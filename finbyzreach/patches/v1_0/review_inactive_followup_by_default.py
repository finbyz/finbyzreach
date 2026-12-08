"""Win-back emails wait for a person's approval unless someone chose otherwise.

The Review Before Sending setting is new. A site that already uses the follow-up keeps
sending automatically only if its setting was saved with the box off, so set it on here
when no value was ever stored.
"""

import frappe

SETTING = "Lead Followup Setting"


def execute():
	stored = frappe.db.sql(
		"select value from `tabSingles` where doctype = %s and field = 'review_before_sending'",
		SETTING,
	)
	if stored:
		return
	frappe.db.set_single_value(SETTING, "review_before_sending", 1)
