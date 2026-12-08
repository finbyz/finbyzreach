import frappe


def execute():
	"""The event window default went from 1440 to 480 minutes (Mailgun retries for 8 hours).

	Only the old default is changed; any value a person chose stays.
	"""
	if frappe.db.sql(
		"select 1 from `tabSingles` where doctype='Mailgun Settings' and field='signature_max_age_minutes' and value='1440'"
	):
		frappe.db.set_single_value("Mailgun Settings", "signature_max_age_minutes", 480)
