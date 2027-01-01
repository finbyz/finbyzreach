import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from finbyzai.hub import flow_bridge, flow_tasks
from finbyzai.hub.functions import FunctionError, template_variables
from finbyzreach.flow_jobs.company_research import FIELDS, TASK
from finbyzreach.utils import research, web_research

ANSWER = {
	"company_overview": "What they do: pumps.",
	"industry_type": None,
	"lead_type": "Client",
	"country": "India",
	"state": None,
	"city": "Pune",
	"website": None,
	"designation": None,
	"no_of_employees": "51-200",
	"language": "en",
	"sources": ["https://acme.example/about", "https://invented.example/"],
}
SETTINGS = frappe._dict(research_on_web=1, research_model="Test Model", company_profile="We sell ERP systems.")


def reply(**changes):
	return frappe._dict(name="RUN-1", session="SES-1", output=json.dumps({**ANSWER, **changes}))


class TestCompanyResearchFlowJob(IntegrationTestCase):
	def research(self, replies, lead=None, party="LEAD-TEST"):
		"""research_company on an unsaved Lead, with the Flow server mocked."""
		doc = frappe.new_doc("Lead")
		doc.update({"first_name": "Test", "company_name": "Acme Pumps", "website": "acme.example", **(lead or {})})
		with (
			patch.object(research.frappe, "get_doc", return_value=doc),
			patch.object(doc, "save") as save,
			patch.object(research, "website_text", return_value="We make pumps in Pune"),
			patch.object(research, "_one_step_agent", return_value=None),
			patch.object(web_research, "web_research_problem", return_value=None),
			patch.object(web_research.frappe, "get_cached_doc", return_value=SETTINGS),
			patch.object(flow_bridge, "tool_text", return_value="1. Acme\nhttps://www.acme.example/about/\nPumps"),
			patch.object(flow_tasks, "run_as_user", return_value="flow@example.com"),
			patch.object(flow_bridge, "new_job_session", return_value="SES-1"),
			patch.object(flow_bridge, "run_and_wait", side_effect=replies) as run,
		):
			try:
				result = research.research_company("Lead", party)
			except Exception as exc:
				result = exc
		return doc, result, run, save

	def test_agent_holds_fixed_text_and_schema_only(self):
		agent = TASK.agent()
		self.assertEqual(agent.name, "finbyzreach/company_research")
		self.assertEqual(agent.model, "anthropic/claude-sonnet-5-5")
		self.assertNotIn("{{", agent.instructions)
		self.assertNotIn("Kersten", agent.instructions + TASK.template)
		self.assertNotIn("FinByz", agent.instructions + TASK.template)  # who we are comes from AI Settings
		self.assertEqual([tool.name for tool in agent.tools], ["web_search", "web_fetch"])
		for field in FIELDS:
			self.assertIn(f'"{field}"', agent.instructions)

	def test_every_input_reaches_the_message(self):
		industry = frappe.get_all("Industry Type", pluck="name", limit=1)[0]
		lead = {"city": "Pune", "state": "Maharashtra", "country": "India", "territory": "India"}
		_doc, _result, run, _save = self.research([reply()], lead)
		agent, message = run.call_args.args
		self.assertEqual(agent, "finbyzreach/company_research")
		for text in ("Test", "Acme Pumps", "acme.example", "Pune, Maharashtra, India (territory: India)",
			"We make pumps in Pune", "We sell ERP systems.", industry, "Client, Channel Partner, Consultant"):
			self.assertIn(text, message)
		self.assertNotIn("{{", message)
		# the cost row points at the record
		self.assertEqual(run.call_args.kwargs["reference_doctype"], "Lead")
		self.assertEqual(run.call_args.kwargs["reference_name"], "LEAD-TEST")
		self.assertEqual(run.call_args.kwargs["run_as"], "flow@example.com")

	def test_template_uses_exactly_what_the_caller_passes(self):
		passed = {"full_name", "company", "website", "country", "city", "state", "territory",
			"available_lead_types", "available_industry_types", "website_text", "company_profile",
			"company_knowledge"}
		self.assertEqual(set(template_variables(TASK.template)), passed)

	def test_result_is_saved_as_before(self):
		doc, result, run, save = self.research([reply()], {"customer_details": "Met at the expo.", "city": "Mumbai", "country": None, "no_of_employees": None})
		self.assertEqual(run.call_count, 1)
		save.assert_called_once()
		self.assertEqual(result.company_overview, "What they do: pumps.")
		self.assertTrue(doc.customer_details.startswith("Met at the expo."))
		self.assertIn(research.RESEARCH_HEADING, doc.customer_details)
		self.assertIn("What they do: pumps.", doc.customer_details)
		# only the address the agent really saw
		self.assertTrue(doc.customer_details.endswith("Sources:\n- https://acme.example/about"))
		self.assertEqual(doc.city, "Mumbai")  # a filled field is kept
		self.assertEqual(doc.country, "India")
		self.assertEqual(doc.no_of_employees, "51-200")
		self.assertEqual(doc.type, "Client")

	def test_country_that_is_not_in_the_list_is_left_out_and_the_research_is_saved(self):
		doc, _result, _run, save = self.research([reply(country="USA")], {"country": None})
		self.assertFalse(doc.country)
		self.assertIn("What they do: pumps.", doc.customer_details)
		save.assert_called_once()

	def test_lead_type_outside_the_options_is_not_saved(self):
		doc, _result, _run, save = self.research([reply(lead_type="Reseller")])
		self.assertFalse(doc.type)
		save.assert_called_once()

	def test_invalid_reply_is_repaired_once(self):
		bad = frappe._dict(name="RUN-1", session="SES-1", output="Here you go")
		doc, result, run, save = self.research([bad, reply()])
		self.assertEqual(run.call_count, 2)
		self.assertEqual(run.call_args.kwargs["session"], "SES-1")
		self.assertEqual(result.city, "Pune")
		save.assert_called_once()

	def test_reply_that_stays_invalid_saves_nothing(self):
		bad = frappe._dict(name="RUN-1", session="SES-1", output=json.dumps({"company_overview": "x"}))
		doc, result, run, save = self.research([bad, bad])
		self.assertIsInstance(result, FunctionError)
		self.assertEqual(run.call_count, 2)
		save.assert_not_called()
		self.assertFalse(doc.customer_details)

	def test_failed_run_saves_nothing(self):
		_doc, result, _run, save = self.research([frappe.ValidationError("Flow run RUN-1 failed: no credit")])
		self.assertIsInstance(result, frappe.ValidationError)
		save.assert_not_called()


class TestResearchButton(IntegrationTestCase):
	def test_no_permission_queues_nothing(self):
		with (
			patch.object(research.frappe, "get_doc", return_value=frappe.new_doc("Lead")),
			patch.object(research, "check_doc_permission", side_effect=frappe.PermissionError),
			patch.object(research.frappe, "enqueue") as enqueue,
		):
			self.assertRaises(frappe.PermissionError, research.enqueue_research, "Lead", "LEAD-TEST")
		enqueue.assert_not_called()

	def test_other_doctypes_are_refused(self):
		with patch.object(research.frappe, "enqueue") as enqueue:
			self.assertRaises(frappe.ValidationError, research.enqueue_research, "Supplier", "X")
		enqueue.assert_not_called()

	def test_allowed_user_gets_one_job_per_record(self):
		with (
			patch.object(research.frappe, "get_doc", return_value=frappe.new_doc("Lead")),
			patch.object(research, "check_doc_permission") as check,
			patch.object(research.frappe, "enqueue", side_effect=[object(), None]) as enqueue,
		):
			self.assertEqual(research.enqueue_research("Lead", "LEAD-TEST"), {"queued": True})
			self.assertEqual(research.enqueue_research("Lead", "LEAD-TEST"), {"queued": False})
		self.assertEqual([call.args[1] for call in check.call_args_list[:2]], ["read", "write"])
		options = enqueue.call_args.kwargs
		self.assertEqual(enqueue.call_args.args[0], "finbyzreach.utils.research.run_research_job")
		self.assertEqual(options["job_id"], "company_research::Lead::LEAD-TEST")
		self.assertTrue(options["deduplicate"])
		self.assertEqual((options["party_type"], options["party_name"]), ("Lead", "LEAD-TEST"))

	def test_job_checks_permissions_again_and_tells_the_user(self):
		with (
			patch.object(research, "research_company") as run,
			patch.object(research.frappe, "publish_realtime") as publish,
		):
			research.run_research_job("Lead", "LEAD-TEST")
		run.assert_called_once_with("Lead", "LEAD-TEST", enforce_permissions=True)
		event, message = publish.call_args.args
		self.assertEqual(event, "company_research_done")
		self.assertEqual(message, {"doctype": "Lead", "name": "LEAD-TEST"})
		self.assertEqual(publish.call_args.kwargs, {"user": frappe.session.user, "after_commit": True})

	def test_failed_job_is_logged_and_tells_the_user(self):
		with (
			patch.object(research, "research_company", side_effect=frappe.ValidationError("<b>Flow run</b> failed")),
			patch.object(research.frappe, "publish_realtime") as publish,
			patch.object(research.frappe, "log_error") as log_error,
		):
			research.run_research_job("Lead", "LEAD-TEST")
		log_error.assert_called_once()
		message = publish.call_args.args[1]
		self.assertEqual(message["error"], "Flow run failed")
		self.assertNotIn("after_commit", publish.call_args.kwargs)
