"""Requests that used to do unbounded work now batch it."""
from unittest import TestCase
from unittest.mock import patch

import frappe

from finbyzreach import marketing_actions, segment_service, workflow_email_stats
from finbyzreach.email_template_builder import languages


class TestBoundedRequests(TestCase):
	def test_email_sendings_fetches_one_readable_campaign_per_template(self):
		campaign = frappe._dict(name="CAMP", campaign_name="Newsletter", custom_broadcast_status="Draft")
		with (
			patch.object(frappe, "has_permission", return_value=True),
			patch.object(frappe, "get_list", side_effect=[["Email A", "Email B"], [campaign], []]) as get_list,
		):
			result = marketing_actions.email_sendings(["Email A", "Email B"])
		self.assertEqual(result["Email A"]["campaign"], "CAMP")
		self.assertIsNone(result["Email B"])
		self.assertEqual(
			[(call.kwargs["filters"]["custom_email_template"], call.kwargs["limit_page_length"])
				for call in get_list.call_args_list[1:]],
			[("Email A", 1), ("Email B", 1)],
		)

	def test_segment_with_small_membership_and_large_history_uses_background_purge(self):
		def get_all(doctype, **kwargs):
			if doctype == "Reach Segment Membership Event":
				return ["history"] * kwargs["limit_page_length"]
			return []

		with patch.object(frappe, "get_all", side_effect=get_all):
			self.assertTrue(segment_service.needs_background_purge("SEG"))

	def test_workflow_report_queues_only_when_missing_and_serves_cached_result(self):
		cached = {"rows": [{"workflow": "Welcome"}], "totals": {"sent": 1}, "days": 30}
		with (
			patch.object(frappe, "has_permission") as permission,
			patch.object(frappe.db, "table_exists", return_value=True),
			patch.object(frappe.cache, "get_value", side_effect=[None, cached]),
			patch.object(frappe, "enqueue") as enqueue,
			patch.object(workflow_email_stats, "_sent_workflow_rows") as scan,
		):
			self.assertTrue(workflow_email_stats.workflow_email_usage(30)["preparing"])
			self.assertEqual(workflow_email_stats.workflow_email_usage(30), cached)
		permission.assert_called_with("Email Template", "read", throw=True)
		enqueue.assert_called_once()
		self.assertTrue(enqueue.call_args.kwargs["deduplicate"])
		scan.assert_not_called()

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
