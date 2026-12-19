"""drain_batch must survive MariaDB error 1020 (snapshot isolation) without losing pending rows."""
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach import segment_automation

PREFIX = 'drain-conflict-test-'


class TestDrainBatchWriteConflict(IntegrationTestCase):
    def setUp(self):
        self.clean()
        self.rows = {}
        for i in range(2):
            row = frappe.get_doc({
                'doctype': 'Reach Segment Pending Record',
                'record_doctype': 'Contact',
                'record_name': f'{PREFIX}{i}',
            }).insert(ignore_permissions=True)
            self.rows[f'{PREFIX}{i}'] = row.name
        frappe.db.commit()

    def tearDown(self):
        self.clean()

    def clean(self):
        frappe.db.rollback()
        frappe.db.delete('Reach Segment Pending Record', {'record_name': ['like', f'{PREFIX}%']})
        frappe.db.commit()

    def pending(self):
        return set(frappe.get_all('Reach Segment Pending Record', pluck='record_name',
                                  filters={'record_name': ['like', f'{PREFIX}%']}))

    def test_conflict_keeps_the_pending_row_and_the_next_batch_applies_it(self):
        conflicts = []

        def fake_sync_record(doctype, name):
            if not conflicts:
                conflicts.append(name)
                # error 1020 ends the transaction, so its savepoint is gone
                frappe.db.rollback()
                raise frappe.QueryDeadlockError('(1020, "Record has changed since last read")')
            return set()

        with patch.object(segment_automation, 'sync_record', side_effect=fake_sync_record), \
                patch.object(segment_automation, 'update_counts'):
            segment_automation.drain_batch()
            self.assertEqual(self.pending(), {conflicts[0]})
            segment_automation.drain_batch()
        self.assertEqual(self.pending(), set())
