import frappe

from finbyzreach.subscription_preferences import statuses, unsubscribe


def execute():
	# ``bench migrate`` syncs DocTypes before post_model_sync patches. A direct
	# console invocation skips that phase, so install the audit DocType first.
	if not frappe.db.exists("DocType", "Email Subscription Event"):
		frappe.reload_doc("finbyzreach", "doctype", "email_subscription_event")
	for topic in frappe.get_all("Subscription Topic", fields=["name", "category"], limit_page_length=0):
		if not topic.category:
			frappe.db.set_value("Subscription Topic", topic.name, "category", "Mailing Type")
	for row in frappe.get_all(
		"Unsubscribe Topic Multi Select",
		filters={"parenttype": "Lead", "parentfield": "custom_unsubscribe_topics"},
		fields=["parent", "subscription_topic"],
		limit_page_length=0,
	):
		email = frappe.db.get_value("Lead", row.parent, "email_id")
		if (
			email
			and frappe.utils.validate_email_address(email, throw=False)
			and frappe.db.exists("Subscription Topic", row.subscription_topic)
			and statuses(email).get(row.subscription_topic) != "Unsubscribed"
		):
			unsubscribe(email, row.subscription_topic, "Legacy Lead opt-out migration")
