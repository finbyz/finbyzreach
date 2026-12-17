"""Who an email comes from and where replies go: the sending mailbox, its display name and the Reply-To."""

from email.utils import formataddr

import frappe
from frappe.utils import validate_email_address

# EM-26: the Reply-To of a campaign is a choice, not free text: the sending mailbox (empty), the
# address of an enabled outgoing Email Account, or the owner of each contact. The owner is kept
# as this marker and turned into an address for every recipient when the mail is queued.
REPLY_TO_OWNER = "@contact_owner"
OWNER_FIELDS = {"Lead": "lead_owner", "Customer": "account_manager"}


def reply_to_choices():
	"""Addresses of enabled outgoing Email Accounts the user may read, in the order of the account list.

	Same permission as the sender step of Campaign Studio, so the server accepts what the page offers.
	"""
	if not frappe.has_permission("Email Account", ptype="read"):
		return []
	rows = frappe.get_list(
		"Email Account", filters={"enable_outgoing": 1}, fields=["email_id"], order_by="name asc", limit_page_length=500
	)
	return list(dict.fromkeys(str(row.email_id).strip() for row in rows if row.email_id))


def resolve_reply_to(value, party=None, doctype=None):
	"""The Reply-To address for one recipient, or None (replies then go to the sending mailbox)."""
	value = str(value or "").strip()
	if value != REPLY_TO_OWNER:
		return value or None
	field = OWNER_FIELDS.get(doctype or getattr(party, "doctype", None))
	owner = party.get(field) if party is not None and field and hasattr(party, "get") else None
	address = frappe.db.get_value("User", owner, "email") if owner else None
	return address if address and validate_email_address(address) else None


def _sender(campaign):
	account = frappe.get_cached_doc("Email Account", campaign.custom_email_account)
	return (
		formataddr((campaign.custom_sender_name, account.email_id))
		if campaign.custom_sender_name
		else account.email_id
	)
