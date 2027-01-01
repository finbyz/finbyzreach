from unittest.mock import Mock, patch

import frappe
from frappe.tests import IntegrationTestCase

from finbyzai.hub import flow_bridge, flow_tasks
from finbyzreach.flow_jobs.person_research import TASK as PERSON
from finbyzreach.utils import web_research

ON = frappe._dict(research_on_web=1, research_model="M", company_profile="We sell pumps.")
MODEL = {"enabled": True, "api_key": "x", "base_url": None, "provider": "openrouter"}


class TestWebResearch(IntegrationTestCase):
	def problem(self, settings=ON, model=MODEL, agent=frappe._dict(enabled=1, model="M"), run_as=None):
		with (
			patch.object(flow_tasks, "run_as_user", side_effect=run_as),
			patch.object(flow_bridge, "get_model", return_value=model),
			patch.object(web_research.frappe.db, "get_value", return_value=agent),
			patch.object(web_research.frappe.db, "exists", return_value=True),
		):
			return web_research.web_research_problem(settings)

	def test_the_status_names_what_is_missing(self):
		self.assertIsNone(self.problem())
		self.assertIn("off", self.problem(settings=frappe._dict(research_on_web=0)))
		self.assertIn("API key", self.problem(model={**MODEL, "api_key": None}))
		self.assertIn("disabled", self.problem(model={**MODEL, "enabled": False}))
		self.assertIn("migrate", self.problem(agent=None))
		self.assertIn("run_as", self.problem(run_as=frappe.ValidationError("Set finbyzai_flow_run_as")))

	def run_person(self, problem=None, error=None, fallback=None):
		task = Mock(run=Mock(side_effect=error, return_value=frappe._dict(sources=[], flow_session="S")))
		with (
			patch.object(web_research, "PERSON", task),
			patch.object(web_research, "web_research_problem", return_value=problem),
			patch.object(web_research.frappe, "get_cached_doc", return_value=ON),
			patch.object(web_research.frappe, "log_error") as log,
			patch.object(flow_bridge, "tool_text", return_value=""),
		):
			return web_research.research_person_on_web({}, fallback=fallback, reference_name="C-1"), task, log

	def test_the_profile_and_the_model_come_from_the_settings(self):
		_result, task, _log = self.run_person()
		self.assertEqual(task.run.call_args.args[0]["company_profile"], "We sell pumps.")
		self.assertEqual(task.run.call_args.kwargs, {"model": "M", "reference_name": "C-1"})

	def test_the_one_step_agent_answers_when_the_web_agent_cannot(self):
		result, task, log = self.run_person(problem="off", fallback=lambda: "one step")
		self.assertEqual(result, "one step")
		task.run.assert_not_called()
		log.assert_not_called()
		result, _task, log = self.run_person(error=RuntimeError("no credit"), fallback=lambda: "one step")
		self.assertEqual(result, "one step")
		log.assert_called_once()

	def test_without_another_agent_the_reason_is_raised(self):
		with self.assertRaises(frappe.ValidationError):
			self.run_person(problem="No key")
		with self.assertRaises(RuntimeError):
			self.run_person(error=RuntimeError("no credit"))

	def knowledge(self, kbs=("Products", "Sales"), **search):
		settings = frappe._dict(knowledge_bases=[frappe._dict(knowledge_base=kb) for kb in kbs])
		info = {"company": "Muster AG", "website_text": "Roofs"}
		with (
			patch.object(flow_bridge, "knowledge_search", **search) as called,
			patch.object(web_research.frappe, "log_error") as log,
		):
			return web_research.company_knowledge(info, settings), called, log

	def test_the_chosen_knowledge_bases_are_searched_for_the_lead(self):
		text, called, _log = self.knowledge(return_value=[{"text": "In-roof\n  modules"}])
		self.assertEqual(text, "- In-roof modules")
		called.assert_called_once_with(
			["Products", "Sales"], "Muster AG Roofs", limit=web_research.KNOWLEDGE_PASSAGES
		)

	def test_research_goes_on_without_a_knowledge_base(self):
		text, called, _log = self.knowledge(kbs=())
		self.assertEqual(text, "")
		called.assert_not_called()
		text, _called, log = self.knowledge(side_effect=RuntimeError("down"))
		self.assertEqual(text, "")
		log.assert_called_once()

	def test_the_company_message_shows_the_knowledge(self):
		from finbyzai.hub.functions import render

		from finbyzreach.flow_jobs.company_research import TEMPLATE

		self.assertIn("No profile is given", render(TEMPLATE, {}))
		message = render(TEMPLATE, {"company_knowledge": "- In-roof modules"})
		self.assertIn("- In-roof modules", message)
		self.assertNotIn("No profile is given", message)

	def test_an_invented_address_is_dropped(self):
		seen = "1. Anna Muster\nhttps://ch.linkedin.com/in/anna-muster\n[Team](https://firm.example/team)"
		answer = frappe._dict(
			flow_session="S",
			linkedin_profile="https://ch.linkedin.com/in/anna-muster/",
			sources=["https://www.firm.example/team/", "https://firm.example/made-up"],
		)
		with patch.object(flow_bridge, "tool_text", return_value=seen):
			web_research.check_sources(answer)
			self.assertEqual(answer.sources, ["https://www.firm.example/team/"])
			self.assertEqual(answer.linkedin_profile, "https://ch.linkedin.com/in/anna-muster/")
			for bad in ("https://linkedin.com/in/someone-else", "https://firm.example/team"):
				answer.linkedin_profile = bad
				web_research.check_sources(answer)
				self.assertIsNone(answer.linkedin_profile)

	def test_the_person_agent_can_search_but_not_touch_records(self):
		self.assertEqual([tool.name for tool in PERSON.agent().tools], ["web_search", "web_fetch"])
