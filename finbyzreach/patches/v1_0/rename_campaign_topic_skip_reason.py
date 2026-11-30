"""EM-20: stored skip reasons say "mailing type", like new ones."""
import frappe

from finbyzreach.email_marketing import LEGACY_TOPIC_REASONS, TOPIC_UNSUBSCRIBED_REASON


def execute():
	if not frappe.db.has_column("Email Campaign", "custom_excluded_reason"):
		return
	recipient = frappe.qb.DocType("Email Campaign")
	(
		frappe.qb.update(recipient)
		.set(recipient.custom_excluded_reason, TOPIC_UNSUBSCRIBED_REASON)
		.where(recipient.custom_excluded_reason.isin(list(LEGACY_TOPIC_REASONS)))
	).run()
