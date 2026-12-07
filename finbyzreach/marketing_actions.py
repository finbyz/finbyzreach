"""Server helpers for the Megasol Marketing lists and start page.

Thin, permission-checked wrappers over existing behaviour: campaign pause / resume / cancel live in
``email_marketing``, form duplicate / archive in ``forms_pro``. Nothing here sends e-mail.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, now_datetime

CAMPAIGN_ACTIONS = {
	"pause": ("Preparing Audience", "Scheduled", "Sending"),
	"resume": ("Paused",),
	"cancel": ("Preparing Audience", "Scheduled", "Sending", "Paused"),
}
FORM_PERIODS = {"7d": 7, "30d": 30, "90d": 90, "365d": 365}
MAX_ROWS = 100


def _names(values):
	names = frappe.parse_json(values) if isinstance(values, str) else values
	if isinstance(names, str):
		names = [names]
	if not isinstance(names, list | tuple):
		frappe.throw(_("Invalid list of names"))
	return [str(name) for name in dict.fromkeys(names) if name][:MAX_ROWS]


def actions_for_status(status):
	"""Campaign actions a marketing user may take on a sending in this status."""
	return [action for action, allowed in CAMPAIGN_ACTIONS.items() if status in allowed]


def _studio_time(value):
	if not value:
		return ""
	from finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio import _system_to_studio_datetime

	return str(_system_to_studio_datetime(value).replace(tzinfo=None))


# Campaigns -----------------------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def campaign_action(campaign_name, action):
	"""Pause, resume or cancel a sending from Megasol Marketing (EM-25)."""
	if action not in CAMPAIGN_ACTIONS:
		frappe.throw(_("Unknown action"))
	campaign = frappe.get_doc("Campaign", campaign_name)
	campaign.check_permission("write")
	campaign.check_permission("email")
	from finbyzreach import email_marketing

	handler = {
		"pause": email_marketing.pause_campaign,
		"resume": email_marketing.resume_campaign,
		"cancel": email_marketing.cancel_campaign,
	}[action]
	result = handler(campaign_name=campaign.name) or {}
	result["status"] = frappe.db.get_value("Campaign", campaign.name, "custom_broadcast_status")
	return result


def can_duplicate_campaign():
	return frappe.has_permission("Campaign", "create") and frappe.has_permission("Email Template", "create")


@frappe.whitelist(methods=["POST"])
def duplicate_campaign(campaign_name):
	"""Duplicate a sending through the Studio's own duplicate."""
	from finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio import duplicate_campaign as duplicate

	return duplicate(campaign=campaign_name)


@frappe.whitelist(methods=["POST"])
def email_sendings(template_names):
	"""Latest sending per e-mail on screen: campaign, raw status, send time and allowed actions."""
	frappe.has_permission("Email Template", "read", throw=True)
	names = _names(template_names)
	if names:
		names = frappe.get_list("Email Template", filters={"name": ["in", names]}, pluck="name", limit_page_length=0)
	result = {name: None for name in names}
	if not names or not frappe.has_permission("Campaign", "read"):
		return result
	rows = frappe.get_list(
		"Campaign",
		filters={"custom_email_template": ["in", names]},
		fields=["name", "campaign_name", "custom_email_template", "custom_broadcast_status", "custom_queued", "custom_start_on"],
		order_by="modified desc, name desc",
		limit_page_length=0,
	)
	can_duplicate = can_duplicate_campaign()
	for row in rows:
		if result.get(row.custom_email_template):
			continue
		status = "Queued for scheduling" if row.custom_queued else row.custom_broadcast_status or "Draft"
		can_manage = frappe.has_permission("Campaign", "write", doc=row.name) and frappe.has_permission("Campaign", "email", doc=row.name)
		result[row.custom_email_template] = {
			"campaign": row.name,
			"title": row.campaign_name or row.name,
			"status": status,
			"send_time": _studio_time(row.custom_start_on),
			"actions": actions_for_status(status) if can_manage else [],
			"can_duplicate": can_duplicate,
		}
	return result


# Forms ---------------------------------------------------------------------------------------------


def _readable_forms(names):
	return frappe.get_list("Form", filters={"name": ["in", names]}, pluck="name", limit_page_length=0) if names else []


@frappe.whitelist(methods=["POST"])
def form_rows(form_names, period=None):
	"""Status and successful submissions per form; ``period`` limits the count (7d, 30d, 90d, 365d)."""
	names = _readable_forms(_names(form_names))
	result = {name: {"status": "Draft", "submissions": 0} for name in names}
	if not names:
		return result
	for row in frappe.get_all("Form", filters={"name": ["in", names]}, fields=["name", "status", "is_published"]):
		status = row.status or ("Published" if row.is_published else "Draft")
		result[row.name]["status"] = status
	if not frappe.db.exists("DocType", "FP Form Submission"):
		return result
	submission = frappe.qb.DocType("FP Form Submission")
	query = (
		frappe.qb.from_(submission)
		.select(submission.form, frappe.query_builder.functions.Count(submission.name).as_("total"))
		.where(submission.form.isin(names))
		.where(submission.status == "Success")
		.groupby(submission.form)
	)
	days = FORM_PERIODS.get(period or "")
	if days:
		query = query.where(submission.submitted_at >= add_days(now_datetime(), -days))
	for row in query.run(as_dict=True):
		result[row.form]["submissions"] = cint(row.total)
	return result


@frappe.whitelist(methods=["POST"])
def move_forms_to_folder(form_names, folder=None):
	names = _names(form_names)
	folder = folder or None
	if folder and not frappe.db.exists("FP Form Folder", folder):
		frappe.throw(_("Folder {0} does not exist").format(folder))
	for name in names:
		frappe.has_permission("Form", "write", doc=name, throw=True)
	for name in names:
		frappe.db.set_value("Form", name, "folder", folder)
	return {"moved": len(names)}


def _forms_pro_action(name):
	"""A Forms Pro builder function, or a clear message when this Forms Pro version lacks it.

	Restore and delete need a newer forms_pro than duplicate and archive. Without the check,
	an older forms_pro gives the user an ImportError instead of a message.
	"""
	from forms_pro.api.v1.builder import data

	action = getattr(data, name, None)
	if not action:
		frappe.throw(_("This action needs a newer version of Forms Pro. Ask your administrator to update it."))
	return action


@frappe.whitelist(methods=["POST"])
def duplicate_forms(form_names):
	duplicate_form = _forms_pro_action("duplicate_form")
	names = _names(form_names)
	# A copy shows everything in the source form, so the user must be able to read the source.
	for name in names:
		frappe.has_permission("Form", "read", doc=name, throw=True)
	return [duplicate_form(form_name=name) for name in names]


@frappe.whitelist(methods=["POST"])
def archive_forms(form_names):
	archive_form = _forms_pro_action("archive_form")

	names = _names(form_names)
	for name in names:
		frappe.has_permission("Form", "write", doc=name, throw=True)
	for name in names:
		archive_form(form_name=name)
	return {"archived": len(names)}


@frappe.whitelist(methods=["POST"])
def restore_forms(form_names):
	"""FB-08: bring archived forms back as drafts."""
	restore_form = _forms_pro_action("restore_form")

	names = _names(form_names)
	for name in names:
		frappe.has_permission("Form", "write", doc=name, throw=True)
	for name in names:
		restore_form(form_name=name)
	return {"restored": len(names)}


@frappe.whitelist(methods=["POST"])
def delete_forms(form_names):
	"""FB-38: delete forms that never collected an answer (others must be archived)."""
	delete_form = _forms_pro_action("delete_form")

	names = _names(form_names)
	for name in names:
		frappe.has_permission("Form", "delete", doc=name, throw=True)
	for name in names:
		delete_form(form_name=name)
	return {"deleted": len(names)}


# E-mail metadata backfill (EM-40) ------------------------------------------------------------------


def _active_type(value):
	if not value:
		return None
	disabled = frappe.db.get_value("Subscription Topic", value, "disabled")
	return value if disabled == 0 else None


def backfill_email_metadata():
	"""Fill an empty e-mail type or language on older e-mails from what is known about them.

	Sources, first match wins: the master the e-mail was copied from (same builder content hash),
	the e-mail its language versions belong to (type only), then the latest campaign that sent it
	(type only). A value that is already set is never changed, so running it again changes nothing.
	"""
	from finbyzreach.email_template_builder.languages import email_languages

	emails = frappe.get_all(
		"Email Template",
		filters=[["custom_email_type", "is", "not set"]],
		fields=["name", "custom_email_type", "custom_language", "custom_version_group", "custom_builder_content_hash"],
		limit_page_length=0,
	) + frappe.get_all(
		"Email Template",
		filters=[["custom_email_type", "is", "set"], ["custom_language", "is", "not set"]],
		fields=["name", "custom_email_type", "custom_language", "custom_version_group", "custom_builder_content_hash"],
		limit_page_length=0,
	)
	if not emails:
		return {"type": 0, "language": 0}
	masters = {}
	if frappe.db.exists("DocType", "Email Template Master"):
		for row in frappe.get_all(
			"Email Template Master",
			filters={"custom_builder_content_hash": ["is", "set"]},
			fields=["custom_builder_content_hash", "custom_email_type", "custom_language"],
			order_by="modified desc",
			limit_page_length=0,
		):
			masters.setdefault(row.custom_builder_content_hash, row)
	campaign_types = {}
	for row in frappe.get_all(
		"Campaign",
		filters={"custom_email_template": ["is", "set"], "custom_subscription_topic": ["is", "set"]},
		fields=["custom_email_template", "custom_subscription_topic"],
		order_by="modified desc",
		limit_page_length=0,
	):
		campaign_types.setdefault(row.custom_email_template, row.custom_subscription_topic)

	counts = {"type": 0, "language": 0}
	for email in emails:
		master = masters.get(email.custom_builder_content_hash) if email.custom_builder_content_hash else None
		values = {}
		if not email.custom_email_type:
			group_type = None
			if email.custom_version_group and email.custom_version_group != email.name:
				group_type = frappe.db.get_value("Email Template", email.custom_version_group, "custom_email_type")
			email_type = next(
				(t for t in (master and master.custom_email_type, group_type, campaign_types.get(email.name)) if _active_type(t)),
				None,
			)
			if email_type:
				values["custom_email_type"] = email_type
		if not email.custom_language and master and master.custom_language in email_languages():
			values["custom_language"] = master.custom_language
		if values:
			frappe.db.set_value("Email Template", email.name, values, update_modified=False)
			counts["type"] += "custom_email_type" in values
			counts["language"] += "custom_language" in values
	return counts
