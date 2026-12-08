# Copyright (c) 2025, Finbyz Tech Pvt Ltd and Contributors
# See license.txt

import frappe
from frappe.tests import UnitTestCase
from finbyzreach.ai_email_outreach.doctype.outbound_email.outbound_email import contact_country, get_schedule_objective



class TestoutboundEmail(UnitTestCase):
	def test_schedule_objective_forwards_branch_condition(self):
		schedule = frappe._dict(
			description="Send a case study",
			send_after=2,
			custom_branch_condition="Opened Not Clicked",
		)

		self.assertEqual(
			get_schedule_objective(schedule, 2),
			"Email 2. Send a case study (Send After: 2 days, Branch Condition: Opened Not Clicked)\n",
		)

	def test_schedule_objective_works_without_custom_branch_field(self):
		schedule = frappe._dict(description="Introduce the company", send_after=0)

		self.assertEqual(
			get_schedule_objective(schedule, 1),
			"Email 1. Introduce the company (Send After: 0 days)\n",
		)

	def test_contact_country_reads_the_contact_custom_field(self):
		if not frappe.get_meta("Contact").has_field("custom_country"):
			self.skipTest("Contact.custom_country is not installed")
		self.assertEqual(contact_country(frappe._dict(custom_country="Switzerland")), "Switzerland")
		self.assertEqual(contact_country(frappe._dict(custom_country=None)), "")

	def test_contact_country_is_empty_without_the_custom_field(self):
		from unittest.mock import patch

		meta = frappe._dict(has_field=lambda fieldname: False)
		with patch.object(frappe, "get_meta", return_value=meta):
			self.assertEqual(contact_country(frappe._dict(custom_country="Switzerland")), "")
