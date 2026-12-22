from finbyzreach.utils.research import enqueue_research
import frappe

@frappe.whitelist(methods=["POST"])
def research_customer(doc=None, name=None):
    if doc:
        doc = frappe.parse_json(doc)
        name = doc.get("name")
        if doc.get("company_details"):
            return
    if not name:
        return
    # queued: the Customer form reloads when the job says it is done
    return enqueue_research("Customer", name)
