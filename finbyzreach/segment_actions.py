"""Actions on several Reach Segments at once (archive, move to a folder) and the segment picker's search."""

import frappe
from frappe import _
from frappe.utils import cint

from finbyzreach.permission_messages import check_doc_permission

BULK_SEGMENT_LIMIT = 200


def _segment_names(names):
	names = frappe.parse_json(names) if isinstance(names, str) else names
	if not isinstance(names, list) or not names or not all(isinstance(name, str) for name in names):
		frappe.throw(_('Choose one or more segments'))
	return list(dict.fromkeys(names))[:BULK_SEGMENT_LIMIT]


def _change_segments(names, change):
	"""Apply one change to each segment through a normal save, so every rule of the form still applies.

	A segment that cannot be changed (no permission, used by a live workflow, ...) is reported with its
	reason and does not stop the others.
	"""
	done, failed = [], []
	for name in _segment_names(names):
		# A hook that raises after the row is written must not leave a half-saved segment behind.
		save_point = 'bulk_segment_change'
		frappe.db.savepoint(save_point)
		try:
			doc = frappe.get_doc('Reach Segment', name)
			check_doc_permission(doc, 'write')
			change(doc)
			doc.save()
			done.append(name)
		except (frappe.ValidationError, frappe.PermissionError, frappe.DoesNotExistError) as error:
			frappe.db.rollback(save_point=save_point)
			failed.append(dict(name=name, reason=frappe.utils.strip_html(str(error))))
			frappe.clear_last_message()
	return dict(done=done, failed=failed)


@frappe.whitelist(methods=['POST'])
def set_segments_archived(names, archived=1):
	"""SEG-32: archive or restore segments. An archived segment is hidden from lists and pickers."""
	flag = 1 if cint(archived) else 0

	def change(doc):
		doc.archived = flag
	return _change_segments(names, change)


@frappe.whitelist(methods=['POST'])
def move_segments_to_folder(names, folder=None):
	"""SEG-30: move segments to a folder (empty: Without Folder)."""
	folder = str(folder or '').strip()
	if folder and not frappe.db.exists('Reach Segment Folder', folder):
		frappe.throw(_('Folder {0} does not exist').format(frappe.bold(folder)))

	def change(doc):
		doc.folder = folder or None
	return _change_segments(names, change)


@frappe.whitelist()
def search_segments(doctype, txt, searchfield, start, page_len, filters, as_dict=False):
	"""SEG-32: a segment picker never offers archived segments, unless the caller asks for them."""
	if isinstance(filters, str):
		filters = frappe.parse_json(filters)
	if isinstance(filters, (list, tuple)):
		filters = list(filters)
		asked = any(isinstance(row, (list, tuple)) and 'archived' in row for row in filters)
		if not asked:
			filters.append(['archived', '=', 0])
	else:
		filters = dict(filters or {})
		filters.setdefault('archived', 0)
	text = f'%{txt or ""}%'
	rows = frappe.get_list('Reach Segment', filters=filters,
		or_filters=[['name', 'like', text], ['segment_name', 'like', text]],
		fields=['name', 'audience_doctype', 'segment_type'], order_by='modified desc',
		start=start, limit_page_length=page_len)
	if as_dict:
		return rows
	return [(row.name, f'{row.audience_doctype} · {row.segment_type}') for row in rows]
