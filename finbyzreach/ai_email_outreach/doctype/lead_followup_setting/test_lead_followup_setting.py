# Copyright (c) 2025, Finbyz Tech Pvt Ltd and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase


# The doctype links to Customer Group and Territory. Their ERPNext test records need a "_Test Customer", which is not on this site,
# so the whole class stopped in setUpClass. These tests build their documents in memory and need none of them.
IGNORE_TEST_RECORD_DEPENDENCIES = ["Customer Group", "Territory", "Customer"]


class TestLeadFollowupSetting(IntegrationTestCase):
	def test_transactional_inactive_email_type_is_rejected(self):
		"""M11: inactive customer follow-up is a win-back/marketing flow. Transactional
		bypasses consent_exclusion entirely, so it must never be a valid choice here.

		Calls validate() directly on an unsaved doc, rather than going through
		get_single()/save(), so this does not depend on unrelated ERPNext test fixtures.
		"""
		doc = frappe.new_doc("Lead Followup Setting")
		doc.inactive_email_type = "Transactional"
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

		doc.inactive_email_type = "Updates"
		doc.validate()  # a non-Transactional type must not raise
