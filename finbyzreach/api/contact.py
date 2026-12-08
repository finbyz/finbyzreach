from finbyzreach.utils.research import research_person
import frappe
from finbyzreach.permission_messages import check_doc_permission, require_permission

@frappe.whitelist(methods=["POST"])
def research_contact(name):
    result = research_person(name, enforce_permissions=True)
    
    return {
        "status": "success",
        "contact": name,
        "result": result   
    }

@frappe.whitelist(methods=["POST"])
def add_to_ai_email_campaign(name,campaign=None):
    check_doc_permission(frappe.get_doc("Contact", name), "read")
    require_permission("Outbound Email", "create")
    outbound_emails = frappe.get_doc({
        'doctype': 'Outbound Email',
        "ai_email_campaign": campaign or 'Default',
        "contact": name
    })
    outbound_emails.insert()
