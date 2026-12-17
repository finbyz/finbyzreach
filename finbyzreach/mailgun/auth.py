"""Is a webhook request from Mailgun, and is it new? Signature per row, receipt against replay."""

import hashlib
import hmac
from datetime import datetime, timedelta, timezone

import frappe
from frappe.utils import cint, now_datetime

from finbyzreach.mailgun import config

EVENT_RECEIPT = "Mailgun Event Receipt"


def signing_account(signature, max_age_minutes, webhook_key):
	"""The enabled account row named by ?account=<webhook_key> whose signing key signed this event, else None.

	Each row has its own URL, so a key of one Mailgun account cannot post events as another.
	"""
	if not webhook_key:
		return None
	for row in config.accounts():
		if row.webhook_key == webhook_key:
			key = row.get_password("webhook_signing_key", raise_exception=False)
			return row.name if signature_valid(key, signature, max_age_minutes) else None
	return None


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
	return timedelta(minutes=-5) <= age <= timedelta(minutes=_window(max_age_minutes))


def claim_signature(signature, max_age_minutes):
	"""Claim the signed request in the same transaction as its updates. False when already claimed."""
	name = hashlib.sha256(str(signature["signature"]).encode()).hexdigest()
	expires_on = now_datetime() + timedelta(minutes=_window(max_age_minutes) + 5)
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


def _window(max_age_minutes):
	return max(cint(max_age_minutes), 60)
