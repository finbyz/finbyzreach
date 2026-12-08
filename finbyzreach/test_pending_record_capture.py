"""Transactional capture must not share a key with a row being drained."""
import sqlite3
from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe
from finbyzreach import segment_automation as automation
from frappe.utils import CallbackManager


class PendingRecordCaptureTest(TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(':memory:')
        self.addCleanup(self.connection.close)
        self.connection.execute('CREATE TABLE pending (name TEXT PRIMARY KEY, creation TEXT, modified TEXT, owner TEXT, modified_by TEXT, record_doctype TEXT, record_name TEXT)')
        self.db = MagicMock()
        self.db.before_commit = CallbackManager()
        self.db.bulk_insert.side_effect = lambda doctype, fields, rows, **kwargs: self.connection.executemany(
            'INSERT OR IGNORE INTO pending VALUES (?,?,?,?,?,?,?)', rows)
        self.db.get_value.side_effect = lambda doctype, name, *a, **k: name
        self.db.delete.side_effect = lambda doctype, filters: self.connection.execute(
            'DELETE FROM pending WHERE name=?', (filters['name'],))
        for item in (patch.object(frappe.local, 'db', self.db),
                     patch.object(frappe.local, 'session', frappe._dict(user='Administrator')),
                     patch.object(automation, 'enqueue_changes'),
                     patch.object(frappe.utils, 'now_datetime', return_value=datetime(2026, 11, 26, 12))):
            item.start()
            self.addCleanup(item.stop)
        self.doc = frappe._dict(doctype='Contact', name='CONTACT-1')

    def rows(self):
        return [frappe._dict(name=r[0], record_doctype=r[1], record_name=r[2]) for r in
                self.connection.execute('SELECT name,record_doctype,record_name FROM pending')]

    def test_repeated_saves_share_one_pending_row_in_the_parent_transaction(self):
        automation.capture_change(self.doc)
        automation.capture_change(self.doc)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.db.commit.assert_not_called()
        self.db.rollback.assert_not_called()
        self.connection.rollback()
        self.assertEqual(self.rows(), [])

    def test_savepoint_rollback_does_not_drop_a_later_capture(self):
        self.connection.execute('SAVEPOINT contact_save')
        automation.capture_change(self.doc)
        self.connection.execute('ROLLBACK TO contact_save')
        automation.capture_change(self.doc)
        self.assertEqual(len(self.rows()), 1)

    def test_capture_during_drain_is_not_deleted_with_the_old_change(self):
        automation.capture_change(self.doc)
        batch = self.rows()
        self.db.before_commit.run()
        with (patch.object(automation, 'pending_batch', return_value=batch),
              patch.object(automation, 'sync_record', side_effect=lambda *a: automation.capture_change(self.doc) or set()),
              patch.object(automation, 'schedule_dependents')):
            automation.drain_batch()
        remaining = self.rows()
        self.assertEqual(len(remaining), 1)
        self.assertNotEqual(remaining[0].name, batch[0].name)
        self.assertEqual(remaining[0].record_name, self.doc.name)

    def test_drain_coalesces_same_identity_but_consumes_every_captured_row(self):
        automation.capture_change(self.doc)
        self.db.before_commit.run()
        automation.capture_change(self.doc)
        with (patch.object(automation, 'pending_batch', return_value=self.rows()),
              patch.object(automation, 'sync_record', return_value=set()) as sync,
              patch.object(automation, 'schedule_dependents')):
            self.assertEqual(automation.drain_batch(), 2)
        sync.assert_called_once_with('Contact', 'CONTACT-1')
        self.assertEqual(self.rows(), [])

    def test_drain_removes_repeat_rows_of_a_record_outside_the_batch_but_not_newer_commits(self):
        for _ in range(3):
            automation.capture_change(self.doc)
            self.db.before_commit.run()
        first, *repeats = self.rows()

        def get_all(doctype, pluck=None, filters=None, **kwargs):
            return [row.name for row in self.rows()
                    if row.name != first.name and row.record_name == filters['record_name']]

        def delete(doctype, filters):
            names = filters['name'][1] if isinstance(filters['name'], list) else [filters['name']]
            self.connection.executemany('DELETE FROM pending WHERE name=?', [(name,) for name in names])

        self.db.get_all.side_effect = get_all
        self.db.delete.side_effect = delete

        def concurrent_save(*args):
            automation.capture_change(self.doc)  # committed after this batch's snapshot
            return set()

        with (patch.object(automation, 'pending_batch', return_value=[first]),
              patch.object(automation, 'sync_record', side_effect=concurrent_save) as sync,
              patch.object(automation, 'schedule_dependents')):
            self.assertEqual(automation.drain_batch(), 1)
        sync.assert_called_once_with('Contact', 'CONTACT-1')
        remaining = self.rows()
        self.assertEqual(len(remaining), 1)
        self.assertNotIn(remaining[0].name, [first.name, *[row.name for row in repeats]])

    def test_capture_does_not_hide_database_failures_or_commit_the_parent(self):
        self.db.bulk_insert.side_effect = frappe.QueryDeadlockError('database unavailable')
        with self.assertRaises(frappe.QueryDeadlockError):
            automation.capture_change(self.doc)
        self.db.commit.assert_not_called()
        self.db.rollback.assert_not_called()


class PendingRecordCaptureDatabaseTest(TestCase):
    """Run against a test-enabled MariaDB site, with two actual transactions."""
    def test_capture_does_not_wait_on_the_row_a_drain_has_locked(self):
        if frappe.db.db_type != 'mariadb':
            self.skipTest('Requires a MariaDB site')
        from uuid import uuid4
        from frappe.database import get_db
        identity = 'test-capture-race-' + uuid4().hex
        conf = frappe.conf
        other = get_db(socket=conf.db_socket, host=conf.db_host, port=conf.db_port,
                       user=conf.db_user or conf.db_name, password=conf.db_password, cur_db_name=conf.db_name)
        doctype = 'Reach Segment Pending Record'
        doc = frappe._dict(doctype='Contact', name=identity)
        original = frappe.db
        try:
            with patch.object(original, 'exists', return_value=True):
                automation.capture_change(doc, enqueue=False)
            original.commit()
            old = original.get_value(doctype, {'record_name': identity}, 'name')
            original.get_value(doctype, old, 'name', for_update=True)
            other.sql('SET SESSION innodb_lock_wait_timeout=1')
            # The old deterministic key blocks here until the drain releases it.
            with patch.object(frappe.local, 'db', other), patch.object(other, 'exists', return_value=True):
                automation.capture_change(doc, enqueue=False)
                other.commit()
            original.delete(doctype, {'name': old})
            original.commit()
            remaining = frappe.get_all(doctype, filters={'record_name': identity}, pluck='name')
            self.assertEqual(len(remaining), 1)
            self.assertNotEqual(remaining[0], old)
        finally:
            other.rollback()
            other.close()
            original.rollback()
            original.delete(doctype, {'record_name': identity})
            original.commit()


class DrainLockWindowTest(TestCase):
	"""A segment delete must not wait for the rest of a drain batch (UAT: "being modified by another user")."""

	def test_segment_lock_taken_for_one_record_is_released_before_the_next_record(self):
		rows = [frappe._dict(name=f'LOCK-{number}', record_doctype='Contact', record_name=f'C-{number}') for number in range(3)]
		events = []

		def sync(doctype, name):
			events.append(('sync', name))
			return set()

		with (patch.object(automation, 'pending_batch', return_value=rows),
			  patch.object(automation, 'sync_record', side_effect=sync),
			  patch.object(automation, 'schedule_dependents'),
			  patch.object(frappe.local, 'db', MagicMock()) as db):
			db.get_value.side_effect = lambda doctype, name, *a, **k: name
			db.get_all.return_value = []
			db.commit.side_effect = lambda: events.append(('commit',))
			automation.drain_batch()
		self.assertEqual(events, [('sync', 'C-0'), ('commit',), ('sync', 'C-1'), ('commit',), ('sync', 'C-2'), ('commit',)])
