"""CS-07: the Lead and Contact lists show and filter the subscriptions of the primary email address."""
import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach import subscription_columns as columns
from finbyzreach import subscription_preferences as preferences

SHORT = "ZZ Column"
LONG = "ZZ Column Mails"
TOPIC = "ZZ Column Topic"
EMAIL = "zz-columns@example.com"
OTHER = "zz-columns-other@example.com"
SUBSCRIBED = columns.FIELDS["Subscribed"]
UNSUBSCRIBED = columns.FIELDS["Unsubscribed"]


class TestSubscriptionColumns(IntegrationTestCase):
	def setUp(self):
		columns.ensure_fields()
		for name, category in ((SHORT, "Mailing Type"), (LONG, "Mailing Type"), (TOPIC, "Topic")):
			if not frappe.db.exists("Subscription Topic", name):
				frappe.get_doc({"doctype": "Subscription Topic", "topic_name": name, "category": category,
					"consent_required": int(category == "Mailing Type")}).insert(ignore_permissions=True)
		self.contact = self._contact("ZZ Columns", EMAIL)

	def tearDown(self):
		frappe.db.rollback()

	def _contact(self, first_name, *emails):
		return frappe.get_doc({"doctype": "Contact", "first_name": first_name,
			"email_ids": [{"email_id": email, "is_primary": int(index == 0)} for index, email in enumerate(emails)],
		}).insert(ignore_permissions=True)

	def _value(self, doc, fieldname=SUBSCRIBED):
		return frappe.db.get_value(doc.doctype, doc.name, fieldname) or ""

	def _save(self, topic, status, email=EMAIL):
		preferences._save(email, topic, status, "Test")

	def test_a_change_reaches_every_record_with_the_address(self):
		twin = self._contact("ZZ Columns Twin", EMAIL)
		modified = frappe.db.get_value("Contact", self.contact.name, "modified")
		self._save(LONG, "Subscribed")
		self._save(TOPIC, "Subscribed")
		for doc in (self.contact, twin):
			self.assertEqual(self._value(doc), f";{LONG};{TOPIC};")
		self.assertEqual(frappe.db.get_value("Contact", self.contact.name, "modified"), modified)
		self._save(LONG, "Unsubscribed")
		self.assertEqual(self._value(self.contact), f";{TOPIC};")
		self.assertEqual(self._value(self.contact, UNSUBSCRIBED), f";{LONG};")

	def test_pending_is_in_neither_column(self):
		self._save(LONG, "Pending")
		self.assertEqual(self._value(self.contact), "")
		self.assertEqual(self._value(self.contact, UNSUBSCRIBED), "")

	def test_only_the_primary_address_counts(self):
		self._save(LONG, "Subscribed", OTHER)
		both = self._contact("ZZ Columns Both", EMAIL, OTHER)
		self.assertEqual(self._value(both), "")
		for row in both.email_ids:
			row.is_primary = int(row.email_id == OTHER)
		both.save(ignore_permissions=True)
		self.assertEqual(self._value(both), f";{LONG};")

	def test_a_stale_form_cannot_write_an_old_value(self):
		stale = frappe.get_doc("Contact", self.contact.name)
		self._save(LONG, "Subscribed")
		stale.set(SUBSCRIBED, ";Made up;")
		stale.save(ignore_permissions=True)
		self.assertEqual(self._value(self.contact), f";{LONG};")

	def test_a_new_lead_gets_the_known_subscriptions(self):
		self._save(LONG, "Subscribed")
		lead = frappe.get_doc({"doctype": "Lead", "first_name": "ZZ Columns", "email_id": EMAIL})
		columns.set_on_record(lead)
		self.assertEqual(lead.get(SUBSCRIBED), f";{LONG};")

	def test_filters_match_one_option_exactly(self):
		short = self._contact("ZZ Columns Short", OTHER)
		self._save(LONG, "Subscribed")
		self._save(SHORT, "Subscribed", OTHER)
		found = lambda operator, option: set(frappe.get_list("Contact", pluck="name", limit_page_length=0,
			filters=[["name", "in", [self.contact.name, short.name]], [SUBSCRIBED, operator, f"%;{option};%"]]))
		self.assertEqual(found("like", SHORT), {short.name})
		self.assertEqual(found("like", LONG), {self.contact.name})
		# Also finds records whose field is empty or NULL.
		frappe.db.set_value("Contact", short.name, SUBSCRIBED, None)
		self.assertEqual(found("not like", LONG), {short.name})

	def test_a_name_with_like_characters_matches_only_itself(self):
		special, similar = "ZZ 100% A_B", "ZZ 100x AxB"
		for name in (special, similar):
			frappe.get_doc({"doctype": "Subscription Topic", "topic_name": name, "category": "Topic"}).insert(ignore_permissions=True)
		other = self._contact("ZZ Columns Other", OTHER)
		self._save(special, "Subscribed")
		self._save(similar, "Subscribed", OTHER)
		# The value subscription_list.js sends.
		found = frappe.get_list("Contact", pluck="name", filters=[
			["name", "in", [self.contact.name, other.name]], [SUBSCRIBED, "like", "%;ZZ 100\\% A\\_B;%"]])
		self.assertEqual(found, [self.contact.name])

	def test_a_separator_in_a_name_does_not_split_it(self):
		frappe.get_doc({"doctype": "Subscription Topic", "topic_name": "ZZ A;B", "category": "Topic"}).insert(ignore_permissions=True)
		self._save("ZZ A;B", "Subscribed")
		self.assertEqual(self._value(self.contact), ";ZZ A,B;")

	def test_a_corrected_address_clears_the_old_record(self):
		other = self._contact("ZZ Columns Other", OTHER)
		self._save(LONG, "Subscribed")
		preference = frappe.get_doc(columns.PREFERENCE, preferences.preference_name(EMAIL, LONG))
		preference.email = OTHER
		preference.save(ignore_permissions=True)
		self.assertEqual(self._value(self.contact), "")
		self.assertEqual(self._value(other), f";{LONG};")

	def test_a_deleted_preference_leaves_the_column(self):
		self._save(LONG, "Subscribed")
		frappe.delete_doc(columns.PREFERENCE, preferences.preference_name(EMAIL, LONG), ignore_permissions=True, force=True)
		self.assertEqual(self._value(self.contact), "")

	def test_rebuild_repairs_and_hides_disabled_options(self):
		self._save(LONG, "Subscribed")
		frappe.db.set_value("Contact", self.contact.name, SUBSCRIBED, "")
		self.assertGreaterEqual(columns.rebuild(), 1)
		self.assertEqual(self._value(self.contact), f";{LONG};")
		self.assertEqual(columns.rebuild(), 0)
		frappe.db.set_value("Subscription Topic", LONG, "disabled", 1)
		columns.rebuild()
		self.assertEqual(self._value(self.contact), "")
