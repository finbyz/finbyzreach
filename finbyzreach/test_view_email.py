"""Regression tests for signed browser-preview references."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import frappe

from finbyzreach.www import view_email


class TestViewEmail(TestCase):
	def setUp(self):
		self.enterContext(patch.object(view_email, "_sign_message", return_value="valid"))

	def test_unsigned_reference_appended_after_signature_is_rejected(self):
		query = (b"is_test=1&campaign=CAM-1&_signature=valid"
			b"&reference_doctype=Contact&reference_name=OTHER-CONTACT")
		with patch.object(frappe, "request", new=SimpleNamespace(query_string=query)), \
			patch.object(frappe, "get_doc") as get_doc:
			context = view_email.get_context(frappe._dict())
		self.assertIn("invalid", context.error_message.lower())
		get_doc.assert_not_called()

	def test_signed_duplicate_reference_key_is_rejected(self):
		query = b"campaign=CAM-1&reference_name=CONT-1&reference_name=CONT-2&_signature=valid"
		with patch.object(frappe, "request", new=SimpleNamespace(query_string=query)):
			self.assertIsNone(view_email._verified_params())

	def test_an_expired_test_preview_link_is_rejected(self):
		"""REACH-L4: an is_test=1 preview link with a past `exp` must stop working."""
		query = b"is_test=1&template=Template-1&exp=1&_signature=valid"
		with patch.object(frappe, "request", new=SimpleNamespace(query_string=query)):
			self.assertIsNone(view_email._verified_params())

	def test_a_not_yet_expired_test_preview_link_still_works(self):
		query = b"is_test=1&template=Template-1&exp=99999999999&_signature=valid"
		with patch.object(frappe, "request", new=SimpleNamespace(query_string=query)):
			params = view_email._verified_params()
		self.assertIsNotNone(params)
		self.assertEqual(params["template"], "Template-1")

	def test_a_link_signed_before_exp_existed_still_works(self):
		"""Legacy links have no `exp` at all and must keep working."""
		query = b"is_test=1&template=Template-1&_signature=valid"
		with patch.object(frappe, "request", new=SimpleNamespace(query_string=query)):
			params = view_email._verified_params()
		self.assertIsNotNone(params)

	def _customer_preview(self, query, linked=True):
		campaign = frappe._dict(
			name="CAM-1", custom_broadcast_status="Draft", custom_email_template="Template-1",
			custom_subject_override=None, custom_email_account=None, custom_sender_name="Megasol",
			custom_audience_doctype="Customer", custom_contact_mode="Primary Contact",
		)
		customer = frappe._dict(name="CUST-1", email_id="customer@example.com")
		contact = frappe._dict(name="CONT-1", email_id="person@example.com")
		documents = {("Campaign", "CAM-1"): campaign, ("Customer", "CUST-1"): customer,
			("Contact", "CONT-1"): contact}
		with patch.object(frappe, "request", new=SimpleNamespace(query_string=query)), \
			patch.object(frappe.db, "exists", return_value=True), \
			patch.object(frappe, "get_doc", side_effect=lambda doctype, name: documents[(doctype, name)]), \
			patch.object(view_email, "get_campaign_snapshot", return_value=frappe._dict(
				subject="Preview", html="<p>Hello</p>", mode="Visual", preheader="")), \
			patch.object(view_email, "render_campaign_snapshot", return_value=frappe._dict(
				subject="Preview", html="<p>Hello</p>")) as render, \
			patch("finbyzreach.customer_campaign.contact_for_customer", return_value=linked) as linkage:
			context = view_email.get_context(frappe._dict())
			return context, render, linkage, customer, contact

	def test_customer_preview_restores_signed_contact_context(self):
		query = (b"is_test=1&campaign=CAM-1&reference_doctype=Customer&reference_name=CUST-1"
			b"&customer=CUST-1&contact=CONT-1&_signature=valid")
		context, render, linkage, customer, contact = self._customer_preview(query)
		self.assertEqual(context.email_subject, "Preview")
		self.assertIs(render.call_args.args[2], customer)
		self.assertIs(render.call_args.kwargs["extra_context"]["contact"], contact)
		linkage.assert_called_once_with("CUST-1", "CONT-1")

	def test_contact_personalization_keeps_customer_context(self):
		query = (b"is_test=1&campaign=CAM-1&reference_doctype=Contact&reference_name=CONT-1"
			b"&customer=CUST-1&contact=CONT-1&_signature=valid")
		context, render, linkage, customer, contact = self._customer_preview(query)
		self.assertEqual(context.email_subject, "Preview")
		self.assertIs(render.call_args.args[2], contact)
		self.assertIs(render.call_args.kwargs["extra_context"]["customer"], customer)
		linkage.assert_called_once_with("CUST-1", "CONT-1")

	def test_customer_preview_rejects_unlinked_contact(self):
		query = (b"is_test=1&campaign=CAM-1&reference_doctype=Customer&reference_name=CUST-1"
			b"&customer=CUST-1&contact=CONT-1&_signature=valid")
		context, render, _linkage, _customer, _contact = self._customer_preview(query, linked=False)
		self.assertIn("not linked", context.error_message)
		render.assert_not_called()

	def test_unsaved_customer_template_restores_both_references(self):
		query = (b"is_test=1&template=Template-1&reference_doctype=Contact&reference_name=CONT-1"
			b"&customer=CUST-1&contact=CONT-1&_signature=valid")
		customer = frappe._dict(name="CUST-1", email_id="")
		contact = frappe._dict(name="CONT-1", email_id="person@example.com")
		with patch.object(frappe, "request", new=SimpleNamespace(query_string=query)), \
			patch.object(frappe.db, "exists", return_value=True), \
			patch.object(frappe, "get_doc", side_effect=lambda doctype, name:
				{"Customer": customer, "Contact": contact}[doctype]), \
			patch.object(view_email, "get_campaign_snapshot", return_value=frappe._dict(
				subject="Preview", html="<p>Hello</p>", mode="Visual", preheader="")), \
			patch.object(view_email, "render_campaign_snapshot", return_value=frappe._dict(
				subject="Preview", html="<p>Hello</p>")) as render, \
			patch("finbyzreach.customer_campaign.contact_for_customer", return_value=True):
			context = view_email.get_context(frappe._dict())
		self.assertEqual(context.recipient_email, "person@example.com")
		self.assertIs(render.call_args.kwargs["extra_context"]["customer"], customer)
		self.assertIs(render.call_args.kwargs["extra_context"]["contact"], contact)


class ViewEmailPageTest(TestCase):
	"""EM-09: the web version shows only the email, without the website frame."""

	def test_page_is_standalone_without_website_frame(self):
		import os

		path = os.path.join(os.path.dirname(view_email.__file__), "view_email.html")
		source = open(path).read()
		self.assertNotIn("{% extends", source)
		self.assertIn("</body>", source)
		html = frappe.render_template(source, {
			"email_subject": "Hello", "email_html_json": '"\\u003cp>Hi\\u003c/p>"', "_": frappe._,
		})
		self.assertIn("ve-frame", html)
		for chrome in ("navbar", "web-footer", "Powered by", "ERPNext"):
			self.assertNotIn(chrome, html)

	def test_error_is_shown_without_website_frame(self):
		import os

		path = os.path.join(os.path.dirname(view_email.__file__), "view_email.html")
		html = frappe.render_template(open(path).read(), {"error_message": "This link is invalid.", "_": frappe._})
		self.assertIn("This link is invalid.", html)
		self.assertNotIn("navbar", html)
