import frappe
from frappe.utils.password import get_decrypted_password

SETTINGS = "Mailgun Settings"


def execute():
	"""The single webhook signing key was replaced by one key per account row.

	A site that had Mailgun on with the old key has no account row now, so every event is refused until
	one exists. When exactly one outgoing Email Account is enabled, the old key can only belong to it, so
	the row is made from it. With none or several the account is unknown: leave a note in the Error Log
	so this is not found only through lost events. Either way the webhook URL in Mailgun must be replaced
	by the row's new URL, because the old URL has no ?account=.
	"""
	if not frappe.db.get_single_value(SETTINGS, "enabled"):
		return
	if frappe.db.count("Mailgun Webhook Account", {"parent": SETTINGS}):
		return
	if not old_key_exists():
		return
	accounts = frappe.get_all("Email Account", filters={"enable_outgoing": 1}, pluck="name", limit=2)
	if len(accounts) == 1 and add_row_from_old_key(accounts[0]):
		frappe.log_error(
			title="Mailgun Settings: replace the webhook URL",
			message=(
				f"The old Mailgun webhook signing key was moved to a row for {accounts[0]}. Copy that row's "
				"Webhook URL from Mailgun Settings into the webhooks of its domain in Mailgun. The old URL "
				"has no ?account= and is refused."
			),
		)
		return
	frappe.log_error(
		title="Mailgun Settings: add an account row",
		message=(
			"Mailgun delivery events are switched on, but the single webhook signing key no longer exists. "
			"Open Mailgun Settings, add one row per Mailgun account (Email Account and its webhook signing key), "
			"then put each row's Webhook URL into that domain's webhooks in Mailgun. Until then events are refused."
		),
	)


def add_row_from_old_key(email_account):
	key = get_decrypted_password(SETTINGS, SETTINGS, "webhook_signing_key", raise_exception=False)
	if not key:
		return False
	settings = frappe.get_doc(SETTINGS)
	settings.append("accounts", {"enabled": 1, "email_account": email_account, "webhook_signing_key": key})
	try:
		settings.save(ignore_permissions=True)
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="Mailgun Settings: old key not moved to an account row")
		return False
	frappe.db.delete("__Auth", {"doctype": SETTINGS, "name": SETTINGS, "fieldname": "webhook_signing_key"})
	return True


def old_key_exists():
	auth = frappe.qb.Table("__Auth")
	query = (
		frappe.qb.from_(auth)
		.select(auth.name)
		.where((auth.doctype == SETTINGS) & (auth.fieldname == "webhook_signing_key"))
		.limit(1)
	)
	return bool(query.run())
