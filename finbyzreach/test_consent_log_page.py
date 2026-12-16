"""Consent log and address check of the Subscriptions & consent page (Kaya, UAT retest 15.12.2026)."""
import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach.finbyzreach.page.subscriptions_consent import subscriptions_consent as page

EMAIL = "zz-consent-log@example.com"


class TestConsentLogPage(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def _event(self, source, topic="Transactional", status="Subscribed", version=None):
		frappe.get_doc({"doctype": "Email Subscription Event", "email": EMAIL, "subscription_topic": topic, "status": status,
			"source": source, "event_time": frappe.utils.now_datetime(), "consent_version": version, "consent_text": "I agree" if version else None}).insert(ignore_permissions=True)

	def test_desk_and_import_sources_are_grouped(self):
		self.assertEqual(page.source_group("Desk: Lead CRM-LEAD-2026-00061"), "Manual (Desk)")
		self.assertEqual(page.source_group("Desk: resend confirmation"), "Manual (Desk)")
		self.assertEqual(page.source_group("Import OPTIN-00001 (2026-11-23): Website"), "Import")
		self.assertEqual(page.source_group("Public registration"), "Public registration")

	def test_the_filter_lists_groups_once_and_filters_by_them(self):
		for source in ("Desk: Lead L-1", "Desk: Contact C-2", "Import OPTIN-9 (2026-12-01): Fair", "Public registration"):
			self._event(source)
		options = page._source_options()
		self.assertEqual(options.count("Manual (Desk)"), 1)
		self.assertEqual(options.count("Import"), 1)
		self.assertIn("Public registration", options)
		self.assertFalse([option for option in options if option.startswith(("Desk: ", "Import "))])
		rows = page.consent_log(search=EMAIL, source="Manual (Desk)")["rows"]
		self.assertCountEqual([row.source for row in rows], ["Desk: Lead L-1", "Desk: Contact C-2"])
		self.assertEqual({row.source_group for row in rows}, {"Manual (Desk)"})
		exact = page.consent_log(search=EMAIL, source="Public registration")["rows"]
		self.assertEqual([row.source for row in exact], ["Public registration"])

	def test_a_desk_source_links_to_its_record(self):
		self._event("Desk: Lead CRM-LEAD-2026-00061")
		row = page.consent_log(search=EMAIL)["rows"][0]
		self.assertEqual(row.source_record, {"doctype": "Lead", "name": "CRM-LEAD-2026-00061"})
		self.assertIsNone(page._desk_record("Desk: resend confirmation"))
		self.assertIsNone(page._desk_record("Public registration"))

	def test_the_text_version_shows_the_type_and_date_with_the_text(self):
		self._event("Public registration", version="2026-09-25 07:51:01.967098")
		self._event("Email unsubscribe link", status="Unsubscribed")
		rows = {row.source: row for row in page.consent_log(search=EMAIL)["rows"]}
		self.assertEqual(rows["Public registration"].version_label, "Transactional · 2026-09-25 07:51")
		self.assertEqual(rows["Public registration"].consent_text, "I agree")
		self.assertEqual(rows["Email unsubscribe link"].version_label, "")

	def test_address_check_shows_no_subscription_needed_and_the_topics(self):
		topic = frappe.get_doc({"doctype": "Subscription Topic", "topic_name": "ZZ Check Topic", "category": "Topic"}).insert(ignore_permissions=True)
		rows = {row["name"]: row for row in page.address_preview(EMAIL)}
		self.assertEqual(rows["Transactional"]["status"], "No subscription needed")
		self.assertIsNone(rows["Transactional"]["reason"])
		self.assertEqual(rows[topic.name]["category"], "Topic")
		self.assertEqual(rows[topic.name]["status"], "Not chosen")
		self.assertIsNone(rows[topic.name]["reason"])
		for row in rows.values():
			if row["category"] == "Mailing Type" and row["status"] == "Not subscribed":
				self.assertTrue(frappe.db.get_value("Subscription Topic", row["name"], "consent_required"))
