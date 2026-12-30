"""Segments on sales documents with rolling dates, product, status and the primary contact option."""
import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, getdate, nowdate

from finbyzreach import segment_service as service
from finbyzreach.segment_documents import document_text

ITEM = "ZZTEST Seg Item"
OTHER_ITEM = "ZZTEST Seg Other"


class TestSegmentDocuments(IntegrationTestCase):
    def setUp(self):
        super().setUp()
        frappe.set_user("Administrator")
        group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
        for code in (ITEM, OTHER_ITEM):
            frappe.get_doc({"doctype": "Item", "name": code, "item_code": code, "item_name": code,
                            "item_group": group, "stock_uom": "Nos"}).db_insert()
        self.buyer, self.primary, self.old = (self._row("Contact", tag, first_name=tag) for tag in ("Buyer", "Primary", "Old"))
        self.customer = self._row("Customer", "Co", customer_name="ZZTEST Seg Co", customer_primary_contact=self.primary)
        self.ours = {self.buyer, self.primary, self.old}

    def tearDown(self):
        frappe.db.rollback()
        super().tearDown()

    def _row(self, doctype, tag, **values):
        name = f"ZZTEST Seg {tag}"
        frappe.get_doc({"doctype": doctype, "name": name, **values}).db_insert()
        return name

    def _document(self, doctype, tag, contact=None, item=ITEM, status="Draft", docstatus=0, **age):
        date = getdate(add_to_date(nowdate(), **age)) if age else getdate()
        values = {"contact_person": contact, "status": status, "docstatus": docstatus}
        values.update({"party_name": self.customer, "quotation_to": "Customer"} if doctype == "Quotation" else {"customer": self.customer})
        values["posting_date" if doctype in ("Delivery Note", "Sales Invoice") else "transaction_date"] = date
        name = self._row(doctype, tag, **values)
        frappe.get_doc({"doctype": f"{doctype} Item", "name": f"{name} row", "parent": name, "parenttype": doctype,
                        "parentfield": "items", "idx": 1, "item_code": item}).db_insert()

    def _members(self, audience="Contact", **node):
        node = {"kind": "document", "doctype": "Sales Order", "field": "transaction_date", "comparison": "within_last",
                "amount": 6, "unit": "months", **node}
        table = frappe.qb.DocType(audience)
        condition = service.expression_condition(audience, {"operator": "AND", "conditions": [node]})
        found = set(frappe.qb.from_(table).select(table.name).where(condition).run(pluck=True))
        return found & (self.ours | {self.customer})

    def test_bought_a_product_in_the_last_six_months(self):
        self._document("Sales Order", "SO new", self.buyer, months=-5)
        self._document("Sales Order", "SO old", self.old, months=-7)
        self._document("Sales Order", "SO other", self.primary, item=OTHER_ITEM)
        self.assertEqual(self._members(item_code=ITEM), {self.buyer})
        self.assertEqual(self._members(item_code=ITEM, comparison="older_than"), {self.old})

    def test_every_document_type(self):
        for doctype, field in (("Quotation", "transaction_date"), ("Delivery Note", "posting_date"), ("Sales Invoice", "posting_date")):
            self._document(doctype, f"{doctype} new", self.buyer, days=-3)
            self.assertEqual(self._members(doctype=doctype, field=field, item_code=ITEM), {self.buyer}, doctype)
            self.assertEqual(self._members("Customer", doctype=doctype, field=field, item_code=ITEM), {self.customer}, doctype)

    def test_the_primary_contact_only_for_documents_without_a_person(self):
        self._document("Sales Order", "SO nobody")
        self.assertEqual(self._members(item_code=ITEM), set())
        self.assertEqual(self._members(item_code=ITEM, use_primary_contact=1), {self.primary})
        frappe.db.set_value("Sales Order", "ZZTEST Seg SO nobody", "contact_person", self.buyer)
        self.assertEqual(self._members(item_code=ITEM, use_primary_contact=1), {self.buyer})

    def test_no_primary_contact_adds_nobody(self):
        self._document("Sales Order", "SO nobody")
        frappe.db.set_value("Customer", self.customer, "customer_primary_contact", None)
        self.assertEqual(self._members(item_code=ITEM, use_primary_contact=1), set())

    def test_cancelled_documents_are_left_out_unless_chosen(self):
        self._document("Sales Order", "SO cancelled", self.buyer, status="Cancelled", docstatus=2)
        self.assertEqual(self._members(item_code=ITEM), set())
        self.assertEqual(self._members(item_code=ITEM, status="Cancelled"), {self.buyer})

    def test_date_and_product_must_be_on_the_same_document(self):
        self._document("Sales Order", "SO old", self.buyer, months=-7)
        self._document("Sales Order", "SO other", self.buyer, item=OTHER_ITEM)
        self.assertEqual(self._members(item_code=ITEM), set())

    def test_unknown_choices_are_refused(self):
        for wrong in ({"doctype": "User"}, {"field": "owner"}, {"status": "Nonsense"}, {"amount": 0}, {"comparison": "x"}):
            with self.assertRaises(frappe.ValidationError):
                self._members(**wrong)
        with self.assertRaises(frappe.ValidationError):
            self._members("Lead")

    def test_change_log_text(self):
        text = document_text({"doctype": "Sales Order", "field": "transaction_date", "comparison": "within_last",
                              "amount": 6, "unit": "months", "item_code": ITEM, "use_primary_contact": 1})
        self.assertIn(ITEM, text)
        self.assertIn("6", text)
