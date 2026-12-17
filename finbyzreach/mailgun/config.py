"""Mailgun Settings and its account rows."""

import frappe
from frappe.utils import cint

SETTINGS = "Mailgun Settings"
ACCOUNT = "Mailgun Webhook Account"


def enabled():
	# A Single DocType has no table of its own, so table_exists would say no. The value is cached per request.
	try:
		return bool(cint(frappe.db.get_single_value(SETTINGS, "enabled")))
	except frappe.DoesNotExistError:
		return False


def accounts():
	"""Enabled account rows of Mailgun Settings. The cached doc is cleared when the settings are saved."""
	try:
		settings = frappe.get_cached_doc(SETTINGS)
	except frappe.DoesNotExistError:
		return []
	return [row for row in settings.get("accounts") or [] if cint(row.enabled)]


def sends_through_mailgun(email_account):
	"""A mail goes through Mailgun when its Email Account is one of the enabled rows."""
	return bool(email_account) and any(row.email_account == email_account for row in accounts())
