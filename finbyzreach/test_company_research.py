from unittest.mock import patch

import frappe
import httpx
from frappe.tests import IntegrationTestCase

from finbyzreach.utils import research
from finbyzreach.utils.website_text import MAX_CHARS, website_text

PUBLIC = "finbyzai.hub.mcp_client.resolve_public_ip"


def site(handler):
	return httpx.MockTransport(handler)


def page(text):
	return httpx.Response(200, headers={"content-type": "text/html"}, text=f"<html><title>Acme</title><body>{text}</body></html>")


class TestWebsiteText(IntegrationTestCase):
	def test_reads_the_page_without_a_scheme(self):
		with patch(PUBLIC, return_value="93.184.216.34"):
			text = website_text("acme.example", transport=site(lambda r: page("We make pumps")))
		self.assertIn("We make pumps", text)

	def test_falls_back_to_http(self):
		def answer(request):
			if request.url.scheme == "https":
				raise httpx.ConnectError("no https")
			return page("Old site")

		with patch(PUBLIC, return_value="93.184.216.34"):
			self.assertIn("Old site", website_text("acme.example", transport=site(answer)))

	def test_long_page_is_cut(self):
		with patch(PUBLIC, return_value="93.184.216.34"):
			self.assertEqual(len(website_text("acme.example", transport=site(lambda r: page("a " * 20000)))), MAX_CHARS)

	def test_internal_addresses_are_refused_quietly(self):
		called = []
		frappe.local.message_log = []
		for url in ("http://127.0.0.1:8000", "http://169.254.169.254/latest", "localhost.localdomain", "http://10.0.0.1"):
			self.assertEqual(website_text(url, transport=site(lambda r: called.append(r) or page("secret"))), "")
		self.assertEqual(called, [])
		self.assertEqual(frappe.local.message_log, [])

	def test_redirect_to_internal_address_is_refused(self):
		def answer(request):
			if request.url.host == "127.0.0.1":
				return page("secret")
			return httpx.Response(302, headers={"location": "http://127.0.0.1/"})

		def resolve(host, port, **kwargs):
			if host == "127.0.0.1":
				frappe.throw("internal")
			return "93.184.216.34"

		with patch(PUBLIC, side_effect=resolve):
			self.assertEqual(website_text("https://acme.example", transport=site(answer)), "")

	def test_bad_values_and_failures_give_no_text(self):
		with patch(PUBLIC, return_value="93.184.216.34"):
			for value in (None, "", "N/A", "info@acme.example", "file:///etc/passwd", "acme corp"):
				self.assertEqual(website_text(value, transport=site(lambda r: page("x"))), "")
			self.assertEqual(website_text("acme.example", transport=site(lambda r: httpx.Response(500))), "")
			pdf = httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF")
			self.assertEqual(website_text("https://acme.example", transport=site(lambda r: pdf)), "")


class TestResearchCompany(IntegrationTestCase):
	def run_research(self, **answer):
		doc = frappe.new_doc("Lead")
		doc.update({"first_name": "Test", "company_name": "Acme", "website": "acme.example", "industry": "Manufacturing"})
		result = frappe._dict(
			**{"company_overview": "Makes pumps.", "industry_type": None, "country": None, "state": None, "city": None,
			"website": None, "designation": None, "no_of_employees": None, "lead_type": None, **answer}
		)
		with (
			patch.object(research.frappe, "get_doc", return_value=doc),
			patch.object(doc, "save"),
			patch.object(research, "_get_agent_name", return_value="Company Research"),
			patch.object(research, "website_text", return_value="We make pumps"),
			patch.object(research, "AgentService") as service,
		):
			service.return_value.invoke.return_value = result
			research.research_company("Lead", "LEAD-TEST")
		return doc, service.return_value.invoke.call_args.kwargs

	def test_prompt_gets_the_website_text(self):
		_doc, inputs = self.run_research()
		self.assertEqual(inputs["company"], "Acme")
		self.assertEqual(inputs["website_text"], "We make pumps")

	def test_typed_notes_stay_and_old_research_is_replaced(self):
		first = research.with_research("Met at the expo.", "Makes pumps.")
		self.assertTrue(first.startswith("Met at the expo."))
		second = research.with_research(first, "Makes valves.")
		self.assertTrue(second.startswith("Met at the expo."))
		self.assertIn("Makes valves.", second)
		self.assertNotIn("Makes pumps.", second)
		self.assertEqual(research.with_research(first, None), first)
		self.assertEqual(second.count(research.RESEARCH_HEADING), 1)

	def test_unknown_industry_keeps_the_current_one(self):
		self.assertEqual(self.run_research()[0].industry, "Manufacturing")
		self.assertEqual(self.run_research(industry_type="No Such Industry")[0].industry, "Manufacturing")

	def test_known_industry_is_saved(self):
		name = frappe.get_all("Industry Type", filters={"name": ("!=", "Manufacturing")}, pluck="name", limit=1)[0]
		self.assertEqual(self.run_research(industry_type=name)[0].industry, name)
