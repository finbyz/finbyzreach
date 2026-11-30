"""Segment open items of 30.11.2026: SEG-13 address filters, SEG-22 e-mail search, SEG-28 backfill,
SEG-37 column labels, EM-36 activity by e-mail and workflow."""
import json

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from finbyzreach import segment_service as service


def _hash():
	return frappe.generate_hash(length=6)


def _members(doctype, node, ours):
	table = frappe.qb.DocType(doctype)
	condition = service.expression_condition(doctype, {"operator": "AND", "conditions": [node]})
	return set(frappe.qb.from_(table).select(table.name).where(condition).run(pluck=True)) & ours


def _address(country, *links):
	return frappe.get_doc({
		"doctype": "Address", "address_title": f"ZZTEST {_hash()}", "address_type": "Billing",
		"address_line1": "Street 1", "city": "Bern", "country": country,
		"links": [{"link_doctype": dt, "link_name": name} for dt, name in links],
	}).insert(ignore_permissions=True)


def _lead(tag):
	lead = frappe.get_doc({"doctype": "Lead", "first_name": f"ZZTEST Open {tag}",
		"email_id": f"zztest-open-{tag.lower()}-{_hash()}@example.com"})
	lead.flags.skip_automation = True
	return lead.insert(ignore_permissions=True)


def _country_node(country, quantifier="any"):
	return {"kind": "related", "doctype": "Address", "quantifier": quantifier,
		"filters": [[["Address", "country", "=", country]]]}


class TestAddressSegmentFilter(IntegrationTestCase):
	"""SEG-13: "country" finds the record's address country, also the company's for a Contact."""

	def setUp(self):
		frappe.set_user("Administrator")
		for country in ("Switzerland", "Germany"):
			if not frappe.db.exists("Country", country):
				self.skipTest(f"Country {country} is missing")

	def tearDown(self):
		frappe.db.rollback()

	def test_lead_address_country_any_and_all(self):
		swiss, german, both, none = (_lead(t) for t in ("Swiss", "German", "Both", "None"))
		_address("Switzerland", ("Lead", swiss.name))
		_address("Germany", ("Lead", german.name))
		_address("Switzerland", ("Lead", both.name))
		_address("Germany", ("Lead", both.name))
		ours = {swiss.name, german.name, both.name, none.name}
		self.assertEqual(_members("Lead", _country_node("Switzerland"), ours), {swiss.name, both.name})
		self.assertEqual(_members("Lead", _country_node("Switzerland", "all"), ours), {swiss.name})

	def test_contact_uses_its_main_customers_address(self):
		if not frappe.get_meta("Contact").has_field("custom_reach_main_customer"):
			self.skipTest("Contacts have no main customer field on this site")
		customer = frappe.get_doc({"doctype": "Customer", "customer_name": f"ZZTEST Company {_hash()}",
			"customer_type": "Company"}).insert(ignore_permissions=True)
		contact = frappe.get_doc({"doctype": "Contact", "first_name": f"ZZTEST Person {_hash()}",
			"links": [{"link_doctype": "Customer", "link_name": customer.name}]}).insert(ignore_permissions=True)
		other = frappe.get_doc({"doctype": "Contact", "first_name": f"ZZTEST Other {_hash()}"}).insert(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Contact", contact.name, "custom_reach_main_customer"), customer.name)
		_address("Switzerland", ("Customer", customer.name))
		ours = {contact.name, other.name}
		self.assertEqual(_members("Contact", _country_node("Switzerland"), ours), {contact.name})
		self.assertEqual(_members("Contact", _country_node("Germany"), ours), set())
		self.assertEqual(_members("Customer", _country_node("Switzerland"), {customer.name}), {customer.name})

	def test_address_is_not_offered_for_opportunities(self):
		with self.assertRaises(frappe.ValidationError):
			service.related_condition("Opportunity", _country_node("Switzerland"))

	def test_segment_with_address_filter_saves(self):
		lead = _lead("Saved")
		_address("Switzerland", ("Lead", lead.name))
		segment = frappe.get_doc({"doctype": "Reach Segment", "segment_name": f"ZZTEST Swiss {_hash()}",
			"audience_doctype": "Lead", "segment_type": "Active", "filter_groups_json": "[]",
			"filter_expression_json": json.dumps({"operator": "OR", "conditions": [_country_node("Switzerland")]})}).insert()
		self.assertIn(lead.name, service.member_names(segment))


class TestMemberSearchByEmail(IntegrationTestCase):
	"""SEG-22: the member search also matches the e-mail address."""

	def tearDown(self):
		frappe.db.rollback()

	def test_preview_search_finds_email(self):
		from finbyzreach import segments

		frappe.set_user("Administrator")
		lead = _lead("Search")
		segment = frappe.get_doc({"doctype": "Reach Segment", "segment_name": f"ZZTEST Search {_hash()}",
			"audience_doctype": "Lead", "segment_type": "Active",
			"filter_groups_json": json.dumps([[["Lead", "name", "=", lead.name]]])}).insert()
		local_part = lead.email_id.split("@")[0]
		result = segments.preview_segment_page(segment_name=segment.name, search=local_part)
		self.assertEqual([row.name for row in result["rows"]], [lead.name])
		self.assertEqual(result["count"], 1)
		self.assertFalse(segments.preview_segment_page(segment_name=segment.name, search="zz-no-such-mail")["rows"])

	def test_email_groups_field_is_hidden(self):
		self.assertTrue(frappe.get_meta("Reach Segment").get_field("exclude_email_groups_json").hidden)


class TestSegmentColumnLabels(IntegrationTestCase):
	"""SEG-37: the column and export choosers get labels, not field names."""

	def tearDown(self):
		frappe.db.rollback()

	def test_segment_columns_returns_labels(self):
		from finbyzreach import segments

		frappe.set_user("Administrator")
		segment = frappe.get_doc({"doctype": "Reach Segment", "segment_name": f"ZZTEST Columns {_hash()}",
			"audience_doctype": "Lead", "segment_type": "Static"}).insert()
		fields = {row["value"]: row["label"] for row in segments.segment_columns(segment.name)["fields"]}
		self.assertEqual(fields["name"], "ID")
		self.assertEqual(fields["mobile_no"], frappe.get_meta("Lead").get_label("mobile_no"))
		self.assertNotEqual(fields["mobile_no"], "mobile_no")


class TestDefinitionChangeBackfill(IntegrationTestCase):
	"""SEG-28: older segments get a "Last Definition Change"."""

	def tearDown(self):
		frappe.db.rollback()

	def test_backfill_uses_creation_and_is_idempotent(self):
		from finbyzreach.patches.v1_0 import backfill_segment_definition_change as patch

		frappe.set_user("Administrator")
		segment = frappe.get_doc({"doctype": "Reach Segment", "segment_name": f"ZZTEST Backfill {_hash()}",
			"audience_doctype": "Lead", "segment_type": "Static"}).insert()
		frappe.db.set_value("Reach Segment", segment.name, {"last_definition_change": None,
			"last_definition_changed_by": None}, update_modified=False)
		patch.execute()
		row = frappe.db.get_value("Reach Segment", segment.name,
			["last_definition_change", "last_definition_changed_by", "creation", "owner"], as_dict=True)
		self.assertIsNotNone(row.last_definition_change)
		self.assertEqual(row.last_definition_changed_by, row.owner)
		frappe.db.set_value("Reach Segment", segment.name, "last_definition_change", "2020-01-01 10:00:00", update_modified=False)
		patch.execute()
		self.assertEqual(str(frappe.db.get_value("Reach Segment", segment.name, "last_definition_change")), "2020-01-01 10:00:00")


class TestActivityByEmail(IntegrationTestCase):
	"""EM-36: "opened e-mail X in the last 30 days", for workflow and campaign e-mails."""

	def setUp(self):
		frappe.set_user("Administrator")
		if not frappe.db.table_exists("Email Tracking Event"):
			self.skipTest("Email tracking is not installed")
		self.template = frappe.get_doc({"doctype": "Email Template", "name": f"ZZTEST Mail {_hash()}",
			"subject": "Hello", "response": "Hello"}).insert(ignore_permissions=True)
		self.other = frappe.get_doc({"doctype": "Email Template", "name": f"ZZTEST Other {_hash()}",
			"subject": "Other", "response": "Other"}).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.db.rollback()

	def _workflow_open(self, lead, template):
		communication = frappe.get_doc({"doctype": "Communication", "communication_type": "Automated Message",
			"communication_medium": "Email", "sent_or_received": "Sent", "subject": "ZZTEST wf", "content": "x",
			"reference_doctype": "Lead", "reference_name": lead.name, "email_template": template}).insert(ignore_permissions=True)
		frappe.get_doc({"doctype": "Email Tracking Event", "event_type": "Opened", "event_time": now_datetime(),
			"communication": communication.name}).insert(ignore_permissions=True)

	def test_opened_specific_workflow_email(self):
		opened, other, quiet = _lead("Opened"), _lead("OtherMail"), _lead("Quiet")
		self._workflow_open(opened, self.template.name)
		self._workflow_open(other, self.other.name)
		ours = {opened.name, other.name, quiet.name}
		node = {"kind": "activity", "event": "Opened", "days": 30, "email_template": self.template.name}
		self.assertEqual(_members("Lead", node, ours), {opened.name})
		self.assertEqual(_members("Lead", {**node, "source": "workflow"}, ours), {opened.name})
		self.assertEqual(_members("Lead", {**node, "source": "campaign"}, ours), set())
		self.assertEqual(_members("Lead", {"kind": "activity", "event": "Opened", "days": 30, "source": "workflow"}, ours),
			{opened.name, other.name})
		self.assertEqual(_members("Lead", {**node, "event": "Clicked"}, ours), set())

	def test_invalid_source_and_unknown_email_are_rejected(self):
		for node in ({"kind": "activity", "event": "Opened", "days": 30, "source": "sms"},
					{"kind": "activity", "event": "Opened", "days": 30, "email_template": "ZZTEST does not exist"}):
			with self.subTest(node=node), self.assertRaises(frappe.ValidationError):
				service.activity_condition("Lead", node)

	def test_changelog_names_the_email(self):
		from finbyzreach.segment_changelog import activity_text

		text = activity_text({"event": "Opened", "days": 30, "email_template": "Welcome", "source": "workflow"})
		self.assertIn("Welcome", text)
		self.assertIn("workflow", text)
		self.assertIn("30", text)
