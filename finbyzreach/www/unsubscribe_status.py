"""Unsubscribe confirmation and result page, in the email's language and the preference center design.

Rendered by finbyzreach.subscription_preferences.confirm_unsubscribe_page / unsubscribed_page, which
pass the mode and language. Opened directly, it only says the link is invalid.
"""
import frappe

from finbyzreach.preference_center import apply_design
from finbyzreach.subscription_preferences import clean_language, default_language

no_cache = 1


def get_context(context):
	response = getattr(frappe.local, "response", None) or {}
	given = response.get("context") or {}
	context.no_cache = 1
	language = clean_language(given.get("language") or frappe.form_dict.get("lang"), default_language())
	context.language = language
	apply_design(context, "manage", language)
	mode = given.get("unsubscribe_mode")
	context.unsubscribe_mode = mode if mode in ("confirm", "done") else "invalid"
	topic = given.get("topic_label") or ""
	text = context.text
	context.result_text = text["unsub_done_topic"].replace("{topic}", topic) if topic else text["unsub_done"]
	return context
