import frappe
from finbyzreach.flow_jobs.lead_follow_up import TASK
from finbyzreach.utils.research import research_company
from frappe.core.doctype.communication.email import make
from datetime import datetime


def run_followup_job():
    """Background job to analyze opportunity-related activities and draft follow-up emails"""
    setting = frappe.get_single("AI Settings")
    result = {"queued": 0}

    if frappe.utils.cint(setting.get("enable_inactive_customer_followup")):
        from finbyzreach.tasks.every_4PM.inactive_customer_followup import run_inactive_customer_followup

        try:
            result["inactive_customers_queued"] = run_inactive_customer_followup(setting)["queued"]
        except Exception:
            frappe.log_error("Inactive Customer Followup failed", frappe.get_traceback())

    if not frappe.utils.cint(setting.enable_opportunity_followup):
        return result
    if not setting.company_profile:
        # The email is written in our name: without the profile the AI does not know who that is.
        frappe.log_error(
            title="Opportunity follow-up not sent",
            message="Fill the Company Profile in AI Settings, or switch the follow-up off there.",
        )
        return result

    followups = get_opportunity_followups(setting.days_since_last_activity) or []
    queued = 0

    for row in followups:
        frappe.enqueue(
            "finbyzreach.tasks.every_4PM.smart_followup.process_followup_row",
            queue="long",
            timeout=900,
            enqueue_after_commit=True,
            job_name=f"Smart Followup - {row.get('party_type')} {row.get('party_name')}",
            row=dict(row),
        )
        queued += 1

    result["queued"] = queued
    return result


def process_followup_row(row):
    party = {
        "party_type": row.get("party_type"),
        "name": row.get("party_name"),
        "lead_name": row.get("customer_name"),
        "email_id": row.get("email"),
        "company_name": row.get("company"),
        "status": row.get("opportunity_status"),
        "person_research": row.get("person_research"),
        "customer_details": row.get("customer_details"),
        "contact_name": row.get("contact_name"),
        "country": row.get("country"),
        "city": row.get("city"),
        "state": row.get("state"),
    }

    if not party.get("person_research") and party.get("contact_name"):
        party["person_research"] = _person_research(party.get("contact_name"))

    if not party.get("customer_details"):
        research_result = research_company(
            party.get("party_type"),
            party.get("name"),
            country=party.get("country"),
            city=party.get("city"),
            state=party.get("state")
        )
        party["customer_details"] = _research_summary(research_result)

    activities = get_party_activities(party.get("party_type"), party.get("name"))

    activity_summary = "\n".join(
        [f"- {a.get('type')}: {a.get('subject')} on {a.get('date')}" for a in activities]
    )

    setting = frappe.get_single("AI Settings")
    email_draft = draft_email(party, activity_summary)
    send_email_draft(party, email_draft, setting.email_account)


def _person_research(contact_name):
    """Person research is optional: the email is still drafted when it is removed or fails."""
    try:
        from finbyzreach.utils.research import research_person
    except ImportError:
        return ""
    try:
        return _research_summary(research_person(contact_name))
    except Exception:
        frappe.log_error("Smart Followup: person research failed", frappe.get_traceback())
        return ""


def _research_summary(result):
    if not result:
        return ""
    if isinstance(result, str):
        return result
    return (
        getattr(result, "research_summary", None)
        or getattr(result, "company_overview", None)
        or str(result)
    )

    
def get_opportunity_followups(days_since_last_activity=5):
    """Fetch parties with active Opportunity and no recent communication within the given days"""
    # the Contact column goes away with Person Research
    person_research = "ct.person_research" if frappe.db.has_column("Contact", "person_research") else "NULL"
    lead_opportunity  = frappe.db.sql(f"""
        SELECT DISTINCT
            l.name AS party_name,
            "Lead" as party_type,
            l.lead_name AS customer_name,
            COALESCE(ct.email_id, l.email_id) AS email,
            l.company_name AS company,
            l.customer_details AS customer_details,
            o.name AS opportunity_id,
            o.status AS opportunity_status,
            o.country,
            o.city,
            o.state,
            comm.last_activity,
            {person_research} AS person_research,
            ct.name AS contact_name
        FROM `tabLead` l
        INNER JOIN `tabOpportunity` o 
            ON o.opportunity_from = 'Lead' AND o.party_name = l.name
        LEFT JOIN `tabContact` ct
            ON ct.name = o.contact_person
        LEFT JOIN (
            SELECT reference_name, MAX(communication_date) AS last_activity
            FROM `tabCommunication`
            WHERE reference_doctype = 'Lead'
            GROUP BY reference_name
        ) comm ON comm.reference_name = l.name
        WHERE o.status NOT IN ('Closed', 'Lost', 'Converted')
            AND (comm.last_activity IS NULL OR comm.last_activity < DATE_SUB(CURDATE(), INTERVAL %s DAY))
            AND l.status NOT IN ('Converted', 'Do Not Contact')
        LIMIT 50
        """, (days_since_last_activity,), as_dict=True)
        
    customers_opportunity = frappe.db.sql(f"""
        SELECT DISTINCT
            c.name AS party_name,
            "Customer" as party_type,
            c.customer_name AS customer_name,
            COALESCE(ct.email_id, c.email_id) AS email,
            c.customer_group AS company,
            o.name AS opportunity_id,
            o.status AS opportunity_status,
            o.country,
            o.city,
            o.state,
            comm.last_activity,
            {person_research} AS person_research,
            c.customer_details AS customer_details,
            ct.name AS contact_name
        FROM `tabCustomer` c
        INNER JOIN `tabOpportunity` o 
            ON o.opportunity_from = 'Customer' AND o.party_name = c.name
        LEFT JOIN `tabContact` ct
            ON ct.name = o.contact_person
        LEFT JOIN (
            SELECT reference_name, MAX(communication_date) AS last_activity
            FROM `tabCommunication`
            WHERE reference_doctype = 'Customer'
            GROUP BY reference_name
        ) comm ON comm.reference_name = c.name
        WHERE o.status NOT IN ('Closed', 'Lost', 'Converted')
            AND (comm.last_activity IS NULL OR comm.last_activity < DATE_SUB(CURDATE(), INTERVAL %s DAY))
        LIMIT 50
    """, (days_since_last_activity,), as_dict=True)
    result = [*customers_opportunity,*lead_opportunity]
    return result

def get_party_activities(party_type, party_name):
    """Fetch recent activities for a given party type (Lead/Customer) and name"""
    activities = []

    comms = frappe.get_all(
        "Communication",
        filters={"reference_doctype": party_type, "reference_name": party_name},
        fields=["subject", "content", "communication_date as date"],
        order_by="communication_date desc",
        limit=5,
    )
    # set here: Frappe v16 no longer accepts string literals ("'Email' as type") in fields
    activities.extend(dict(c, type="Email") for c in comms)

    notes = frappe.get_all(
        "CRM Note",
        filters={"parent": party_name},
        fields=["note as subject", "creation as date"],
        order_by="creation desc",
        limit=5,
    )
    activities.extend(dict(n, type="Note") for n in notes)

    return activities

def draft_email(lead, activity_summary):
    """Runs a Flow Agent and waits for it: call this from a background job only."""
    setting = frappe.get_single("AI Settings")
    result = TASK.run(
        {
            "company_profile": setting.company_profile or "",
            "lead_name": lead.get("lead_name") or "",
            "company_name": lead.get("company_name") or "",
            "country": lead.get("country") or "",
            "status": lead.get("status") or "",
            # process_followup_row stores the company research under customer_details
            "company_research": lead.get("company_research") or lead.get("customer_details") or "",
            "person_research": lead.get("person_research") or "",
            "activity_summary": activity_summary or "No recent activities.",
            "today": frappe.utils.formatdate(frappe.utils.today(), "d MMMM yyyy"),
        },
        reference_doctype=lead.get("party_type"),
        reference_name=lead.get("name"),
    )
    signature = frappe.get_value("Email Account", setting.email_account , "signature")
    if result:
        return {
            "subject": result.subject,
            "body": f"{result.body} <br><br> {signature if signature else ''}"
        }
    return None


def send_email_draft(party, email_draft,email_account=None):
    """Save draft in Communication as Draft type"""
    if not email_draft:
        return
    try:
        if email_account:
            sender = frappe.get_value("Email Account", email_account , "email_id")
        else:
            sender = frappe.get_value("Email Account", {"default_outgoing": 1}, "email_id")
        make(
            recipients=party.get("email_id"),
            subject=email_draft.get('subject'),
            content=email_draft.get('body'),
            doctype=party.get("party_type", "Lead"),
            name=party.get("name"),
            send_email=True,
            sender=sender,
        )
    except frappe.OutgoingEmailError as e:
        frappe.log_error('Lead Auto Followup error',e)
