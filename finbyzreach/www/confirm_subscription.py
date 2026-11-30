import frappe

from finbyzreach.preference_center import apply_design
from finbyzreach.subscription_preferences import clean_language, default_language


def get_context(context):
	context.no_cache = True
	context.language = clean_language(frappe.form_dict.get("lang"), default_language())
	preview = bool(frappe.form_dict.get("pc_preview"))
	apply_design(context, "confirm", context.language, preview=preview)
	context.preference = frappe.form_dict.get("preference")
	context.token = frappe.form_dict.get("token")
	context.valid_link = preview or bool(context.preference and context.token)
	return context
