import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, get_url

WEBHOOK_METHOD = "/api/method/finbyzreach.mailgun.webhook"


def webhook_url(webhook_key):
	return f"{get_url(WEBHOOK_METHOD)}?account={webhook_key}"


def is_masked(value):
	"""A saved Password field is loaded as asterisks; Frappe keeps the stored key when it gets those back."""
	return bool(value) and set(str(value)) == {"*"}


class MailgunSettings(Document):
	def validate(self):
		if cint(self.enabled) and cint(self.signature_max_age_minutes) < 60:
			frappe.throw(_("Accept events at least 60 minutes old, so repeated events are not lost."))
		self.validate_accounts()

	def validate_accounts(self):
		seen, keys = {}, set()
		for row in self.accounts:
			if row.is_new():
				# The grid's Duplicate copies every field, also the URL key, the counters and the masked key.
				row.webhook_key = None
				row.events_received = 0
				row.last_event_at = row.last_event_type = None
				if is_masked(row.webhook_signing_key):
					row.webhook_signing_key = None
			if not row.webhook_key or row.webhook_key in keys:
				row.webhook_key = frappe.generate_hash(length=16)
			keys.add(row.webhook_key)
			row.webhook_url = webhook_url(row.webhook_key)
			if not row.webhook_signing_key:
				frappe.throw(_("Row {0}: enter the Webhook Signing Key from Mailgun.").format(row.idx))
			if not cint(row.enabled):
				continue
			if row.email_account in seen:
				frappe.throw(
					_("Row {0}: Email Account {1} is already used in row {2}.").format(
						row.idx, frappe.bold(row.email_account), seen[row.email_account]
					)
				)
			seen[row.email_account] = row.idx
		if cint(self.enabled) and not seen:
			frappe.throw(_("Add at least one enabled Mailgun account."))
