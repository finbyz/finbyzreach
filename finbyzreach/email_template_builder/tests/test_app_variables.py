"""Values an app passes in itself (hook email_builder_variables) can be picked, checked and previewed."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from ..api import get_merge_fields, render_preview
from ..reference_fields import is_permitted_reference_path

DECLARED = {
	"Contact": [
		{"fieldname": "zz_login_link", "label": "Sign-in link", "sample": "/portal"},
		{"fieldname": "zz_company", "label": "Company", "sample": "Muster AG"},
		{"fieldname": "first_name", "label": "Not used, Contact has this field", "sample": "Wrong"},
	]
}


class TestAppVariables(IntegrationTestCase):
	def setUp(self):
		get_hooks = frappe.get_hooks
		patcher = patch.object(
			frappe,
			"get_hooks",
			lambda hook=None, *args, **kwargs: DECLARED
			if hook == "email_builder_variables"
			else get_hooks(hook, *args, **kwargs),
		)
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_only_the_declared_doctype_accepts_them(self):
		self.assertTrue(is_permitted_reference_path("Contact", "zz_login_link"))
		self.assertFalse(is_permitted_reference_path("Lead", "zz_login_link"))
		self.assertFalse(is_permitted_reference_path("Contact", "zz_unknown"))

	def test_picker_lists_them_once_and_a_real_field_wins(self):
		labels = {}
		for row in get_merge_fields("Contact"):
			labels.setdefault(row["fieldname"], []).append(row["label"])
		self.assertEqual(labels["zz_login_link"], ["Sign-in link"])
		self.assertEqual(len(labels["first_name"]), 1)
		self.assertNotIn("Not used, Contact has this field", labels["first_name"])

	def test_preview_shows_the_samples(self):
		block = {"type": "button", "content": {"text": "{{ zz_company }}", "href": "{{ zz_login_link }}"}}
		schema = {"version": 1, "sections": [{"layout": "1", "columns": [{"blocks": [block]}]}]}
		result = render_preview(schema, {"subject": "Hi {{ zz_company }}", "reference_doctype": "Contact"})
		self.assertEqual(result["subject"], "Hi Muster AG")
		self.assertIn(f'href="{frappe.utils.get_url("/portal")}"', result["html"])
