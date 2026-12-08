"""The standard "you do not have permission" message used by finbyzreach (Dec 2026)."""

import re

from frappe.tests import IntegrationTestCase

import frappe
from finbyzreach import permission_messages as messages
from frappe import _

DESK_USER = "_test.reach.perm.desk@example.com"
WEBSITE_USER = "_test.reach.perm.web@example.com"


def _plain(html):
	return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def _make_user(email, roles, user_type="System User"):
	if frappe.db.exists("User", email):
		return email
	user = frappe.new_doc("User")
	user.update({"email": email, "first_name": "Reach Perm", "send_welcome_email": 0, "user_type": user_type})
	for role in roles:
		user.append("roles", {"role": role})
	user.insert(ignore_permissions=True)
	return email


class TestPermissionMessages(IntegrationTestCase):
	def setUp(self):
		_make_user(DESK_USER, ("Desk User",))
		_make_user(WEBSITE_USER, (), user_type="Website User")
		frappe.local.message_log = []

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_message_names_the_action_permission_and_who_to_ask(self):
		frappe.set_user(DESK_USER)
		text = _plain(messages.build_message("Email Template", "write", doc="Welcome"))

		self.assertIn(f"You cannot change {_('Email Template')} Welcome", text)
		self.assertIn(f"no Write permission on {_('Email Template')}", text)
		self.assertIn("Ask your administrator to grant you access", text)

	def test_desk_user_sees_roles_and_website_user_does_not(self):
		frappe.set_user(DESK_USER)
		self.assertIn("Roles that allow this", messages.build_message("Email Template", "read"))

		frappe.set_user(WEBSITE_USER)
		self.assertNotIn("Roles that allow this", messages.build_message("Email Template", "read"))

	def test_names_are_escaped(self):
		text = messages.build_message("Email Template", "read", doc="<img src=x onerror=alert(1)>")
		self.assertNotIn("<img", text)

	def test_require_permission_raises_permission_error_with_the_standard_text(self):
		frappe.set_user(WEBSITE_USER)
		with self.assertRaises(frappe.PermissionError):
			messages.require_permission("Email Template", "write")

		text = _plain(frappe.local.message_log[-1]["message"])
		self.assertIn(f"Your account has no Write permission on {_('Email Template')}", text)

	def test_core_short_message_is_not_sent_as_well(self):
		"""Core queues "No permission for ..." before it raises. Only ours should reach the user."""
		frappe.set_user(WEBSITE_USER)
		frappe.local.message_log = []
		with self.assertRaises(frappe.PermissionError):
			messages.require_permission("Email Template", "write")

		self.assertEqual(len(frappe.local.message_log), 1)
		self.assertIsNone(frappe.flags.error_message)

	def test_earlier_messages_are_kept(self):
		frappe.msgprint("Saved 3 rows")
		frappe.set_user(WEBSITE_USER)
		with self.assertRaises(frappe.PermissionError):
			messages.require_permission("Email Template", "write")

		self.assertIn("Saved 3 rows", frappe.local.message_log[0]["message"])

	def test_permitted_user_is_not_refused(self):
		messages.require_permission("Email Template", "read")  # Administrator
		messages.check_doc_permission(frappe.new_doc("Email Template"), "read")

	def test_check_doc_permission_uses_the_document_check_and_the_standard_text(self):
		frappe.set_user(WEBSITE_USER)
		doc = frappe.new_doc("Email Template")
		doc.name = "Welcome"
		with self.assertRaises(frappe.PermissionError):
			messages.check_doc_permission(doc, "write")

		text = _plain(frappe.local.message_log[-1]["message"])
		self.assertIn(f"You cannot change {_('Email Template')} Welcome", text)

	def test_require_role_lists_the_roles_and_who_to_ask(self):
		frappe.set_user(DESK_USER)
		with self.assertRaises(frappe.PermissionError):
			messages.require_role("Email Designer", "System Manager", what="use the email builder")

		text = _plain(frappe.local.message_log[-1]["message"])
		self.assertIn("You cannot use the email builder", text)
		self.assertIn("Email Designer, System Manager", text)
		self.assertIn("Ask your administrator", text)

	def test_require_role_lets_a_holder_through(self):
		messages.require_role("System Manager")  # Administrator holds every role

	def test_email_builder_gate_uses_the_standard_message(self):
		from finbyzreach.email_template_builder import api

		frappe.set_user(DESK_USER)
		with self.assertRaises(frappe.PermissionError):
			api._require_designer()

		self.assertIn("use the email builder", _plain(frappe.local.message_log[-1]["message"]))

	def test_builder_load_reports_write_permission(self):
		from finbyzreach.email_template_builder import api

		source = open(api.__file__).read()
		self.assertIn('"can_write": bool(doc.has_permission("write"))', source)
		for key in ("write", "email", "create_component", "create_theme", "delete_theme"):
			self.assertIn(f'"{key}": bool(', source)

	def test_ai_rewrite_needs_write_on_the_template(self):
		from finbyzreach.email_template_builder import ai

		source = open(ai.__file__).read()
		start = source.index("def generate_ai_rewrite")
		self.assertIn('_template(template_name, "write", template_doctype=template_doctype)', source[start : start + 1200])
