"""The standard "you do not have permission" message used by finbyzreach (Dec 2026)."""

import re
from unittest.mock import MagicMock, patch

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

	def _doc(self, **allowed):
		doc = MagicMock()
		doc.has_permission.side_effect = lambda ptype: allowed.get(ptype, False)
		return doc

	def test_builder_permission_map_follows_each_permission(self):
		from finbyzreach.email_template_builder import api

		def has_permission(doctype, ptype=None, **kwargs):
			return (doctype, ptype) in {("Email Builder Theme", "create"), ("Email Builder Component", "create")}

		with patch.object(frappe, "has_permission", side_effect=has_permission):
			self.assertEqual(
				api._builder_permissions(self._doc(write=True)),
				{"write": True, "email": False, "create_component": True, "create_theme": True, "delete_theme": False},
			)
			self.assertEqual(
				api._builder_permissions(self._doc(email=True)),
				{"write": False, "email": True, "create_component": True, "create_theme": True, "delete_theme": False},
			)
		with patch.object(frappe, "has_permission", return_value=False):
			self.assertEqual(set(api._builder_permissions(self._doc()).values()), {False})

	def test_load_builder_returns_the_permission_map_and_can_write(self):
		from finbyzreach.email_template_builder import api

		doc = self._doc(write=True)
		doc.get.return_value = None
		doc.name, doc.modified, doc.use_html, doc.response = "Welcome", "2026-01-01", 0, "<p>x</p>"
		with (
			patch.object(api, "_template", return_value=doc),
			patch.object(api, "_manual_html_state", return_value={}),
			patch.object(api, "_subject_source", return_value="Hi"),
			patch.object(api, "_builder_timezone", return_value="UTC"),
			patch.object(api, "refresh_shared_sections", side_effect=lambda schema: schema),
			patch.object(frappe, "has_permission", side_effect=lambda doctype, ptype=None, **kw: ptype == "delete"),
		):
			result = api.load_builder("Welcome")
		self.assertTrue(result["can_write"])
		self.assertEqual(
			result["permissions"],
			{"write": True, "email": False, "create_component": False, "create_theme": False, "delete_theme": True},
		)

	def test_theme_list_says_which_themes_the_user_may_replace(self):
		from finbyzreach.email_template_builder import api

		rows = [
			{"name": "Own", "theme_name": "Own", "settings_json": "{}", "modified": None},
			{"name": "Locked", "theme_name": "Locked", "settings_json": "{}", "modified": None},
		]
		with (
			patch.object(api, "_require_designer"),
			patch.object(api, "require_permission"),
			patch.object(frappe, "get_list", return_value=rows),
			patch.object(frappe, "has_permission", side_effect=lambda doctype, ptype=None, doc=None: doc == "Own") as has,
		):
			result = api.list_themes()
		self.assertEqual([(row["name"], row["can_write"]) for row in result], [("Own", True), ("Locked", False)])
		has.assert_any_call("Email Builder Theme", "write", doc="Own")

	def test_replacing_a_theme_needs_write_on_it_not_create(self):
		from finbyzreach.email_template_builder import api

		existing = MagicMock(theme_name="Own", name="Own")
		with (
			patch.object(api, "_require_designer"),
			patch.object(api, "require_permission") as require,
			patch.object(api, "check_doc_permission") as check,
			patch.object(frappe.db, "exists", return_value=True),
			patch.object(frappe, "get_doc", return_value=existing),
		):
			api.save_theme("Own", "{}")
		check.assert_called_once_with(existing, "write")
		require.assert_not_called()

	def test_ai_rewrite_needs_write_on_the_template(self):
		from finbyzreach.email_template_builder import ai

		with patch.object(ai, "_template", side_effect=frappe.PermissionError) as template:
			with self.assertRaises(frappe.PermissionError):
				ai.generate_ai_rewrite("Welcome", "{}", prompt="Shorter")
		self.assertEqual(template.call_args.args[:2], ("Welcome", "write"))
