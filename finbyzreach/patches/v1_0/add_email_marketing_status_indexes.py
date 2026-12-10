"""Composite indexes for sync_marketing_email_statuses' bounded recipient scans.

sync_marketing_email_statuses (finbyzreach/email_marketing.py) filters/sorts on
Communication.read_by_recipient, Communication.read_by_recipient_on,
Communication.delivery_status, Communication.modified, and Email Campaign's
custom_delivery_status/custom_opened/custom_communication, none of which were
backed by composite indexes, causing full scans as the tables grow.
"""
import frappe

INDEXES = (
    ('Communication', ['read_by_recipient', 'read_by_recipient_on'], 'reach_recipient_open_lookup'),
    ('Communication', ['delivery_status', 'modified'], 'reach_delivery_feedback_lookup'),
    ('Email Campaign', ['custom_delivery_status', 'custom_opened', 'custom_communication'], 'reach_status_sync_lookup'),
)


def execute():
    for doctype, fields, name in INDEXES:
        if frappe.db.table_exists(doctype) and all(frappe.db.has_column(doctype, f) for f in fields):
            frappe.db.add_index(doctype, fields, name)
