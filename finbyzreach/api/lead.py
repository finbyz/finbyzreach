from finbyzreach.utils.research import enqueue_research
import frappe

@frappe.whitelist(methods=["POST"])
def research_lead(name):
    # queued: the Lead form reloads when the job says it is done
    return enqueue_research("Lead", name)
