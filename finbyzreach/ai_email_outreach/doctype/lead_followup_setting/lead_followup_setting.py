# Copyright (c) 2025, Finbyz Tech Pvt Ltd and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from finbyzreach.consent import TRANSACTIONAL


class LeadFollowupSetting(Document):
	def validate(self):
		if self.get("inactive_email_type") == TRANSACTIONAL:
			frappe.throw(
				_(
					"Inactive customer follow-up is a win-back/marketing email, not a transactional one. "
					"Choose a different email type so it carries an unsubscribe link and is checked for consent."
				)
			)
