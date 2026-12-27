from __future__ import annotations

from datetime import date, timedelta
import hashlib
import json
from zoneinfo import ZoneInfo

import frappe
from finbyzreach.permission_messages import check_doc_permission, require_permission
from frappe import _
from frappe.utils import cint, get_datetime, getdate, nowdate

from finbyzreach.workflow_email_stats import _handoff_key, _sent_workflow_rows


PAGE_SIZE = 25
METRICS = (
    "sent", "delivered", "opened", "clicked", "unsubscribed",
    "hard_bounce", "soft_bounce", "spam", "replied", "failed", "skipped",
)
FIELD_METRICS = {
    "opened": ("custom_opened", "custom_opened_on"),
    "clicked": ("custom_clicked", "custom_clicked_on"),
    "unsubscribed": ("custom_unsubscribed", "custom_unsubscribed_on"),
    "replied": ("custom_replied", "custom_replied_on"),
    "delivered": ("custom_delivered", "custom_delivered_on"),
}
FEEDBACK_METRICS = {
    "hard_bounce": "Bounced",
    "soft_bounce": "Soft-Bounced",
    "spam": "Marked As Spam",
}
EFFECTIVE_STATUS = (
    "case when comm.delivery_status in ('Bounced', 'Soft-Bounced', 'Marked As Spam') "
    "then comm.delivery_status else ec.custom_delivery_status end"
)
REPLY_CONDITION = (
    "ec.custom_replied = 1 and exists ("
    "select 1 from `tabCommunication` reply "
    "where reply.in_reply_to = ec.custom_communication "
    "and reply.sent_or_received = 'Received' "
    "and lower(trim(reply.sender)) = lower(trim(ec.custom_recipient_email)))"
)
COMPLETED_STATUSES = ("Sent", "Failed", "Bounced", "Soft-Bounced", "Marked As Spam")
# Skipped recipients (opted out, bounced earlier, duplicate...) are counted next to the completed sends,
# but they never count as attempts: "eligible", the acceptance rate and the engagement rates ignore them.
COHORT_STATUSES = COMPLETED_STATUSES + ("Skipped",)
COHORT_TIME = "coalesce(q.modified, ec.modified)"
AGGREGATE_FIELDS = ("eligible", "sent", "failed", "hard_bounce", "soft_bounce", "spam", "opened", "clicked", "unsubscribed", "replied", "skipped")
COHORT_NOTE = (
    "Period membership uses Email Queue update time, or the recipient update time when no queue exists. "
    "Older send dates may be approximate if these records were updated later. Engagement includes later recorded actions."
)


def _campaign_names(scope, value):
    require_permission("Campaign", "read")
    require_permission("Email Campaign", "read")
    if scope not in ("campaign", "template") or not value:
        frappe.throw(_("Select a campaign or email template"))
    value = str(value)
    if scope == "campaign":
        campaign = frappe.get_doc("Campaign", value)
        check_doc_permission(campaign, "read")
        if not campaign.custom_email_template:
            frappe.throw(_("Select an email broadcast campaign"))
        return [campaign.name]
    require_permission("Email Template", "read")
    if not frappe.db.exists("Email Template", value):
        frappe.throw(_("Email Template does not exist"))
    return frappe.get_list(
        "Campaign",
        filters={"custom_email_template": value},
        pluck="name",
        limit_page_length=0,
    )


def _where(names, alias="ec"):
    return f"{alias}.campaign_name in ({', '.join(['%s'] * len(names))})"


def _summary(names):
    if not names:
        return {"eligible": 0, **{key: (None if key == "delivered" else 0) for key in METRICS}}
    rows = frappe.db.sql(
        f"""
        select
            sum(ec.custom_delivery_status not in ('Skipped', 'Cancelled')) eligible,
            sum(({EFFECTIVE_STATUS}) = 'Sent') sent,
            sum(({EFFECTIVE_STATUS}) = 'Failed') failed,
            sum(ec.custom_delivery_status = 'Skipped') skipped,
            sum(({EFFECTIVE_STATUS}) = 'Bounced') hard_bounce,
            sum(({EFFECTIVE_STATUS}) = 'Soft-Bounced') soft_bounce,
            sum(({EFFECTIVE_STATUS}) = 'Marked As Spam') spam,
            sum(ec.custom_opened = 1) opened,
            sum(ec.custom_clicked = 1) clicked,
            sum(ec.custom_unsubscribed = 1) unsubscribed,
            sum(ec.custom_delivered = 1) delivered,
            sum(({REPLY_CONDITION})) replied
        from `tabEmail Campaign` ec
        left join `tabCommunication` comm on comm.name = ec.custom_communication
        where {_where(names)}
        """,
        names,
        as_dict=True,
    )
    data = {key: cint(value) for key, value in (rows[0] if rows else {}).items()}
    if not _delivery_events_on(names):
        data["delivered"] = None
    return data


BENCHMARK_DAYS = 180
BENCHMARK_CACHE_SECONDS = 300
BENCHMARK_MIN_ACCEPTED = 30
BENCHMARK_MIN_CAMPAIGNS = 2
SEND_TIME_ZONE = "Europe/Zurich"
SEND_TIME_MAX_ROWS = 100000
SEND_TIME_MIN_OPENS = 10
SEND_TIME_MIN_SENT = 20


def _pct(count, total):
    return round(100 * count / total, 2) if total else None


def _benchmark(current_names):
    """Your own average over the other campaigns of the last 180 days, so a result is read against what is
    normal for you. None when there is too little to compare with (under 30 accepted mails or 2 campaigns)."""
    try:
        others = [name for name in _broadcast_names() if name not in set(current_names)]
    except frappe.PermissionError:
        return None
    if not others:
        return None
    today = getdate(nowdate())
    totals = {key: 0 for key in AGGREGATE_FIELDS}
    campaigns = set()
    for row in _cohort_rows(others, today - timedelta(days=BENCHMARK_DAYS), today):
        for key in AGGREGATE_FIELDS:
            totals[key] += cint(row.get(key))
        if cint(row.get("eligible")):
            campaigns.add(row.get("campaign_name"))
    accepted = totals["sent"] + totals["hard_bounce"] + totals["soft_bounce"] + totals["spam"]
    if accepted < BENCHMARK_MIN_ACCEPTED or len(campaigns) < BENCHMARK_MIN_CAMPAIGNS:
        return None
    completed = accepted + totals["failed"]
    return {
        "days": BENCHMARK_DAYS,
        "accepted": accepted,
        "campaigns": len(campaigns),
        "open_rate": _pct(totals["opened"], accepted),
        "click_rate": _pct(totals["clicked"], accepted),
        "click_to_open": _pct(totals["clicked"], totals["opened"]),
        "unsubscribe_rate": _pct(totals["unsubscribed"], accepted),
        "bounce_rate": _pct(totals["hard_bounce"] + totals["soft_bounce"], completed),
        "spam_rate": _pct(totals["spam"], accepted),
    }


def _cached_benchmark(current_names):
    """_benchmark for a few minutes. It reads every campaign of 180 days and changes slowly, but it depends on
    which campaigns this user may read, so the user is part of the key."""
    names_hash = hashlib.sha1(",".join(sorted(current_names)).encode()).hexdigest()
    key = f"finbyzreach_report_benchmark|{frappe.session.user}|{names_hash}"
    cached = frappe.cache.get_value(key)
    if cached is not None:
        return cached or None
    result = _benchmark(current_names)
    # {} stands for "too little to compare with", so that is cached too.
    frappe.cache.set_value(key, result or {}, expires_in_sec=BENCHMARK_CACHE_SECONDS)
    return result


def _clients(names):
    """Mail apps and devices behind the opens of these campaigns. Opens from before the mail app was
    recorded show as 'Not recorded'."""
    empty = {"opened": 0, "recorded": 0, "clients": [], "devices": []}
    if not names:
        return empty
    rows = frappe.db.sql(
        f"""
        select coalesce(nullif(ec.custom_open_client, ''), 'Not recorded') client,
            coalesce(nullif(ec.custom_open_device, ''), 'Unknown') device, count(*) total
        from `tabEmail Campaign` ec
        where ec.custom_opened = 1 and {_where(names)}
        group by 1, 2
        """,
        names,
        as_dict=True,
    )
    clients, devices = {}, {}
    for row in rows:
        clients[row.client] = clients.get(row.client, 0) + cint(row.total)
        if row.client != "Not recorded":
            devices[row.device] = devices.get(row.device, 0) + cint(row.total)
    opened = sum(clients.values())

    def ranked(values):
        ordered = sorted(values.items(), key=lambda item: (-item[1], item[0]))
        return [{"name": name, "count": count} for name, count in ordered]

    return {
        "opened": opened,
        "recorded": opened - clients.get("Not recorded", 0),
        "clients": ranked(clients),
        "devices": ranked(devices),
    }


def _local(value):
    """A site-time datetime as Swiss time, which is the time the Studio schedules in."""
    if not value:
        return None
    return get_datetime(value).replace(tzinfo=ZoneInfo(frappe.utils.get_system_timezone())).astimezone(ZoneInfo(SEND_TIME_ZONE))


def _bucket_send_time(rows):
    """Count opens by hour and weekday of the open, and sends and opens by weekday of the send (Swiss time).
    Monday is 0."""
    opens_by_hour, opens_by_weekday = [0] * 24, [0] * 7
    sent_by_weekday, opened_by_send_weekday = [0] * 7, [0] * 7
    for row in rows:
        # A row may stand for several mails with the same minute (key "n"), which keeps the query small.
        weight = cint(row.get("n")) or 1
        sent = _local(row.get("released"))
        if sent:
            sent_by_weekday[sent.weekday()] += weight
            if cint(row.get("opened")):
                opened_by_send_weekday[sent.weekday()] += weight
        opened = _local(row.get("opened_on")) if cint(row.get("opened")) else None
        if opened:
            opens_by_hour[opened.hour] += weight
            opens_by_weekday[opened.weekday()] += weight
    weekdays = [
        {"weekday": day, "sent": sent_by_weekday[day], "opened": opened_by_send_weekday[day], "open_rate": _pct(opened_by_send_weekday[day], sent_by_weekday[day])}
        for day in range(7)
    ]
    total_opens = sum(opens_by_hour)
    best_hour = max(range(24), key=lambda hour: (opens_by_hour[hour], -hour)) if total_opens >= SEND_TIME_MIN_OPENS else None
    solid = [row for row in weekdays if row["sent"] >= SEND_TIME_MIN_SENT and row["open_rate"] is not None]
    best_weekday = max(solid, key=lambda row: (row["open_rate"], row["sent"]))["weekday"] if len(solid) >= 2 else None
    return {
        "timezone": SEND_TIME_ZONE,
        "opens_by_hour": opens_by_hour,
        "opens_by_weekday": opens_by_weekday,
        "send_weekdays": weekdays,
        "total_sent": sum(sent_by_weekday),
        "total_opens": total_opens,
        "best_hour": best_hour,
        "best_weekday": best_weekday,
        "min_opens": SEND_TIME_MIN_OPENS,
        "min_sent": SEND_TIME_MIN_SENT,
    }


@frappe.whitelist(methods=["GET"])
def get_send_time_insights(days=90):
    """When mails are opened (hour and weekday) and which send weekday gets the best open rate."""
    days = cint(days)
    if days not in (30, 90, 180):
        frappe.throw(_("Choose 30, 90 or 180 days"))
    names = _broadcast_names()
    if not names:
        return {**_bucket_send_time([]), "days": days, "truncated": False}
    first = getdate(nowdate()) - timedelta(days=days)
    # Counted in SQL per minute, not per mail: the hour and weekday are taken in Swiss time afterwards, and a
    # minute (not an hour) keeps that right for a site time zone with a half-hour offset.
    where = f"""{_where(names)} and ec.custom_released_at >= %s
            and ec.custom_delivery_status in ('Sent', 'Bounced', 'Soft-Bounced', 'Marked As Spam')"""
    sent = frappe.db.sql(
        f"""
        select date_format(ec.custom_released_at, '%%Y-%%m-%%d %%H:%%i:00') released, ec.custom_opened opened, count(*) n
        from `tabEmail Campaign` ec
        where {where}
        group by 1, 2
        limit {SEND_TIME_MAX_ROWS + 1}
        """,
        [*names, first],
        as_dict=True,
    )
    opens = frappe.db.sql(
        f"""
        select date_format(ec.custom_opened_on, '%%Y-%%m-%%d %%H:%%i:00') opened_on, 1 opened, count(*) n
        from `tabEmail Campaign` ec
        where {where} and ec.custom_opened = 1 and ec.custom_opened_on is not null
        group by 1
        limit {SEND_TIME_MAX_ROWS + 1}
        """,
        [*names, first],
        as_dict=True,
    )
    truncated = len(sent) > SEND_TIME_MAX_ROWS or len(opens) > SEND_TIME_MAX_ROWS
    rows = sent[:SEND_TIME_MAX_ROWS] + opens[:SEND_TIME_MAX_ROWS]
    return {**_bucket_send_time(rows), "days": days, "truncated": truncated}


@frappe.whitelist(methods=["GET"])
def get_campaign_summary(campaign_name, days=30):
    """Return completed send cohorts for one permitted broadcast campaign."""
    names = _campaign_names("campaign", campaign_name)
    if str(days) not in ("7", "30", "90"):
        frappe.throw(_("Choose 7, 30 or 90 days"))
    first, last = _period_range(str(days))[:2]
    summary = _empty_aggregate(names)
    for row in _cohort_rows(names, first, last):
        _add_counts(summary, row)
    return {**summary, **_rates(summary)}


def _period_range(period="previous_month", from_date=None, to_date=None):
    if period == "custom":
        first, last, label = _timeline_range(30, from_date, to_date)
    elif period == "previous_month":
        if from_date or to_date:
            frappe.throw(_("Custom dates require the Custom period"))
        first_of_month = getdate(nowdate()).replace(day=1)
        last = first_of_month - timedelta(days=1)
        first = last.replace(day=1)
        label = _("Previous calendar month: {0} to {1}").format(first.isoformat(), last.isoformat())
    elif str(period) in ("7", "30", "90"):
        if from_date or to_date:
            frappe.throw(_("Custom dates require the Custom period"))
        first, last, label = _timeline_range(period)
    else:
        frappe.throw(_("Choose a valid period"))
    return first, last, {"from_date": first.isoformat(), "to_date": last.isoformat(), "label": label}


def _read_reporting_permissions():
    for doctype in ("Campaign", "Email Campaign", "Lead"):
        require_permission(doctype, "read")


def _broadcast_names():
    _read_reporting_permissions()
    return [
        row.name for row in frappe.get_list(
            "Campaign", filters={"custom_email_template": ["is", "set"]},
            fields=["name", "custom_email_template"], limit_page_length=0,
        ) if row.custom_email_template
    ]


@frappe.whitelist()
def get_comparison_options(scope="campaign"):
    _read_reporting_permissions()
    if scope not in ("campaign", "template"):
        frappe.throw(_("Choose a valid comparison type"))
    campaigns = frappe.get_list(
        "Campaign", filters={"custom_email_template": ["is", "set"]},
        fields=["name", "custom_email_template"], limit_page_length=0,
    )
    if scope == "campaign":
        return sorted(row.name for row in campaigns if row.custom_email_template)
    require_permission("Email Template", "read")
    template_names = {row.custom_email_template for row in campaigns if row.custom_email_template}
    if not template_names:
        return []
    return frappe.get_list(
        "Email Template", filters={"name": ["in", sorted(template_names)]},
        pluck="name", limit_page_length=0, order_by="name asc",
    )


def _delivery_events_on(names=None):
    """Delivered counts exist only when Mailgun reports them (Mailgun Settings).

    Given campaign names, only when at least one of them sends, or already sent mail, from an Email Account
    that is a Mailgun account. The sent mail is checked too because a campaign's account can be changed
    after sending. Mail sent through another account never gets a delivery event, so its Delivered is
    unavailable, not zero.
    """
    from finbyzreach.mailgun import accounts, enabled

    if not enabled():
        return False
    if names is None:
        return True
    used = sorted({row.email_account for row in accounts() if row.email_account})
    names = list(names)
    if not used or not names:
        return False
    if frappe.db.exists("Campaign", {"name": ["in", names], "custom_email_account": ["in", used]}):
        return True
    return _sent_through(names, used)


def _sent_through(names, email_accounts):
    """True when a recipient of these campaigns was sent from one of these Email Accounts."""
    recipient, queue = frappe.qb.DocType("Email Campaign"), frappe.qb.DocType("Email Queue")
    query = (
        frappe.qb.from_(recipient)
        .join(queue)
        .on(queue.name == recipient.custom_email_queue)
        .select(recipient.name)
        .where(recipient.campaign_name.isin(names) & queue.email_account.isin(email_accounts))
        .limit(1)
    )
    return bool(query.run())


def _empty_aggregate(names=None, on=None):
    """Zeroed counts. `on` is the answer of _delivery_events_on(names) when the caller already has it,
    so a loop over days or campaigns does not ask the database again for each one."""
    if on is None:
        on = _delivery_events_on(names)
    return {**{key: 0 for key in AGGREGATE_FIELDS}, "delivered": 0 if on else None}


def _rates(counts):
    accepted = sum(cint(counts.get(key)) for key in ("sent", "hard_bounce", "soft_bounce", "spam"))
    completed = accepted + cint(counts.get("failed"))
    return {
        "accepted": accepted,
        "completed": completed,
        "acceptance_rate": round(100 * accepted / completed, 1) if completed else None,
        "open_rate": round(100 * cint(counts.get("opened")) / accepted, 1) if accepted else None,
        "click_rate": round(100 * cint(counts.get("clicked")) / accepted, 1) if accepted else None,
        "reply_rate": round(100 * cint(counts.get("replied")) / accepted, 1) if accepted else None,
    }


def _cohort_rows(names, first, last, daily=False):
    if not names:
        return []
    grouped = "date(cohort_time), ec.campaign_name" if daily else "ec.campaign_name"
    day_column = "date(cohort_time) as day," if daily else ""
    rows = []
    for offset in range(0, len(names), 500):
        batch = names[offset:offset + 500]
        rows.extend(frappe.db.sql(
            f"""
            select ec.campaign_name, {day_column}
                sum(effective_status <> 'Skipped') eligible,
                sum(effective_status = 'Skipped') skipped,
                sum(effective_status = 'Sent') sent,
                sum(effective_status = 'Failed') failed,
                sum(effective_status = 'Bounced') hard_bounce,
                sum(effective_status = 'Soft-Bounced') soft_bounce,
                sum(effective_status = 'Marked As Spam') spam,
                sum(ec.custom_opened = 1) opened,
                sum(ec.custom_clicked = 1) clicked,
                sum(ec.custom_unsubscribed = 1) unsubscribed,
                sum(ec.custom_delivered = 1) delivered,
                sum(({REPLY_CONDITION})) replied
            from (
                select ec.name, ec.campaign_name, ec.custom_communication, ec.custom_recipient_email,
                    ec.custom_opened, ec.custom_clicked, ec.custom_unsubscribed, ec.custom_replied, ec.custom_delivered,
                    {EFFECTIVE_STATUS} effective_status, {COHORT_TIME} cohort_time
                from `tabEmail Campaign` ec
                left join `tabEmail Queue` q on q.name = ec.custom_email_queue
                left join `tabCommunication` comm on comm.name = ec.custom_communication
                where {_where(batch)}
            ) ec
            where effective_status in ({', '.join(['%s'] * len(COHORT_STATUSES))})
                and cohort_time >= %s and cohort_time < %s
            group by {grouped}
            """,
            [*batch, *COHORT_STATUSES, first, last + timedelta(days=1)],
            as_dict=True,
        ))
    return rows


def _add_counts(target, row):
    for key in AGGREGATE_FIELDS:
        target[key] += cint(row.get(key))
    if target.get("delivered") is not None:
        target["delivered"] += cint(row.get("delivered"))


@frappe.whitelist()
def get_overview(period="previous_month", from_date=None, to_date=None):
    first, last, selected_range = _period_range(period, from_date, to_date)
    names = _broadcast_names()
    on = _delivery_events_on(names)
    summary = _empty_aggregate(names, on)
    daily = {}
    for row in _cohort_rows(names, first, last, daily=True):
        _add_counts(summary, row)
        day = str(row.day)
        _add_counts(daily.setdefault(day, _empty_aggregate(names, on)), row)
    return {
        "summary": {**summary, **_rates(summary)},
        "trend": [
            {"date": str(first + timedelta(days=offset)), **daily.get(str(first + timedelta(days=offset)), _empty_aggregate(names, on))}
            for offset in range((last - first).days + 1)
        ],
        "campaign_count": len(names),
        "range": selected_range,
        "note": _(COHORT_NOTE),
    }


@frappe.whitelist()
def get_workflow_overview(period="previous_month", from_date=None, to_date=None):
    """EM-27: e-mails sent by automation workflows, shown next to the campaigns and never mixed with them."""
    first, last, selected_range = _period_range(period, from_date, to_date)
    _read_reporting_permissions()
    summary = {"sent": 0, "opened": 0, "clicked": 0, "hard_bounce": 0, "soft_bounce": 0, "spam": 0, "unsubscribed": 0}
    emails = set()
    if frappe.db.table_exists("Automation Effect Ledger"):
        communications = set()
        handoffs = set()
        after = None
        while True:
            filters = [
                ["status", "=", "COMPLETED"],
                ["completed_at", ">=", first],
                ["completed_at", "<", last + timedelta(days=1)],
            ]
            if after:
                filters.append(["name", ">", after])
            rows = frappe.get_all(
                "Automation Effect Ledger", filters=filters,
                fields=["name", "result_json"], order_by="name asc", limit_page_length=500,
            )
            # The overview combines all workflows; the shared handoff verifier
            # does not need their display names here.
            for row in rows:
                row.workflow = row.title = None
            for row in _sent_workflow_rows(rows):
                key = _handoff_key(row)
                if key in handoffs:
                    continue
                handoffs.add(key)
                communications.add(row["communication"])
                if row.get("email_template"):
                    emails.add(row["email_template"])
            if len(rows) < 500:
                break
            after = rows[-1].name
        summary["sent"] = len(handoffs)
        kinds = {"Opened": "opened", "Clicked": "clicked", "Bounced": "hard_bounce", "Soft-Bounced": "soft_bounce", "Unsubscribed": "unsubscribed"}
        seen = {key: set() for key in kinds.values()}
        communications = sorted(communications)
        if frappe.db.table_exists("Email Tracking Event"):
            for offset in range(0, len(communications), 500):
                for event in frappe.get_all(
                    "Email Tracking Event",
                    filters={"communication": ["in", communications[offset:offset + 500]], "event_type": ["in", list(kinds)]},
                    fields=["communication", "event_type"], limit_page_length=0,
                ):
                    seen[kinds[event.event_type]].add(event.communication)
        for key, values in seen.items():
            summary[key] = len(values)
    accepted = summary["sent"]
    summary["open_rate"] = round(100 * summary["opened"] / accepted, 1) if accepted else None
    summary["click_rate"] = round(100 * summary["clicked"] / accepted, 1) if accepted else None
    return {"summary": summary, "email_count": len(emails), "range": selected_range}


@frappe.whitelist()
def get_comparison(scope="campaign", values=None, period="previous_month", from_date=None, to_date=None):
    first, last, selected_range = _period_range(period, from_date, to_date)
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except ValueError:
            frappe.throw(_("Select 2 to 5 campaigns or email templates"))
    if scope not in ("campaign", "template") or not isinstance(values, list) or not 2 <= len(values) <= 5 or any(not isinstance(value, str) or not value.strip() for value in values) or len(set(values)) != len(values):
        frappe.throw(_("Select 2 to 5 distinct campaigns or email templates"))
    selections = {}
    for value in values:
        selections[value] = _campaign_names(scope, value)
    all_names = list(dict.fromkeys(name for names in selections.values() for name in names))
    counts_by_campaign = {name: _empty_aggregate() for name in all_names}
    for row in _cohort_rows(all_names, first, last):
        _add_counts(counts_by_campaign[row.campaign_name], row)
    results = []
    for value, names in selections.items():
        summary = _empty_aggregate(names)
        for name in names:
            _add_counts(summary, counts_by_campaign[name])
        results.append({"name": value, "campaign_count": len(names), "summary": {**summary, **_rates(summary)}})
    return {"scope": scope, "items": results, "range": selected_range, "note": _(COHORT_NOTE)}


def _timeline_range(days, from_date=None, to_date=None):
    if from_date or to_date:
        if not from_date or not to_date:
            frappe.throw(_("Select both From Date and To Date"))
        try:
            first_day = date.fromisoformat(str(from_date))
            last_day = date.fromisoformat(str(to_date))
        except ValueError:
            frappe.throw(_("Enter valid timeline dates"))
        if first_day > last_day:
            frappe.throw(_("From Date must be on or before To Date"))
        if (last_day - first_day).days >= 366:
            frappe.throw(_("Select no more than 366 days for the timeline"))
        label = _("{0} to {1}").format(first_day.isoformat(), last_day.isoformat())
    else:
        days = cint(days)
        if days not in (7, 30, 90):
            frappe.throw(_("Choose a 7, 30, or 90 day timeline"))
        last_day = getdate(nowdate())
        first_day = last_day - timedelta(days=days - 1)
        label = _("Last {0} days").format(days)
    return first_day, last_day, label


def _trend(names, first_day, last_day):
    if not names:
        return []
    end_exclusive = last_day + timedelta(days=1)
    series = {}
    for metric, (flag, timestamp) in FIELD_METRICS.items():
        condition = f"({REPLY_CONDITION})" if metric == "replied" else f"ec.`{flag}` = 1"
        rows = frappe.db.sql(
            f"""
            select date(ec.`{timestamp}`) day, count(*) total
            from `tabEmail Campaign` ec
            where {_where(names)} and {condition}
              and ec.`{timestamp}` >= %s and ec.`{timestamp}` < %s
            group by date(ec.`{timestamp}`)
            """,
            [*names, first_day, end_exclusive],
            as_dict=True,
        )
        for row in rows:
            series.setdefault(str(row.day), {})[metric] = cint(row.total)
    for metric, status in (
        ("sent", "Sent"), ("failed", "Failed"),
        ("hard_bounce", "Bounced"), ("soft_bounce", "Soft-Bounced"),
        ("spam", "Marked As Spam"),
    ):
        if metric == "sent":
            action_time = COHORT_TIME
        elif metric == "failed":
            action_time = "coalesce(q.modified, ec.modified)"
        else:
            action_time = "coalesce(comm.modified, ec.modified)"
        rows = frappe.db.sql(
            f"""
            select date({action_time}) day, count(*) total
            from `tabEmail Campaign` ec
            left join `tabEmail Queue` q on q.name = ec.custom_email_queue
            left join `tabCommunication` comm on comm.name = ec.custom_communication
            where {_where(names)} and ({EFFECTIVE_STATUS}) = %s
              and {action_time} >= %s and {action_time} < %s
            group by date({action_time})
            """,
            [*names, status, first_day, end_exclusive],
            as_dict=True,
        )
        for row in rows:
            series.setdefault(str(row.day), {})[metric] = cint(row.total)
    return [
        {"date": str(first_day + timedelta(days=offset)), **series.get(str(first_day + timedelta(days=offset)), {})}
        for offset in range((last_day - first_day).days + 1)
    ]


def _link_clicks(names, limit=25):
    """EM-35: people who clicked each link. Clicks are logged once per recipient and link."""
    if not names or not frappe.db.table_exists("Email Tracking Event"):
        return []
    rows = frappe.db.sql(
        f"""
        select url, count(*) clicks, max(event_time) last_click
        from `tabEmail Tracking Event`
        where event_type = 'Clicked' and ifnull(url, '') <> ''
            and marketing_email_campaign in ({', '.join(['%s'] * len(names))})
        group by url
        order by clicks desc, url asc
        limit %s
        """,
        [*names, limit],
        as_dict=True,
    )
    return [{"url": row.url, "clicks": cint(row.clicks), "last_click": str(row.last_click or "")} for row in rows]


def _utm_values(names):
    """EM-32: the UTM values added to every link of these campaigns."""
    if not names:
        return []
    fields = ["custom_utm_source", "custom_utm_medium", "custom_utm_campaign"]
    if not all(frappe.db.has_column("Campaign", field) for field in fields):
        return []
    rows = frappe.get_all("Campaign", filters={"name": ["in", names[:200]]}, fields=fields, limit_page_length=200)
    seen, result = set(), []
    for row in rows:
        key = (row.custom_utm_source or "", row.custom_utm_medium or "", row.custom_utm_campaign or "")
        if key not in seen:
            seen.add(key)
            result.append({"source": key[0], "medium": key[1], "campaign": key[2]})
    return result[:10]


@frappe.whitelist()
def get_report(scope="campaign", value=None, days=30, from_date=None, to_date=None):
    first_day, last_day, range_label = _timeline_range(days, from_date, to_date)
    names = _campaign_names(scope, value)
    return {
        "summary": _summary(names),
        "links": _link_clicks(names),
        "utm": _utm_values(names),
        "trend": _trend(names, first_day, last_day),
        "benchmark": _cached_benchmark(names),
        "clients": _clients(names),
        "campaign_count": len(names),
        "days": (last_day - first_day).days + 1,
        "range": {"from_date": first_day.isoformat(), "to_date": last_day.isoformat(), "label": range_label},
        "notes": {
            "delivered": (
                _("Delivered as reported by Mailgun. A mail sent before Mailgun events were switched on has no receipt.")
                if _delivery_events_on(names)
                else _("Inbox delivery receipts are not available; Sent means the mail server accepted the message.")
            ),
            "opened": _("Counted when the tracking image in the mail loads. Image blocking and mail-app privacy features make opens approximate, so clicks are the firmer signal. Percent of accepted sends."),
            "hard_bounce": _("Recorded Frappe Communication Bounced statuses. Missing provider feedback cannot be counted."),
            "soft_bounce": _("Recorded Frappe Communication Soft-Bounced statuses. Missing provider feedback cannot be counted."),
            "spam": _("Recorded Frappe Communication Marked As Spam statuses, as reported by the mail provider through Mailgun. Gmail does not tell senders who marked a mail as spam, so those complaints are not counted here. Zero does not prove no complaints occurred."),
            "timeline": _("Sent dates use mail queue update time, or recipient update time when the queue is missing; these dates may be approximate. Bounce and spam dates use Communication update time. Engagement dates use the first recorded action."),
        },
    }


def _metric_query(names, metric):
    """FROM/WHERE for the recipients behind one metric, plus the action-time expression."""
    if metric in FIELD_METRICS:
        flag, field = FIELD_METRICS[metric]
        condition = f"({REPLY_CONDITION})" if metric == "replied" else f"ec.`{flag}` = 1"
        condition_args = []
        timestamp, timestamp_args = f"ec.`{field}`", []
    else:
        status = FEEDBACK_METRICS.get(metric, "Skipped" if metric == "skipped" else ("Sent" if metric == "sent" else "Failed"))
        condition, condition_args = f"({EFFECTIVE_STATUS}) = %s", [status]
        if metric == "sent":
            timestamp = COHORT_TIME
        elif metric in ("failed", "skipped"):
            timestamp = "coalesce(q.modified, ec.modified)"
        else:
            timestamp = "coalesce(comm.modified, ec.modified)"
        timestamp_args = []
    base = f"""from `tabEmail Campaign` ec
        left join `tabEmail Queue` q on q.name = ec.custom_email_queue
        left join `tabCommunication` comm on comm.name = ec.custom_communication
        where {_where(names)} and {condition}"""
    return base, condition_args, timestamp, timestamp_args


EXPORT_LIMIT = 50000
SEGMENT_LIMIT = 5000


@frappe.whitelist()
def export_metric(scope="campaign", value=None, metric="opened"):
    """EM-34: download the people behind a number as CSV."""
    import csv
    from io import StringIO

    if metric not in METRICS:
        frappe.throw(_("Invalid metric"))
    names = _campaign_names(scope, value)
    require_permission("Email Campaign", "export")
    if not names:
        frappe.throw(_("There is nobody behind this number yet"))
    base, condition_args, timestamp, _unused = _metric_query(names, metric)
    rows = frappe.db.sql(
        f"""select ec.custom_recipient_email email, ec.email_campaign_for audience, ec.recipient record,
                   ec.campaign_name campaign, {timestamp} action_time,
                   coalesce(ec.custom_error_message, ec.custom_excluded_reason) reason
            {base} order by action_time desc, ec.name desc limit %s""",
        [*names, *condition_args, EXPORT_LIMIT],
        as_dict=True,
    )
    out = StringIO()
    writer = csv.writer(out)
    writer.writerow([_("Email"), _("Record type"), _("Record"), _("Campaign"), _("Action time"), _("Reason")])
    for row in rows:
        # A leading = + - @, tab or return would be run as a formula by spreadsheet programs.
        cells = [row.email, row.audience, row.record, row.campaign, str(row.action_time or ""), row.reason or ""]
        writer.writerow(["'" + c if c and c[0] in "=+-@\t\r" else c for c in cells])
    frappe.response["filename"] = f"email-{metric}-{nowdate()}.csv"
    frappe.response["filecontent"] = out.getvalue().encode("utf-8-sig")
    frappe.response["type"] = "download"


@frappe.whitelist(methods=["POST"])
def save_metric_as_segment(scope="campaign", value=None, metric="opened", segment_name=None):
    """EM-34: turn the people behind a number into a static segment."""
    from finbyzreach.segments import change_segment_members, create_segment

    if metric not in METRICS:
        frappe.throw(_("Invalid metric"))
    segment_name = str(segment_name or "").strip()
    if not segment_name:
        frappe.throw(_("Give the segment a name"))
    names = _campaign_names(scope, value)
    if not names:
        frappe.throw(_("There is nobody behind this number yet"))
    base, condition_args, _timestamp, _unused = _metric_query(names, metric)
    rows = frappe.db.sql(
        f"select distinct ec.email_campaign_for audience, ec.recipient record {base} limit %s",
        [*names, *condition_args, SEGMENT_LIMIT + 1],
        as_dict=True,
    )
    rows = [row for row in rows if row.record]
    if not rows:
        frappe.throw(_("There is nobody behind this number yet"))
    if len(rows) > SEGMENT_LIMIT:
        frappe.throw(_("More than {0} people. Use Export instead.").format(SEGMENT_LIMIT))
    audiences = {row.audience or "Lead" for row in rows}
    if len(audiences) > 1:
        frappe.throw(_("These recipients are of different types ({0}). Select one campaign.").format(", ".join(sorted(audiences))))
    audience = audiences.pop()
    segment = create_segment(segment_name, "Static", "[]", audience_doctype=audience)
    records = sorted({row.record for row in rows})
    for start in range(0, len(records), 500):
        change_segment_members(segment["name"], json.dumps(records[start:start + 500]), "add")
    return {"name": segment["name"], "count": len(records), "audience_doctype": audience}


@frappe.whitelist()
def get_details(scope="campaign", value=None, metric="opened", page=1):
    if metric not in METRICS:
        frappe.throw(_("Invalid metric"))
    names = _campaign_names(scope, value)
    page = max(1, cint(page))
    if not names:
        return {"rows": [], "total": 0, "page": page, "page_size": PAGE_SIZE}

    base, condition_args, timestamp, timestamp_args = _metric_query(names, metric)
    total = cint(frappe.db.sql(f"select count(*) {base}", [*names, *condition_args])[0][0])
    rows = frappe.db.sql(
        f"""
        select ec.name, ec.campaign_name, ec.recipient lead, ec.email_campaign_for audience_doctype,
               ec.custom_contact contact,
               ec.custom_recipient_email email, coalesce(ec.custom_error_message, ec.custom_excluded_reason) error,
               {timestamp} action_time
        {base}
        order by action_time desc, ec.name desc
        limit %s offset %s
        """,
        [*timestamp_args, *names, *condition_args, PAGE_SIZE, (page - 1) * PAGE_SIZE],
        as_dict=True,
    )
    lead_names = list({row.lead for row in rows if row.lead and row.audience_doctype == "Lead"})
    customer_names = list({row.lead for row in rows if row.lead and row.audience_doctype == "Customer"})
    contact_key_names = list({row.lead for row in rows if row.lead and row.audience_doctype == "Contact"})
    lead_labels = {row.name: row.lead_name or row.name for row in frappe.get_list(
        "Lead", filters={"name": ["in", lead_names]}, fields=["name", "lead_name"], limit_page_length=0,
    )} if lead_names and frappe.has_permission("Lead", "read") else {}
    customer_labels = {row.name: row.customer_name or row.name for row in frappe.get_list(
        "Customer", filters={"name": ["in", customer_names]}, fields=["name", "customer_name"], limit_page_length=0,
    )} if customer_names and frappe.has_permission("Customer", "read") else {}
    contact_ref_names = list({row.contact for row in rows if row.contact})
    contact_labels = {row.name: row.full_name or row.name for row in frappe.get_list(
        "Contact", filters={"name": ["in", contact_ref_names]}, fields=["name", "full_name"], limit_page_length=0,
    )} if contact_ref_names and frappe.has_permission("Contact", "read") else {}
    contact_key_labels = {row.name: row.full_name or row.name for row in frappe.get_list(
        "Contact", filters={"name": ["in", contact_key_names]}, fields=["name", "full_name"], limit_page_length=0,
    )} if contact_key_names and frappe.has_permission("Contact", "read") else {}
    for row in rows:
        if row.audience_doctype == "Customer":
            row["full_name"] = customer_labels.get(row.lead, row.lead or row.email)
            if row.contact:
                row["full_name"] += " / " + contact_labels.get(row.contact, row.contact)
        elif row.audience_doctype == "Contact":
            row["full_name"] = contact_key_labels.get(row.lead, row.lead or row.email)
        else:
            row["full_name"] = lead_labels.get(row.lead, row.lead or row.email)
    return {"rows": rows, "total": total, "page": page, "page_size": PAGE_SIZE}
