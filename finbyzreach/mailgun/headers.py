"""Headers on outgoing campaign mail, only for mail sent from an Email Account in Mailgun Settings."""

import json
import re

import frappe

from finbyzreach.mailgun import config

# Gmail reports spam only as a rate per Feedback-ID identifier (Google Postmaster Tools), never per person.
# Google wants a SenderId of 5 to 15 characters that stays the same across the mail stream.
SENDER_ID_MIN, SENDER_ID_MAX = 5, 15


def sender_id():
	"""The SenderId of this site: the field on Mailgun Settings, else made from the site name.

	Set the field once and leave it, because Google groups its spam rate by this value.
	"""
	chosen = str(frappe.db.get_single_value(config.SETTINGS, "feedback_sender_id") or "").strip()
	return chosen or default_sender_id()


def default_sender_id():
	"""First part of the site name (megasol.example.com gives megasol), padded when it is too short."""
	name = re.sub(r"[^A-Za-z0-9]", "", str(frappe.local.site or "").split(".")[0])
	return (name + "reach")[:SENDER_ID_MAX] if len(name) < SENDER_ID_MIN else name[:SENDER_ID_MAX]


def add_variables_header(queue):
	"""Tell Mailgun which queue entry a mail is, so its events come back with it."""
	if not _goes_through_mailgun(queue) or _has_header(queue, "X-Mailgun-Variables"):
		return
	line = "X-Mailgun-Variables: " + json.dumps({"email_queue": queue.name}) + "\r\n"
	queue.db_set("message", line + str(queue.message or ""), update_modified=False)


def add_feedback_id_header(queue, campaign):
	"""Add the Feedback-ID header Gmail's feedback loop needs.

	Gmail's loop only works when the mail is DKIM signed by the sender's own domain after this header is
	added, which Mailgun does when it sends.
	"""
	if not _goes_through_mailgun(queue) or _has_header(queue, "Feedback-ID"):
		return
	line = f"Feedback-ID: {feedback_id(campaign)}\r\n"
	queue.db_set("message", line + str(queue.message or ""), update_modified=False)


def feedback_id(campaign):
	"""Feedback-ID value for a campaign mail: campaign : mail type : (unused) : sender id.

	It identifies a campaign, never one mail, because Google groups spam reports by identifier.
	"""
	return ":".join(
		(
			_feedback_part(campaign.get("name")),
			_feedback_part(campaign.get("custom_subscription_topic")),
			"",
			sender_id(),
		)
	)


def _goes_through_mailgun(queue):
	return config.enabled() and config.sends_through_mailgun(queue.get("email_account"))


def _has_header(queue, name):
	"""Only the header block counts: the same text in the mail body is not a header."""
	headers = str(queue.message or "").split("\r\n\r\n", 1)[0].lower()
	return f"{name.lower()}:" in headers


def _feedback_part(value):
	"""One Feedback-ID identifier: letters, digits, dash and underscore only. A colon would split it."""
	return re.sub(r"[^A-Za-z0-9_-]+", "-", str(value or "")).strip("-")[:40]
