"""Topics are preferences only: Subscribed or Unsubscribed, never Pending or Expired (Kaya, UAT retest 15.12.2026)."""
import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach import subscription_preferences as preferences

TOPIC = "ZZ State Topic"
MAILING_TYPE = "ZZ State Mailing Type"
EMAIL = "zz-topic-state@example.com"


class TestTopicStates(IntegrationTestCase):
	def setUp(self):
		for name, category in ((TOPIC, "Topic"), (MAILING_TYPE, "Mailing Type")):
			if not frappe.db.exists("Subscription Topic", name):
				frappe.get_doc({"doctype": "Subscription Topic", "topic_name": name, "category": category}).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.db.rollback()

	def _row(self, topic, status):
		"""A legacy row, written without validation as old versions left them."""
		doc = frappe.get_doc({"doctype": "Email Subscription Preference", "email": EMAIL, "subscription_topic": topic, "status": status})
		doc.flags.ignore_validate = True
		doc.insert(ignore_permissions=True)
		return doc.name

	def test_saving_a_topic_never_stores_pending_or_expired(self):
		self.assertIsNone(preferences._save(EMAIL, TOPIC, "Expired", "Scheduler"))
		doc = preferences._save(EMAIL, TOPIC, "Pending", "Preference center")
		self.assertEqual(doc.status, "Subscribed")
		self.assertEqual(frappe.db.get_value("Email Subscription Preference", doc.name, "status"), "Subscribed")

	def test_desk_cannot_set_a_topic_to_pending_or_expired(self):
		for status in ("Pending", "Expired"):
			doc = frappe.get_doc({"doctype": "Email Subscription Preference", "email": EMAIL, "subscription_topic": TOPIC, "status": status})
			with self.assertRaises(frappe.ValidationError):
				doc.insert(ignore_permissions=True)

	def test_a_mailing_type_still_has_pending(self):
		doc = frappe.get_doc({"doctype": "Email Subscription Preference", "email": EMAIL, "subscription_topic": MAILING_TYPE, "status": "Pending"})
		doc.insert(ignore_permissions=True)
		self.assertEqual(doc.status, "Pending")

	def test_patch_moves_old_topic_rows_and_logs_them(self):
		from finbyzreach.patches.v1_0 import topics_subscribed_or_unsubscribed as patch_module

		pending = self._row(TOPIC, "Pending")
		other = frappe.get_doc({"doctype": "Subscription Topic", "topic_name": TOPIC + " 2", "category": "Topic"}).insert(ignore_permissions=True)
		expired = frappe.get_doc({"doctype": "Email Subscription Preference", "email": EMAIL, "subscription_topic": other.name, "status": "Expired"})
		expired.flags.ignore_validate = True
		expired.insert(ignore_permissions=True)
		kept = frappe.get_doc({"doctype": "Email Subscription Preference", "email": EMAIL, "subscription_topic": MAILING_TYPE, "status": "Pending"}).insert(ignore_permissions=True)

		patch_module.execute()

		self.assertEqual(frappe.db.get_value("Email Subscription Preference", pending, "status"), "Subscribed")
		self.assertEqual(frappe.db.get_value("Email Subscription Preference", expired.name, "status"), "Unsubscribed")
		self.assertEqual(frappe.db.get_value("Email Subscription Preference", kept.name, "status"), "Pending")
		events = frappe.get_all("Email Subscription Event", filters={"email": EMAIL, "source": patch_module.SOURCE}, pluck="status")
		self.assertCountEqual(events, ["Subscribed", "Unsubscribed"])
