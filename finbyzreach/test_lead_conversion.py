"""No database: the reads are replaced."""

import unittest
from unittest.mock import MagicMock, patch

import frappe

from finbyzreach import lead_conversion


class TestLeadConversion(unittest.TestCase):
	def converted(self, customers=(), quotations=(), ordered=()):
		rows = {
			"Customer": list(customers),
			"Quotation": [frappe._dict(name=q, party_name=lead) for q, lead in quotations],
			"Sales Order Item": list(ordered),
		}
		with patch.object(lead_conversion.frappe, "get_all", side_effect=lambda doctype, **kw: rows[doctype]):
			return lead_conversion.converted_leads(["L1", "L2", None])

	def test_customer_or_order_makes_a_lead_a_customer(self):
		self.assertEqual(self.converted(), set())
		self.assertEqual(self.converted(customers=["L1"]), {"L1"})
		self.assertEqual(self.converted(quotations=[("Q1", "L2")]), set())
		self.assertEqual(self.converted(quotations=[("Q1", "L2")], ordered=["Q1"]), {"L2"})

	def test_only_plain_email_campaigns_are_stopped(self):
		rows = [frappe._dict(name="E1", campaign_name="Plain"), frappe._dict(name="E2", campaign_name="Studio")]
		db = MagicMock()
		with (
			patch.object(lead_conversion.frappe, "get_all", return_value=rows) as get_all,
			patch.object(lead_conversion.frappe, "db", db),
			patch("finbyzreach.email_marketing._is_email_broadcast", side_effect=lambda name: name == "Studio"),
		):
			lead_conversion.stop_email_campaigns(["L1"])
		self.assertEqual(get_all.call_args.kwargs["filters"]["email_campaign_for"], "Lead")
		db.set_value.assert_called_once_with("Email Campaign", "E1", "status", "Unsubscribed")
