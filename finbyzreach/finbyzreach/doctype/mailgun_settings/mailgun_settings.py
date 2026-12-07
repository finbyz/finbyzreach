import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, get_url


class MailgunSettings(Document):
	def validate(self):
		if cint(self.enabled) and not self.get_password("webhook_signing_key", raise_exception=False):
			frappe.throw(_("Enter the Webhook Signing Key from Mailgun."))
		if cint(self.enabled) and cint(self.signature_max_age_minutes) < 60:
			frappe.throw(_("Accept events at least 60 minutes old, so repeated events are not lost."))
		self.webhook_url = get_url("/api/method/finbyzreach.mailgun.webhook")
