"""What one Mailgun event changes: the Communication, the recipient rows and the suppression list."""

from datetime import datetime, timezone
from functools import cached_property
from email.utils import getaddresses

import frappe
from frappe.utils import cint, now_datetime
from frappe.utils.data import convert_utc_to_system_timezone

from finbyzreach import consent

# A stronger outcome is never replaced by a weaker one (a late soft bounce after a hard bounce).
RANK = {"Soft-Bounced": 1, "Bounced": 2, "Marked As Spam": 3}
SUPPRESSION_REASON = {"Bounced": "Hard bounce", "Marked As Spam": "Spam complaint"}
RECIPIENT_FIELDS = [
	"name",
	"campaign_name",
	"custom_delivery_status",
	"custom_delivered",
	"custom_recipient_email",
]


def apply_event(event_data, email_account=None):
	"""Write one event. Returns what happened, for the response and the tests. Safe to repeat.

	With `email_account`, only a mail that was sent from that Email Account is changed, so the signing key
	of one Mailgun account cannot change mail of another. A mail whose account is unknown is not changed.
	"""
	result = outcome(event_data)
	if not result:
		return "ignored"
	communication = find_communication(event_data)
	if not communication:
		return "unknown message"
	if email_account and sent_from(communication) != email_account:
		return "other account"
	kind, status = result
	event = CommunicationEvent(frappe.get_doc("Communication", communication, for_update=True), event_data)
	return event.delivered() if kind == "delivered" else event.feedback(status)


def outcome(event_data):
	"""Map an event to ('delivered', None) or ('feedback', Communication.delivery_status), else None."""
	event = str(event_data.get("event") or "").lower()
	severity = str(event_data.get("severity") or "").lower()
	if event == "delivered":
		return "delivered", None
	if event == "failed":
		return "feedback", "Bounced" if severity == "permanent" else "Soft-Bounced"
	if event == "complained":
		return "feedback", "Marked As Spam"
	return None


def event_label(event_data):
	"""Event name for the activity counters. A failure says if Mailgun retries it: temporary or permanent."""
	event = str(event_data.get("event") or "")
	severity = str(event_data.get("severity") or "").lower()
	if event.lower() == "failed" and severity in ("temporary", "permanent"):
		return f"{event} ({severity})"
	return event


class CommunicationEvent:
	"""One event applied to the locked Communication of the mail it is about."""

	def __init__(self, doc, event_data):
		self.doc = doc
		self.data = event_data
		self.email = str(event_data.get("recipient") or "").strip().lower()
		# A mail with Cc or several To addresses has one Communication, but an event belongs to one address.
		self.shared = len(addresses(doc)) > 1

	@cached_property
	def when(self):
		# Only some paths need the time, and its fallback (now) reads the system time zone.
		return event_time(self.data)

	def feedback(self, status):
		"""A bounce or spam complaint."""
		if self.shared:
			# Marking the Communication would suppress every address on it, so only this address is handled.
			return self._suppress_one(status)
		if RANK.get(self.doc.delivery_status, 0) >= RANK[status]:
			return "already recorded"
		if status == "Soft-Bounced" and self._delivered_since():
			# Events can arrive out of order or be repeated. A temporary failure that Mailgun reported before
			# the mail was delivered must not turn a delivered mail back into a soft bounce.
			return "already recorded"
		self._set_status(status)
		return status

	def delivered(self):
		if self.doc.delivery_status in ("Bounced", "Marked As Spam"):
			return "already recorded"
		rows = self._recipient_rows()
		if self.doc.delivery_status == "Soft-Bounced":
			self._take_back_soft_bounce(rows)
		self._mark_delivered(rows)
		return "Delivered"

	def _take_back_soft_bounce(self, rows):
		if self.shared:
			# The soft bounce of the other addresses stands; only this address's count is taken back.
			self._clear_soft_bounce()
			return
		# Mailgun tries again after a temporary failure. The mail arrived after all, so it is no bounce.
		self._set_status("Sent")
		for row in rows:
			if row.custom_delivery_status == "Soft-Bounced":
				frappe.db.set_value(
					"Email Campaign", row.name, "custom_delivery_status", "Sent", update_modified=False
				)

	def _mark_delivered(self, rows):
		# Imported here: email_marketing is large and imports this package itself.
		from finbyzreach.email_marketing import mark_campaign_metrics_dirty

		for row in rows:
			if cint(row.custom_delivered):
				continue
			frappe.db.set_value(
				"Email Campaign",
				row.name,
				{"custom_delivered": 1, "custom_delivered_on": self.when},
				update_modified=False,
			)
			mark_campaign_metrics_dirty(row.campaign_name)

	def _recipient_rows(self):
		rows = frappe.get_all(
			"Email Campaign", filters={"custom_communication": self.doc.name}, fields=RECIPIENT_FIELDS
		)
		if self.shared and self.email:
			# One Communication, several addresses: this event says only that this address got the mail.
			rows = [row for row in rows if _same_address(row.get("custom_recipient_email"), self.email)]
		return rows

	def _set_status(self, status):
		self.doc.db_set("delivery_status", status, update_modified=True)
		self.doc.delivery_status = status
		# db_set does not run on_change, which keeps the soft-bounce count and the suppression list.
		consent.capture_delivery_failure(self.doc)

	def _delivered_since(self):
		"""True when a delivered event at or after this event is already recorded for this mail."""
		# A locking read, so a delivery that committed while this webhook waited for the Communication lock
		# is seen. A plain read uses the snapshot this request began with and would miss it.
		return bool(
			frappe.db.get_value(
				"Email Campaign",
				{
					"custom_communication": self.doc.name,
					"custom_delivered": 1,
					"custom_delivered_on": [">=", self.when],
				},
				"name",
				for_update=True,
			)
		)

	def _suppress_one(self, status):
		"""Hard bounce or spam complaint for one address of a mail with several recipients."""
		reason = SUPPRESSION_REASON.get(status)
		if not reason or self.email not in addresses(self.doc):
			return "not applied (several recipients)"
		if frappe.db.get_value("Email Delivery Suppression", {"email": self.email}, "name"):
			return "already recorded"
		frappe.get_doc(
			dict(
				doctype="Email Delivery Suppression",
				email=self.email,
				reason=reason,
				communication=self.doc.name,
				recorded_on=now_datetime(),
			)
		).insert(ignore_permissions=True, ignore_if_duplicate=True)
		return reason

	def _clear_soft_bounce(self):
		"""Drop the soft-bounce record of this address only, leaving the other addresses of the mail alone."""
		if self.email and frappe.db.table_exists(consent.BOUNCE_RECIPIENT):
			frappe.db.delete(consent.BOUNCE_RECIPIENT, {"communication": self.doc.name, "email": self.email})


def find_communication(event_data):
	"""The sent Communication behind an event: by our queue variable first, then by Message-ID."""
	variables = event_data.get("user-variables") or {}
	queue = variables.get("email_queue") if isinstance(variables, dict) else None
	if queue:
		name = frappe.db.get_value("Email Queue", queue, "communication")
		if name:
			return name
	headers = (event_data.get("message") or {}).get("headers") or {}
	message_id = str(headers.get("message-id") or "").strip().strip("<>")
	if not message_id:
		return None
	for value in (message_id, f"<{message_id}>"):
		name = frappe.db.get_value("Communication", {"message_id": value, "sent_or_received": "Sent"}, "name")
		if name:
			return name
	queue_filter = {"message_id": ["in", [message_id, f"<{message_id}>"]]}
	return frappe.db.get_value("Email Queue", queue_filter, "communication") or None


def sent_from(communication):
	"""The Email Account a mail went out from. Campaign mails have it on the Email Queue only, so that is
	asked first; the Communication is the fallback. Empty when neither knows."""
	return frappe.db.get_value("Email Queue", {"communication": communication}, "email_account") or (
		frappe.db.get_value("Communication", communication, "email_account")
	)


def addresses(doc):
	"""Every address the mail was sent to: To, Cc and Bcc (Mailgun reports events per address)."""
	values = [str(doc.get(field) or "") for field in ("recipients", "cc", "bcc")]
	return sorted(
		{
			address.strip().lower()
			for _name, address in getaddresses(values)
			if frappe.utils.validate_email_address(address.strip(), throw=False)
		}
	)


def _same_address(value, email):
	return str(value or "").strip().lower() == email


def event_time(event_data):
	"""When Mailgun saw the event, in system time; now when the event has no usable timestamp."""
	try:
		stamp = datetime.fromtimestamp(float(event_data.get("timestamp")), timezone.utc).replace(tzinfo=None)
	except (TypeError, ValueError, OverflowError, OSError):
		return now_datetime()
	return convert_utc_to_system_timezone(stamp).replace(tzinfo=None)
