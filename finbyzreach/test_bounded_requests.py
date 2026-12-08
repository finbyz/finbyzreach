"""Requests that used to do unbounded work now batch it."""
from unittest import TestCase
from unittest.mock import patch

import frappe

from finbyzreach import segment_service
from finbyzreach.email_template_builder import languages


class TestBoundedRequests(TestCase):
	def test_purge_segment_rows_deletes_in_batches_until_empty(self):
		remaining = {"Reach Segment Member": 3}
		calls = []

		def sql(query, *args, **kwargs):
			calls.append(query)
			table = query.split("`")[1].replace("tab", "", 1)
			if query.startswith("DELETE"):
				remaining[table] = max(remaining.get(table, 0) - 1, 0)
				return None
			return [(1,)] if remaining.get(table) else []

		with patch.object(frappe.db, "sql", side_effect=sql), patch.object(frappe.db, "commit") as commit:
			segment_service.purge_segment_rows("SEG", commit=True)
		deletes = [query for query in calls if query.startswith("DELETE")]
		self.assertEqual(sum("`tabReach Segment Member`" in query for query in deletes), 3)
		self.assertTrue(all(f"LIMIT {segment_service.PURGE_BATCH}" in query for query in deletes))
		self.assertTrue(commit.called)

	def test_email_usage_reads_workflow_versions_once(self):
		versions = [frappe._dict(workflow="WF-1", graph_json='{"template": "Welcome"}')]
		reads = []

		def get_all(doctype, **kwargs):
			reads.append(doctype)
			return versions

		with patch.object(languages, "_", side_effect=lambda value: value), \
			patch.object(frappe.db, "exists", return_value=True), \
			patch.object(frappe, "has_permission", return_value=True), \
			patch.object(frappe, "get_all", side_effect=get_all), \
			patch.object(frappe, "get_list", side_effect=lambda doctype, **kw: (
				["Welcome", "Other"] if doctype == "Email Template" and kw.get("pluck")
				else [frappe._dict(name="WF-1", title="Onboarding")] if doctype == "Automation Workflow" else [])):
			result = languages.email_usage('["Welcome", "Other"]')
		self.assertEqual(reads.count("Automation Workflow Version"), 1)
		self.assertEqual(result["Welcome"]["used_in"], [{"kind": "workflow", "name": "WF-1", "title": "Onboarding"}])
		self.assertEqual(result["Other"]["used_in"], [])
