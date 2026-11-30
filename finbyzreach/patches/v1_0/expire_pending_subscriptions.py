"""Mark double opt-ins whose confirmation link already ran out as Expired (also done daily)."""
import frappe


def execute():
	frappe.reload_doc("finbyzreach", "doctype", "email_subscription_preference")
	frappe.reload_doc("finbyzreach", "doctype", "email_subscription_event")
	from finbyzreach.subscription_preferences import expire_pending_confirmations

	expire_pending_confirmations()
