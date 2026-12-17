"""WF-30: an email carries its own sender (account, name, Reply-To)."""
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach.email_template_builder import languages
from finbyzreach.email_template_builder.library import COPY_FIELDS


class FakeEmail(SimpleNamespace):
	def is_new(self):
		return True

	def has_value_changed(self, fieldname):
		return True

	def get(self, fieldname, default=None):
		return getattr(self, fieldname, default)


class TestEmailSenderFields(IntegrationTestCase):
	def test_the_sender_fields_exist_on_emails_and_masters_and_are_copied(self):
		for doctype in ("Email Template", "Email Template Master"):
			meta = frappe.get_meta(doctype)
			for fieldname in ("custom_email_account", "custom_sender_name", "custom_reply_to"):
				self.assertTrue(meta.has_field(fieldname), f"{doctype}.{fieldname}")
		for fieldname in ("custom_email_account", "custom_sender_name", "custom_reply_to"):
			self.assertIn(fieldname, COPY_FIELDS)

	def test_an_account_must_be_enabled_for_outgoing_mail(self):
		doc = FakeEmail(doctype="Email Template", custom_email_account="Gmail")
		with patch.object(frappe.db, "get_value", return_value=0):
			with self.assertRaisesRegex(frappe.ValidationError, "not enabled for outgoing mail"):
				languages._validate_sender(doc)
		with patch.object(frappe.db, "get_value", return_value=1), \
			patch.object(languages.frappe, "get_cached_doc", return_value=frappe._dict(doctype="Email Account")), \
			patch.object(languages, "check_doc_permission") as check:
			languages._validate_sender(doc)
		check.assert_called_once()
		self.assertEqual(check.call_args.args[1], "read")

	def test_reply_to_must_be_an_email_address(self):
		with self.assertRaisesRegex(frappe.ValidationError, "not an email address"):
			languages._validate_sender(FakeEmail(doctype="Email Template", custom_reply_to="not an address"))
		languages._validate_sender(FakeEmail(doctype="Email Template", custom_reply_to="sales@example.com"))
		languages._validate_sender(FakeEmail(doctype="Email Template"))
