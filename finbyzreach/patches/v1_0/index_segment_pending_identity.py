import frappe


def execute():
    if frappe.db.table_exists("Reach Segment Pending Record"):
        frappe.db.add_index("Reach Segment Pending Record", ["record_doctype", "record_name"])
