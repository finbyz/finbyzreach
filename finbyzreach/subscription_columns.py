"""Subscription columns and filters for the Lead and Contact lists (briefing CS-07).

Consent is stored per email address in Email Subscription Preference. The lists can only show and
filter real fields, so each Lead and Contact keeps a read-only copy for its primary email address,
the same address that segments use. Only the options an address is subscribed to or unsubscribed
from are copied. The send guard never reads these fields.

A value looks like ";Marketing E-Mails;BIPV;". The separators around every name let a "like" filter
on "%;Marketing;%" match that option only, not "Marketing E-Mails".
"""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

PREFERENCE = "Email Subscription Preference"
TOPIC = "Subscription Topic"
DOCTYPES = ("Lead", "Contact")
FIELDS = {"Subscribed": "custom_subscribed_to", "Unsubscribed": "custom_unsubscribed_from"}
SEPARATOR = ";"


def ensure_fields():
	"""Create the missing fields only, so a site's own list settings are kept."""
	labels = {"Subscribed": "Subscribed to", "Unsubscribed": "Unsubscribed from"}
	missing = {}
	for doctype in DOCTYPES:
		meta = frappe.get_meta(doctype, cached=False)
		fields = [
			{
				"fieldname": fieldname,
				"label": labels[status],
				"fieldtype": "Small Text",
				"insert_after": "custom_email_preferences_html",
				"module": "Finbyzreach",
				"read_only": 1,
				"no_copy": 1,
				"print_hide": 1,
				"in_list_view": int(status == "Subscribed"),
				# The form already shows the "Communication subscriptions" panel.
				"depends_on": "eval:false",
			}
			for status, fieldname in FIELDS.items()
			if not meta.has_field(fieldname)
		]
		if fields:
			missing[doctype] = fields
	if missing:
		create_custom_fields(missing, ignore_validate=True)
	return missing


def _ready(doctype):
	return all(frappe.get_meta(doctype).has_field(fieldname) for fieldname in FIELDS.values())


def _clean(email):
	return str(email or "").strip().lower()


def _active_options():
	"""Active mailing types first, then topics. A disabled option disappears from the lists."""
	rows = frappe.get_all(TOPIC, filters={"disabled": 0, "category": ["in", ["Mailing Type", "Topic"]]},
		fields=["name"], order_by="category asc, name asc", limit_page_length=0)
	return [row.name for row in rows]


def _values(statuses, options):
	"""Field values for one address. ``statuses`` maps an option to its status."""
	values = {}
	for status, fieldname in FIELDS.items():
		# A separator inside a name would split it in two; subscription_list.js replaces it the same way.
		names = [option.replace(SEPARATOR, ",") for option in options if statuses.get(option) == status]
		values[fieldname] = SEPARATOR + SEPARATOR.join(names) + SEPARATOR if names else ""
	return values


def _address_values(email):
	email = _clean(email)
	rows = frappe.get_all(PREFERENCE, filters={"email": email},
		fields=["subscription_topic", "status"], limit_page_length=0) if email else []
	return _values({row.subscription_topic: row.status for row in rows}, _active_options() if rows else [])


def set_on_record(doc, method=None):
	"""Lead and Contact before_save: the primary email address may have changed."""
	if _ready(doc.doctype):
		doc.update(_address_values(doc.get("email_id")))


def preference_changed(doc, method=None):
	"""Preference on_update and after_delete: copy the new status to every record with this address."""
	before = doc.get_doc_before_save()
	# A corrected address: its old records lose the subscription.
	for email in {_clean(doc.email), _clean(before.email if before else "")} - {""}:
		values = _address_values(email)
		for doctype in DOCTYPES:
			if not _ready(doctype):
				continue
			for name in frappe.get_all(doctype, filters={"email_id": email}, pluck="name", limit_page_length=0):
				# "modified" stays, so an open form can still be saved.
				frappe.db.set_value(doctype, name, values, update_modified=False)


def option_changed(doc, method=None):
	"""Subscription Topic on_update: disabling or enabling an option changes the lists."""
	if doc.has_value_changed("disabled"):
		frappe.enqueue("finbyzreach.subscription_columns.rebuild", queue="long",
			job_id="finbyzreach_subscription_columns", deduplicate=True, enqueue_after_commit=True)


def rebuild():
	"""Compare every record with the preferences and write only the differences.

	Runs once a day too, for changes that bypass the document events (imports, direct updates).
	"""
	statuses = {}
	for row in frappe.get_all(PREFERENCE, fields=["email", "subscription_topic", "status"], limit_page_length=0):
		statuses.setdefault(_clean(row.email), {})[row.subscription_topic] = row.status
	options = _active_options()
	fieldnames = list(FIELDS.values())
	changed = 0
	for doctype in DOCTYPES:
		if not _ready(doctype):
			continue
		updates = {}
		for row in frappe.get_all(doctype, fields=["name", "email_id", *fieldnames], limit_page_length=0):
			values = _values(statuses.get(_clean(row.email_id), {}), options)
			if any((row.get(fieldname) or "") != values[fieldname] for fieldname in fieldnames):
				updates[row.name] = values
		if updates:
			frappe.db.bulk_update(doctype, updates, chunk_size=200, update_modified=False)
		changed += len(updates)
	return changed
