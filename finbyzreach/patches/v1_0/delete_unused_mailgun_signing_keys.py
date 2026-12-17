import frappe

ACCOUNT = "Mailgun Webhook Account"


def execute():
	"""Drop signing keys nothing uses any more: the old single key, and the keys of removed account rows.

	Frappe deletes a removed child row but not its password, so these stayed in __Auth and in every backup.
	"""
	frappe.db.delete("__Auth", {"doctype": "Mailgun Settings", "fieldname": "webhook_signing_key"})
	kept = frappe.get_all(ACCOUNT, filters={"parenttype": "Mailgun Settings"}, pluck="name")
	filters = {"doctype": ACCOUNT}
	if kept:
		filters["name"] = ("not in", kept)
	frappe.db.delete("__Auth", filters)
