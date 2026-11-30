"""Editor preview of the double opt-in confirmation email (Subscriptions & consent, fourth item).

Editors only: it shows the draft design with "{topic}" kept, so texts can be edited in place.
"""
import frappe

from finbyzreach.preference_center import doi_email, draft_config, require_preview
from finbyzreach.subscription_preferences import clean_language, default_language

no_cache = 1


def get_context(context):
	require_preview()
	context.no_cache = 1
	language = clean_language(frappe.form_dict.get("lang"), default_language())
	subject, html = doi_email(language, "", "#", config=draft_config(), preview=True)
	context.language = language
	context.subject = subject
	context.email_html = html
	return context
