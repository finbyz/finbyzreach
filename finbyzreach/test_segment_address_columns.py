from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach import segments


class TestSegmentAddressColumns(IntegrationTestCase):
	def test_contact_rows_get_the_address_of_the_linked_address(self):
		def get_all(doctype, **kwargs):
			if doctype == "Contact":
				return [frappe._dict(name="C-1", address="ADDR-1"), frappe._dict(name="C-2", address=None)]
			if doctype == "Dynamic Link":
				return [frappe._dict(parent="ADDR-2", link_name="C-2")]
			return []

		addresses = [
			frappe._dict(name="ADDR-1", address_line1="Bahnhofstrasse 1", pincode="3000", city="Bern", country="Switzerland"),
			frappe._dict(name="ADDR-2", address_line1="Hauptstrasse 2", pincode="8000", city="Zurich", country="Switzerland"),
		]
		rows = [frappe._dict(name="C-1", full_name="Anna"), frappe._dict(name="C-2", full_name="Beat")]

		def get_list(doctype, **kwargs):
			return addresses if doctype == "Address" else rows

		with patch.object(segments.frappe, "get_all", side_effect=get_all), \
				patch.object(segments.frappe, "get_list", side_effect=get_list), \
				patch.object(segments.frappe, "get_meta") as get_meta:
			get_meta.return_value.get_field.return_value = True
			result = segments.fetch_rows("Contact", ["C-1", "C-2"], ["name", "full_name", "_address_city", "_address_pincode"])
		self.assertEqual([(row.name, row["_address_city"], row["_address_pincode"]) for row in result],
			[("C-1", "Bern", "3000"), ("C-2", "Zurich", "8000")])

	def test_a_contact_without_any_address_has_empty_address_columns(self):
		rows = [frappe._dict(name="C-3", full_name="Cara")]
		with patch.object(segments.frappe, "get_all", return_value=[]), \
				patch.object(segments.frappe, "get_list", return_value=rows), \
				patch.object(segments.frappe, "get_meta") as get_meta:
			get_meta.return_value.get_field.return_value = False
			result = segments.fetch_rows("Contact", ["C-3"], ["full_name", "_address_city"])
		self.assertIsNone(result[0]["_address_city"])

	def test_lead_keeps_its_own_address_fields(self):
		self.assertFalse(segments.address_columns_available("Lead"))
