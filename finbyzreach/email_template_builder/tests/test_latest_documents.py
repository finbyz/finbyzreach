"""EM-04: latest sales order and latest quotation merge fields."""
from __future__ import annotations

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from .. import latest_documents
from ..reference_fields import is_permitted_reference_path, link_target_doctype, reference_field_rows, resolve_linked_value


class LatestDocumentsTest(IntegrationTestCase):
	def setUp(self):
		frappe.local.latest_documents_cache = {}

	def test_the_picker_lists_both_fields_for_lead_contact_and_customer_only(self):
		for doctype in ("Lead", "Contact", "Customer"):
			names = {row["fieldname"]: row for row in reference_field_rows(doctype)}
			self.assertEqual(names["latest_sales_order"]["fieldtype"], "Link")
			self.assertEqual(names["latest_sales_order"]["options"], "Sales Order")
			self.assertEqual(names["latest_quotation"]["options"], "Quotation")
		self.assertNotIn("latest_sales_order", {row["fieldname"] for row in reference_field_rows("Opportunity")})

	def test_children_are_the_short_fixed_list(self):
		rows = latest_documents.virtual_child_rows("latest_sales_order")
		self.assertEqual([row["fieldname"] for row in rows], [f"latest_sales_order.{name}" for name in ("name", "transaction_date", "grand_total", "currency", "status", "delivery_date")])
		self.assertEqual(link_target_doctype("Customer", "latest_quotation"), "Quotation")

	def test_only_listed_fields_pass_the_field_check(self):
		self.assertTrue(is_permitted_reference_path("Customer", "latest_sales_order.grand_total"))
		self.assertTrue(is_permitted_reference_path("Lead", "latest_quotation.valid_till"))
		self.assertFalse(is_permitted_reference_path("Customer", "latest_sales_order.owner"))
		self.assertFalse(is_permitted_reference_path("Opportunity", "latest_sales_order.grand_total"))
		self.assertFalse(is_permitted_reference_path("Customer", "latest_sales_order.items.rate"))

	def test_values_are_formatted_and_blank_when_the_person_has_no_document(self):
		row = frappe._dict(name="SAL-ORD-1", transaction_date="2026-11-10", grand_total=12345.5, currency="CHF", status="To Deliver", delivery_date=None)
		with patch.object(latest_documents, "_latest_row", return_value=row):
			self.assertEqual(resolve_linked_value("Customer", "latest_sales_order.name", {"name": "C-1"}), ("SAL-ORD-1", True))
			total, valid = resolve_linked_value("Customer", "latest_sales_order.grand_total", {"name": "C-1"})
			self.assertTrue(valid)
			self.assertIn("12", total)
			self.assertIn("345", total)
			self.assertNotEqual(total, "12345.5")
			self.assertEqual(resolve_linked_value("Customer", "latest_sales_order.delivery_date", {"name": "C-1"}), ("", True))
			date, _ok = resolve_linked_value("Customer", "latest_sales_order.transaction_date", {"name": "C-1"})
			self.assertIn("2026", date)
		frappe.local.latest_documents_cache = {}
		with patch.object(latest_documents, "_latest_row", return_value=None):
			self.assertEqual(resolve_linked_value("Lead", "latest_quotation.name", {"name": "L-1"}), ("", True))

	def test_an_unlisted_field_or_unsupported_doctype_is_not_resolved(self):
		self.assertEqual(resolve_linked_value("Customer", "latest_sales_order.owner", {"name": "C-1"}), (None, False))

	def test_the_lookup_is_done_once_per_person_and_field_group(self):
		with patch.object(latest_documents, "_latest_row", return_value=frappe._dict(name="X", currency="CHF")) as lookup:
			resolve_linked_value("Customer", "latest_sales_order.name", {"name": "C-1"})
			resolve_linked_value("Customer", "latest_sales_order.status", {"name": "C-1"})
			self.assertEqual(lookup.call_count, 1)


class RecordOwnerFieldsTest(IntegrationTestCase):
	"""EM-04: the Megasol user assigned to the record, as merge fields with a fallback."""

	def setUp(self):
		frappe.local.latest_documents_cache = {}

	def test_record_owner_is_listed_first_for_lead_contact_and_customer(self):
		for doctype in ("Lead", "Contact", "Customer"):
			rows = reference_field_rows(doctype)
			self.assertEqual(rows[1]["fieldname"], "record_owner")
			self.assertEqual(rows[1]["options"], "User")
			self.assertIn("owner", rows[1]["label"].lower())
		self.assertEqual(link_target_doctype("Contact", "record_owner"), "User")
		children = [row["fieldname"] for row in latest_documents.virtual_child_rows("record_owner")]
		for field in ("full_name", "email", "phone"):
			self.assertIn(f"record_owner.{field}", children)
		self.assertTrue(is_permitted_reference_path("Lead", "record_owner.email"))
		self.assertFalse(is_permitted_reference_path("Lead", "record_owner.api_key"))

	def test_owner_source_per_doctype(self):
		calls = []

		def fake_get_value(doctype, name, field, *args, **kwargs):
			calls.append((doctype, field))
			return {"Lead": "lead.owner@example.com", "Customer": "manager@example.com"}.get(doctype)

		with patch.object(frappe.db, "get_value", side_effect=fake_get_value):
			self.assertEqual(latest_documents._owner_user("Lead", "L-1"), "lead.owner@example.com")
			self.assertEqual(latest_documents._owner_user("Customer", "C-1"), "manager@example.com")
		self.assertIn(("Lead", "lead_owner"), calls)
		self.assertIn(("Customer", "account_manager"), calls)

	def test_values_resolve_and_are_blank_without_an_owner(self):
		owner = frappe._dict(full_name="Anna Muster", first_name="Anna", last_name="Muster", email="anna@example.com", phone="+41 31 000 00 00", mobile_no="")
		with patch.object(latest_documents, "_owner_row", return_value=owner):
			self.assertEqual(resolve_linked_value("Lead", "record_owner.full_name", {"name": "L-1"}), ("Anna Muster", True))
			self.assertEqual(resolve_linked_value("Lead", "record_owner.email", {"name": "L-1"}), ("anna@example.com", True))
		frappe.local.latest_documents_cache = {}
		with patch.object(latest_documents, "_owner_user", return_value=""):
			self.assertEqual(resolve_linked_value("Customer", "record_owner.full_name", {"name": "C-1"}), ("", True))

	def test_phone_falls_back_to_mobile(self):
		user = frappe._dict(full_name="A", first_name="A", last_name="", email="a@example.com", phone="", mobile_no="+41 79 000 00 00", enabled=1)
		with patch.object(latest_documents, "_owner_user", return_value="a@example.com"), patch.object(frappe.db, "get_value", return_value=user):
			self.assertEqual(latest_documents._owner_row("Lead", "L-1")["phone"], "+41 79 000 00 00")
