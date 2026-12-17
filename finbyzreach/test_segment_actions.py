"""Segment list and form actions (Kaya, UAT retest 15.12.2026): archive and restore, move to a folder,
pickers that skip archived segments, and finding a person to exclude by name or e-mail."""
import json

import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach import segments


class TestSegmentActions(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.tag = frappe.generate_hash(length=6)
		self.segments = [self._segment(f"ZZTEST Actions {i} {self.tag}") for i in range(2)]

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def _segment(self, name):
		doc = frappe.get_doc({"doctype": "Reach Segment", "segment_name": name, "audience_doctype": "Lead", "segment_type": "Active",
			"filter_groups_json": json.dumps([[["Lead", "status", "=", "Open"]]])}).insert()
		return doc.name

	def test_archive_and_restore_several_segments(self):
		result = segments.set_segments_archived(json.dumps(self.segments), 1)
		self.assertCountEqual(result["done"], self.segments)
		self.assertEqual(result["failed"], [])
		self.assertEqual([frappe.db.get_value("Reach Segment", name, "archived") for name in self.segments], [1, 1])
		result = segments.set_segments_archived(self.segments, 0)
		self.assertCountEqual(result["done"], self.segments)
		self.assertEqual([frappe.db.get_value("Reach Segment", name, "archived") for name in self.segments], [0, 0])

	def test_a_segment_that_cannot_be_changed_is_reported_and_the_others_still_are(self):
		result = segments.set_segments_archived([self.segments[0], "ZZTEST does not exist"], 1)
		self.assertEqual(result["done"], [self.segments[0]])
		self.assertEqual(result["failed"][0]["name"], "ZZTEST does not exist")
		self.assertTrue(result["failed"][0]["reason"])

	def test_a_segment_whose_save_fails_after_writing_is_rolled_back_and_the_others_still_change(self):
		from unittest.mock import patch

		from finbyzreach.finbyzreach.doctype.reach_segment.reach_segment import ReachSegment

		def fail_for_first(doc, *args, **kwargs):
			if doc.name == self.segments[0]:
				frappe.throw("A hook of another app refused this segment")

		def archive(doc):
			doc.archived = 1

		# on_update runs after the row is written, like a doc_event of another app that raises late.
		with patch.object(ReachSegment, "on_update", fail_for_first, create=True):
			result = segments._change_segments(json.dumps(self.segments), archive)
		self.assertEqual(result["done"], [self.segments[1]])
		self.assertEqual([row["name"] for row in result["failed"]], [self.segments[0]])
		self.assertEqual(frappe.db.get_value("Reach Segment", self.segments[0], "archived"), 0)
		self.assertEqual(frappe.db.get_value("Reach Segment", self.segments[1], "archived"), 1)

	def test_nothing_chosen_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			segments.set_segments_archived([], 1)

	def test_move_to_a_folder_and_back(self):
		folder = frappe.get_doc({"doctype": "Reach Segment Folder", "folder_name": f"ZZTEST Folder {self.tag}"}).insert(ignore_permissions=True)
		result = segments.move_segments_to_folder(self.segments, folder.name)
		self.assertCountEqual(result["done"], self.segments)
		self.assertEqual({frappe.db.get_value("Reach Segment", name, "folder") for name in self.segments}, {folder.name})
		segments.move_segments_to_folder(self.segments, "")
		self.assertEqual({frappe.db.get_value("Reach Segment", name, "folder") for name in self.segments}, {None})
		with self.assertRaises(frappe.ValidationError):
			segments.move_segments_to_folder(self.segments, "ZZTEST no such folder")

	def test_the_picker_skips_archived_segments_unless_asked(self):
		segments.set_segments_archived([self.segments[0]], 1)
		found = [row[0] for row in segments.search_segments("Reach Segment", self.tag, "name", 0, 20, {})]
		self.assertEqual(found, [self.segments[1]])
		found = [row[0] for row in segments.search_segments("Reach Segment", self.tag, "name", 0, 20, [["Reach Segment", "audience_doctype", "=", "Lead"]])]
		self.assertEqual(found, [self.segments[1]])
		asked = [row[0] for row in segments.search_segments("Reach Segment", self.tag, "name", 0, 20, {"archived": 1})]
		self.assertEqual(asked, [self.segments[0]])

	def test_the_picker_is_what_a_link_field_uses(self):
		from frappe.desk.search import search_link
		segments.set_segments_archived([self.segments[0]], 1)
		found = {row["value"] for row in search_link("Reach Segment", self.tag)}
		self.assertEqual(found, {self.segments[1]})

	def test_a_person_who_is_not_a_member_is_found_by_name_or_email(self):
		lead = frappe.get_doc({"doctype": "Lead", "first_name": "Zzfind", "last_name": f"Person{self.tag}", "email_id": f"zzfind.{self.tag}@example.com", "status": "Replied"})
		lead.flags.skip_automation = True
		lead.insert(ignore_permissions=True)
		by_name = segments.search_segment_records(self.segments[0], f"Person{self.tag}")
		by_email = segments.search_segment_records(self.segments[0], f"zzfind.{self.tag}@")
		self.assertEqual([row["value"] for row in by_name], [lead.name])
		self.assertEqual([row["value"] for row in by_email], [lead.name])
		self.assertIn(f"zzfind.{self.tag}@example.com", by_email[0]["description"])
		self.assertEqual(segments.search_segment_records(self.segments[0], "z"), [])
		# The lead is "Replied", so it does not match the filter. It can still be excluded.
		segments.change_segment_members(self.segments[0], json.dumps([lead.name]), "exclude")
		excluded = segments.excluded_segment_records(self.segments[0])
		self.assertEqual([row["record_name"] for row in excluded], [lead.name])
		self.assertTrue(excluded[0]["manual"])
		paged = segments.excluded_segment_records(self.segments[0], with_paging=1)
		self.assertEqual(paged["total"], 1)
