"""EM-33 Delivered, EM-38: delivery events from Mailgun.

Frappe hands a campaign mail to Mailgun over SMTP and only learns that it was accepted. Mailgun then tells this
site what happened through a webhook. A bounce or spam complaint is written to the Communication, where the
existing code already turns it into the recipient's status, the suppression list and the soft-bounce count.
"Delivered" has no Communication status, so it is kept on the recipient row (custom_delivered).
"""
import hashlib
import hmac
import json
import re
from datetime import datetime, timedelta, timezone

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

SETTINGS = "Mailgun Settings"
ACCOUNT = "Mailgun Webhook Account"
EVENT_RECEIPT = "Mailgun Event Receipt"
# A stronger outcome is never replaced by a weaker one (a late soft bounce after a hard bounce).
RANK = {"Soft-Bounced": 1, "Bounced": 2, "Marked As Spam": 3}
# Gmail reports spam only as a rate per Feedback-ID identifier (Google Postmaster Tools), never per person.
# Google wants a SenderId of 5 to 15 characters that stays the same across the mail stream.
FEEDBACK_SENDER_ID = "megasol"


def enabled():
	# A Single DocType has no table of its own, so table_exists would say no. The value is cached per request.
	try:
		return bool(cint(frappe.db.get_single_value(SETTINGS, "enabled")))
	except frappe.DoesNotExistError:
		return False


def accounts():
	"""Enabled Mailgun accounts (rows of Mailgun Settings). The cached doc is cleared when the settings are saved."""
	try:
		settings = frappe.get_cached_doc(SETTINGS)
	except frappe.DoesNotExistError:
		return []
	return [row for row in settings.get("accounts") or [] if cint(row.enabled)]


def sends_through_mailgun(email_account):
	"""A mail goes through Mailgun when its Email Account is one of the enabled rows."""
	return bool(email_account) and any(row.email_account == email_account for row in accounts())


def add_variables_header(queue):
	"""Tell Mailgun which queue entry a mail is, so its events come back with it.

	Only mail sent from an Email Account listed in Mailgun Settings goes through Mailgun.
	"""
	if not enabled() or not sends_through_mailgun(queue.get("email_account")):
		return
	line = "X-Mailgun-Variables: " + json.dumps({"email_queue": queue.name}) + "\r\n"
	message = str(queue.message or "")
	if "x-mailgun-variables:" not in message.split("\r\n\r\n", 1)[0].lower():
		queue.db_set("message", line + message, update_modified=False)


def _feedback_part(value):
	"""One Feedback-ID identifier: letters, digits, dash and underscore only. A colon would split it."""
	return re.sub(r"[^A-Za-z0-9_-]+", "-", str(value or "")).strip("-")[:40]


def feedback_id(campaign):
	"""Feedback-ID value for a campaign mail: campaign : mail type : (unused) : sender id.

	It identifies a campaign, never one mail, because Google groups spam reports by identifier.
	"""
	return ":".join(
		(
			_feedback_part(campaign.get("name")),
			_feedback_part(campaign.get("custom_subscription_topic")),
			"",
			FEEDBACK_SENDER_ID,
		)
	)


def add_feedback_id_header(queue, campaign):
	"""Add the Feedback-ID header Gmail's feedback loop needs, to mail that goes through Mailgun.

	Gmail's loop only works when the mail is DKIM signed by the sender's own domain after this header is
	added, which Mailgun does when it sends. Mail sent through any other account is left alone.
	"""
	if not enabled() or not sends_through_mailgun(queue.get("email_account")):
		return
	message = str(queue.message or "")
	if "feedback-id:" in message.split("\r\n\r\n", 1)[0].lower():
		return
	queue.db_set("message", f"Feedback-ID: {feedback_id(campaign)}\r\n" + message, update_modified=False)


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


def event_label(event_data):
	"""Event name for the activity counters. A failure says whether Mailgun will retry it: failed (temporary) or (permanent)."""
	event = str(event_data.get("event") or "")
	severity = str(event_data.get("severity") or "").lower()
	if event.lower() == "failed" and severity in ("temporary", "permanent"):
		return f"{event} ({severity})"
	return event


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


def _sent_from(communication):
	"""The Email Account a mail went out from. Campaign mails have it on the Email Queue only, so that is
	asked first; the Communication is the fallback. Empty when neither knows."""
	return frappe.db.get_value("Email Queue", {"communication": communication}, "email_account") or frappe.db.get_value(
		"Communication", communication, "email_account"
	)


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
	if email_account and _sent_from(communication) != email_account:
		return "other account"
	kind, status = result
	doc = frappe.get_doc("Communication", communication, for_update=True)
	if kind == "delivered":
		return _apply_delivered(doc, _event_time(event_data), str(event_data.get("recipient") or "").strip().lower())
	if len(_addresses(doc)) > 1:
		# A mail with Cc or several To addresses has one Communication, but an event belongs to one address.
		# Marking the Communication would suppress every address on it, so only the address in the event is handled.
		return _suppress_one(doc, event_data, status)
	current = doc.delivery_status
	if RANK.get(current, 0) >= RANK[status]:
		return "already recorded"
	if status == "Soft-Bounced" and _delivered_since(doc, _event_time(event_data)):
		# Events can arrive out of order or be repeated. A temporary failure that Mailgun reported before
		# the mail was delivered must not turn a delivered mail back into a soft bounce.
		return "already recorded"
	doc.db_set("delivery_status", status, update_modified=True)
	doc.delivery_status = status
	# db_set does not run on_change, which keeps the soft-bounce count and the suppression list.
	from finbyzreach.consent import capture_delivery_failure

	capture_delivery_failure(doc)
	return status


def _delivered_since(doc, when):
	"""True when a delivered event at or after `when` is already recorded for this mail."""
	# A locking read, so a delivery that committed while this webhook waited for the Communication lock
	# is seen. A plain read uses the snapshot this request began with and would miss it.
	return bool(
		frappe.db.get_value(
			"Email Campaign",
			{"custom_communication": doc.name, "custom_delivered": 1, "custom_delivered_on": [">=", when]},
			"name",
			for_update=True,
		)
	)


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


def _locked_total():
	"""Current events_received of the settings, read under a row lock.

	Frappe ignores for_update for a Single DocType, so the stored rows are locked directly. The
	'enabled' row is the lock, because set_single_value deletes and re-inserts the counter row. A save
	of the settings deletes and re-inserts every row, 'enabled' too; then the save and this read wait
	for each other on that row. The counter is read after the lock is held, as a locking read, so it is
	the latest committed value and not the snapshot this transaction began with.
	"""
	singles = frappe.qb.DocType("Singles")

	def read(field):
		query = frappe.qb.from_(singles).select(singles.value).where(
			(singles.doctype == SETTINGS) & (singles.field == field)
		)
		rows = query.for_update().run()
		return rows[0][0] if rows else None

	read("enabled")
	return cint(read("events_received"))


def _note_event(event_name, account=None):
	"""Count the event with one read-modify-write under a row lock, so two events at once do not
	both write the same total. The total is kept on the settings and, when known, on the account row
	that signed the event."""
	now = now_datetime()
	current = _locked_total()
	# update_modified=False: an admin who has Mailgun Settings open must not get "modified after you opened it".
	frappe.db.set_single_value(SETTINGS, "events_received", current + 1, update_modified=False)
	frappe.db.set_single_value(
		SETTINGS, {"last_event_at": now, "last_event_type": event_name}, update_modified=False
	)
	frappe.db.value_cache.pop(SETTINGS, None)
	if account:
		count = frappe.db.get_value(ACCOUNT, account, "events_received", for_update=True)
		frappe.db.set_value(
			ACCOUNT,
			account,
			{"events_received": cint(count) + 1, "last_event_at": now, "last_event_type": event_name},
			update_modified=False,
		)


def signing_account(signature, max_age_minutes, webhook_key):
	"""The enabled account row named by ?account=<webhook_key> whose signing key signed this event, else None.

	Each row has its own URL, so a key of one Mailgun account cannot post events as another.
	"""
	if not webhook_key:
		return None
	for row in accounts():
		if row.webhook_key == webhook_key:
			key = row.get_password("webhook_signing_key", raise_exception=False)
			return row.name if signature_valid(key, signature, max_age_minutes) else None
	return None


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
	signature = payload.get("signature")
	webhook_key = str(frappe.request.args.get("account") or "").strip() if frappe.request.args else ""
	account = signing_account(signature, settings.signature_max_age_minutes, webhook_key)
	if not account:
		frappe.throw(_("Invalid signature"), frappe.AuthenticationError)
	event_data = payload.get("event-data") or {}
	if not isinstance(event_data, dict):
		return {"result": "ignored"}
	frappe.set_user("Administrator")
	if not _record_signature(signature, settings.signature_max_age_minutes):
		return {"result": "already recorded"}
	result = apply_event(event_data, frappe.db.get_value(ACCOUNT, account, "email_account"))
	_note_event(event_label(event_data), account)
	frappe.db.commit()
	# Mailgun repeats an event until it gets a 2xx answer, so a message of another system also gets one.
	return {"result": result}
