from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach.email_template_builder import languages


class _Doc(frappe._dict):
	"""A saved email: new or changed, with the two methods the hook calls."""

	def __init__(self, *args, changed=True, new=True, **kwargs):
		super().__init__(*args, **kwargs)
		self["changed"], self["new"] = changed, new

	def is_new(self):
		return self["new"]

	def has_value_changed(self, fieldname):
		return self["changed"]


class TestEmailLanguages(IntegrationTestCase):
	def test_email_languages_follow_the_configured_list(self):
		with patch("finbyzreach.subscription_preferences.language_options", return_value=[("de", "Deutsch"), ("es", "Español")]):
			self.assertEqual(languages.email_languages(), ("de", "es"))
			doc = _Doc(custom_language="es", custom_email_type=None, doctype="Email Template")
			languages.validate_metadata(doc)
			doc.custom_language = "fr"
			with self.assertRaises(frappe.ValidationError):
				languages.validate_metadata(doc)

	def test_unchanged_language_removed_later_does_not_block_editing(self):
		with patch("finbyzreach.subscription_preferences.language_options", return_value=[("de", "Deutsch")]):
			doc = _Doc(custom_language="fr", custom_email_type=None, doctype="Email Template", changed=False, new=False)
			languages.validate_metadata(doc)
			doc.changed = True
			with self.assertRaises(frappe.ValidationError):
				languages.validate_metadata(doc)

	def test_a_language_in_use_cannot_be_removed(self):
		from finbyzreach.finbyzreach.doctype.subscription_center_settings.subscription_center_settings import SubscriptionCenterSettings

		before = frappe._dict(languages=[frappe._dict(code="de"), frappe._dict(code="fr")], translations=[])
		settings = SubscriptionCenterSettings({"doctype": "Subscription Center Settings"})
		settings.languages = []
		for code in ("de",):
			settings.append("languages", {"code": code, "label": "Deutsch"})
		with patch.object(SubscriptionCenterSettings, "get_doc_before_save", return_value=before), \
				patch.object(languages, "languages_in_use", return_value={"fr"}):
			with self.assertRaises(frappe.ValidationError):
				settings.validate()

	def test_boot_info_carries_the_language_list(self):
		from finbyzreach.boot import extend_bootinfo

		boot = frappe._dict()
		with patch("finbyzreach.subscription_preferences.language_options", return_value=[("de", "Deutsch"), ("es", "Español")]):
			extend_bootinfo(boot)
		self.assertEqual(boot.finbyzreach_languages, [["de", "Deutsch"], ["es", "Español"]])
