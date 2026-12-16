"""Topics are preferences only: they are Subscribed or Unsubscribed, never Pending or Expired.

Kaya, UAT retest 15.12.2026 (decision Q9). Older versions left Pending rows (and, after
expire_pending_topic_subscriptions, Expired rows) on Topics. A Pending topic is a wish to
receive the topic, so it becomes Subscribed. An Expired one never got confirmed and
becomes Unsubscribed. Each change is written to the consent history.
"""
import frappe
from frappe.utils import now_datetime

PREFERENCE = "Email Subscription Preference"
EVENT = "Email Subscription Event"
SOURCE = "Migration: topics are preferences only"
TARGET = {"Pending": "Subscribed", "Expired": "Unsubscribed"}


def execute():
	if not frappe.db.table_exists(PREFERENCE):
		return
	topics = frappe.get_all("Subscription Topic", filters={"category": "Topic"}, pluck="name", limit_page_length=0)
	if not topics:
		return
	rows = frappe.get_all(
		PREFERENCE,
		filters={"status": ["in", list(TARGET)], "subscription_topic": ["in", topics]},
		fields=["name", "email", "subscription_topic", "status", "consent_version", "consent_text"],
		limit_page_length=0,
	)
	now = now_datetime()
	for row in rows:
		status = TARGET[row.status]
		values = {"status": status, "consent_source": SOURCE, "confirmation_hash": None, "confirmation_expires_on": None}
		values["confirmed_on" if status == "Subscribed" else "unsubscribed_on"] = now
		frappe.db.set_value(PREFERENCE, row.name, values, update_modified=False)
		if frappe.db.table_exists(EVENT):
			frappe.get_doc({
				"doctype": EVENT, "email": row.email, "subscription_topic": row.subscription_topic,
				"status": status, "source": SOURCE, "event_time": now,
				"consent_version": row.consent_version, "consent_text": row.consent_text,
			}).insert(ignore_permissions=True)
