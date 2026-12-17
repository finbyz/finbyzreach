import frappe


def execute():
	"""The single webhook signing key was replaced by one key per account row.

	A site that had Mailgun on with the old key has no account row now, so every event is refused
	until an admin adds one. The old key cannot be turned into a row because the Email Account it
	belongs to is unknown. Leave a note in the Error Log so this is not found only through lost events.
	"""
	if not frappe.db.get_single_value("Mailgun Settings", "enabled"):
		return
	if frappe.db.count("Mailgun Webhook Account", {"parent": "Mailgun Settings"}):
		return
	if not old_key_exists():
		return
	frappe.log_error(
		title="Mailgun Settings: add an account row",
		message=(
			"Mailgun delivery events are switched on, but the single webhook signing key no longer exists. "
			"Open Mailgun Settings, add one row per Mailgun account (Email Account and its webhook signing key), "
			"then put each row's Webhook URL into that domain's webhooks in Mailgun. Until then events are refused."
		),
	)


def old_key_exists():
	auth = frappe.qb.Table("__Auth")
	query = (
		frappe.qb.from_(auth)
		.select(auth.name)
		.where((auth.doctype == "Mailgun Settings") & (auth.fieldname == "webhook_signing_key"))
		.limit(1)
	)
	return bool(query.run())
