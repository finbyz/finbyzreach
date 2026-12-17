"""Language-aware email setup and independently editable language versions."""
import re

import frappe
from finbyzreach.permission_messages import check_doc_permission, require_permission
from frappe import _

from finbyzreach.email_status import STATUS_OF_CAMPAIGN

# NEW-REACH-3: matches is_segment_member('Seg-1', ...) / is_segment_member("Seg-1", ...)
# in raw Jinja source, to validate segment-read access at save time for sources that are
# not the Visual builder's structured schema (where _validate_reference_usage already runs).
_SEGMENT_MEMBER_CALL = re.compile(r"is_segment_member\s*\(\s*(['\"])(.*?)\1")


def email_languages():
	"""Languages an e-mail can be written in: the list marketing keeps in Subscription Center Settings."""
	from finbyzreach.subscription_preferences import languages

	return languages()


EMAIL_DOCTYPES = ("Email Template", "Email Template Master")


def languages_in_use(codes=None):
	"""Languages that saved emails or masters still use (all of them, or only `codes`)."""
	used = set()
	for doctype in EMAIL_DOCTYPES:
		if not frappe.db.has_column(doctype, "custom_language"):
			continue
		filters = {"custom_language": ["in", list(codes)]} if codes else {"custom_language": ["is", "set"]}
		used.update(frappe.get_all(doctype, filters=filters, pluck="custom_language", distinct=True, limit_page_length=0))
	return used


def sync_language_options():
	"""Offer the configured languages in the Language field of e-mails and master templates.

	A Select field validates its value against its options, so a language added in Subscription
	Center Settings has to be added here as well, or an e-mail in that language cannot be saved.
	"""
	from frappe.custom.doctype.property_setter.property_setter import make_property_setter

	# A language that emails still use stays selectable, so they can be opened and saved.
	options = "\n" + "\n".join(dict.fromkeys([*email_languages(), *sorted(languages_in_use())]))
	for doctype in ("Email Template", "Email Template Master"):
		if frappe.db.get_value("Property Setter", {"doc_type": doctype, "field_name": "custom_language", "property": "options"}, "value") == options:
			continue
		make_property_setter(doctype, "custom_language", "options", options, "Text", validate_fields_for_doctype=False)


def validate_metadata(doc, method=None):
	language = doc.get("custom_language")
	# Only a new or changed language is checked: an email in a language that was removed later can still be edited.
	if language and (doc.is_new() or doc.has_value_changed("custom_language")) and language not in email_languages():
		frappe.throw(_("Choose a language from the language list"))
	# New masters need a type. Masters made before the type was required can still be saved without one.
	if doc.doctype == "Email Template Master" and doc.is_new() and not doc.get("custom_email_type"):
		frappe.throw(_("Choose an email type"), title=_("Email Type"))
	if doc.get("custom_email_type"):
		from finbyzreach.consent import email_policy
		if not email_policy(doc.custom_email_type).available:
			frappe.throw(_("Choose an active email type"))
	_validate_sender(doc)
	if doc.doctype == "Email Template Master" and doc.get("enabled") and language and doc.get("custom_email_type"):
		if frappe.db.exists(doc.doctype, {"name": ["!=", doc.name or ""], "enabled": 1,
			"custom_language": language, "custom_email_type": doc.custom_email_type}):
			frappe.throw(_("An enabled master already exists for this email type and language"))
	if doc.doctype in ("Email Template", "Email Template Master"):
		_validate_raw_segment_member_usage(doc)


def _validate_sender(doc):
	"""The sender an email carries: an enabled outgoing account, an optional name and a valid Reply-To."""
	account = doc.get("custom_email_account")
	if account and (doc.is_new() or doc.has_value_changed("custom_email_account")):
		if not frappe.db.get_value("Email Account", account, "enable_outgoing"):
			frappe.throw(_("Email Account {0} is not enabled for outgoing mail").format(frappe.bold(account)))
		# The Link picker hides accounts the user may not read, but link validation does not check
		# permission, and workflows send this email from the account. Campaigns make the same check.
		check_doc_permission(frappe.get_cached_doc("Email Account", account), "read")
	reply_to = (doc.get("custom_reply_to") or "").strip()
	if reply_to:
		from frappe.utils import validate_email_address

		if not validate_email_address(reply_to):
			frappe.throw(_("Reply-To {0} is not an email address").format(frappe.bold(reply_to)))
	if doc.get("custom_sender_name") and len(doc.custom_sender_name) > 140:
		frappe.throw(_("The sender name can have at most 140 characters"))


def _validate_raw_segment_member_usage(doc):
	"""NEW-REACH-3: a Raw HTML email (doc.response, edited directly, not via the Visual
	builder's schema) skips _validate_reference_usage's segment-read check at save time.
	render_campaign_snapshot/is_segment_member then trust that any saved template was
	already permission-validated (EMAIL_RENDER_FLAG), which previously was not true for
	Raw HTML templates: they could probe arbitrary Reach Segment membership with no
	permission check ever having happened. So scan the raw source here too.
	"""
	if doc.get("use_html"):
		# Visual builder content: _validate_reference_usage (email_template_builder/api.py)
		# already checks segment_conditions permissions when the schema is saved via the builder.
		return
	sources = [doc.get("response") or "", doc.get("subject") or ""]
	segment_names = set()
	for source in sources:
		for match in _SEGMENT_MEMBER_CALL.finditer(source):
			segment_names.add(match.group(2))
	for segment_name in sorted(segment_names):
		if not frappe.db.exists("Reach Segment", segment_name):
			continue
		segment = frappe.get_doc("Reach Segment", segment_name)
		check_doc_permission(segment, "read")


@frappe.whitelist(methods=["GET"])
def suggested_master(email_type, language):
	require_permission("Email Template Master", "read")
	if language not in email_languages():
		frappe.throw(_("Unsupported email language"))
	rows = frappe.get_list("Email Template Master", filters={"enabled": 1, "custom_email_type": email_type,
		"custom_language": language}, fields=["name", "subject"], order_by="creation desc, name asc", limit_page_length=1)
	return rows[0] if rows else None


@frappe.whitelist(methods=["POST"])
def configure_email(template_name, email_type, language, folder=None):
	if language not in email_languages():
		frappe.throw(_("Choose an email language"))
	doc = frappe.get_doc("Email Template", template_name)
	check_doc_permission(doc, "write")
	if folder:
		check_doc_permission(frappe.get_doc("Email Folder", folder), "read")
	values = {"custom_email_type": email_type, "custom_language": language, "custom_folder": folder or None}
	if all(doc.get(key) == value for key, value in values.items()):
		return {"updated": False}
	doc.update(values)
	doc.save()
	return {"updated": True}


@frappe.whitelist(methods=["POST"])
def add_language_version(template_name, language, new_name, master_name=None):
	if language not in email_languages():
		frappe.throw(_("Choose an email language"))
	require_permission("Email Template", "create")
	source = frappe.get_doc("Email Template", template_name, for_update=True)
	check_doc_permission(source, "write")
	group = source.get("custom_version_group") or source.name
	frappe.db.get_value("Email Template", group, "name", for_update=True)
	if source.custom_language == language or frappe.db.exists("Email Template", {"custom_version_group": group, "custom_language": language}):
		frappe.throw(_("This email already has a version in that language"))
	if not source.get("custom_version_group"):
		source.db_set("custom_version_group", group, update_modified=False)
	if master_name:
		master = frappe.get_doc("Email Template Master", master_name)
		check_doc_permission(master, "read")
		if not master.enabled or master.custom_language != language or master.custom_email_type != source.custom_email_type:
			frappe.throw(_("Choose a master for the target language and email type"))
		from finbyzreach.email_template_builder.library import create_email_from_master
		result = create_email_from_master(master_name, new_name)
		doc = frappe.get_doc("Email Template", result["name"])
	else:
		new_name = str(new_name or "").strip()
		if not new_name or len(new_name) > 140:
			frappe.throw(_("Choose a name between 1 and 140 characters"))
		doc = frappe.copy_doc(source)
		doc.name = new_name
		doc.insert()
		from finbyzreach.email_template_builder.library import _copy_public_attachments
		_copy_public_attachments(source, doc)
	doc.update({"custom_language": language, "custom_email_type": source.custom_email_type,
		"custom_version_group": group, "custom_folder": source.get("custom_folder")})
	doc.save()
	return {"name": doc.name}


@frappe.whitelist(methods=["GET"])
def email_setup(template_name):
	doc = frappe.get_doc("Email Template", template_name)
	check_doc_permission(doc, "read")
	return {
		"language": doc.get("custom_language") or "", "folder": doc.get("custom_folder") or "",
		"email_type": doc.get("custom_email_type") or "", "has_unsubscribe": _has_unsubscribe(doc.name),
	}


def _has_unsubscribe(template_name):
	"""EM-11: does the email carry the recipient's unsubscribe link? None when it cannot be told."""
	from finbyzreach.consent import email_has_unsubscribe
	from finbyzreach.email_template_builder.services import get_campaign_snapshot
	try:
		return email_has_unsubscribe(get_campaign_snapshot(template_name, None).html)
	except Exception:
		return None


@frappe.whitelist(methods=["POST"])
def duplicate_email(template_name, new_name=None):
	"""EM-41: an independent copy of an email (its own name, no shared language group)."""
	require_permission("Email Template", "create")
	source = frappe.get_doc("Email Template", template_name)
	check_doc_permission(source, "read")
	base = str(new_name or "").strip() or f"{source.name} (copy)"
	if len(base) > 140:
		frappe.throw(_("Choose a name of at most 140 characters"))
	name, number = base, 2
	while frappe.db.exists("Email Template", name):
		suffix = f" {number}"
		name, number = base[:140 - len(suffix)] + suffix, number + 1
	doc = frappe.copy_doc(source)
	doc.name = name
	doc.custom_version_group = None
	doc.insert()
	from finbyzreach.email_template_builder.library import _copy_public_attachments
	_copy_public_attachments(source, doc)
	return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
def move_emails_to_folder(template_names, folder=None):
	"""EM-41: bulk "Move to folder" for the selected emails; an empty folder means "No folder"."""
	names = frappe.parse_json(template_names)
	if not isinstance(names, list) or not names or len(names) > 200:
		frappe.throw(_("Select between 1 and 200 emails"))
	if folder:
		check_doc_permission(frappe.get_doc("Email Folder", folder), "read")
	moved = 0
	for name in names:
		doc = frappe.get_doc("Email Template", name)
		check_doc_permission(doc, "write")
		if (doc.get("custom_folder") or None) != (folder or None):
			doc.db_set("custom_folder", folder or None)
			moved += 1
	return {"moved": moved}


@frappe.whitelist(methods=["POST"])
def email_usage(template_names):
	"""EM-40: status, where used and send time of the emails on screen (one batch per list page)."""
	names = frappe.parse_json(template_names)
	if not isinstance(names, list):
		frappe.throw(_("Invalid list of emails"))
	names = [str(name) for name in names[:100] if name]
	require_permission("Email Template", "read")
	if names:
		names = frappe.get_list("Email Template", filters={"name": ["in", names]}, pluck="name", limit_page_length=0)
	result = {name: {"status": "", "used_in": [], "send_time": ""} for name in names}
	if not names:
		return result
	if frappe.has_permission("Campaign", "read"):
		rows = frappe.get_list(
			"Campaign", filters={"custom_email_template": ["in", names]},
			fields=["name", "campaign_name", "custom_email_template", "custom_broadcast_status", "custom_start_on", "modified"],
			order_by="modified desc, name desc", limit_page_length=0,
		)
		for row in rows:
			entry = result[row.custom_email_template]
			entry["used_in"].append({"kind": "campaign", "name": row.name, "title": row.campaign_name or row.name})
			if not entry["status"]:
				entry["status"] = STATUS_OF_CAMPAIGN.get(row.custom_broadcast_status or "Draft", "Draft")
				entry["send_time"] = str(row.custom_start_on or "")
	if frappe.has_permission("Automation Workflow", "read") and frappe.db.exists("DocType", "Automation Workflow Version"):
		# One query for all emails on screen instead of one graph_json scan per email.
		versions = frappe.get_all(
			"Automation Workflow Version",
			or_filters=[["graph_json", "like", f"%{name}%"] for name in names],
			fields=["workflow", "graph_json"], order_by="modified desc", limit_page_length=500,
		)
		workflow_names = {}
		for name in names:
			matched = [row.workflow for row in versions if name in str(row.graph_json or "")][:20]
			workflow_names[name] = list(dict.fromkeys(matched))
		all_names = list({workflow for values in workflow_names.values() for workflow in values})
		titles = {
			workflow.name: workflow.title or workflow.name
			for workflow in frappe.get_list(
				"Automation Workflow", filters={"name": ["in", all_names]}, fields=["name", "title"], limit_page_length=0
			)
		} if all_names else {}
		for name in names:
			found = [workflow for workflow in workflow_names[name] if workflow in titles]
			for workflow in found:
				result[name]["used_in"].append({"kind": "workflow", "name": workflow, "title": titles[workflow]})
			if found and not result[name]["status"]:
				result[name]["status"] = "In workflow"
	return result
