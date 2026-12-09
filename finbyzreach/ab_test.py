"""EM-30 and EM-31: A/B test for a campaign, with two to four versions (A, B, C, D).

A share of the audience takes part in the test and is split equally between the versions
(different subject, different content, or both). Email C and D are optional. The rest waits. When the test time is over, the
variant with the higher open or click rate wins (a tie goes to the earlier version, so A) and the winner is sent to the rest.
"""
import hashlib
from math import ceil

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, now_datetime

HOLD = "2999-01-01 00:00:00"  # the rest of the audience waits here until a winner is chosen
MIN_TEST_RECIPIENTS = 2
MIN_SHARE, MAX_SHARE = 5, 50
ALL_VARIANTS = ("A", "B", "C", "D")
METRICS = {"Opens": "custom_opened", "Clicks": "custom_clicked"}


def enabled(campaign):
	return bool(cint(campaign.get("custom_ab_enabled")))


def _field(kind, variant):
	"""Campaign field of a version. B keeps its original names, C and D add a suffix."""
	v = variant.lower()
	if kind == "snapshot_subject":
		return "custom_ab_snapshot_subject" if v == "b" else f"custom_ab_snapshot_subject_{v}"
	if kind == "snapshot_html":
		return "custom_ab_snapshot_html" if v == "b" else f"custom_ab_snapshot_html_{v}"
	return f"custom_ab_{kind}_{v}"


def variants(campaign):
	"""The versions in this test: A, B, and C or D when they have their own email or subject."""
	out = ["A", "B"]
	for variant in ("C", "D"):
		if campaign.get(_field("template", variant)) or str(campaign.get(_field("subject", variant)) or "").strip():
			out.append(variant)
	return out


def validate(campaign):
	"""Throw a clear message when the test settings cannot work."""
	if not enabled(campaign):
		return
	if not (campaign.get("custom_ab_template_b") or str(campaign.get("custom_ab_subject_b") or "").strip()):
		frappe.throw(_("Choose a different email or a different subject for variant B."), title=_("A/B test"))
	share = cint(campaign.get("custom_ab_share"))
	if not MIN_SHARE <= share <= MAX_SHARE:
		frappe.throw(_("The test share must be between {0}% and {1}% of the audience.").format(MIN_SHARE, MAX_SHARE), title=_("A/B test"))
	if cint(campaign.get("custom_ab_hours")) < 1:
		frappe.throw(_("The test must run for at least one hour."), title=_("A/B test"))
	if campaign.get("custom_ab_metric") not in METRICS:
		frappe.throw(_("Choose whether opens or clicks decide the winner."), title=_("A/B test"))


def test_size(eligible_count, share, count=2):
	"""A test group that splits equally between the versions, at least one person each, never above the audience."""
	size = max(count, ceil(eligible_count * cint(share) / 100))
	size = min(size, eligible_count)
	return size - (size % count) if size >= count else size


def _order_key(campaign_name, row):
	return hashlib.sha256(f"{campaign_name}\0{row.normalized_email or row.email}".encode()).hexdigest()


def plan(campaign_name, eligible_rows, share, letters=("A", "B")):
	"""Return [(row, variant, phase)]: the test group first (rotating through the versions), then the rest."""
	ordered = sorted(eligible_rows, key=lambda row: _order_key(campaign_name, row))
	size = test_size(len(ordered), share, len(letters))
	return [
		(row, letters[index % len(letters)] if index < size else "", "Test" if index < size else "Rest")
		for index, row in enumerate(ordered)
	]


def test_end(batches, test_count, hours):
	"""The test ends `hours` after the last batch that carries a test recipient."""
	covered = 0
	for batch in batches:
		covered += batch.size
		if covered >= test_count:
			return add_to_date(get_datetime(batch.scheduled_at), hours=cint(hours))
	return add_to_date(get_datetime(batches[-1].scheduled_at), hours=cint(hours))


def variant_content(campaign, recipient):
	"""Subject and HTML for this recipient: versions B, C and D have their own frozen copy."""
	variant = recipient.get("custom_ab_variant")
	if enabled(campaign) and variant in ("B", "C", "D") and campaign.get(_field("snapshot_html", variant)):
		return campaign.get(_field("snapshot_subject", variant)) or campaign.custom_snapshot_subject, campaign.get(_field("snapshot_html", variant))
	return campaign.custom_snapshot_subject, campaign.custom_snapshot_html


# Email Campaign delivery statuses reached only after SMTP handoff.
HANDED_OFF_STATUSES = ("Sent", "Bounced", "Soft-Bounced", "Marked As Spam")
# Test recipients that have not left the queue yet. A winner picked now would be chosen on partial data.
IN_FLIGHT_STATUSES = ("Planned", "Processing", "Queued")
# How long past its end time a test waits for the last test mails to leave before it is decided anyway.
DECIDE_GRACE_HOURS = 6
MAX_DECIDE_FAILURES = 5
FAILURE_KEY = "finbyzreach_ab_decide_failure|"
DEFERRED_KEY = "finbyzreach_ab_decide_deferred|"
DEFERRED_PAUSE_SECONDS = 10 * 60
MAX_DECISIONS_PER_RUN = 50
MAX_SCANNED_PER_RUN = 4 * MAX_DECISIONS_PER_RUN


def results(campaign_name):
	"""Sent, opened and clicked counts per variant for the test group."""
	table = frappe.qb.DocType("Email Campaign")
	rows = (
		frappe.qb.from_(table)
		.select(
			table.custom_ab_variant,
			frappe.query_builder.functions.Count("*").as_("sent"),
			frappe.query_builder.functions.Sum(table.custom_opened).as_("opened"),
			frappe.query_builder.functions.Sum(table.custom_clicked).as_("clicked"),
		)
		.where(table.campaign_name == campaign_name)
		.where(table.custom_ab_phase == "Test")
		.where(table.custom_email_queue.isnotnull())
		.where(table.custom_email_queue != "")
		# The recipient row keeps its own delivery status, which stays after
		# Log Settings purges the Email Queue row.
		.where(table.custom_delivery_status.isin(HANDED_OFF_STATUSES))
		.groupby(table.custom_ab_variant)
		.run(as_dict=True)
	)
	out = {variant: {"sent": 0, "opened": 0, "clicked": 0} for variant in ALL_VARIANTS}
	for row in rows:
		if row.custom_ab_variant in out:
			out[row.custom_ab_variant] = {"sent": cint(row.sent), "opened": cint(row.opened), "clicked": cint(row.clicked)}
	return out


def choose_winner(stats, metric):
	"""The highest rate wins. A tie, or no data at all, goes to the earlier version, so to A."""
	key = "opened" if metric == "Opens" else "clicked"

	def rate(variant):
		sent = stats[variant]["sent"]
		return stats[variant][key] / sent if sent else 0.0

	winner = "A"
	for variant in ALL_VARIANTS[1:]:
		if variant in stats and stats[variant]["sent"] and rate(variant) > rate(winner):
			winner = variant
	return winner


def decide(campaign_name):
	"""Pick the winner and release the rest of the audience with the winning email."""
	from finbyzreach import email_marketing as mail

	campaign = frappe.get_doc("Campaign", campaign_name, for_update=True)
	if campaign.custom_ab_status != "Testing" or campaign.custom_broadcast_status not in ("Scheduled", "Sending"):
		return None
	waiting = frappe.db.count(
		"Email Campaign",
		{"campaign_name": campaign_name, "custom_ab_phase": "Test", "custom_delivery_status": ["in", list(IN_FLIGHT_STATUSES)]},
	)
	if waiting:
		ends_at = campaign.get("custom_ab_ends_at")
		if not ends_at or now_datetime() < add_to_date(get_datetime(ends_at), hours=DECIDE_GRACE_HOURS):
			# Sending stalled or is slow: wait for the test mails instead of choosing on partial results.
			return {"deferred": waiting}
	stats = results(campaign_name)
	winner = choose_winner(stats, campaign.custom_ab_metric)
	filters = {"campaign_name": campaign_name, "custom_ab_phase": "Rest", "custom_delivery_status": "Planned"}
	rest_count = frappe.db.count("Email Campaign", filters)
	released = 0
	if rest_count:
		batches = mail.calculate_delivery_batches(campaign, rest_count, start_local=now_datetime())
		released = _release_rest(filters, batches, winner)
		frappe.db.set_value("Campaign", campaign_name, "custom_last_scheduled_at", batches[-1].scheduled_at, update_modified=False)
	frappe.db.set_value("Campaign", campaign_name, {"custom_ab_status": "Decided", "custom_ab_winner": winner}, update_modified=False)
	return {"winner": winner, "stats": stats, "released": released}


def _release_rest(filters, batches, winner):
	"""Release the waiting rows batch by batch and return how many rows were really released.

	The batch sizes come from a count taken earlier, so the rows can have changed since. The loop ends
	when no rows are left: rows added meanwhile join the last batch, rows that went away are not counted.
	"""
	cursor = None
	released = 0

	def release_page(limit, batch):
		nonlocal cursor, released
		page = {**filters, "name": [">", cursor]} if cursor else filters
		names = frappe.get_all(
			"Email Campaign", filters=page, pluck="name", order_by="name asc", limit_page_length=limit
		)
		if not names or (cursor and names[-1] <= cursor):
			return 0
		frappe.db.set_value(
			"Email Campaign", {**filters, "name": ["in", names]},
			{"custom_ab_variant": winner, "custom_scheduled_at": batch.scheduled_at,
				"custom_batch_number": batch.number}, update_modified=False,
		)
		cursor = names[-1]
		released += len(names)
		return len(names)

	for batch in batches:
		taken = 0
		while taken < batch.size:
			got = release_page(min(1000, batch.size - taken), batch)
			if not got:
				return released
			taken += got
	while batches and release_page(1000, batches[-1]):
		pass
	return released


def _backoff_minutes(failures):
	return min(10 * 2 ** (max(failures, 1) - 1), 360)


def _failure_state(name):
	state = frappe.cache.get_value(FAILURE_KEY + name)
	return state if isinstance(state, dict) else {"count": 0, "retry_at": None}


def _due_for_retry(name):
	"""A test that keeps failing waits longer each time and is given up on after a few tries."""
	state = _failure_state(name)
	if state["count"] >= MAX_DECIDE_FAILURES:
		return False
	return not state["retry_at"] or now_datetime() >= get_datetime(state["retry_at"])


def _record_failure(name):
	count = _failure_state(name)["count"] + 1
	frappe.cache.set_value(
		FAILURE_KEY + name,
		{"count": count, "retry_at": str(add_to_date(now_datetime(), minutes=_backoff_minutes(count)))},
		expires_in_sec=7 * 86400,
	)
	return count


def decide_due_tests():
	"""Scheduler job: decide every test whose time is over.

	A test that fails is retried with a growing pause (10 min, 20 min, ... up to 6 h) and left alone after
	five failures, so a handful of broken campaigns cannot use up every run and starve the others.
	A test that is waiting for queued test mails is not a decision: it is skipped for ten minutes and
	does not count against the cap of 50 decisions, and one run looks at 200 tests at most.
	"""
	if not frappe.db.has_column("Campaign", "custom_ab_status"):
		return
	decided = 0
	scanned = 0
	for name in frappe.get_all(
		"Campaign",
		filters={"custom_ab_status": "Testing", "custom_broadcast_status": ["in", ["Scheduled", "Sending"]], "custom_ab_ends_at": ["<=", now_datetime()]},
		order_by="custom_ab_ends_at asc, name asc",
		pluck="name",
		limit_page_length=500,
	):
		if decided >= MAX_DECISIONS_PER_RUN or scanned >= MAX_SCANNED_PER_RUN:
			break
		if not _due_for_retry(name) or frappe.cache.get_value(DEFERRED_KEY + name):
			continue
		scanned += 1
		try:
			result = decide(name)
			frappe.db.commit()
			if result is None or (isinstance(result, dict) and "deferred" in result):
				if result:
					frappe.cache.set_value(DEFERRED_KEY + name, 1, expires_in_sec=DEFERRED_PAUSE_SECONDS)
				continue
			decided += 1
			frappe.cache.delete_value(FAILURE_KEY + name)
		except Exception:
			decided += 1
			frappe.db.rollback()
			count = _record_failure(name)
			title = f"A/B test decision failed for {name}"
			if count >= MAX_DECIDE_FAILURES:
				title = f"A/B test decision given up for {name} after {count} failures"
			frappe.log_error(title=title)
