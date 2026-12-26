"""Sales mails to a Lead stop once the Lead is a customer (Mukesh, 26 Dec 2026).

A Lead counts as a customer when a Customer names it as its Lead, or when a Sales Order was submitted
from a Quotation made to it. The Lead status is not enough: a later save can put it back to Opportunity.

Used by campaigns with a Lead audience and ERPNext Email Campaigns.
Mails to a Customer or Contact audience, such as a customer update sequence, are not touched.
"""

import frappe


def converted_leads(leads) -> set[str]:
	"""Those of `leads` that are customers now."""
	leads = [lead for lead in set(leads or []) if lead]
	found = set()
	for start in range(0, len(leads), 500):
		names = leads[start : start + 500]
		found.update(frappe.get_all("Customer", filters={"lead_name": ["in", names]}, pluck="lead_name"))
		quotations = {
			row.name: row.party_name
			for row in frappe.get_all(
				"Quotation",
				filters={"quotation_to": "Lead", "party_name": ["in", names], "docstatus": 1},
				fields=["name", "party_name"],
			)
		}
		if quotations:
			ordered = frappe.get_all(
				"Sales Order Item",
				filters={"prevdoc_docname": ["in", list(quotations)], "docstatus": 1},
				pluck="prevdoc_docname",
				distinct=True,
				order_by=None,
			)
			found.update(quotations[name] for name in ordered)
	return found


def on_customer_change(doc, method=None):
	"""Customer on_update (also runs on insert)."""
	if doc.get("lead_name") and doc.has_value_changed("lead_name"):
		stop_email_campaigns([doc.lead_name])


def on_sales_order_submit(doc, method=None):
	lead = frappe.db.get_value("Customer", doc.customer, "lead_name")
	quotations = {row.prevdoc_docname for row in doc.items if row.get("prevdoc_docname")}
	leads = {lead} if lead else set()
	if quotations:
		leads.update(
			frappe.get_all(
				"Quotation", filters={"name": ["in", list(quotations)], "quotation_to": "Lead"}, pluck="party_name"
			)
		)
	stop_email_campaigns(leads)


def stop_email_campaigns(leads):
	"""End the running ERPNext Email Campaigns of these Leads. "Unsubscribed" is the only status ERPNext
	does not set back by date; it says nothing about the person, whose own opt-out is not changed.
	Broadcast rows of Email Campaign Studio are delivery logs: those are checked at sending time."""
	leads = [lead for lead in set(leads or []) if lead]
	if not leads:
		return
	try:
		from finbyzreach.email_marketing import _is_email_broadcast

		rows = frappe.get_all(
			"Email Campaign",
			filters={
				"email_campaign_for": "Lead",
				"recipient": ["in", leads],
				"status": ["not in", ["Completed", "Unsubscribed"]],
			},
			fields=["name", "campaign_name"],
		)
		for row in rows:
			if not _is_email_broadcast(row.campaign_name):
				frappe.db.set_value("Email Campaign", row.name, "status", "Unsubscribed")
	except Exception:
		# a mail list must never block a Customer or an order
		frappe.log_error(title="Lead mailers: could not stop Email Campaigns")
