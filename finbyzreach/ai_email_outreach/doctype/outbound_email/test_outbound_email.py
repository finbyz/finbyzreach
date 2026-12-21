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


class TestPartyLanguage(UnitTestCase):
	def run_with(self, stored, default="en", has_field=True):
		from unittest.mock import MagicMock, patch

		from finbyzreach.ai_email_outreach.doctype.outbound_email.outbound_email import party_language

		db = MagicMock()
		db.get_value.return_value = stored
		db.get_default.return_value = default
		meta = frappe._dict(has_field=lambda fieldname: has_field)
		with patch.object(frappe, "db", db), patch.object(frappe, "get_meta", return_value=meta):
			return party_language("Lead", "L1")

	def test_a_chosen_language_is_passed_on(self):
		self.assertEqual(self.run_with("de"), "de")

	def test_the_site_default_says_nothing_and_is_not_passed(self):
		self.assertEqual(self.run_with("en"), "")
		self.assertEqual(self.run_with("de", default="de"), "")

	def test_no_language_or_no_field_gives_nothing(self):
		self.assertEqual(self.run_with(None), "")
		self.assertEqual(self.run_with("de", has_field=False), "")


class TestDraftEmailsLanguage(UnitTestCase):
	def test_the_lead_language_reaches_the_agent(self):
		from unittest.mock import MagicMock, patch

		from finbyzreach.ai_email_outreach.doctype.outbound_email import outbound_email as module

		class Captured(Exception):
			pass

		contact = frappe._dict(
			first_name="Anna",
			last_name="Muster",
			company_name="Landis Bau",
			person_details="Roofer.",
			links=[frappe._dict(link_doctype="Lead", link_name="L1")],
		)
		campaign = frappe._dict(
			email_accounts=["a"],
			campaign_schedules=[frappe._dict(description="Intro", send_after=0)],
			ai_agent="Outreach Agent",
		)
		agent = MagicMock()
		agent.agent_service.invoke.side_effect = Captured

		def get_doc(doctype, name=None):
			return {"Contact": contact, "AI Email Campaign": campaign, "AI Agent": agent}[doctype]

		def get_value(doctype, name, field):
			return {"customer_details": "Builds roofs.", "website": "https://landis.ch", "country": "Switzerland"}[field]

		doc = MagicMock(contact="C1", ai_email_campaign="Camp")
		with (
			patch.object(frappe, "get_doc", side_effect=get_doc),
			patch.object(frappe, "get_value", side_effect=get_value),
			patch.object(module, "party_language", return_value="de") as language,
			patch.object(module, "contact_country", return_value=""),
		):
			with self.assertRaises(Captured):
				module.OutboundEmail._draft_emails(doc)
		language.assert_called_once_with("Lead", "L1")
		self.assertEqual(agent.agent_service.invoke.call_args.kwargs["language"], "de")
