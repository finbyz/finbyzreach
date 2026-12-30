import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach.patches.v1_0 import merge_into_ai_settings as merge


class TestMergeIntoAISettings(IntegrationTestCase):
	"""The values of a site that still has the old records. Rolled back after each test."""

	def store(self, doctype, **values):
		frappe.db.delete("Singles", {"doctype": doctype})
		for field, value in values.items():
			frappe.db.sql("insert into `tabSingles` (doctype, field, value) values (%s, %s, %s)", (doctype, field, value))

	def migrate(self, main, followup, company="Example Ltd"):
		self.store(merge.NEW, **main)
		self.store(merge.FOLLOWUP, **followup)
		frappe.db.set_default("company", company)
		merge.execute()
		return merge._stored(merge.NEW)

	def test_followup_options_are_carried_over_and_the_main_page_wins(self):
		values = self.migrate(
			{"person_research_agent": "Main", "enable_check": "1", "email_agent": "Unused"},
			{"is_enable": "1", "days_since_last_activity": "4", "email_account": "Sales", "person_research_agent": "Other", "email_agent": "Unused"},
		)
		self.assertEqual(values["enable_opportunity_followup"], "1")
		self.assertEqual((values["days_since_last_activity"], values["email_account"]), ("4", "Sales"))
		self.assertEqual(values["person_research_agent"], "Main")
		self.assertEqual((values["research_on_web"], values["days_since_last_order"]), ("1", "60"))
		self.assertFalse({"email_agent", "enable_check", "is_enable"} & set(values))
		self.assertFalse(merge._stored(merge.FOLLOWUP))

	def test_only_the_finbyz_site_gets_the_finbyz_profile(self):
		on = {"is_enable": "1"}
		self.assertNotIn("company_profile", self.migrate({"name": merge.NEW}, on))
		self.assertIn("ERPNext", self.migrate({"name": merge.NEW}, on, company="FinByz Tech Pvt. Ltd.")["company_profile"])

	def test_running_it_again_changes_nothing(self):
		first = self.migrate({"person_research_agent": "Main"}, {"is_enable": "0"})
		merge.execute()
		self.assertEqual(merge._stored(merge.NEW), first)
