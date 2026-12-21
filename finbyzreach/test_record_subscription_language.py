"""Subscribing from a Lead/Contact sends the confirmation email in the chosen language."""
from unittest import TestCase
from unittest.mock import patch

import frappe

from finbyzreach import subscription_preferences as prefs


class RecordSubscriptionLanguageTest(TestCase):
	def test_record_language_prefers_preferred_then_language_then_site_default(self):
		four = [("de", "Deutsch"), ("fr", "Français"), ("it", "Italiano"), ("en", "English")]
		with patch.object(prefs, "language_options", return_value=four), \
			patch.object(prefs.frappe.db, "get_single_value", return_value="en"):
			self.assertEqual(prefs.record_language(frappe._dict(custom_preferred_language="fr", language="de")), "fr")
			self.assertEqual(prefs.record_language(frappe._dict(language="it-CH")), "it")
			self.assertEqual(prefs.record_language(frappe._dict(language="es")), "en")
			self.assertEqual(prefs.record_language(frappe._dict()), "en")

	def test_default_language_is_the_system_language_when_configured(self):
		four = [("de", "Deutsch"), ("fr", "Français"), ("it", "Italiano"), ("en", "English")]
		with patch.object(prefs, "language_options", return_value=four):
			with patch.object(prefs.frappe.db, "get_single_value", return_value="fr"):
				self.assertEqual(prefs.default_language(), "fr")
			with patch.object(prefs.frappe.db, "get_single_value", return_value="es"):
				self.assertEqual(prefs.default_language(), "en")
		with patch.object(prefs, "language_options", return_value=[("de", "Deutsch")]), \
			patch.object(prefs.frappe.db, "get_single_value", return_value="es"):
			self.assertEqual(prefs.default_language(), "de")

	def _subscribe(self, language):
		doc = frappe._dict(check_permission=lambda *_: None)
		person = {"email": "person@example.com", "emails": ["person@example.com"], "topics": [], "language": "fr"}
		with patch.object(frappe, "get_doc", return_value=doc), \
				patch.object(frappe, "get_roles", return_value=["System Manager"]), \
				patch.object(prefs, "get_person_preferences", return_value=person), \
				patch.object(prefs, "request_subscription", return_value="Pending") as request:
			prefs.set_person_preference("Lead", "LEAD-1", "Marketing E-Mails", 1, "person@example.com", language)
		return request.call_args.kwargs["language"]

	def test_chosen_language_is_used(self):
		self.assertEqual(self._subscribe("it"), "it")

	def test_without_a_choice_the_person_language_is_used(self):
		self.assertEqual(self._subscribe(None), "fr")


class RepeatConfirmationTest(TestCase):
	TOKEN = "the-token"

	def _confirm(self, doc, preference="PREF-1", token=TOKEN, exists=True):
		db = frappe._dict(exists=lambda *_: exists)
		with patch.object(frappe, "get_doc", return_value=doc), patch.object(frappe, "db", new=db):
			return prefs.confirm(preference, token)

	def _confirmed(self):
		import hashlib

		return frappe._dict(status="Subscribed", confirmed_on="2026-11-17 12:00:00", email="person@example.com",
			confirmation_hash=hashlib.sha256(self.TOKEN.encode()).hexdigest())

	def test_opening_the_link_again_after_confirming_is_not_an_error(self):
		self.assertEqual(self._confirm(self._confirmed()), "person@example.com")

	def test_a_confirmed_preference_needs_the_right_token(self):
		with self.assertRaises(frappe.PermissionError):
			self._confirm(self._confirmed(), token="wrong-token")

	def test_a_filter_dict_or_unknown_preference_is_refused(self):
		with self.assertRaises(frappe.PermissionError):
			self._confirm(self._confirmed(), preference={"status": "Subscribed"})
		with self.assertRaises(frappe.PermissionError):
			self._confirm(self._confirmed(), exists=False)

	def test_the_endpoint_does_not_return_the_address(self):
		with patch.object(prefs, "confirm", return_value="person@example.com"):
			self.assertIsNone(prefs.confirm_subscription("PREF-1", self.TOKEN))

	def test_a_wrong_token_is_still_refused_while_pending(self):
		doc = frappe._dict(status="Pending", confirmed_on=None, email="person@example.com", confirmation_hash="x" * 64,
			confirmation_expires_on="2099-01-01 00:00:00")
		with self.assertRaises(frappe.PermissionError):
			self._confirm(doc, token="wrong-token")
