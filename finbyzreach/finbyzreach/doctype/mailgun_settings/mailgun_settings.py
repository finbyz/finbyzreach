import ipaddress
import re
from urllib.parse import urlparse

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, get_url

WEBHOOK_METHOD = "/api/method/finbyzreach.mailgun.webhook"
ACCOUNT = "Mailgun Webhook Account"
# Written by the webhook while the form is open, so the values the form sends back can be old.
ACTIVITY_FIELDS = ("events_received", "last_event_at", "last_event_type")


class MailgunSettings(Document):
	def validate(self):
		if cint(self.enabled) and cint(self.signature_max_age_minutes) < 60:
			frappe.throw(_("Accept events at least 60 minutes old, so repeated events are not lost."))
		self.validate_sender_id()
		self.keep_stored_activity()
		self.validate_accounts()
		self.warn_if_url_unreachable()

	def on_update(self):
		self.delete_removed_signing_keys()

	def validate_sender_id(self):
		value = (self.feedback_sender_id or "").strip()
		if value and not re.fullmatch(r"[A-Za-z0-9]{5,15}", value):
			frappe.throw(_("The Feedback-ID Sender ID needs 5 to 15 letters and digits."))
		self.feedback_sender_id = value

	def keep_stored_activity(self):
		"""Keep the counters the webhook wrote, not the ones the form loaded."""
		for field in ACTIVITY_FIELDS:
			self.set(field, frappe.db.get_single_value(self.doctype, field, cache=False))
		stored = {
			row.name: row
			for row in frappe.get_all(
				ACCOUNT,
				filters={"parenttype": self.doctype, "parent": self.doctype},
				fields=["name", *ACTIVITY_FIELDS],
			)
		}
		for row in self.accounts:
			if row.name in stored:
				row.update({field: stored[row.name][field] for field in ACTIVITY_FIELDS})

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

	def warn_if_url_unreachable(self):
		host = urlparse(get_url()).hostname or ""
		if self.accounts and not public_host(host):
			frappe.msgprint(
				_(
					"The Webhook URLs use {0}, which Mailgun cannot reach. Set host_name in the site config, "
					"or save these settings from the site's public address."
				).format(frappe.bold(host)),
				title=_("Webhook URL not public"),
				indicator="orange",
			)

	def delete_removed_signing_keys(self):
		"""Frappe deletes a removed row but not its password, so drop the keys of rows that are gone."""
		kept = [row.name for row in self.accounts]
		filters = {"doctype": ACCOUNT}
		if kept:
			filters["name"] = ("not in", kept)
		frappe.db.delete("__Auth", filters)


def webhook_url(webhook_key):
	return f"{get_url(WEBHOOK_METHOD)}?account={webhook_key}"


def is_masked(value):
	"""A saved Password field is loaded as asterisks; Frappe keeps the stored key when it gets those back."""
	return bool(value) and set(str(value)) == {"*"}


def public_host(host):
	if not host or host == "localhost" or host.endswith((".localhost", ".local")):
		return False
	try:
		address = ipaddress.ip_address(host)
	except ValueError:
		return True
	return address.is_global
