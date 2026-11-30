"""SEG-28: older segments have no "Last Definition Change". Fill it from the last saved filter change, else creation.

Idempotent: only segments with an empty value are touched.
"""
import json

import frappe

DEFINITION_FIELDS = {'filter_groups_json', 'filter_expression_json', 'exclude_filters_json',
                     'exclude_segments_json', 'exclude_email_groups_json', 'segment_type'}


def last_definition_version(segment_name):
    for row in frappe.get_all('Version', filters={'ref_doctype': 'Reach Segment', 'docname': segment_name},
                              fields=['creation', 'owner', 'data'], order_by='creation desc', limit_page_length=200):
        try:
            data = json.loads(row.data or '{}')
        except ValueError:
            continue
        if any(item and item[0] in DEFINITION_FIELDS for item in data.get('changed') or []):
            return row
    return None


def execute():
    if not frappe.db.has_column('Reach Segment', 'last_definition_change'):
        return
    for segment in frappe.get_all('Reach Segment', filters={'last_definition_change': ['is', 'not set']},
                                  fields=['name', 'creation', 'owner', 'last_definition_changed_by']):
        version = last_definition_version(segment.name)
        when, by = (version.creation, version.owner) if version else (segment.creation, segment.owner)
        frappe.db.set_value('Reach Segment', segment.name, {
            'last_definition_change': when,
            'last_definition_changed_by': segment.last_definition_changed_by or by,
        }, update_modified=False)
