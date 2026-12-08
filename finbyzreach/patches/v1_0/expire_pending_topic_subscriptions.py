"""Close Pending rows of Topic options.

Topics are preferences only and never need a confirmation, so a Pending row of a Topic
can never be confirmed in a meaningful way. Mark them Expired (never Subscribed, because
nobody confirmed) and drop the unused link.
"""
import frappe

PREFERENCE = "Email Subscription Preference"


def execute():
	if not frappe.db.table_exists(PREFERENCE):
		return
	topics = frappe.get_all("Subscription Topic", filters={"category": "Topic"}, pluck="name", limit_page_length=0)
	if not topics:
		return
	frappe.db.set_value(
		PREFERENCE,
		{"status": "Pending", "subscription_topic": ["in", topics]},
		{"status": "Expired", "confirmation_hash": None},
		update_modified=False,
	)
