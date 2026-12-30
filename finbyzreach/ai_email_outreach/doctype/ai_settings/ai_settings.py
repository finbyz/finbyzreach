# Copyright (c) 2026, Finbyz Tech Pvt Ltd and contributors
# For license information, please see license.txt

"""One page for everything the outreach AI needs: research, campaigns and follow-ups.

It replaces AI Settings and AI Settings (patches/v1_0/merge_into_ai_settings.py).
"""

import frappe
from frappe import _
from frappe.model.document import Document

from finbyzreach.consent import TRANSACTIONAL


class AISettings(Document):
	def onload(self):
		from finbyzreach.utils.web_research import web_research_problem

		self.set_onload("web_research_problem", web_research_problem(self))

	def validate(self):
		if self.get("inactive_email_type") == TRANSACTIONAL:
			frappe.throw(
				_(
					"Inactive customer follow-up is a win-back/marketing email, not a transactional one. "
					"Choose a different email type so it carries an unsubscribe link and is checked for consent."
				)
			)
