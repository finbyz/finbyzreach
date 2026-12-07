from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach.email_template_builder import languages


class TestEmailLanguages(IntegrationTestCase):
	def test_email_languages_follow_the_configured_list(self):
		with patch("finbyzreach.subscription_preferences.language_options", return_value=[("de", "Deutsch"), ("es", "Español")]):
			self.assertEqual(languages.email_languages(), ("de", "es"))
			doc = frappe._dict(custom_language="es", custom_email_type=None, doctype="Email Template")
			languages.validate_metadata(doc)
			doc.custom_language = "fr"
			with self.assertRaises(frappe.ValidationError):
				languages.validate_metadata(doc)

	def test_boot_info_carries_the_language_list(self):
		from finbyzreach.boot import extend_bootinfo

		boot = frappe._dict()
		with patch("finbyzreach.subscription_preferences.language_options", return_value=[("de", "Deutsch"), ("es", "Español")]):
			extend_bootinfo(boot)
		self.assertEqual(boot.finbyzreach_languages, [["de", "Deutsch"], ["es", "Español"]])
