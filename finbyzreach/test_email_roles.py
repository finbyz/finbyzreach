"""EM-42: the e-mail roles and what each may do."""
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach import email_roles


class TestEmailRoles(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		email_roles.ensure_email_roles()

	def _rights(self, doctype, role):
		return {
			right for right in ("read", "write", "create", "delete", "email")
			if frappe.db.get_value("Custom DocPerm", {"parent": doctype, "role": role, "permlevel": 0}, right)
		}

	def test_viewer_only_reads(self):
		self.assertEqual(self._rights("Campaign", "Email Viewer"), {"read"})
		self.assertEqual(self._rights("Email Template", "Email Viewer"), {"read"})

	def test_sender_can_send_campaigns_but_not_edit_or_delete_emails(self):
		self.assertEqual(self._rights("Campaign", "Email Sender"), {"read", "write", "create", "email"})
		self.assertEqual(self._rights("Email Template", "Email Sender"), {"read"})

	def test_manager_deletes(self):
		self.assertIn("delete", self._rights("Email Template", "Email Manager"))
		self.assertIn("delete", self._rights("Campaign", "Email Manager"))

	def test_running_it_again_changes_nothing(self):
		before = frappe.db.count("Custom DocPerm", {"role": ["in", list(email_roles.MATRIX)]})
		email_roles.ensure_email_roles()
		self.assertEqual(frappe.db.count("Custom DocPerm", {"role": ["in", list(email_roles.MATRIX)]}), before)

	def test_manager_deletes_builder_revisions(self):
		self.assertEqual(self._rights("Email Builder Revision", "Email Manager"), {"read", "delete"})

	def test_a_doctype_that_cannot_take_the_rule_does_not_stop_the_rest(self):
		"""A bad permission row on one DocType must not break migrate."""
		real = email_roles.add_permission

		def add_permission(doctype, role, permlevel=0):
			if doctype == "Campaign":
				raise frappe.ValidationError("bad row")
			return real(doctype, role, permlevel)

		with patch.object(email_roles, "add_permission", side_effect=add_permission), \
				patch.object(frappe, "log_error") as log_error:
			email_roles.ensure_email_roles()
		self.assertTrue(log_error.called)
		self.assertIn("delete", self._rights("Email Template", "Email Manager"))
