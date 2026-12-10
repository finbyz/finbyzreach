"""Regression tests for M9: drain_batch must not let one poison record block the queue."""
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from finbyzreach import segment_automation


class TestDrainBatchPoisonRecord(IntegrationTestCase):
    def setUp(self):
        frappe.db.delete('Reach Segment Pending Record')
        self.rows = []
        for i in range(3):
            row = frappe.get_doc({
                'doctype': 'Reach Segment Pending Record',
                'record_doctype': 'Contact',
                'record_name': f'poison-test-record-{i}',
            }).insert(ignore_permissions=True)
            self.rows.append(row.name)
        frappe.db.commit()

    def tearDown(self):
        frappe.db.delete('Reach Segment Pending Record')
        frappe.db.commit()

    def test_poison_record_is_skipped_without_blocking_others(self):
        processed_names = []
        real_get_doc = frappe.get_doc

        def fake_sync_record(doctype, name):
            processed_names.append(name)
            if name == 'poison-test-record-1':
                raise RuntimeError('boom')
            return {f'segment-for-{name}'}

        def fake_get_doc(doctype, name=None, *args, **kwargs):
            if doctype == 'Reach Segment':
                return frappe._dict(name=name)
            return real_get_doc(doctype, name, *args, **kwargs)

        with patch.object(segment_automation, 'sync_record', side_effect=fake_sync_record), \
             patch.object(segment_automation, '_other_pending_rows', return_value=[]), \
             patch.object(frappe, 'get_doc', side_effect=fake_get_doc), \
             patch.object(segment_automation, 'update_counts') as mock_update_counts, \
             patch.object(segment_automation, 'schedule_dependents') as mock_schedule_dependents, \
             patch.object(frappe, 'log_error') as mock_log_error:
            count = segment_automation.drain_batch()

        self.assertEqual(count, 3)
        # all three records were attempted
        self.assertEqual(sorted(processed_names), [
            'poison-test-record-0', 'poison-test-record-1', 'poison-test-record-2',
        ])
        # the poison record was logged, not silently dropped
        self.assertTrue(mock_log_error.called)
        # none of the pending rows remain: record 1 is removed/deferred rather than
        # blocking the queue, and records 0/2 were processed and cleared normally.
        self.assertEqual(frappe.db.count('Reach Segment Pending Record'), 0)
        # update_counts/schedule_dependents still ran for the successfully processed records
        affected_arg = mock_schedule_dependents.call_args[0][0]
        self.assertIn('segment-for-poison-test-record-0', affected_arg)
        self.assertIn('segment-for-poison-test-record-2', affected_arg)
        self.assertNotIn('segment-for-poison-test-record-1', affected_arg)
        updated_segments = {call.args[0].name for call in mock_update_counts.call_args_list}
        self.assertEqual(updated_segments, {
            'segment-for-poison-test-record-0', 'segment-for-poison-test-record-2',
        })
