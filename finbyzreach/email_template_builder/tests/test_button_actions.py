"""EM-06: button actions (URL, email, public file, phone, SMS) and the full-width option."""
from __future__ import annotations

import frappe
from frappe.tests import IntegrationTestCase

from ..compiler import compile_schema
from ..schema import validate_schema


def _button(action, href, full_width=False):
	return {"version": 1, "settings": {}, "sections": [{"id": "s", "layout": "1", "columns": [{"id": "c", "blocks": [
		{"id": "b", "type": "button", "content": {"text": "Go", "action": action, "href": href, "full_width": full_width}}]}]}]}


def _href(action, href):
	return validate_schema(_button(action, href))["sections"][0]["columns"][0]["blocks"][0]["content"]["href"]


class ButtonActionsTest(IntegrationTestCase):
	def test_each_action_builds_its_link(self):
		self.assertEqual(_href("url", "example.com"), "https://example.com")
		self.assertEqual(_href("email", "info@example.com"), "mailto:info@example.com")
		self.assertEqual(_href("telephone", "+41 44 123 45 67"), "tel:+41441234567")
		self.assertEqual(_href("telephone", "(044) 123-45-67"), "tel:0441234567")
		self.assertEqual(_href("sms", "+41791234567"), "sms:+41791234567")
		self.assertEqual(_href("file", "/files/a.pdf"), "/files/a.pdf")

	def test_an_sms_link_needs_a_real_number_and_may_prefill_the_message(self):
		self.assertEqual(_href("sms", "sms:+41791234567"), "sms:+41791234567")
		self.assertEqual(_href("sms", "+41791234567?body=Hello%20there"), "sms:+41791234567?body=Hello%20there")
		self.assertEqual(_href("sms", "+41791234567?body=Hello there, please call me"), "sms:+41791234567?body=Hello there, please call me")
		self.assertEqual(_href("sms", "{{ mobile_no }}"), "sms:{{ mobile_no }}")
		for bad in ("abc", "sms:abc", "sms:hello world", "+41791234567?body=<script>"):
			self.assertEqual(_href("sms", bad), "#", bad)

	def test_a_phone_link_needs_a_real_number(self):
		self.assertEqual(_href("telephone", "tel:+41441234567"), "tel:+41441234567")
		for bad in ("abc", "tel:abc"):
			self.assertEqual(_href("telephone", bad), "#", bad)

	def test_unsafe_or_wrong_values_never_become_live_links(self):
		self.assertEqual(_href("url", "javascript:alert(1)"), "#")
		self.assertEqual(_href("email", "not an email"), "#")

	def test_private_files_are_refused(self):
		with self.assertRaises(frappe.ValidationError):
			_href("file", "/private/files/a.pdf")

	def test_full_width_makes_the_button_fill_the_row(self):
		wide = compile_schema(validate_schema(_button("url", "https://example.com", True)))["html"]
		narrow = compile_schema(validate_schema(_button("url", "https://example.com", False)))["html"]
		self.assertIn('align="left" width="100%"', wide)
		self.assertNotIn('align="left" width="100%"', narrow)


class FileButtonDownloadTest(IntegrationTestCase):
	"""EM-06: a public file button downloads the file."""

	def test_file_button_has_download_attribute(self):
		html = compile_schema(_button("file", "/files/Product Datasheet.pdf"))["html"]
		self.assertIn('class="etb-btn"', html)
		self.assertIn('download="Product Datasheet.pdf"', html)

	def test_other_buttons_have_no_download_attribute(self):
		html = compile_schema(_button("url", "https://example.com"))["html"]
		self.assertNotIn(" download", html)

	def test_file_picker_lists_public_files_only(self):
		from ..api import list_builder_files

		template = frappe.get_doc({
			"doctype": "Email Template", "name": "_Test EM06 file picker", "subject": "Hi", "response": "<p>Hi</p>",
		})
		if not frappe.db.exists("Email Template", template.name):
			template.insert(ignore_permissions=True)
		tag = frappe.generate_hash(length=8)
		public = frappe.get_doc({"doctype": "File", "file_name": f"em06-{tag}-public.txt", "content": b"x", "is_private": 0}).insert(ignore_permissions=True)
		private = frappe.get_doc({"doctype": "File", "file_name": f"em06-{tag}-private.txt", "content": b"x", "is_private": 1}).insert(ignore_permissions=True)
		try:
			rows = list_builder_files(template.name, search=f"em06-{tag}")
			urls = {row["file_url"] for row in rows}
			self.assertIn(public.file_url, urls)
			self.assertNotIn(private.file_url, urls)
		finally:
			public.delete(ignore_permissions=True)
			private.delete(ignore_permissions=True)
			frappe.delete_doc("Email Template", template.name, ignore_permissions=True, force=True)
