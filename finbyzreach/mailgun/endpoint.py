"""The address Mailgun calls for each event: finbyzreach.mailgun.webhook?account=<webhook_key>."""

import frappe
from frappe import _

from finbyzreach.mailgun import auth, config, counters, events


@frappe.whitelist(allow_guest=True, methods=["POST"])
def webhook():
	"""Only a correctly signed, new event is applied."""
	if not config.enabled():
		frappe.throw(_("Mailgun events are not switched on."), frappe.PermissionError)
	payload = frappe.request.get_json(silent=True) or {}
	if not isinstance(payload, dict):
		frappe.throw(_("Invalid signature"), frappe.AuthenticationError)
	max_age = frappe.get_cached_doc(config.SETTINGS).signature_max_age_minutes
	signature = payload.get("signature")
	account = auth.signing_account(signature, max_age, _webhook_key())
	if not account:
		frappe.throw(_("Invalid signature"), frappe.AuthenticationError)
	event_data = payload.get("event-data") or {}
	if not isinstance(event_data, dict):
		return {"result": "ignored"}
	frappe.set_user("Administrator")
	if not auth.claim_signature(signature, max_age):
		return {"result": "already recorded"}
	result = events.apply_event(event_data, frappe.db.get_value(config.ACCOUNT, account, "email_account"))
	counters.note_event(events.event_label(event_data), account)
	frappe.db.commit()
	# Mailgun repeats an event until it gets a 2xx answer, so a message of another system also gets one.
	return {"result": result}


def _webhook_key():
	return str(frappe.request.args.get("account") or "").strip() if frappe.request.args else ""
