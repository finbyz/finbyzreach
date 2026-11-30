import frappe

from finbyzreach.preference_center import apply_design
from finbyzreach.subscription_preferences import clean_language, default_language, topic_rows


def get_context(context):
	context.no_cache = True
	context.embedded = frappe.form_dict.get("embed") == "1"
	context.language = clean_language(frappe.form_dict.get("lang"), default_language())
	# Texts, styles, theme and sections come from the published design (draft in editor preview).
	apply_design(context, "subscribe", context.language, preview=bool(frappe.form_dict.get("pc_preview")))
	context.topics = topic_rows(None, context.language)
	return context
