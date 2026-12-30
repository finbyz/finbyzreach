from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from finbyzai.hub import flow_bridge, flow_tasks
from finbyzai.hub.functions import FunctionError
from finbyzreach.flow_jobs.lead_follow_up import TASK, agents
from finbyzreach.tasks.every_4PM import smart_followup
from finbyzreach.utils import research

GOOD = '{"subject": "Next step on your ERP", "body": "<p>Hi Asha,</p><p>Shall we fix a short call?</p>"}'


def party(**values):
	lead = {
		"party_type": "Lead",
		"name": "LEAD-TEST-1",
		"lead_name": "Asha Rao",
		"email_id": "test-inquiry@example.com",
		"company_name": "Acme Pumps",
		"status": "Open",
		"person_research": "Heads purchase at Acme Pumps.",
		"customer_details": "Makes industrial pumps in Pune.",
		"contact_name": "Asha Rao-Acme",
		"country": "India",
	}
	lead.update(values)
	return lead


class TestLeadFollowUp(IntegrationTestCase):
	def draft(self, *outputs, lead=None, activity="- Email: Demo of stock module on 2026-12-01", signature=None):
		"""draft_email with the flow server mocked; returns (draft, run mock)."""
		runs = [
			text if isinstance(text, Exception) else frappe._dict(name=f"r{i}", session="s1", output=text)
			for i, text in enumerate(outputs)
		]
		setting = frappe._dict(email_account="Sales", company_profile="We are Example Ltd and sell pumps.")
		with (
			patch.object(frappe, "get_single", return_value=setting),
			patch.object(frappe, "get_value", return_value=signature),
			patch.object(flow_tasks, "run_as_user", return_value="flow@example.com"),
			patch.object(flow_bridge, "new_job_session", return_value="s1"),
			patch.object(flow_bridge, "run_and_wait", side_effect=runs) as run,
		):
			return smart_followup.draft_email(lead or party(), activity), run

	def test_agent_is_declared_for_finbyzreach_with_fixed_instructions(self):
		agent = agents()[0]
		self.assertEqual(
			(agent.app, agent.name, agent.model),
			("finbyzreach", "finbyzreach/lead_follow_up", "anthropic/claude-sonnet-5-5"),
		)
		fixed = agent.instructions.split("Reply with one JSON object")[0]
		self.assertNotIn("{", fixed)  # nothing per run
		self.assertNotIn("</ul>", fixed)  # stray tags of the old prompt
		self.assertNotIn("Finbyz", agent.instructions)  # every client writes in its own name
		self.assertEqual(list(agent.tools or []), [])  # it can only write text

	def test_inputs_reach_the_message_and_the_party_is_the_reference(self):
		draft, run = self.draft(GOOD, signature="<p>Finbyz Tech</p>")
		message = run.call_args.args[1]
		for text in (
			"The company you write for:\nWe are Example Ltd and sell pumps.",
			"Today's date: " + frappe.utils.formatdate(frappe.utils.today(), "d MMMM yyyy"),
			"Lead: Asha Rao",
			"Company: Acme Pumps",
			"Country: India",
			"Opportunity status: Open",
			"Company research:\nMakes industrial pumps in Pune.",
			"Person research:\nHeads purchase at Acme Pumps.",
			"Recent activity:\n- Email: Demo of stock module on 2026-12-01",
		):
			self.assertIn(text, message)
		self.assertEqual(run.call_args.args[0], "finbyzreach/lead_follow_up")
		self.assertEqual(run.call_args.kwargs["reference_doctype"], "Lead")
		self.assertEqual(run.call_args.kwargs["reference_name"], "LEAD-TEST-1")
		self.assertEqual(run.call_count, 1)
		# saved as before: subject, and body with the signature after it
		self.assertEqual(draft["subject"], "Next step on your ERP")
		self.assertEqual(
			draft["body"], "<p>Hi Asha,</p><p>Shall we fix a short call?</p> <br><br> <p>Finbyz Tech</p>"
		)

	def test_missing_research_and_activity_leave_no_empty_headings(self):
		lead = party(person_research=None, customer_details="", country=None)
		draft, run = self.draft(GOOD, lead=lead, activity="")
		message = run.call_args.args[1]
		self.assertNotIn("Person research", message)
		self.assertNotIn("Company research", message)
		self.assertNotIn("None", message)
		self.assertIn("Recent activity:\nNo recent activities.", message)
		self.assertEqual(draft["body"], "<p>Hi Asha,</p><p>Shall we fix a short call?</p> <br><br> ")

	def test_invalid_answer_is_repaired_once_then_raises(self):
		draft, run = self.draft("Sorry, no JSON", GOOD)
		self.assertEqual(draft["subject"], "Next step on your ERP")
		self.assertEqual(run.call_count, 2)
		with self.assertRaises(FunctionError):
			self.draft("no", '{"subject": "only a subject"}')

	def test_failed_run_raises_so_no_email_goes_out(self):
		with self.assertRaises(frappe.ValidationError):
			self.draft(frappe.ValidationError("Flow run failed"))


class TestFollowupRows(IntegrationTestCase):
	def sql_texts(self):
		"""The rows and the two queries (Lead, then Customer) that fetched them."""
		real, seen = frappe.db.sql, []

		def sql(query, *args, **kwargs):
			seen.append(query)
			return real(query, *args, **kwargs)

		with patch.object(frappe.db, "sql", side_effect=sql):
			rows = smart_followup.get_opportunity_followups(5)
		return rows, [text for text in seen if "tabOpportunity" in text]

	def test_lead_rows_read_research_from_where_it_is_saved(self):
		rows, (lead_sql, _customer_sql) = self.sql_texts()
		self.assertIn("l.customer_details AS customer_details", lead_sql)
		self.assertNotIn("company_research", lead_sql)
		# the same field research_company writes, so a second pass finds it
		self.assertTrue(frappe.get_meta("Lead").has_field("customer_details"))
		for row in rows:
			if row.party_type == "Lead":
				self.assertEqual(
					row.customer_details, frappe.db.get_value("Lead", row.party_name, "customer_details")
				)

	def test_rows_load_without_the_person_research_column(self):
		with patch.object(frappe.db, "has_column", return_value=False):
			rows, texts = self.sql_texts()
		self.assertEqual(len(texts), 2)
		for text in texts:
			self.assertNotIn("ct.person_research", text)
			self.assertIn("NULL AS person_research", text)
		self.assertTrue(all(row.person_research is None for row in rows))

	def test_person_research_is_optional(self):
		saved = research.research_person
		self.addCleanup(setattr, research, "research_person", saved)

		research.research_person = lambda contact: frappe._dict(research_summary="Buyer at Acme.")
		self.assertEqual(smart_followup._person_research("C-1"), "Buyer at Acme.")

		def broken(contact):
			raise frappe.ValidationError("Please set Person Research Agent")

		research.research_person = broken
		with patch.object(frappe, "log_error") as log_error:
			self.assertEqual(smart_followup._person_research("C-1"), "")
		log_error.assert_called_once()

		del research.research_person  # the function is deleted from the app
		self.assertEqual(smart_followup._person_research("C-1"), "")
