from __future__ import annotations

import json
import math
import re
from collections import Counter
from datetime import UTC, timedelta
from email.utils import formataddr
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frappe
from finbyzreach.permission_messages import check_doc_permission, require_permission
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils import (
	cint,
	get_datetime,
	get_system_timezone,
	get_url,
	now_datetime,
	slug,
	strip_html,
	validate_email_address,
)
from frappe.utils.verified_command import get_signed_params

from finbyzreach.email_template_builder.api import _check_test_email_rate_limit
from finbyzreach.email_template_builder.services import (
	get_campaign_snapshot,
	render_campaign_snapshot,
)
from finbyzreach import email_marketing
from finbyzreach.segments import get_segment_filters
from finbyzreach.consent import policy_ready


MAX_EXCLUSION_LISTS = 50
MAX_TOPIC_OPTOUT_SAMPLES = 25
MAX_AUDIENCE_HEALTH_PAGE_LENGTH = 1000
EDITABLE_BROADCAST_STATUSES = {"", "Draft"}
# EM-40: the wizard step a draft reopens at.
STUDIO_STEPS = ("what", "design", "sender", "who", "when", "check")


def _check_permission(ptype="create", audience_doctype="Lead"):
	require_permission("Campaign", ptype=ptype)
	if audience_doctype not in ("Lead", "Contact", "Customer"):
		frappe.throw(_("Unsupported campaign audience"))
	require_permission(audience_doctype, ptype="read")
	if audience_doctype == "Customer":
		require_permission("Contact", ptype="read")


def _time_string(value):
	if not value:
		return ""
	if hasattr(value, "strftime"):
		return value.strftime("%H:%M:%S")
	return str(value)


def _studio_timezone():
	"""Every Studio time is in one zone (EM-23): site_config `marketing_timezone`, else the system timezone.

	Using each user's own zone meant the same "09:00" meant different moments for
	different users, and the page never said which zone it used.
	"""
	from finbyzreach.marketing_time import marketing_timezone_name

	name = marketing_timezone_name()
	try:
		return ZoneInfo(name)
	except ZoneInfoNotFoundError:
		frappe.throw(_("The user timezone {0} is invalid").format(frappe.bold(name)))


def _studio_to_system_datetime(value):
	"""Store a Studio wall-clock choice as Frappe's system-local Datetime."""
	local = get_datetime(value)
	zone = _studio_timezone()
	aware = local.replace(tzinfo=zone)
	if aware.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != local:
		frappe.throw(_("The selected start time does not exist in your timezone"))
	if aware.replace(fold=1).utcoffset() != aware.utcoffset():
		frappe.throw(_("The selected start time is ambiguous in your timezone"))
	return aware.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def _system_to_studio_datetime(value):
	"""Show a stored system-local Datetime in the current user's timezone."""
	return (
		get_datetime(value)
		.replace(tzinfo=ZoneInfo(get_system_timezone()))
		.astimezone(_studio_timezone())
	)


def _parse_payload(payload):
	try:
		payload = frappe.parse_json(payload or {})
	except (TypeError, ValueError):
		frappe.throw(_("Campaign data must contain valid JSON"))
	if not isinstance(payload, dict):
		frappe.throw(_("Campaign data must be an object"))
	return frappe._dict(payload)


def _parse_json_list(value, label):
	try:
		value = frappe.parse_json(value or [])
	except (TypeError, ValueError):
		frappe.throw(_("{0} must contain valid JSON").format(label))
	if not isinstance(value, list):
		frappe.throw(_("{0} must be a list").format(label))
	result = []
	for item in value:
		item = str(item or "").strip()
		if item and item not in result:
			result.append(item)
	if len(result) > MAX_EXCLUSION_LISTS:
		frappe.throw(_("Select no more than {0} {1}").format(MAX_EXCLUSION_LISTS, label))
	return result


def _lead_names(filters_json, audience_doctype="Lead"):
	return email_marketing._lead_names_from_filter_groups(filters_json, audience_doctype=audience_doctype)


SEGMENT_MARKER_VALUES = ("#REACH_SEGMENT#", "#STATIC_SEGMENT#")


def _segment_name_list(value):
	"""Accept a JSON list, a Python list or one name; return unique, non-empty names in order."""
	if not value:
		return []
	if isinstance(value, str):
		value = value.strip()
		value = frappe.parse_json(value) if value.startswith("[") else ([value] if value else [])
	if not isinstance(value, (list, tuple)):
		frappe.throw(_("Segments must be a list of segment names"))
	return list(dict.fromkeys(str(name or "").strip() for name in value if str(name or "").strip()))


def _mailing_segment(name, audience_doctype):
	segment = frappe.get_doc("Reach Segment", name)
	check_doc_permission(segment, "read")
	if (segment.get("audience_doctype") or "Lead") != audience_doctype:
		frappe.throw(_("Segment {0} targets a different audience type").format(segment.name))
	if segment.get("archived"):
		frappe.throw(_("Archived segments cannot be used for mailings"))
	return segment


def _segment_marker_group(audience_doctype, name):
	return [[audience_doctype, "name", "in", ["#REACH_SEGMENT#", name]]]


def split_segment_groups(groups):
	"""Split stored filter groups into plain rule groups and the segment names used as markers."""
	plain, names = [], []
	for group in groups or []:
		if (isinstance(group, list) and len(group) == 1 and isinstance(group[0], list) and len(group[0]) == 4
			and group[0][1:3] == ["name", "in"] and isinstance(group[0][3], list) and len(group[0][3]) == 2
			and group[0][3][0] in SEGMENT_MARKER_VALUES):
			names.append(group[0][3][1])
		else:
			plain.append(group)
	return plain, list(dict.fromkeys(names))


def _campaign_audience_fields(campaign):
	include, include_segments = split_segment_groups(frappe.parse_json(campaign.custom_lead_filters_json or "[]"))
	exclude, exclude_segments = split_segment_groups(frappe.parse_json(campaign.custom_exclude_filters_json or "[]"))
	return {
		"filters": include,
		"exclude_filters": exclude,
		"segment_name": include_segments[0] if include_segments else "",
		"segment_names": include_segments[1:],
		"exclude_segment_names": exclude_segments,
	}


def _audience_context(
	filters, exclude_filters=None, exclude_email_groups=None, require_filters=True,
	segment_name=None, audience_doctype="Lead", contact_mode="Primary Contact", resolve_names=True,
	segment_names=None, exclude_segment_names=None, manual_exclusions=None,
):
	def filter_payload(value):
		return value if isinstance(value, str) else json.dumps(value or [])

	def group_list(value):
		value = frappe.parse_json(value) if isinstance(value, str) and value.strip() else (value or [])
		return list(value) if isinstance(value, list) else []

	segment_name = str(segment_name or "").strip()
	# EM-19: one or several segments to send to, plus segments to exclude. Each one
	# becomes a marker group, so the audience is resolved again at send time.
	extra_segments = [name for name in _segment_name_list(segment_names) if name != segment_name]
	excluded_segments = _segment_name_list(exclude_segment_names)
	static_leads = None
	if segment_name:
		segment = frappe.get_doc("Reach Segment", segment_name)
		check_doc_permission(segment, "read")
		if (segment.get("audience_doctype") or "Lead") != audience_doctype:
			frappe.throw(_("Selected segment targets a different audience type"))
		if segment.get("archived"):
			frappe.throw(_("Archived segments cannot be used for mailings"))
		# Persist a server-resolved reference, including mandatory saved exclusions.
		filters = [[[audience_doctype, "name", "in", ["#REACH_SEGMENT#", segment.name]]]]
		# A saved segment's exclusions remain mandatory even when an older Studio
		# client omits them from the audience payload.
		saved_groups = _parse_json_list(segment.exclude_email_groups_json, _("blacklist email groups"))
		exclude_email_groups = list(dict.fromkeys(
			[*saved_groups, *_parse_json_list(exclude_email_groups, _("blacklist email groups"))]
		))
	if extra_segments:
		groups = group_list(filters)
		saved_groups = []
		for name in extra_segments:
			segment = _mailing_segment(name, audience_doctype)
			groups.append(_segment_marker_group(audience_doctype, segment.name))
			saved_groups.extend(_parse_json_list(segment.exclude_email_groups_json, _("blacklist email groups")))
		filters = groups
		exclude_email_groups = list(dict.fromkeys(
			[*_parse_json_list(exclude_email_groups, _("blacklist email groups")), *saved_groups]
		))
	if excluded_segments:
		groups = group_list(exclude_filters)
		for name in excluded_segments:
			groups.append(_segment_marker_group(audience_doctype, _mailing_segment(name, audience_doctype).name))
		exclude_filters = groups
	include_filters_json = email_marketing.validate_lead_filter_groups(
		filter_payload(filters), require_filters=require_filters, audience_doctype=audience_doctype
	)
	if exclude_filters:
		exclude_filters_json = email_marketing.validate_lead_filter_groups(
			filter_payload(exclude_filters), audience_doctype=audience_doctype
		)
		exclude_leads = _lead_names(exclude_filters_json, audience_doctype) if resolve_names else []
	else:
		exclude_filters_json = "[]"
		exclude_leads = []
	email_groups = email_marketing.validate_excluded_email_groups(
		json.dumps(_parse_json_list(exclude_email_groups, _("blacklist email groups")))
	)
	return frappe._dict(
		include_filters_json=include_filters_json,
		exclude_filters_json=exclude_filters_json,
		email_groups=email_groups,
		include_leads=(static_leads if static_leads is not None else _lead_names(include_filters_json, audience_doctype)) if resolve_names else [],
		exclude_leads=_lead_names(exclude_filters_json, audience_doctype) if resolve_names else [],
		audience_doctype=audience_doctype,
		contact_mode=contact_mode,
		segment_name=segment_name,
		manual_exclusions=email_marketing.normalize_manual_exclusions(manual_exclusions or "[]"),
	)


def _resolved_studio_audience(context, subscription_topic=None, content_topic=None):
	if not context.include_leads and not frappe.parse_json(context.include_filters_json or "[]"):
		return []
	transient_campaign = frappe._dict(
		studio_include_leads=context.include_leads,
		studio_exclude_leads=context.exclude_leads,
		custom_lead_filters_json=context.include_filters_json,
		custom_exclude_filters_json=context.exclude_filters_json,
		custom_exclude_email_groups_json=frappe.as_json(context.email_groups),
		custom_subscription_topic=subscription_topic,
		custom_content_topic=content_topic,
		custom_audience_doctype=context.audience_doctype,
		custom_contact_mode=context.get("contact_mode") or "Primary Contact",
		custom_manual_exclusions_json=frappe.as_json(context.get("manual_exclusions") or []),
	)
	return email_marketing.resolve_campaign_audience(transient_campaign)


def _lead_preview_rows(lead_names, limit, audience_doctype="Lead"):
	lead_names = list(dict.fromkeys(lead_names))[:limit]
	if not lead_names:
		return []
	return frappe.get_list(
		audience_doctype,
		filters={"name": ["in", lead_names]},
		fields=["name", "lead_name", "company_name", "email_id"] if audience_doctype == "Lead" else ["name", "full_name as lead_name", "company_name", "email_id"],
		order_by="lead_name asc" if audience_doctype == "Lead" else "full_name asc",
		limit=limit,
	)


def _customer_preview_rows(rows, limit):
	rows = list(rows or [])[:limit]
	customer_names = list({row.lead for row in rows if row.get("lead")})
	contact_names = list({row.get("contact") for row in rows if row.get("contact")})
	customers = {
		row.name: row.customer_name
		for row in frappe.get_list("Customer", filters={"name": ["in", customer_names]},
			fields=["name", "customer_name"], limit_page_length=0)
	} if customer_names else {}
	contacts = {
		row.name: row.full_name
		for row in frappe.get_list("Contact", filters={"name": ["in", contact_names]},
			fields=["name", "full_name"], limit_page_length=0)
	} if contact_names else {}
	result = []
	for row in rows:
		customer = customers.get(row.lead) or row.lead
		contact = contacts.get(row.get("contact")) or ""
		result.append(frappe._dict(
			name=row.lead, lead_name=f"{customer} / {contact}" if contact else customer,
			company_name=customer, email_id=row.get("email") or row.get("custom_recipient_email") or "",
			contact=row.get("contact"), reason=row.get("reason") or row.get("custom_excluded_reason") or "",
		))
	return result


def _frozen_recipient_preview_rows(recipients, limit, audience_doctype="Lead"):
	recipients = list(recipients or [])[:limit]
	if not recipients:
		return []
	if audience_doctype == "Customer":
		return _customer_preview_rows([
			frappe._dict(lead=row.recipient, contact=row.get("custom_contact"),
				custom_recipient_email=row.custom_recipient_email,
				custom_excluded_reason=row.get("custom_excluded_reason"))
			for row in recipients
		], limit)
	lead_names = [row.recipient for row in recipients]
	leads = frappe.get_list(
		audience_doctype,
		filters={"name": ["in", lead_names]},
		fields=["name", "lead_name", "company_name"] if audience_doctype == "Lead" else ["name", "full_name as lead_name", "company_name"],
		limit=limit,
	)
	leads_by_name = {row.name: row for row in leads}
	return [
		frappe._dict(
			name=row.recipient,
			lead_name=(leads_by_name.get(row.recipient) or {}).get("lead_name")
			or row.recipient,
			company_name=(leads_by_name.get(row.recipient) or {}).get("company_name"),
			email_id=row.custom_recipient_email or "",
			reason=row.get("custom_excluded_reason") or row.get("reason") or "",
		)
		for row in recipients
	]


def _clean_audience_search(search_text):
	return str(search_text or "").strip()[:140]


def _filter_resolved_by_search(resolved, search_text, audience_doctype="Lead"):
	search_text = _clean_audience_search(search_text)
	resolved = list(resolved or [])
	if not search_text or not resolved:
		return resolved, search_text
	if audience_doctype == "Customer":
		needle = search_text.casefold()
		rows = _customer_preview_rows(resolved, len(resolved))
		return [row for row, sample in zip(resolved, rows) if needle in " ".join(
			str(sample.get(field) or "") for field in ("name", "lead_name", "email_id", "contact")
		).casefold()], search_text

	lead_names = list(dict.fromkeys(row.lead for row in resolved if row.get("lead")))
	if not lead_names:
		return [], search_text

	pattern = f"%{search_text}%"
	matching_names = set(
		frappe.get_all(
			audience_doctype,
			filters=[["name", "in", lead_names]],
			or_filters=[
				["name", "like", pattern],
				["full_name" if audience_doctype == "Contact" else "lead_name", "like", pattern],
				["company_name", "like", pattern],
				["email_id", "like", pattern],
			],
			pluck="name",
			limit=0,
		)
	)
	return [row for row in resolved if row.lead in matching_names], search_text


def _frozen_audience_query(campaign_name, search_text, audience_doctype="Lead"):
	recipient = frappe.qb.DocType("Email Campaign")
	lead = frappe.qb.DocType(audience_doctype)
	query = (
		frappe.qb.from_(recipient)
		.left_join(lead)
		.on(lead.name == recipient.recipient)
		.where(recipient.campaign_name == campaign_name)
	)
	contact = None
	if audience_doctype == "Customer":
		contact = frappe.qb.DocType("Contact")
		query = query.left_join(contact).on(contact.name == recipient.custom_contact)
	search_text = _clean_audience_search(search_text)
	if search_text:
		pattern = f"%{search_text}%"
		condition = (
			(recipient.recipient.like(pattern))
			| (recipient.custom_recipient_email.like(pattern))
			| (getattr(lead, "customer_name" if audience_doctype == "Customer" else "full_name" if audience_doctype == "Contact" else "lead_name").like(pattern))
		)
		if contact is not None:
			condition = condition | contact.full_name.like(pattern)
		query = query.where(condition)
	return query, recipient, search_text


def _query_count(query, table):
	result = query.select(Count(table.name)).run()
	return cint(result[0][0]) if result else 0


def _preview_response(
	resolved,
	subscription_topic=None,
	eligible_page=1,
	eligible_page_length=8,
	excluded_page=1,
	search_text=None,
	audience_doctype="Lead",
):
	resolved, search_text = _filter_resolved_by_search(resolved, search_text, audience_doctype)
	reasons = Counter(row.reason for row in resolved if row.reason)
	eligible_rows = [row for row in resolved if row.eligible]
	excluded_rows = [row for row in resolved if not row.eligible]
	eligible_names = [row.lead for row in eligible_rows]
	excluded_names = [row.lead for row in excluded_rows]
	page_length = min(
		max(cint(eligible_page_length) or 8, 1), MAX_AUDIENCE_HEALTH_PAGE_LENGTH
	)

	total_pages = (
		(len(eligible_names) + page_length - 1) // page_length if eligible_names else 0
	)
	page = max(cint(eligible_page) or 1, 1)
	if total_pages:
		page = min(page, total_pages)
	offset = (page - 1) * page_length
	samples = (_customer_preview_rows(eligible_rows[offset : offset + page_length], page_length)
		if audience_doctype == "Customer" else (_lead_preview_rows(eligible_names[offset : offset + page_length], page_length) if audience_doctype == "Lead" else _lead_preview_rows(eligible_names[offset : offset + page_length], page_length, audience_doctype)))

	excluded_total_pages = (
		(len(excluded_names) + page_length - 1) // page_length if excluded_names else 0
	)
	exc_page = max(cint(excluded_page) or 1, 1)
	if excluded_total_pages:
		exc_page = min(exc_page, excluded_total_pages)
	exc_offset = (exc_page - 1) * page_length
	excluded_samples = (_customer_preview_rows(excluded_rows[exc_offset : exc_offset + page_length], page_length)
		if audience_doctype == "Customer" else (_lead_preview_rows(excluded_names[exc_offset : exc_offset + page_length], page_length) if audience_doctype == "Lead" else _lead_preview_rows(excluded_names[exc_offset : exc_offset + page_length], page_length, audience_doctype)))
	if audience_doctype in ("Lead", "Contact"):
		resolved_by_lead = {row.lead: row for row in resolved}
		for sample in excluded_samples:
			sample.reason = resolved_by_lead[sample.name].reason

	topic_reason = (
		_("Unsubscribed from topic {0}").format(subscription_topic)
		if subscription_topic
		else None
	)
	topic_unsubscribed_names = [
		row.lead
		for row in resolved
		if topic_reason
		and (row.get("topic_unsubscribed") or row.reason == topic_reason)
	]
	topic_unsubscribed_samples = (_customer_preview_rows(
		[row for row in resolved if row.get("topic_unsubscribed")][:MAX_TOPIC_OPTOUT_SAMPLES], MAX_TOPIC_OPTOUT_SAMPLES)
		if audience_doctype == "Customer" else (_lead_preview_rows(topic_unsubscribed_names, MAX_TOPIC_OPTOUT_SAMPLES) if audience_doctype == "Lead" else _lead_preview_rows(topic_unsubscribed_names, MAX_TOPIC_OPTOUT_SAMPLES, audience_doctype)))
	return {
		"candidate_count": len(resolved),
		"eligible_count": len(eligible_names),
		"excluded_count": len(excluded_names),
		"excluded_reasons": dict(reasons),
		"eligible_samples": samples,
		"eligible_page": page,
		"eligible_page_length": page_length,
		"eligible_total_pages": total_pages,
		"excluded_samples": excluded_samples,
		"excluded_page": exc_page,
		"excluded_total_pages": excluded_total_pages,
		"subscription_topic": subscription_topic or "",
		"topic_unsubscribed_count": len(topic_unsubscribed_names),
		"topic_unsubscribed_samples": topic_unsubscribed_samples,
		"topic_unsubscribed_more": max(
			0, len(topic_unsubscribed_names) - len(topic_unsubscribed_samples)
		),
		"search_text": search_text,
	}


def _frozen_preview_response(
	campaign,
	eligible_page=1,
	eligible_page_length=8,
	excluded_page=1,
	search_text=None,
):
	"""Return the scheduled recipient snapshot without recalculating live filters."""
	audience_doctype = campaign.get("custom_audience_doctype") or "Lead"
	page_length = min(
		max(cint(eligible_page_length) or 8, 1), MAX_AUDIENCE_HEALTH_PAGE_LENGTH
	)
	base_query, recipient, search_text = _frozen_audience_query(campaign.name, search_text, audience_doctype)

	eligible_query = base_query.where(recipient.custom_batch_number > 0)
	actual_eligible_count = _query_count(eligible_query, recipient)
	eligible_count = actual_eligible_count if search_text else cint(campaign.custom_eligible_count)
	total_pages = (
		(actual_eligible_count + page_length - 1) // page_length
		if actual_eligible_count else 0
	)
	page = max(cint(eligible_page) or 1, 1)
	if total_pages:
		page = min(page, total_pages)
	offset = (page - 1) * page_length
	recipients = (
		eligible_query
		.select(recipient.recipient, recipient.custom_contact, recipient.custom_recipient_email)
		.orderby(recipient.custom_batch_number)
		.orderby(recipient.name)
		.offset(offset)
		.limit(page_length)
	).run(as_dict=True)

	excluded_query = base_query.where(recipient.custom_batch_number == 0)
	actual_excluded_count = _query_count(excluded_query, recipient)
	excluded_count = actual_excluded_count if search_text else cint(campaign.custom_excluded_count)
	excluded_total_pages = (
		(actual_excluded_count + page_length - 1) // page_length
		if actual_excluded_count else 0
	)
	exc_page = max(cint(excluded_page) or 1, 1)
	if excluded_total_pages:
		exc_page = min(exc_page, excluded_total_pages)
	exc_offset = (exc_page - 1) * page_length
	excluded_recipients = (
		excluded_query
		.select(
			recipient.recipient,
			recipient.custom_contact,
			recipient.custom_recipient_email,
			recipient.custom_excluded_reason,
		)
		.orderby(recipient.name)
		.offset(exc_offset)
		.limit(page_length)
	).run(as_dict=True)

	reason_rows = (
		excluded_query
		.where(recipient.custom_excluded_reason != "")
		.select(
			recipient.custom_excluded_reason,
			Count(recipient.name).as_("count"),
		)
		.groupby(recipient.custom_excluded_reason)
	).run(as_dict=True)
	reasons = {row.custom_excluded_reason: cint(row.count) for row in reason_rows}

	topic_reason = (
		_("Unsubscribed from topic {0}").format(campaign.custom_subscription_topic)
		if campaign.custom_subscription_topic
		else ""
	)
	topic_names = []
	topic_count = 0
	if campaign.custom_subscription_topic:
		topic_query = base_query.where(
			(recipient.custom_topic_unsubscribed == 1)
			| (recipient.custom_excluded_reason == topic_reason)
			| (recipient.custom_unsubscribed == 1)
		)
		topic_count = _query_count(topic_query, recipient)
		topic_names = (
			topic_query
			.select(
				recipient.recipient,
				recipient.custom_contact,
				recipient.custom_recipient_email,
				recipient.custom_excluded_reason,
			)
			.orderby(recipient.name)
			.limit(MAX_TOPIC_OPTOUT_SAMPLES + 1)
		).run(as_dict=True)

	candidate_count = (
		actual_eligible_count + actual_excluded_count
		if search_text
		else cint(campaign.custom_candidate_count)
	)
	return {
		"candidate_count": candidate_count,
		"eligible_count": eligible_count,
		"excluded_count": excluded_count,
		"excluded_reasons": reasons,
		"eligible_samples": _frozen_recipient_preview_rows(recipients, page_length, audience_doctype),
		"eligible_page": page,
		"eligible_page_length": page_length,
		"eligible_total_pages": total_pages,
		"excluded_samples": _frozen_recipient_preview_rows(excluded_recipients, page_length, audience_doctype),
		"excluded_page": exc_page,
		"excluded_total_pages": excluded_total_pages,
		"subscription_topic": campaign.custom_subscription_topic or "",
		"content_topic": campaign.get("custom_content_topic") or "",
		"topic_unsubscribed_count": topic_count,
		"topic_unsubscribed_samples": _frozen_recipient_preview_rows(
			topic_names[:MAX_TOPIC_OPTOUT_SAMPLES], MAX_TOPIC_OPTOUT_SAMPLES, audience_doctype
		),
		"topic_unsubscribed_more": max(
			0,
			topic_count - min(len(topic_names), MAX_TOPIC_OPTOUT_SAMPLES),
		),
		"search_text": search_text,
		"frozen": 1,
		"broadcast_status": campaign.custom_broadcast_status,
	}


def _studio_email_setup(values):
	from finbyzreach.email_template_builder.languages import email_languages

	language = str(values.get("email_language") or "").strip()
	source = values.get("template_source")
	return {
		"email_language": language if language in email_languages() else "",
		"email_folder": str(values.get("email_folder") or "").strip()[:140],
		"template_source": source if source in ("Suggested template", "Other template…", "Start from scratch", "Existing email") else "",
		"master_template": str(values.get("master_template") or "").strip()[:140],
		"send_now": int(bool(cint(values.get("send_now")))),
	}


def _campaign_for_studio(campaign_name):
	if not campaign_name:
		return None
	campaign = frappe.get_doc("Campaign", campaign_name)
	check_doc_permission(campaign, "read")
	start_on = _system_to_studio_datetime(campaign.custom_start_on) if campaign.custom_start_on else None
	from finbyzreach.marketing_actions import actions_for_status

	can_write = campaign.has_permission("write")
	can_manage = can_write and campaign.has_permission("email")
	saved_setup = frappe.parse_json(campaign.get("custom_studio_email_setup") or "{}")
	setup = _studio_email_setup(saved_setup)
	if campaign.custom_email_template and not saved_setup:
		language, folder = frappe.db.get_value("Email Template", campaign.custom_email_template, ["custom_language", "custom_folder"]) or ("", "")
		setup.update(email_language=language, email_folder=folder, template_source="Existing email")
	return {
		**setup,
		"delivery_actions": actions_for_status(campaign.custom_broadcast_status) if can_manage and not campaign.custom_queued else [],
		"name": campaign.name,
		"campaign_title": campaign.campaign_name or campaign.name,
		"broadcast_status": "Queued for scheduling" if campaign.custom_queued else (campaign.custom_broadcast_status or "Draft"),
		"editable": can_write and (campaign.custom_broadcast_status or "Draft") == "Draft" and not campaign.custom_queued,
		"email_template": campaign.custom_email_template,
		"audience_doctype": campaign.get("custom_audience_doctype") or "Lead",
		"contact_mode": campaign.get("custom_contact_mode") or "Primary Contact",
		"personalization_doctype": campaign.get("custom_personalization_doctype") or "Lead",
		"subject_override": campaign.custom_subject_override,
		"preheader_override": campaign.get("custom_preheader_override") or "",
		"ab_enabled": cint(campaign.get("custom_ab_enabled")),
		"ab_template_b": campaign.get("custom_ab_template_b") or "",
		"ab_subject_b": campaign.get("custom_ab_subject_b") or "",
		"ab_template_c": campaign.get("custom_ab_template_c") or "",
		"ab_subject_c": campaign.get("custom_ab_subject_c") or "",
		"ab_template_d": campaign.get("custom_ab_template_d") or "",
		"ab_subject_d": campaign.get("custom_ab_subject_d") or "",
		"ab_share": cint(campaign.get("custom_ab_share")) or 20,
		"ab_hours": cint(campaign.get("custom_ab_hours")) or 24,
		"ab_metric": campaign.get("custom_ab_metric") or "Clicks",
		"ab_status": campaign.get("custom_ab_status") or "",
		"ab_winner": campaign.get("custom_ab_winner") or "",
		"subscription_topic": campaign.custom_subscription_topic,
		"content_topic": campaign.get("custom_content_topic") or "",
		"email_account": campaign.custom_email_account,
		"sender_name": campaign.custom_sender_name,
		"reply_to": campaign.custom_reply_to,
		"attachments": [
			{"name": row.name, "file_name": row.file_name, "file_size": cint(row.file_size)}
			for row in email_marketing.campaign_attachment_files(campaign.name)
		],
		**_campaign_audience_fields(campaign),
		"exclude_email_groups": frappe.parse_json(campaign.custom_exclude_email_groups_json or "[]"),
		"manual_exclusions": email_marketing.normalize_manual_exclusions(campaign.get("custom_manual_exclusions_json") or "[]"),
		"studio_step": campaign.get("custom_studio_step") or "",
		"raw_status": campaign.custom_broadcast_status or "Draft",
		"start_date": start_on.strftime("%Y-%m-%d") if start_on else "",
		"start_time": start_on.strftime("%H:%M:%S") if start_on else "",
		"batch_size": campaign.custom_batch_size or 100,
		"repeat_every": campaign.custom_repeat_every or 1,
		"repeat_unit": campaign.custom_repeat_unit or "Hours",
		"restrict_sending_window": cint(campaign.custom_restrict_sending_window),
		"window_start": _time_string(campaign.custom_window_start),
		"window_end": _time_string(campaign.custom_window_end),
		"enable_open_tracking": cint(campaign.custom_enable_open_tracking),
		"enable_click_tracking": cint(campaign.custom_enable_click_tracking),
		"utm_source": campaign.custom_utm_source or "newsletter",
		"utm_medium": campaign.custom_utm_medium or "email",
		"send_monday": cint(campaign.custom_send_monday),
		"send_tuesday": cint(campaign.custom_send_tuesday),
		"send_wednesday": cint(campaign.custom_send_wednesday),
		"send_thursday": cint(campaign.custom_send_thursday),
		"send_friday": cint(campaign.custom_send_friday),
		"send_saturday": cint(campaign.custom_send_saturday),
		"send_sunday": cint(campaign.custom_send_sunday),
	}


def _sample_document(payload, sample_name):
	"""Use one Customer and a linked Contact to mirror delivery personalization."""
	audience_doctype = payload.get("audience_doctype") or "Lead"
	_check_permission("read", audience_doctype)
	party = frappe.get_doc(audience_doctype, sample_name)
	check_doc_permission(party, "read")
	if audience_doctype != "Customer":
		return party, {"customer": None, "contact": party if audience_doctype == "Contact" else None}
	from finbyzreach.customer_campaign import customer_contacts
	contacts = customer_contacts(party, payload.get("contact_mode") or "Primary Contact")
	if not contacts:
		frappe.throw(_("Choose a Customer with a linked Contact for preview"))
	contact = frappe.get_doc("Contact", contacts[0])
	check_doc_permission(contact, "read")
	selected = contact if payload.get("personalization_doctype") == "Contact" else party
	return selected, {"customer": party, "contact": contact}


@frappe.whitelist(methods=["GET"])
def get_bootstrap(campaign_name=None):
	campaign_name = str(campaign_name or "").strip()
	from finbyzreach.marketing_actions import can_duplicate_campaign

	workflow_only = False
	if campaign_name:
		audience_doctype = frappe.db.get_value("Campaign", campaign_name, "custom_audience_doctype") or "Lead"
		_check_permission("read", audience_doctype)
	else:
		can_target = any(frappe.has_permission(dt, ptype="read") for dt in ("Lead", "Contact"))
		workflow_only = not (frappe.has_permission("Campaign", ptype="create") and can_target)
		if workflow_only:
			# Composing a reusable workflow email must not require Campaign creation
			# or access to campaign recipients. Sending endpoints keep their checks.
			if not frappe.has_permission("Email Template", ptype="create"):
				require_permission("Email Template", ptype="write")
	accounts = frappe.get_list(
		"Email Account",
		filters={"enable_outgoing": 1},
		fields=["name", "email_id", "default_outgoing"],
		order_by="default_outgoing desc, modified desc",
		limit=100,
	) if frappe.has_permission("Email Account", ptype="read") else []
	email_groups = frappe.get_list(
		"Email Group",
		fields=["name", "title"],
		order_by="title asc",
		limit=500,
	) if frappe.has_permission("Email Group", ptype="read") else []
	start = _system_to_studio_datetime(now_datetime() + timedelta(minutes=5))
	return {
		"workflow_only": workflow_only,
		"can_duplicate": can_duplicate_campaign(),
		"consent_policy_enabled": policy_ready(),
		"start_date": start.strftime("%Y-%m-%d"),
		"start_time": start.strftime("%H:%M:%S"),
		"email_accounts": [
			{
				"value": account.name,
				"label": strip_html(account.email_id or account.name),
				"description": strip_html(account.name),
			}
			for account in accounts
		],
		"reply_to_options": [
			{"value": "", "label": _("Sending mailbox (no separate Reply-To)")},
			{"value": email_marketing.REPLY_TO_OWNER, "label": _("The owner of each contact")},
			# From the permission-checked account list above, so a user who may not read
			# Email Accounts is not shown their addresses.
			*({"value": address, "label": address} for address in dict.fromkeys(
				str(account.email_id).strip() for account in accounts if account.email_id
			)),
		],
		"email_groups": [
			{"value": group.name, "label": strip_html(group.title or group.name)}
			for group in email_groups
		],
		"default_email_account": accounts[0].name if accounts else "",
		"default_test_recipient": frappe.session.user if "@" in frappe.session.user else "",
		"timezone": _studio_timezone().key,
		"default_window": email_marketing.default_sending_window(),
		"campaign": _campaign_for_studio(campaign_name),
	}


@frappe.whitelist(methods=["POST"])
def preview_audience(
	filters=None,
	exclude_filters=None,
	exclude_email_groups=None,
	subscription_topic=None,
	content_topic=None,
	segment_name=None,
	segment_names=None,
	exclude_segment_names=None,
	eligible_page=1,
	eligible_page_length=8,
	excluded_page=1,
	campaign_name=None,
	search_text=None,
	audience_doctype="Lead",
	contact_mode="Primary Contact",
	manual_exclusions=None,
):
	if campaign_name:
		audience_doctype = frappe.db.get_value("Campaign", campaign_name, "custom_audience_doctype") or "Lead"
	_check_permission("read", audience_doctype)
	if campaign_name:
		campaign = frappe.get_doc("Campaign", campaign_name)
		check_doc_permission(campaign, "read")
		if (campaign.custom_broadcast_status or "Draft") != "Draft":
			return _frozen_preview_response(
				campaign, eligible_page, eligible_page_length, excluded_page, search_text
			)
	context = _audience_context(
		filters, exclude_filters, exclude_email_groups, segment_name=segment_name,
		audience_doctype=audience_doctype, contact_mode=contact_mode,
		segment_names=segment_names, exclude_segment_names=exclude_segment_names,
		manual_exclusions=manual_exclusions,
	)
	return _preview_response(
		_resolved_studio_audience(context, subscription_topic, content_topic),
		subscription_topic,
		eligible_page,
		eligible_page_length,
		excluded_page,
		search_text,
		audience_doctype,
	)


@frappe.whitelist(methods=["POST"])
def preview_email(payload=None, sample_lead=None):
	"""Render a safe, non-sending preview using current draft or frozen campaign content."""
	payload = _parse_payload(payload)
	source_campaign = str(payload.get("source_campaign") or "").strip()
	campaign = None
	if source_campaign:
		campaign = frappe.get_doc("Campaign", source_campaign)
		check_doc_permission(campaign, "read")
		if campaign.custom_broadcast_status != "Draft":
			payload.audience_doctype = campaign.get("custom_audience_doctype") or "Lead"
			payload.contact_mode = campaign.get("custom_contact_mode") or "Primary Contact"
			payload.personalization_doctype = campaign.get("custom_personalization_doctype") or payload.audience_doctype
	lead, sample_context = _sample_document(payload, sample_lead)
	frozen = bool(campaign and campaign.custom_broadcast_status != "Draft")
	if frozen and not (
		campaign.custom_snapshot_subject and campaign.custom_snapshot_html
	):
		frappe.throw(_("The frozen campaign content is unavailable. This campaign cannot be previewed safely."))
	if frozen:
		snapshot = frappe._dict(
			mode=campaign.custom_template_mode or "Standard",
			subject=campaign.custom_snapshot_subject,
			preheader=campaign.custom_snapshot_preheader or "",
			html=campaign.custom_snapshot_html,
		)
		campaign_title = campaign.campaign_name or campaign.name
		utm_source = campaign.custom_utm_source or "newsletter"
		utm_medium = campaign.custom_utm_medium or "email"
		utm_campaign = campaign.custom_utm_campaign or slug(campaign_title)
	else:
		snapshot = get_campaign_snapshot(
			_required(payload, "email_template", _("Email Template")),
			payload.get("subject_override"),
			preheader_override=payload.get("preheader_override"),
		)
		expected_doctype = payload.get("personalization_doctype") if payload.get("audience_doctype") == "Customer" else (payload.get("audience_doctype") or "Lead")
		if snapshot.reference_doctype and snapshot.reference_doctype != expected_doctype:
			frappe.throw(_("The selected template must use {0} personalization").format(expected_doctype))
		campaign_title = str(payload.get("campaign_title") or _("Email Preview")).strip()
		utm_source = str(payload.get("utm_source") or "newsletter").strip()
		utm_medium = str(payload.get("utm_medium") or "email").strip()
		utm_campaign = slug(campaign_title)

	rendered = render_campaign_snapshot(
		snapshot.subject,
		snapshot.html,
		lead,
		extra_context={"email_preview_url": "#", **sample_context},
	)
	preheader = ""
	if snapshot.get("preheader"):
		preheader = render_campaign_snapshot(
			snapshot.preheader, snapshot.preheader, lead
		).subject
	tracking_context = frappe._dict(
		custom_enable_click_tracking=0,
		custom_utm_source=utm_source,
		custom_utm_medium=utm_medium,
		custom_utm_campaign=utm_campaign,
	)
	html = email_marketing.decorate_campaign_links(
		rendered.html, tracking_context, "studio-preview", track_clicks=0
	)
	return {
		"subject": rendered.subject,
		"preheader": preheader,
		"html": html,
		"mode": snapshot.mode,
		"sample_lead": lead.name,
		"sample_lead_label": lead.get("lead_name") or lead.get("customer_name") or lead.get("full_name") or lead.name,
		"frozen": cint(frozen),
	}


def _reply_to_choice(value, campaign_name=None):
	"""Reply-To must be one of the choices of the sender step. A value the campaign already has stays valid."""
	value = str(value or "").strip()
	if not value or value == email_marketing.REPLY_TO_OWNER:
		return value
	if (
		campaign_name
		and frappe.has_permission("Campaign", ptype="read", doc=campaign_name)
		and value == str(frappe.db.get_value("Campaign", campaign_name, "custom_reply_to") or "").strip()
	):
		return value
	if value.lower() not in {address.lower() for address in email_marketing.reply_to_choices()}:
		frappe.throw(_("Choose the Reply-To from the list."), title=_("Reply-To"))
	return value


def _required(payload, fieldname, label):
	value = payload.get(fieldname)
	if value in (None, "", []):
		frappe.throw(_("{0} is required").format(label))
	return value


def _default_if_blank(value, default):
	return default if value in (None, "") else value


def _normalized_campaign_title(value):
	title = str(value or "").strip()
	if not title or len(title) > 140:
		frappe.throw(_("Campaign Title must contain between 1 and 140 characters"))
	return title


def _campaign_title_available(title, source_campaign=None):
	filters = {"campaign_name": title}
	if source_campaign:
		filters["name"] = ["!=", source_campaign]
	return not frappe.db.exists("Campaign", filters)


@frappe.whitelist(methods=["GET"])
def check_campaign_title(title, source_campaign=None):
	"""Return availability only; do not expose another campaign's details."""
	require_permission("Campaign", "write" if source_campaign else "create")
	if source_campaign:
		check_doc_permission(frappe.get_doc("Campaign", source_campaign), "write")
	title = _normalized_campaign_title(title)
	return {"available": _campaign_title_available(title, source_campaign)}


def _ensure_utm_campaign(campaign_name):
	"""Create the UTM Campaign that ERPNext's Campaign controller expects to exist.

	Campaign.after_insert / on_change resolve ``UTM Campaign`` by campaign name via
	frappe.get_doc and only construct it inside an ``except DoesNotExistError`` branch.
	get_doc records the "... not found" message before raising, so the swallowed
	exception surfaces as a phantom error client-side. Ensuring the record exists first
	makes the lookup succeed; after_insert then simply reuses it. UTM Campaign is named
	by the user with no mandatory fields, so the name alone is enough.
	"""
	if not campaign_name or frappe.db.exists("UTM Campaign", campaign_name):
		return
	utm = frappe.new_doc("UTM Campaign")
	utm.name = campaign_name
	utm.insert(ignore_permissions=True)


def _campaign_values(payload, context, require_ready=True, preview=None):
	start_date = (
		_required(payload, "start_date", _("Start Date"))
		if require_ready
		else payload.get("start_date")
	)
	start_time = (
		_required(payload, "start_time", _("Start Time"))
		if require_ready
		else payload.get("start_time")
	)
	def ready_value(fieldname, label):
		return _required(payload, fieldname, label) if require_ready else payload.get(fieldname)

	batch_size = cint(_default_if_blank(payload.get("batch_size"), 100))
	values = {
		"doctype": "Campaign",
		"campaign_name": _normalized_campaign_title(_required(payload, "campaign_title", _("Campaign Title"))),
		"custom_audience_doctype": context.audience_doctype,
		"custom_contact_mode": context.contact_mode if context.audience_doctype == "Customer" else "Primary Contact",
		"custom_personalization_doctype": (payload.get("personalization_doctype") or "Customer") if context.audience_doctype == "Customer" else context.audience_doctype,
		"custom_broadcast_status": "Draft",
		"custom_email_template": ready_value("email_template", _("Email Template")),
		"custom_subject_override": str(payload.get("subject_override") or "").strip()[:140],
		"custom_preheader_override": str(payload.get("preheader_override") or "").strip()[:140],
		"custom_ab_enabled": 1 if cint(payload.get("ab_enabled")) else 0,
		"custom_ab_template_b": str(payload.get("ab_template_b") or "").strip() or None,
		"custom_ab_subject_b": str(payload.get("ab_subject_b") or "").strip()[:140],
		"custom_ab_template_c": str(payload.get("ab_template_c") or "").strip() or None,
		"custom_ab_subject_c": str(payload.get("ab_subject_c") or "").strip()[:140],
		"custom_ab_template_d": str(payload.get("ab_template_d") or "").strip() or None,
		"custom_ab_subject_d": str(payload.get("ab_subject_d") or "").strip()[:140],
		"custom_ab_share": cint(_default_if_blank(payload.get("ab_share"), 20)),
		"custom_ab_hours": cint(_default_if_blank(payload.get("ab_hours"), 24)),
		"custom_ab_metric": payload.get("ab_metric") if payload.get("ab_metric") in ("Opens", "Clicks") else "Clicks",
		"custom_subscription_topic": ready_value("subscription_topic", _("Subscription Topic")),
		"custom_content_topic": payload.get("content_topic"),
		"custom_email_account": ready_value("email_account", _("Email Account")),
		"custom_sender_name": str(payload.get("sender_name") or "").strip()[:140],
		"custom_reply_to": _reply_to_choice(payload.get("reply_to"), payload.get("source_campaign")),
		"custom_lead_filters_json": context.include_filters_json,
		"custom_exclude_filters_json": context.exclude_filters_json,
		"custom_exclude_email_groups_json": frappe.as_json(context.email_groups),
		"custom_manual_exclusions_json": frappe.as_json(context.get("manual_exclusions") or []),
		"custom_studio_step": payload.get("studio_step") if payload.get("studio_step") in STUDIO_STEPS else "what",
		"custom_studio_email_setup": frappe.as_json(_studio_email_setup(payload)) if not require_ready else None,
		"custom_start_on": _studio_to_system_datetime(f"{start_date} {start_time}") if start_date and start_time else None,
		"custom_schedule_timezone": _studio_timezone().key,
		"custom_batch_size": batch_size,
		"custom_repeat_every": cint(_default_if_blank(payload.get("repeat_every"), 1)),
		"custom_repeat_unit": _default_if_blank(payload.get("repeat_unit"), "Hours"),
		"custom_restrict_sending_window": cint(payload.get("restrict_sending_window")),
		"custom_window_start": payload.get("window_start"),
		"custom_window_end": payload.get("window_end"),
		"custom_enable_open_tracking": cint(payload.get("enable_open_tracking", 1)),
		"custom_enable_click_tracking": cint(payload.get("enable_click_tracking", 1)),
		"custom_utm_source": str(payload.get("utm_source") or "newsletter").strip()[:140],
		"custom_utm_medium": str(payload.get("utm_medium") or "email").strip()[:140],
		"custom_send_monday": cint(payload.get("send_monday")),
		"custom_send_tuesday": cint(payload.get("send_tuesday")),
		"custom_send_wednesday": cint(payload.get("send_wednesday")),
		"custom_send_thursday": cint(payload.get("send_thursday")),
		"custom_send_friday": cint(payload.get("send_friday")),
		"custom_send_saturday": cint(payload.get("send_saturday")),
		"custom_send_sunday": cint(payload.get("send_sunday")),
	}
	if preview is not None:
		eligible_count = cint(preview.get("eligible_count"))
		values.update(
			{
				"custom_candidate_count": cint(preview.get("candidate_count")),
				"custom_eligible_count": eligible_count,
				"custom_excluded_count": cint(preview.get("excluded_count")),
				"custom_batch_count": math.ceil(eligible_count / batch_size) if batch_size > 0 else 0,
			}
		)
	return values


@frappe.whitelist(methods=["POST"])
def create_campaign(payload=None, launch="schedule"):
	launch = str(launch or "").strip().lower()
	if launch not in ("schedule", "draft"):
		frappe.throw(_("Launch action must be schedule or draft"))
	payload = _parse_payload(payload)
	source_campaign = str(payload.get("source_campaign") or "").strip()
	audience_doctype = payload.get("audience_doctype") or "Lead"
	_check_permission("write" if source_campaign else "create", audience_doctype)
	require_ready = launch == "schedule"
	context = _audience_context(
		payload.get("filters"),
		payload.get("exclude_filters"),
		payload.get("exclude_email_groups"),
		require_filters=require_ready,
		segment_name=payload.get("segment_name"),
		audience_doctype=audience_doctype,
		contact_mode=payload.get("contact_mode") or "Primary Contact", resolve_names=False,
		segment_names=payload.get("segment_names"),
		exclude_segment_names=payload.get("exclude_segment_names"),
		manual_exclusions=payload.get("manual_exclusions"),
	)
	# Audience eligibility and exact counts are calculated by the resumable worker.
	preview = None

	values = _campaign_values(payload, context, require_ready=require_ready, preview=preview)
	if not _campaign_title_available(values["campaign_name"], source_campaign):
		frappe.throw(_("Campaign Title is not unique. Choose a different title."))
	# ERPNext's Campaign.after_insert/on_change fetch the matching "UTM Campaign" with
	# frappe.get_doc and only build it inside an `except DoesNotExistError` branch. Because
	# get_doc appends a "... not found" message to the log before raising, that swallowed
	# exception leaks a phantom error to the client even though the save succeeds. Creating
	# the UTM Campaign up front makes the lookup succeed so nothing is ever thrown.
	_ensure_utm_campaign(values["campaign_name"])
	if source_campaign:
		campaign = frappe.get_doc("Campaign", source_campaign, for_update=True)
		check_doc_permission(campaign, "write")
		if campaign.custom_queued:
			frappe.throw(_("Cannot edit campaign while it is being queued for scheduling."))
		if (campaign.custom_broadcast_status or "Draft") not in EDITABLE_BROADCAST_STATUSES:
			frappe.throw(_("Only draft campaigns can be edited in Studio. Delivery history is immutable."))
		for fieldname, value in values.items():
			if fieldname != "doctype":
				campaign.set(fieldname, value)
		campaign.save()
	else:
		try:
			campaign = frappe.get_doc(values).insert()
		except frappe.DuplicateEntryError:
			# Two quick saves of a new draft both passed the title check above; the second loses the race.
			frappe.throw(_("Campaign Title is not unique. Choose a different title."))
	if "attachments" in payload:
		email_marketing.set_campaign_attachments(campaign, payload.get("attachments") or [])
	if launch == "schedule":
		email_marketing.validate_schedule_preflight(campaign)
		campaign.db_set("custom_queued", 1)
		frappe.enqueue(
			"finbyzreach.email_marketing.schedule_campaign",
			campaign_name=campaign.name,
			queue="long",
			timeout=1500,
			now=frappe.flags.in_test,
			enqueue_after_commit=True
		)
		status = "Queued for scheduling"
	else:
		status = "Draft"

	return {
		"campaign": campaign.name,
		"created": not bool(source_campaign),
		"status": status,
		"preview": preview,
		"route": ["Form", "Campaign", campaign.name],
	}


MAX_TEST_RECIPIENTS = 10


def _test_recipient_list(recipients=None, recipient=None):
	"""EM-28: users, contacts and free addresses; a JSON list or text split by comma, semicolon or line."""
	values = []
	for value in (recipients, recipient):
		if not value:
			continue
		if isinstance(value, str) and value.strip().startswith("["):
			value = frappe.parse_json(value)
		if isinstance(value, str):
			value = re.split(r"[,;\n\r]+", value)
		values.extend(str(item or "").strip() for item in value)
	emails = list(dict.fromkeys(item.lower() for item in values if item))
	if not emails:
		frappe.throw(_("Enter at least one test recipient"))
	if len(emails) > MAX_TEST_RECIPIENTS:
		frappe.throw(_("Send a test to at most {0} addresses at a time").format(MAX_TEST_RECIPIENTS))
	for email in emails:
		validate_email_address(email, throw=True)
	return emails


@frappe.whitelist(methods=["POST"])
def send_test(payload=None, recipient=None, sample_lead=None, recipients=None):
	payload = _parse_payload(payload)
	source_campaign = str(payload.get("source_campaign") or "").strip()
	campaign = None
	if source_campaign:
		campaign = frappe.get_doc("Campaign", source_campaign)
		check_doc_permission(campaign, "email")
	frozen = bool(campaign and campaign.custom_broadcast_status != "Draft")
	if frozen:
		payload.audience_doctype = campaign.get("custom_audience_doctype") or "Lead"
		payload.contact_mode = campaign.get("custom_contact_mode") or "Primary Contact"
		payload.personalization_doctype = campaign.get("custom_personalization_doctype") or payload.audience_doctype
	audience_doctype = payload.get("audience_doctype") or "Lead"
	_check_permission("email", audience_doctype)
	emails = _test_recipient_list(recipients, recipient)
	test_topic = (
		campaign.custom_subscription_topic
		if campaign and campaign.custom_broadcast_status != "Draft"
		else payload.get("subscription_topic")
	)
	# The send guard applies to tests as well: opted-out or bounced addresses are skipped.
	blocked, allowed = [], []
	for email in emails:
		reason = email_marketing.test_recipient_exclusion(email, test_topic, audience_doctype)
		if reason:
			blocked.append({"email": email, "reason": str(reason)})
		else:
			allowed.append(email)
	if not allowed:
		frappe.throw(_("Test email blocked by recipient suppression: {0}").format(
			"; ".join(f"{row['email']} ({row['reason']})" for row in blocked)
		))
	_check_test_email_rate_limit()

	if frozen and not (
		campaign.custom_snapshot_subject and campaign.custom_snapshot_html
	):
		frappe.throw(_("The frozen campaign content is unavailable. A test email cannot be sent safely."))
	account_name = (
		campaign.custom_email_account
		if frozen
		else _required(payload, "email_account", _("Email Account"))
	)
	account = frappe.get_doc("Email Account", account_name)
	check_doc_permission(account, "read")
	if not cint(account.enable_outgoing):
		frappe.throw(_("Email Account {0} is not enabled for outgoing mail").format(account_name))
	lead, sample_context = _sample_document(payload, sample_lead)
	if frozen:
		snapshot = frappe._dict(
			mode=campaign.custom_template_mode or "Standard",
			subject=campaign.custom_snapshot_subject,
			html=campaign.custom_snapshot_html,
		)
	else:
		snapshot = get_campaign_snapshot(
			_required(payload, "email_template", _("Email Template")), payload.get("subject_override"),
			preheader_override=payload.get("preheader_override"),
		)
		expected_doctype = payload.get("personalization_doctype") if payload.get("audience_doctype") == "Customer" else (payload.get("audience_doctype") or "Lead")
		if snapshot.reference_doctype and snapshot.reference_doctype != expected_doctype:
			frappe.throw(_("The selected template must use {0} personalization").format(expected_doctype))
	test_params = {"is_test": "1"}
	if campaign:
		test_params["campaign"] = campaign.name
	else:
		test_params["template"] = payload.get("email_template")
		if payload.get("subject_override"):
			test_params["subject_override"] = payload.get("subject_override")
	if lead and hasattr(lead, "name"):
		if lead.doctype == "Lead":
			test_params["lead"] = lead.name
		else:
			test_params["reference_doctype"] = lead.doctype
			test_params["reference_name"] = lead.name
			if sample_context.get("customer"):
				test_params["customer"] = sample_context["customer"].name
			if sample_context.get("contact"):
				test_params["contact"] = sample_context["contact"].name
	preview_url = get_url(f"/view_email?{get_signed_params(test_params)}")

	tracking_context = frappe._dict(
		custom_enable_click_tracking=0,
		custom_utm_source=str(
			(campaign.custom_utm_source if frozen else payload.get("utm_source"))
			or "newsletter"
		).strip(),
		custom_utm_medium=str(
			(campaign.custom_utm_medium if frozen else payload.get("utm_medium")) or "email"
		).strip(),
		custom_utm_campaign=(
			campaign.custom_utm_campaign
			if frozen
			else slug(_required(payload, "campaign_title", _("Campaign Title")))
		),
	)
	reply_to = email_marketing.resolve_reply_to(
		(campaign.custom_reply_to if frozen else _reply_to_choice(payload.get("reply_to"), payload.get("source_campaign"))),
		lead,
		getattr(lead, "doctype", None),
	) or ""
	if reply_to:
		validate_email_address(reply_to, throw=True)
	sender_name = str(
		(campaign.custom_sender_name if frozen else payload.get("sender_name")) or ""
	).strip()
	sender = formataddr((sender_name, account.email_id)) if sender_name else account.email_id
	# EM-18: a test carries the same attachments the real send will.
	# Only files the user uploaded in Studio, or this campaign's own mail attachments, qualify.
	if frozen:
		attachment_rows = email_marketing.campaign_attachment_files(campaign.name)
		email_marketing.check_attachment_limit(attachment_rows)
	else:
		attachment_rows = email_marketing.studio_attachment_rows(
			payload.get("attachments") or [], campaign.name if campaign else None
		)
	test_attachments = [{"fid": row.name} for row in attachment_rows]
	# EM-11: the unsubscribe and preference links of the template must work in the
	# test too. Each tester gets the links of their own address, so a click can
	# only ever change the tester's own subscription (after a confirmation page).
	from finbyzreach.subscription_preferences import address_urls

	marketing = bool(test_topic) and test_topic != "Transactional"
	language = _test_email_language(campaign, payload) if marketing else None
	queues = []
	for batch in ([[email] for email in allowed] if marketing else [allowed]):
		compliance_urls = address_urls(batch[0], test_topic, language=language) if marketing else {}
		rendered = render_campaign_snapshot(
			snapshot.subject,
			snapshot.html,
			lead,
			extra_context={"email_preview_url": preview_url, **sample_context, **compliance_urls},
		)
		html = email_marketing.decorate_campaign_links(
			rendered.html, tracking_context, "studio-test", track_clicks=0
		)
		queue = frappe.sendmail(
			recipients=batch,
			sender=sender,
			reply_to=reply_to or None,
			subject=f"[TEST] {rendered.subject}",
			content=html,
			reference_doctype=lead.doctype,
			reference_name=lead.name,
			raw_html=snapshot.mode == "Visual",
			add_css=snapshot.mode != "Visual",
			add_unsubscribe_link=0,
			attachments=test_attachments or None,
		)
		if queue:
			queues.append(queue.name)
	return {
		"status": "queued",
		"email_queue": queues[0] if queues else None,
		"email_queues": queues,
		"recipients": allowed,
		"blocked": blocked,
	}


def _test_email_language(campaign, payload):
	"""Language of the tested email, so its links open the matching pages."""
	template = campaign.custom_email_template if campaign else payload.get("email_template")
	if template and frappe.db.has_column("Email Template", "custom_language"):
		from finbyzreach.subscription_preferences import clean_language

		language = clean_language(frappe.db.get_value("Email Template", template, "custom_language"))
		if language:
			return language
	return "de"
																														


@frappe.whitelist(methods=["GET"])
def ab_results(campaign_name):
	"""Sent, opened and clicked counts of email A and B in the test group."""
	campaign = frappe.get_doc("Campaign", campaign_name)
	check_doc_permission(campaign, "read")
	from finbyzreach import ab_test
	return {
		"status": campaign.get("custom_ab_status") or "",
		"winner": campaign.get("custom_ab_winner") or "",
		"metric": campaign.get("custom_ab_metric") or "Clicks",
		"ends_at": str(campaign.get("custom_ab_ends_at") or ""),
		"variants": ab_test.results(campaign.name),
	}


@frappe.whitelist(methods=["POST"])
def set_email_type(template_name, email_type):
	from finbyzreach.consent import email_policy, policy_ready
	if not policy_ready():
		frappe.throw(_("The consent policy migration must be applied first"))
	if not email_policy(email_type).available:
		frappe.throw(_("Choose an active email type"))
	template = frappe.get_doc("Email Template", template_name, for_update=True)
	check_doc_permission(template, "read")
	if template.get("custom_email_type") == email_type:
		return {"updated": False}
	check_doc_permission(template, "write")
	template.custom_email_type = email_type
	template.save()
	return {"updated": True}


@frappe.whitelist(methods=["POST"])
def autosave_campaign(payload=None):
	"""EM-40: quiet Draft save while the wizard is open.

	A draft that cannot be saved yet (no unique title, an audience rule in progress)
	returns ``saved: False`` with the reason instead of an error dialog.
	"""
	savepoint = "studio_autosave"
	frappe.db.savepoint(savepoint)
	try:
		result = create_campaign(payload, launch="draft")
	except (frappe.ValidationError, frappe.PermissionError) as error:
		frappe.db.rollback(save_point=savepoint)
		frappe.local.message_log = []
		return {"saved": False, "message": strip_html(str(error) or _("The draft could not be saved yet."))}
	return {"saved": True, **result}


def _unique_email_name(base):
	base = str(base or "").strip()[:140] or _("New email")
	name, number = base, 2
	while frappe.db.exists("Email Template", name):
		suffix = f" {number}"
		name, number = base[: 140 - len(suffix)] + suffix, number + 1
	return name


@frappe.whitelist(methods=["POST"])
def create_studio_email(language, email_type=None, campaign_title=None, folder=None, master_name=None):
	"""EM-16: create the email for step Design from the chosen master template, or blank."""
	from finbyzreach.email_template_builder.languages import configure_email, email_languages

	if language not in email_languages():
		frappe.throw(_("Choose an email language"))
	name = _unique_email_name(campaign_title)
	master_name = str(master_name or "").strip()
	if master_name:
		from finbyzreach.email_template_builder.library import create_email_from_master

		master = frappe.get_doc("Email Template Master", master_name)
		check_doc_permission(master, "read")
		if not master.enabled or master.custom_language != language or master.custom_email_type != email_type:
			frappe.throw(_("Choose an enabled template that matches the email type and language."))
		result = create_email_from_master(master_name, name)
	else:
		from finbyzreach.email_template_builder.api import create_visual_template

		result = create_visual_template(name, subject=str(campaign_title or "").strip() or name)
	configure_email(result["name"], email_type or None, language, folder or None)
	return {"name": result["name"], "master": master_name}


def _email_subject(template_name, subject_override=None):
	if str(subject_override or "").strip():
		return str(subject_override).strip()
	return str(frappe.db.get_value("Email Template", template_name, "subject") or "").strip()


@frappe.whitelist(methods=["POST"])
def launch_checklist(payload=None):
	"""EM-21: what must be in place before Review & Schedule. The client adds the recipient count."""
	from finbyzreach.consent import email_has_unsubscribe

	payload = _parse_payload(payload)
	require_permission("Campaign", "read")
	items = []

	def add(key, label, ok, reason=""):
		items.append({"key": key, "label": label, "ok": bool(ok), "reason": "" if ok else reason})

	versions = [("A", payload.get("email_template"), payload.get("subject_override"))]
	if cint(payload.get("ab_enabled")):
		for letter in ("B", "C", "D"):
			template = payload.get(f"ab_template_{letter.lower()}")
			subject = payload.get(f"ab_subject_{letter.lower()}")
			if template or str(subject or "").strip():
				versions.append((letter, template or payload.get("email_template"), subject or payload.get("subject_override")))
		add("versions", _("A/B versions"), len(versions) > 1, _("Add another version in Design."))
	templates = [row for row in versions if row[1]]
	for _letter, template, _subject in templates:
		check_doc_permission(frappe.get_doc("Email Template", template), "read")
	add("email", _("Email"), bool(payload.get("email_template")), _("Create or choose the email in step Design."))
	missing_subject = [letter for letter, template, subject in templates if not _email_subject(template, subject)]
	add("subject", _("Subject"), templates and not missing_subject,
		_("Add a subject to email {0}.").format(", ".join(missing_subject)) if missing_subject else _("Add a subject."))
	topic = payload.get("subscription_topic")
	if topic and topic != "Transactional":
		missing_link = []
		for letter, template, _subject in templates:
			try:
				html = get_campaign_snapshot(template, None).html
			except frappe.ValidationError:
				html = ""
			if not email_has_unsubscribe(html):
				missing_link.append(letter)
		add("unsubscribe", _("Unsubscribe link"), templates and not missing_link,
			_("Add an Unsubscribe link block to email {0} in step Design.").format(", ".join(missing_link))
			if missing_link else _("Add an Unsubscribe link block in step Design."))
	elif not topic:
		add("unsubscribe", _("Unsubscribe link"), False, _("Choose the kind of email in step What."))
	account = str(payload.get("email_account") or "").strip()
	sender_ok = bool(account) and bool(frappe.db.get_value("Email Account", account, "enable_outgoing"))
	add("sender", _("Sender"), sender_ok,
		_("Choose an outgoing email account in step Sender.") if not account
		else _("The email account {0} cannot send. Choose another one in step Sender.").format(account))
	return items


def _like_prefix(txt):
	"""A prefix pattern for LIKE. Wildcards typed by the user stay literal, and a leading % is never used,
	so MariaDB can use an index instead of scanning every Lead or Contact."""
	return txt.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@frappe.whitelist(methods=["GET"])
def search_people(audience_doctype="Lead", txt=None):
	"""EM-19: find one person by the start of a name or email to leave out of this sending."""
	_check_permission("read", audience_doctype)
	txt = str(txt or "").strip()[:140]
	if len(txt) < 2:
		return []
	pattern = _like_prefix(txt)
	result = []
	if audience_doctype == "Lead":
		for row in frappe.get_list("Lead", fields=["name", "lead_name", "company_name", "email_id"],
			or_filters=[["name", "like", pattern], ["lead_name", "like", pattern], ["first_name", "like", pattern],
				["last_name", "like", pattern], ["email_id", "like", pattern]],
			order_by="lead_name asc", limit_page_length=20):
			result.append({"doctype": "Lead", "name": row.name, "email": row.email_id or "",
				"label": row.lead_name or row.name, "description": " · ".join(filter(None, [row.email_id, row.company_name]))})
		return result
	if audience_doctype == "Customer":
		for row in frappe.get_list("Customer", fields=["name", "customer_name"],
			or_filters=[["name", "like", pattern], ["customer_name", "like", pattern]],
			order_by="customer_name asc", limit_page_length=10):
			result.append({"doctype": "Customer", "name": row.name, "email": "",
				"label": row.customer_name or row.name, "description": _("Customer, all its contacts")})
	for row in frappe.get_list("Contact", fields=["name", "full_name", "email_id", "company_name"],
		filters=[["email_id", "is", "set"]],
		or_filters=[["name", "like", pattern], ["full_name", "like", pattern], ["first_name", "like", pattern],
			["last_name", "like", pattern], ["email_id", "like", pattern]],
		order_by="full_name asc", limit_page_length=20):
		result.append({"doctype": "Contact", "name": row.name, "email": row.email_id or "",
			"label": row.full_name or row.name, "description": " · ".join(filter(None, [row.email_id, row.company_name]))})
	return result


# Results and frozen state that a copied sending must not inherit (EM-41).
DUPLICATE_RESET_FIELDS = (
	"custom_queued", "custom_ab_status", "custom_ab_winner", "custom_ab_ends_at",
	"custom_ab_snapshot_subject", "custom_ab_snapshot_html",
	"custom_ab_snapshot_subject_c", "custom_ab_snapshot_html_c",
	"custom_ab_snapshot_subject_d", "custom_ab_snapshot_html_d",
	"custom_start_on", "custom_utm_campaign",
)


def _copy_title(title):
	base = f"{str(title or '').strip()} ({_('copy')})"[:140]
	name, number = base, 2
	while not _campaign_title_available(name):
		suffix = f" {number}"
		name, number = base[: 140 - len(suffix)] + suffix, number + 1
	return name


@frappe.whitelist(methods=["POST"])
def duplicate_campaign(campaign):
	"""EM-41: copy a sending's settings, audience and email into a new Draft.

	Recipients, results, frozen content and A/B outcomes are not copied. The copy opens
	at step What so the user checks it before scheduling.
	"""
	source = frappe.get_doc("Campaign", campaign)
	check_doc_permission(source, "read")
	audience_doctype = source.get("custom_audience_doctype") or "Lead"
	_check_permission("create", audience_doctype)
	doc = frappe.copy_doc(source)
	doc.campaign_name = _copy_title(source.campaign_name or source.name)
	doc.custom_broadcast_status = "Draft"
	doc.custom_studio_step = "what"
	from finbyzreach.email_template_builder.languages import duplicate_email

	copies = {}
	for fieldname, version in (("custom_email_template", "A"), ("custom_ab_template_b", "B"),
		("custom_ab_template_c", "C"), ("custom_ab_template_d", "D")):
		template = doc.get(fieldname)
		if template:
			if template not in copies:
				copies[template] = duplicate_email(template, f"{doc.campaign_name[:135]} {version}")["name"]
			doc.set(fieldname, copies[template])
	for fieldname in email_marketing.CAMPAIGN_COPY_COUNT_FIELDS:
		doc.set(fieldname, 0)
	for fieldname in (*email_marketing.CAMPAIGN_COPY_FROZEN_FIELDS, *DUPLICATE_RESET_FIELDS):
		if doc.meta.has_field(fieldname):
			doc.set(fieldname, 0 if doc.meta.get_field(fieldname).fieldtype in ("Check", "Int") else None)
	_ensure_utm_campaign(doc.campaign_name)
	doc.insert()
	for row in email_marketing.campaign_attachment_files(source.name):
		frappe.get_doc({
			"doctype": "File", "file_url": row.file_url, "file_name": row.file_name,
			"is_private": row.is_private, "attached_to_doctype": "Campaign",
			"attached_to_name": doc.name, "attached_to_field": email_marketing.MAIL_ATTACHMENT_FIELD,
		}).insert(ignore_permissions=True)
	return {"campaign": doc.name, "campaign_title": doc.campaign_name}
