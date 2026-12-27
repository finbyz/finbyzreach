"""Checks for the security review of 27 Dec 2026. No mail is sent and nothing is written."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from finbyzreach.ai_email_outreach.doctype.inactive_customer_draft.inactive_customer_draft import InactiveCustomerDraft
from finbyzreach.email_template_builder import reference_fields
from finbyzreach.email_template_builder.tokens import compile_attribute
from finbyzreach.finbyzreach.ai_tools import extract_main_content_from_url as reader
from finbyzreach.tasks.every_10_min import enqueue_outbound_emails as outreach


class TestAppReviewSecurity(TestCase):
	def test_latest_order_field_needs_read_access(self):
		allowed = reference_fields.is_permitted_reference_path
		with patch.object(reference_fields.frappe, "has_permission", return_value=False):
			self.assertFalse(allowed("Lead", "latest_sales_order.grand_total"))
			self.assertTrue(allowed("Lead", "record_owner.email"))
		with patch.object(reference_fields.frappe, "has_permission", return_value=True):
			self.assertTrue(allowed("Lead", "latest_sales_order.grand_total"))

	def test_social_label_token_is_escaped(self):
		self.assertIn("| e }}", compile_attribute("{{ first_name }}"))
		self.assertEqual(compile_attribute('A "b" & <c>'), "A &quot;b&quot; &amp; &lt;c&gt;")

	def test_stopped_or_opted_out_outreach_is_blocked(self):
		target = "finbyzreach.tasks.every_4PM.inactive_customer_followup.blocked_addresses"
		with patch(target, return_value={"a@example.com"}):
			self.assertTrue(outreach.outreach_blocked(frappe._dict(), "A@example.com"))
			self.assertIsNone(outreach.outreach_blocked(frappe._dict(), "b@example.com"))
			self.assertTrue(outreach.outreach_blocked(frappe._dict(custom_ai_outreach_status="Stopped"), "b@example.com"))

	def test_blocked_outreach_never_reaches_the_sender(self):
		row = frappe._dict(name="ROW-1", parent="OUT-1", parenttype="Outbound Email", idx=1)
		parent = MagicMock(contact="CON-1")
		with patch.object(outreach, "frappe", MagicMock()) as framework, patch.object(
			outreach, "outreach_blocked", return_value="opted out"
		), patch.object(outreach, "enqueue_email") as send:
			framework.db.sql.return_value = [row]
			framework.get_doc.return_value = parent
			framework.get_value.return_value = "a@example.com"
			outreach.enqueue_outbound_emails()
		send.assert_not_called()
		framework.db.set_value.assert_called_once_with(
			"Communication Email", "ROW-1", {"status": "Cancelled", "error_message": "opted out"}
		)

	def test_draft_recipient_and_status_are_locked(self):
		before = frappe._dict(status="Sent", customer="C", email="a@example.com", email_type="Updates", sender="s", subject="x", body="y")

		def draft(**changes):
			doc = MagicMock(**{**before, **changes})
			doc.get = lambda key: {**before, **changes}.get(key)
			doc.get_doc_before_save.return_value = before
			return doc

		InactiveCustomerDraft.validate(draft())
		for change in ({"email": "b@example.com"}, {"status": "Awaiting Approval"}, {"email_type": "Transactional"}):
			with self.assertRaises(frappe.ValidationError):
				InactiveCustomerDraft.validate(draft(**change))

	def test_reader_tool_refuses_internal_addresses(self):
		for url in ("http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/", "http://localhost:8000/"):
			self.assertTrue(reader.extract_main_content_from_url_tool.invoke(url).startswith("Error:"), url)

	def test_click_values_come_from_the_signed_query(self):
		from finbyzreach import email_marketing

		request = SimpleNamespace(args={"url": "https://signed.example/"})
		with patch.object(email_marketing, "verify_request", return_value=True), patch.object(
			email_marketing.frappe, "in_test", False
		), patch.object(email_marketing.frappe.local, "request", request, create=True), patch.object(
			email_marketing.frappe.local, "response", frappe._dict(), create=True
		):
			email_marketing.track_marketing_click(campaign_recipient="OTHER", url="https://evil.example/")
			self.assertEqual(frappe.local.response["location"], "https://signed.example/")
