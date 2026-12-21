"""EM-26: the Reply-To of a campaign is a choice, not free text (Kaya, UAT retest 15.12.2026)."""
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach import email_marketing
from finbyzreach.finbyzreach.page.email_campaign_studio import email_campaign_studio as studio


class TestReplyToChoice(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def test_choices_are_the_addresses_of_enabled_outgoing_accounts(self):
		choices = email_marketing.reply_to_choices()
		expected = {row.email_id for row in frappe.get_all("Email Account", filters={"enable_outgoing": 1}, fields=["email_id"])}
		self.assertEqual(set(choices), expected)
		self.assertEqual(len(choices), len(set(choices)))

	def test_free_text_is_refused_but_a_choice_is_kept(self):
		with patch.object(email_marketing, "reply_to_choices", return_value=["marketing@example.com", "info@example.com"]):
			self.assertEqual(studio._reply_to_choice(""), "")
			self.assertEqual(studio._reply_to_choice(email_marketing.REPLY_TO_OWNER), email_marketing.REPLY_TO_OWNER)
			self.assertEqual(studio._reply_to_choice(" Info@Example.com "), "Info@Example.com")
			with self.assertRaises(frappe.ValidationError):
				studio._reply_to_choice("someone@gmail.com")

	def test_a_value_the_campaign_already_has_stays_valid(self):
		with (
			patch.object(email_marketing, "reply_to_choices", return_value=["info@example.com"]),
			patch.object(frappe.db, "get_value", return_value="old@example.com"),
		):
			self.assertEqual(studio._reply_to_choice("old@example.com", "CAMP-1"), "old@example.com")
			with self.assertRaises(frappe.ValidationError):
				studio._reply_to_choice("other@example.com", "CAMP-1")

	def _user_without_email_account_access(self):
		email = "zz-reply-to-designer@example.com"
		if not frappe.db.exists("User", email):
			frappe.get_doc({"doctype": "User", "email": email, "first_name": "ZZ Reply", "send_welcome_email": 0,
				"roles": [{"role": "Email Designer"}]}).insert(ignore_permissions=True)
		return email

	def test_a_user_who_cannot_read_email_accounts_gets_no_mailbox_as_reply_to(self):
		user = self._user_without_email_account_access()
		self.assertTrue(email_marketing.reply_to_choices())  # Administrator sees the mailboxes
		frappe.set_user(user)
		try:
			self.assertFalse(frappe.has_permission("Email Account", "read"))
			self.assertEqual(email_marketing.reply_to_choices(), [])
			mailbox = frappe.get_all("Email Account", filters={"enable_outgoing": 1}, pluck="email_id", limit=1)
		finally:
			frappe.set_user("Administrator")
		frappe.set_user(user)
		try:
			with self.assertRaises(frappe.ValidationError):
				studio._reply_to_choice(mailbox[0])
		finally:
			frappe.set_user("Administrator")

	def test_the_legacy_reply_to_of_a_campaign_the_user_cannot_read_is_refused(self):
		campaign = frappe.get_doc({"doctype": "Campaign", "campaign_name": f"ZZ Reply-To {frappe.generate_hash(length=6)}"}).insert()
		frappe.db.set_value("Campaign", campaign.name, "custom_reply_to", "legacy@example.com")
		self.assertEqual(studio._reply_to_choice("legacy@example.com", campaign.name), "legacy@example.com")
		frappe.set_user(self._user_without_email_account_access())
		try:
			self.assertFalse(frappe.has_permission("Campaign", "read", doc=campaign.name))
			with self.assertRaises(frappe.ValidationError):
				studio._reply_to_choice("legacy@example.com", campaign.name)
		finally:
			frappe.set_user("Administrator")

	def _bootstrap(self, may_read_accounts=True):
		accounts = [
			frappe._dict(name="Mailgun", email_id="marketing@example.com", default_outgoing=1),
			frappe._dict(name="Mailgun 2", email_id="marketing@example.com", default_outgoing=0),
			frappe._dict(name="Info", email_id="info@example.com", default_outgoing=0),
		]

		def has_permission(doctype=None, ptype="read", *args, **kwargs):
			if doctype == "Email Account" and not may_read_accounts:
				return False
			return True

		def get_list(doctype, **kwargs):
			return accounts if doctype == "Email Account" else []

		with patch.object(frappe, "get_list", side_effect=get_list), patch.object(frappe, "has_permission", side_effect=has_permission):
			return studio.get_bootstrap()["reply_to_options"]

	def test_the_bootstrap_lists_the_choices_in_order(self):
		options = self._bootstrap()
		self.assertEqual([option["value"] for option in options], ["", "@contact_owner", "marketing@example.com", "info@example.com"])

	def test_a_user_who_cannot_read_email_accounts_sees_no_addresses(self):
		options = self._bootstrap(may_read_accounts=False)
		self.assertEqual([option["value"] for option in options], ["", "@contact_owner"])

	def test_a_fixed_address_is_used_as_it_is(self):
		self.assertEqual(email_marketing.resolve_reply_to("info@example.com", SimpleNamespace(), "Lead"), "info@example.com")
		self.assertIsNone(email_marketing.resolve_reply_to("", SimpleNamespace(), "Lead"))

	def test_the_contact_owner_is_resolved_for_each_recipient(self):
		lead = frappe._dict(doctype="Lead", lead_owner="owner@example.com")
		customer = frappe._dict(doctype="Customer", account_manager="manager@example.com")
		emails = {"owner@example.com": "sales.one@example.com", "manager@example.com": "sales.two@example.com"}
		with patch.object(frappe.db, "get_value", side_effect=lambda doctype, name, field: emails.get(name)):
			self.assertEqual(email_marketing.resolve_reply_to(email_marketing.REPLY_TO_OWNER, lead, "Lead"), "sales.one@example.com")
			self.assertEqual(email_marketing.resolve_reply_to(email_marketing.REPLY_TO_OWNER, customer, "Customer"), "sales.two@example.com")

	def test_without_an_owner_replies_go_to_the_sending_mailbox(self):
		self.assertIsNone(email_marketing.resolve_reply_to(email_marketing.REPLY_TO_OWNER, frappe._dict(doctype="Lead", lead_owner=None), "Lead"))
		self.assertIsNone(email_marketing.resolve_reply_to(email_marketing.REPLY_TO_OWNER, frappe._dict(doctype="Contact"), "Contact"))
		with patch.object(frappe.db, "get_value", return_value=None):
			self.assertIsNone(email_marketing.resolve_reply_to(email_marketing.REPLY_TO_OWNER, frappe._dict(doctype="Lead", lead_owner="gone@example.com"), "Lead"))
