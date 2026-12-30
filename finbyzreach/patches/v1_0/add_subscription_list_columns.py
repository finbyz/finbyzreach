"""Add the subscription columns of the Lead and Contact lists and fill them (briefing CS-07)."""
import frappe

from finbyzreach.subscription_columns import ensure_fields, rebuild


def execute():
	if not frappe.db.table_exists("Email Subscription Preference"):
		return
	ensure_fields()
	rebuild()
