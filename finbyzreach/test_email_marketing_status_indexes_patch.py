"""Code-only checks for the new index-creation patch (M12).

No precedent test exists for the sibling index patch (add_segment_delivery_indexes.py):
it is wired only into finbyzreach/install.py for fresh-site setup, with no test that
calls its execute() against the test database. Following that same convention, this
test does not execute add_email_marketing_status_indexes.execute() either -- it only
checks that the module imports cleanly and that execute() has the expected signature
and index definitions. Patch execution against a real database is intentionally left
untested here, pending separate migration approval.
"""
import inspect
from unittest import TestCase

from finbyzreach.patches.v1_0 import add_email_marketing_status_indexes as migration


class EmailMarketingStatusIndexesPatchTest(TestCase):
	def test_execute_function_exists_with_no_required_arguments(self):
		self.assertTrue(callable(migration.execute))
		signature = inspect.signature(migration.execute)
		self.assertEqual(len(signature.parameters), 0)

	def test_index_definitions_cover_the_reported_scan_columns(self):
		doctypes_and_fields = {(doctype, tuple(fields)) for doctype, fields, _name in migration.INDEXES}
		self.assertIn(("Communication", ("read_by_recipient", "read_by_recipient_on")), doctypes_and_fields)
		self.assertIn(("Communication", ("delivery_status", "modified")), doctypes_and_fields)
		self.assertIn(
			("Email Campaign", ("custom_delivery_status", "custom_opened", "custom_communication")),
			doctypes_and_fields,
		)

	def test_index_names_are_unique(self):
		names = [name for _doctype, _fields, name in migration.INDEXES]
		self.assertEqual(len(names), len(set(names)))
