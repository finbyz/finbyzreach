"""Activity counts on Mailgun Settings and on the account row that signed the event."""

import frappe
from frappe.utils import cint, now_datetime

from finbyzreach.mailgun.config import ACCOUNT, SETTINGS


def note_event(event_name, account=None):
	"""Count the event with one read-modify-write under a row lock, so two events at once do not
	both write the same total."""
	now = now_datetime()
	current = _locked_total()
	# update_modified=False: an admin with the settings open must not get "modified after you opened it".
	frappe.db.set_single_value(SETTINGS, "events_received", current + 1, update_modified=False)
	frappe.db.set_single_value(
		SETTINGS, {"last_event_at": now, "last_event_type": event_name}, update_modified=False
	)
	frappe.db.value_cache.pop(SETTINGS, None)
	if account:
		count = frappe.db.get_value(ACCOUNT, account, "events_received", for_update=True)
		frappe.db.set_value(
			ACCOUNT,
			account,
			{"events_received": cint(count) + 1, "last_event_at": now, "last_event_type": event_name},
			update_modified=False,
		)


def _locked_total():
	"""Current events_received of the settings, read under a row lock.

	Frappe ignores for_update for a Single DocType, so the stored rows are locked directly. The
	'enabled' row is the lock, because set_single_value deletes and re-inserts the counter row. A save
	of the settings deletes and re-inserts every row, 'enabled' too; then the save and this read wait
	for each other on that row. The counter is read after the lock is held, as a locking read, so it is
	the latest committed value and not the snapshot this transaction began with.
	"""
	_locked_value("enabled")
	return cint(_locked_value("events_received"))


def _locked_value(field):
	singles = frappe.qb.DocType("Singles")
	query = frappe.qb.from_(singles).select(singles.value).where(
		(singles.doctype == SETTINGS) & (singles.field == field)
	)
	rows = query.for_update().run()
	return rows[0][0] if rows else None
