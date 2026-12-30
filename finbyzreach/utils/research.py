import frappe
from finbyzreach.permission_messages import check_doc_permission
from frappe import _

from finbyzreach.utils.web_research import research_company_on_web, research_person_on_web, with_sources
from finbyzreach.utils.website_text import website_text

SUPPORTED_RESEARCH_PARTIES = {"Lead", "Customer"}
RESEARCH_HEADING = "--- AI research (replaced on every run) ---"
RESEARCH_DONE_EVENT = "company_research_done"
RESEARCH_JOB_TIMEOUT = 900  # the website, the model run and one repair run


def _one_step_agent(fieldname: str, info: dict):
    """The old AI Agent from AI Settings, which answers in one step without the web. None when not set."""
    agent = frappe.db.get_single_value("AI Settings", fieldname)
    if not agent:
        return None

    def answer():
        from finbyzai.ai.agent.agent_service import AgentService

        return AgentService(agent).invoke(**info)

    return answer


def with_research(details: str | None, overview: str | None) -> str:
    """The text people typed stays on top. Only the research under the heading is replaced."""
    if not overview:
        return details or ""
    notes = (details or "").split(RESEARCH_HEADING)[0].strip()
    research = f"{RESEARCH_HEADING}\n{overview.strip()}"
    return f"{notes}\n\n{research}" if notes else research


def enqueue_research(party_type: str, party_name: str) -> dict:
    """For the Research button. Permissions are checked now; the research waits for the model,
    so it runs in a background job, which tells the user when it is done."""
    if party_type not in SUPPORTED_RESEARCH_PARTIES:
        frappe.throw(_("Research is supported only for Lead and Customer."))
    doc = frappe.get_doc(party_type, party_name)
    check_doc_permission(doc, "read")
    check_doc_permission(doc, "write")

    job = frappe.enqueue(
        "finbyzreach.utils.research.run_research_job",
        queue="default",
        timeout=RESEARCH_JOB_TIMEOUT,
        job_id=f"company_research::{party_type}::{party_name}",
        deduplicate=True,
        party_type=party_type,
        party_name=party_name,
    )
    # no job means one is already queued or running for this record
    return {"queued": bool(job)}


def run_research_job(party_type: str, party_name: str):
    """The background job behind the Research button. It runs as the user who clicked."""
    message = {"doctype": party_type, "name": party_name}
    try:
        research_company(party_type, party_name, enforce_permissions=True)
    except Exception as exc:
        frappe.db.rollback()
        frappe.log_error(title=f"Company research failed: {party_type} {party_name}"[:140])
        message["error"] = frappe.utils.strip_html(str(exc))[:300] or _("Research could not be completed.")
        frappe.publish_realtime(RESEARCH_DONE_EVENT, message, user=frappe.session.user)
        return
    # after the commit, so the reloaded form shows the saved research
    frappe.publish_realtime(RESEARCH_DONE_EVENT, message, user=frappe.session.user, after_commit=True)


def research_company(party_type: str, party_name: str, enforce_permissions: bool = False, **kwargs) -> str:
    """Research a lead or customer with the Company Research Flow Agent and save it on the record.
    Waits for the model: call it in a background job (the Research button uses enqueue_research)."""
    if party_type not in SUPPORTED_RESEARCH_PARTIES:
        frappe.throw(_("Research is supported only for Lead and Customer."))

    doc = frappe.get_doc(party_type, party_name)
    if enforce_permissions:
        check_doc_permission(doc, "read")
        check_doc_permission(doc, "write")
    
    lead_info = {}
    if party_type == "Lead":
        lead_info = {
            "full_name" : f"{doc.salutation or ''} {doc.first_name or ''} {doc.last_name or ''}".strip(),
            "company" : doc.company_name or "",
            "website" : doc.website or "",
            "country" : doc.country or kwargs.get("country"),
            "city" : doc.city or kwargs.get("city"),
            "state" : doc.state or kwargs.get("state"),
            "territory" : doc.territory or kwargs.get("territory"),
        }
    else:  # Customer
        lead_info = {
            "full_name" : doc.customer_name or "",
            "company" : doc.customer_name or "",
            "website": doc.website or kwargs.get('website'),
            "country" : kwargs.get("country"),
            "city" : kwargs.get("city"),
            "state" : kwargs.get("state"),
            "territory" : doc.territory or kwargs.get("territory"),
        }
        
    # The Company Research prompt asks the model to pick from these lists.
    lead_type_field = frappe.get_meta("Lead").get_field("type")
    lead_types = [o.strip() for o in (lead_type_field.options or "").split("\n") if o.strip()] if lead_type_field else []
    lead_info["available_lead_types"] = ", ".join(lead_types) or "Client, Channel Partner, Consultant"
    lead_info["available_industry_types"] = ", ".join(frappe.get_all("Industry Type", pluck="name", limit=200))

    # The home page comes with the message, so the agent spends its searches on the rest.
    lead_info["website_text"] = website_text(lead_info["website"])

    result = research_company_on_web(
        lead_info,
        fallback=_one_step_agent("company_research_agent", lead_info),
        reference_doctype=party_type,
        reference_name=party_name,
    )
    frappe.logger("finbyzreach").info(f"Company research result: {frappe.as_json(result)}")

    doc.customer_details = with_research(doc.customer_details, with_sources(result.company_overview, result))
    # No answer, or a name that is not in our list, keeps the industry already on the record.
    if result.industry_type and frappe.db.exists("Industry Type", result.industry_type):
        doc.industry = result.industry_type

    # Country is a link: a name that is not in our list ("USA") would stop the save and lose the research.
    if not doc.get("country") and result.country and frappe.db.exists("Country", result.country):
        doc.country = result.country

    if not doc.get("state"):
        doc.state = result.state

    if not doc.get("city"):
        doc.city = result.city

    if not doc.get("website"):
        doc.website = result.website

    if hasattr(doc, "designation") and not doc.get("designation"):
        doc.designation = result.designation

    if hasattr(doc, "no_of_employees") and not doc.get("no_of_employees"):
        doc.no_of_employees = result.no_of_employees

    # A value outside the Select options would stop the save.
    if hasattr(doc, "type") and not doc.get("type") and result.lead_type in lead_types:
        doc.type = result.lead_type
    
    doc.save(ignore_permissions=not enforce_permissions)
    return result


def research_person(contact_name: str, enforce_permissions: bool = False) -> str:
    """Research a person with the Person Research Flow Agent and save it on the Contact.
    Waits for the model: call it in a background job.
    Automatically detects linked Lead or Customer from the Contact.
    """
    contact = frappe.get_doc("Contact", contact_name)
    if enforce_permissions:
        check_doc_permission(contact, "read")
        check_doc_permission(contact, "write")

    # Find linked Lead or Customer
    party_type, party_doc = None, None
    for link in contact.links or []:
        if link.link_doctype in ["Lead", "Customer"]:
            party_type = link.link_doctype
            party_doc = frappe.get_doc(link.link_doctype, link.link_name)
            if enforce_permissions:
                check_doc_permission(party_doc, "read")
            break

    # Collect company / lead info
    lead_info = {}
    if party_doc:
        lead_info = {
            "website": getattr(party_doc, "website", "") or "",
            "country": getattr(party_doc, "country", "") or "",
            "city": getattr(party_doc, "city", "") or "",
            "territory": getattr(party_doc, "territory", "") or "",
        }
    else:
         lead_info = {
            "website": contact.get("email_id", "").split("@")[1] if contact.get("email_id") and "@" in contact.get("email_id") else "",
            "country": "",
            "city": "",
            "territory": "",
        }

    lead_info.update({
        "company": contact.company_name or (party_doc.customer_name if party_type == "Customer" else party_doc.company_name if party_doc else ""),
        "full_name": " ".join(filter(None, [contact.first_name, contact.middle_name, contact.last_name])),
        "designation": contact.designation or "",
    })
    result = research_person_on_web(
        lead_info,
        fallback=_one_step_agent("person_research_agent", lead_info),
        reference_doctype="Contact",
        reference_name=contact_name,
    )

    # Save to contact
    contact.person_research = with_sources(result.research_summary, result)
    contact.linkedin_profile = result.linkedin_profile
    contact.save(ignore_permissions=not enforce_permissions)
    
    return result
