"""EM-33 Delivered, EM-38: delivery events from Mailgun.

Frappe hands a campaign mail to Mailgun over SMTP and only learns that it was accepted. Mailgun then tells this
site what happened through a webhook. A bounce or spam complaint is written to the Communication, where the
existing code already turns it into the recipient's status, the suppression list and the soft-bounce count.
"Delivered" has no Communication status, so it is kept on the recipient row (custom_delivered).
"""
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, now_datetime

SETTINGS = "Mailgun Settings"
EVENT_RECEIPT = "Mailgun Event Receipt"
# A stronger outcome is never replaced by a weaker one (a late soft bounce after a hard bounce).
RANK = {"Soft-Bounced": 1, "Bounced": 2, "Marked As Spam": 3}


def enabled():
	# A Single DocType has no table of its own, so table_exists would say no. The value is cached per request.
	try:
		return bool(cint(frappe.db.get_single_value(SETTINGS, "enabled")))
	except frappe.DoesNotExistError:
		return False


def add_variables_header(queue):
	"""Tell Mailgun which queue entry a mail is, so its events come back with it."""
	if not enabled():
		return
	line = "X-Mailgun-Variables: " + json.dumps({"email_queue": queue.name}) + "\r\n"
	message = str(queue.message or "")
	if "x-mailgun-variables:" not in message.split("\r\n\r\n", 1)[0].lower():
		queue.db_set("message", line + message, update_modified=False)


def signature_valid(signing_key, signature, max_age_minutes):
	"""Mailgun signs timestamp + token with the account's webhook signing key (HMAC SHA256, hex)."""
	signature = signature if isinstance(signature, dict) else {}
	timestamp, token, digest = (str(signature.get(key) or "") for key in ("timestamp", "token", "signature"))
	if not (signing_key and timestamp and token and digest and digest.isascii()):
		return False
	expected = hmac.new(signing_key.encode(), (timestamp + token).encode(), hashlib.sha256).hexdigest()
	if not hmac.compare_digest(expected, digest):
		return False
	try:
		age = datetime.now(timezone.utc) - datetime.fromtimestamp(int(timestamp), timezone.utc)
	except (ValueError, OverflowError, OSError):
		return False
	return timedelta(minutes=-5) <= age <= timedelta(minutes=max(cint(max_age_minutes), 60))


def outcome(event_data):
	"""Map a Mailgun event to ('delivered', None) or ('feedback', Communication.delivery_status), else None."""
	event = str(event_data.get("event") or "").lower()
	severity = str(event_data.get("severity") or "").lower()
	if event == "delivered":
		return "delivered", None
	if event == "failed":
		return "feedback", "Bounced" if severity == "permanent" else "Soft-Bounced"
	if event == "complained":
		return "feedback", "Marked As Spam"
	return None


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
	queue = frappe.db.get_value("Email Queue", {"message_id": ["in", [message_id, f"<{message_id}>"]]}, "communication")
	return queue or None


def _event_time(event_data):
	try:
		stamp = datetime.fromtimestamp(float(event_data.get("timestamp")), timezone.utc).replace(tzinfo=None)
		from frappe.utils.data import convert_utc_to_system_timezone

		return convert_utc_to_system_timezone(stamp).replace(tzinfo=None)
	except (TypeError, ValueError, OverflowError, OSError):
		return now_datetime()


def apply_event(event_data):
	"""Write one event. Returns what happened, for the response and the tests. Safe to repeat."""
	result = outcome(event_data)
	if not result:
		return "ignored"
	communication = find_communication(event_data)
	if not communication:
		return "unknown message"
	kind, status = result
	doc = frappe.get_doc("Communication", communication)
	if kind == "delivered":
		return _apply_delivered(doc, _event_time(event_data), str(event_data.get("recipient") or "").strip().lower())
	if len(_addresses(doc)) > 1:
		# A mail with Cc or several To addresses has one Communication, but an event belongs to one address.
		# Marking the Communication would suppress every address on it, so only the address in the event is handled.
		return _suppress_one(doc, event_data, status)
	current = doc.delivery_status
	if RANK.get(current, 0) >= RANK[status]:
		return "already recorded"
	doc.db_set("delivery_status", status, update_modified=True)
	doc.delivery_status = status
	# db_set does not run on_change, which keeps the soft-bounce count and the suppression list.
	from finbyzreach.consent import capture_delivery_failure

	capture_delivery_failure(doc)
	return status


def _addresses(doc):
	"""Every address the mail was sent to: To, Cc and Bcc (Mailgun reports events per address)."""
	from email.utils import getaddresses

	values = [str(doc.get(field) or "") for field in ("recipients", "cc", "bcc")]
	return sorted({address.strip().lower() for _name, address in getaddresses(values)
		if frappe.utils.validate_email_address(address.strip(), throw=False)})


def _suppress_one(doc, event_data, status):
	"""Hard bounce or spam complaint for one address of a mail with several recipients."""
	email = str(event_data.get("recipient") or "").strip().lower()
	reason = {"Bounced": "Hard bounce", "Marked As Spam": "Spam complaint"}.get(status)
	if not reason or email not in _addresses(doc):
		return "not applied (several recipients)"
	if frappe.db.get_value("Email Delivery Suppression", {"email": email}, "name"):
		return "already recorded"
	frappe.get_doc(
		dict(doctype="Email Delivery Suppression", email=email, reason=reason, communication=doc.name, recorded_on=now_datetime())
	).insert(ignore_permissions=True, ignore_if_duplicate=True)
	return reason


def _apply_delivered(doc, when, email=""):
	rows = frappe.get_all("Email Campaign", filters={"custom_communication": doc.name}, fields=["name", "campaign_name", "custom_delivery_status", "custom_delivered", "custom_recipient_email"])
	shared = len(_addresses(doc)) > 1
	if shared and email:
		# One Communication, several addresses: this event says only that this address got the mail.
		rows = [row for row in rows if str(row.get("custom_recipient_email") or "").strip().lower() == email]
	if doc.delivery_status == "Soft-Bounced":
		if shared:
			# The soft bounce of the other addresses stands; only this address's count is taken back.
			_clear_soft_bounce(doc, email)
		else:
			# Mailgun tries again after a temporary failure. The mail arrived after all, so it is no bounce.
			doc.db_set("delivery_status", "Sent", update_modified=True)
			doc.delivery_status = "Sent"
			from finbyzreach.consent import capture_delivery_failure

			capture_delivery_failure(doc)
			for row in rows:
				if row.custom_delivery_status == "Soft-Bounced":
					frappe.db.set_value("Email Campaign", row.name, "custom_delivery_status", "Sent", update_modified=False)
	elif doc.delivery_status in ("Bounced", "Marked As Spam"):
		return "already recorded"
	from finbyzreach.email_marketing import mark_campaign_metrics_dirty

	for row in rows:
		if cint(row.custom_delivered):
			continue
		frappe.db.set_value("Email Campaign", row.name, {"custom_delivered": 1, "custom_delivered_on": when}, update_modified=False)
		mark_campaign_metrics_dirty(row.campaign_name)
	return "Delivered"


def _clear_soft_bounce(doc, email):
	"""Drop the soft-bounce record of one address of one mail, leaving the other addresses of it alone."""
	from finbyzreach.consent import BOUNCE_RECIPIENT

	if email and frappe.db.table_exists(BOUNCE_RECIPIENT):
		frappe.db.delete(BOUNCE_RECIPIENT, {"communication": doc.name, "email": email})


def _note_event(event_name):
	"""Count the event with one UPDATE, so two events at once do not both write the same total."""
	if not frappe.db.sql("select 1 from `tabSingles` where doctype=%s and field='events_received' limit 1", SETTINGS):
		frappe.db.set_single_value(SETTINGS, "events_received", 0)
	frappe.db.sql(
		"update `tabSingles` set value = cast(coalesce(nullif(value, ''), '0') as unsigned) + 1 "
		"where doctype=%s and field='events_received'",
		SETTINGS,
	)
	frappe.db.set_single_value(SETTINGS, {"last_event_at": now_datetime(), "last_event_type": event_name})
	frappe.db.value_cache.pop(SETTINGS, None)


def _record_signature(signature, max_age_minutes):
	"""Claim the signed request in the same transaction as its delivery updates."""
	name = hashlib.sha256(str(signature["signature"]).encode()).hexdigest()
	expires_on = now_datetime() + timedelta(minutes=max(cint(max_age_minutes), 60) + 5)
	savepoint = "mailgun_event_receipt"
	frappe.db.savepoint(savepoint)
	try:
		frappe.get_doc(doctype=EVENT_RECEIPT, name=name, expires_on=expires_on).db_insert()
	except frappe.DuplicateEntryError:
		frappe.db.rollback(save_point=savepoint)
		return False
	return True


def expire_event_receipts():
	frappe.db.delete(EVENT_RECEIPT, {"expires_on": ["<", now_datetime()]})


@frappe.whitelist(allow_guest=True, methods=["POST"])
def webhook():
	"""Address that Mailgun calls for each event. Only a correctly signed event is accepted."""
	if not enabled():
		frappe.throw(_("Mailgun events are not switched on."), frappe.PermissionError)
	payload = frappe.request.get_json(silent=True) or {}
	if not isinstance(payload, dict):
		frappe.throw(_("Invalid signature"), frappe.AuthenticationError)
	settings = frappe.get_cached_doc(SETTINGS)
	key = settings.get_password("webhook_signing_key", raise_exception=False)
	signature = payload.get("signature")
	if not signature_valid(key, signature, settings.signature_max_age_minutes):
		frappe.throw(_("Invalid signature"), frappe.AuthenticationError)
	event_data = payload.get("event-data") or {}
	if not isinstance(event_data, dict):
		return {"result": "ignored"}
	frappe.set_user("Administrator")
	if not _record_signature(signature, settings.signature_max_age_minutes):
		return {"result": "already recorded"}
	result = apply_event(event_data)
	_note_event(str(event_data.get("event") or ""))
	frappe.db.commit()
	# Mailgun repeats an event until it gets a 2xx answer, so a message of another system also gets one.
	return {"result": result}
