"""Follow up with customers who have not ordered for a set number of days.

Not scheduled: the daily job that called it was removed on 26 Dec 2026 on Mukesh's word (see hooks.py).
Settings live in Lead Followup Setting.
"""

import frappe
from frappe import _
from frappe.core.doctype.communication.email import make
from frappe.utils import add_days, cint, formatdate, now_datetime, today
from frappe.utils.nestedset import get_descendants_of

from finbyzreach.consent import TRANSACTIONAL, consent_exclusion, suppressed_addresses
from finbyzreach.permission_messages import require_permission, require_role

UNSUBSCRIBE_METHOD = "/api/method/finbyzreach.subscription_preferences.unsubscribe_address"
OPT_OUT_REFERENCES = ("Customer", "Contact", "Lead")

DRAFT_DOCTYPE = "Inactive Customer Draft"

ORDER_DOCTYPES = {
	"Sales Order": ("transaction_date", "Sales Order Item"),
	"Sales Invoice": ("posting_date", "Sales Invoice Item"),
}


def settings_filters(setting):
	return frappe._dict(
		days=cint(setting.days_since_last_order) or 60,
		max_days=cint(setting.max_days_since_last_order),
		order_basis=setting.order_basis or "Sales Order",
		cooldown_days=cint(setting.followup_cooldown_days),
		limit=cint(setting.max_inactive_per_run) or 50,
		customer_group=setting.inactive_customer_group,
		territory=setting.inactive_territory,
	)


def run_inactive_customer_followup(setting=None):
	setting = setting or frappe.get_single("Lead Followup Setting")
	if not cint(setting.enable_inactive_customer_followup):
		return {"queued": 0}

	rows = get_inactive_customer_followups(settings_filters(setting))
	for row in rows:
		frappe.enqueue(
			"finbyzreach.tasks.every_4PM.inactive_customer_followup.process_inactive_customer",
			queue="long",
			timeout=900,
			enqueue_after_commit=True,
			job_id=f"inactive-customer-followup:{row.customer}",
			deduplicate=True,
			row=dict(row),
		)
	return {"queued": len(rows)}


def _tree_values(doctype, name):
	if not name:
		return None
	return [name, *(get_descendants_of(doctype, name, ignore_permissions=True) or [])]


def get_inactive_customer_followups(filters):
	"""Customers whose last order is at least `days` old, with an email we may send to."""
	filters = frappe._dict(filters)
	if filters.order_basis not in ORDER_DOCTYPES:
		frappe.throw(_("Invalid order basis {0}").format(filters.order_basis))

	limit = max(cint(filters.limit), 0)
	if not limit:
		return []

	date_field = ORDER_DOCTYPES[filters.order_basis][0]
	return_clause = "AND so.is_return = 0" if filters.order_basis == "Sales Invoice" else ""
	values = {
		"days": cint(filters.days),
		"max_days": cint(filters.max_days),
		"cooldown": cint(filters.cooldown_days),
		# fetch extra rows: some are dropped below for a missing or suppressed email
		"fetch": limit * 3,
	}

	conditions = ""
	groups = _tree_values("Customer Group", filters.customer_group)
	if groups:
		conditions += " AND c.customer_group IN %(groups)s"
		values["groups"] = tuple(groups)
	territories = _tree_values("Territory", filters.territory)
	if territories:
		conditions += " AND c.territory IN %(territories)s"
		values["territories"] = tuple(territories)
	if values["max_days"] > 0:
		conditions += " AND o.last_order_date >= DATE_SUB(CURDATE(), INTERVAL %(max_days)s DAY)"
	if values["cooldown"] > 0:
		conditions += """
			AND NOT EXISTS (
				SELECT 1 FROM `tabCommunication` cm
				WHERE cm.reference_doctype = 'Customer'
					AND cm.reference_name = c.name
					AND cm.communication_medium = 'Email'
					AND cm.sent_or_received = 'Sent'
					AND cm.communication_date >= DATE_SUB(NOW(), INTERVAL %(cooldown)s DAY)
			)"""

	if frappe.db.table_exists(DRAFT_DOCTYPE):
		# A customer whose email waits for review (or failed to send) is not picked again, so the
		# same customers do not fill every run. Reviewed ones follow the cooldown.
		conditions += """
			AND NOT EXISTS (
				SELECT 1 FROM `tabInactive Customer Draft` d
				WHERE d.customer = c.name
					AND (
						d.status IN ('Awaiting Approval', 'Failed')
						OR (
							%(cooldown)s > 0
							AND d.status IN ('Sent', 'Rejected', 'Blocked')
							AND d.creation >= DATE_SUB(NOW(), INTERVAL %(cooldown)s DAY)
						)
					)
			)"""

	rows = frappe.db.sql(
		f"""
		SELECT
			c.name AS customer,
			c.customer_name,
			c.customer_group,
			c.territory,
			c.customer_primary_contact AS contact_name,
			c.email_id AS customer_email,
			o.last_order_date,
			o.num_orders,
			o.total_value,
			DATEDIFF(CURDATE(), o.last_order_date) AS days_since_last_order
		FROM `tabCustomer` c
		INNER JOIN (
			SELECT so.customer,
				MAX(so.{date_field}) AS last_order_date,
				COUNT(so.name) AS num_orders,
				SUM(so.base_net_total) AS total_value
			FROM `tab{filters.order_basis}` so
			WHERE so.docstatus = 1 {return_clause}
			GROUP BY so.customer
		) o ON o.customer = c.name
		WHERE c.disabled = 0
			AND o.last_order_date <= DATE_SUB(CURDATE(), INTERVAL %(days)s DAY)
			{conditions}
		ORDER BY o.last_order_date DESC
		LIMIT %(fetch)s
		""",
		values,
		as_dict=True,
	)

	attach_emails(rows)
	rows = [row for row in rows if row.email]
	if rows:
		blocked = blocked_addresses([row.email for row in rows])
		rows = [row for row in rows if row.email not in blocked]
	for row in rows:
		row.order_basis = filters.order_basis
	return rows[:limit]


def blocked_addresses(emails):
	"""Addresses that are suppressed or that opted out in any way we record.

	A win-back email is marketing, so any opt-out excludes the address: suppression (bounce,
	spam), an unsubscribe from any email type, Email Unsubscribe rows (global, Customer,
	Contact or Lead), a Lead that is unsubscribed or "Do Not Contact", and an unsubscribed
	Contact that has the address among any of its email addresses.
	"""
	emails = sorted({str(email or "").strip().lower() for email in emails if email})
	if not emails:
		return set()
	blocked = set(suppressed_addresses(emails))
	for offset in range(0, len(emails), 500):
		chunk = emails[offset : offset + 500]
		blocked.update(_opted_out(chunk))
	return blocked


def _lower(values):
	return {str(value or "").strip().lower() for value in values if value}


def _opted_out(emails):
	result = set()
	if frappe.db.table_exists("Email Subscription Preference"):
		result |= _lower(
			frappe.get_all(
				"Email Subscription Preference",
				filters={"email": ["in", emails], "status": "Unsubscribed"},
				pluck="email",
				limit_page_length=0,
			)
		)
	for row in frappe.get_all(
		"Email Unsubscribe",
		filters={"email": ["in", emails]},
		fields=["email", "global_unsubscribe", "reference_doctype"],
		limit_page_length=0,
	):
		if cint(row.global_unsubscribe) or row.reference_doctype in OPT_OUT_REFERENCES:
			result.add(str(row.email or "").strip().lower())
	lead_or_filters = [["Lead", "status", "=", "Do Not Contact"]]
	if frappe.db.has_column("Lead", "unsubscribed"):
		lead_or_filters.append(["Lead", "unsubscribed", "=", 1])
	opted_out_leads = frappe.get_all(
		"Lead",
		filters={"email_id": ["in", emails]},
		or_filters=lead_or_filters,
		fields=["email_id"],
		limit_page_length=0,
	)
	result |= _lower(row.email_id for row in opted_out_leads)
	contact_emails = frappe.get_all(
		"Contact Email", filters={"email_id": ["in", emails], "parenttype": "Contact"},
		fields=["parent", "email_id"], limit_page_length=0,
	)
	if contact_emails:
		unsubscribed = set(
			frappe.get_all(
				"Contact",
				filters={"name": ["in", sorted({row.parent for row in contact_emails})], "unsubscribed": 1},
				pluck="name",
				limit_page_length=0,
			)
		)
		result |= _lower(row.email_id for row in contact_emails if row.parent in unsubscribed)
	return result


def attach_emails(rows):
	"""Primary contact email first, then the customer's own email. Unsubscribed contacts get none."""
	contact_names = [row.contact_name for row in rows if row.contact_name]
	contacts = {}
	if contact_names:
		contacts = {
			c.name: c
			for c in frappe.get_all(
				"Contact",
				filters={"name": ["in", contact_names]},
				fields=["name", "email_id", "unsubscribed", "first_name"],
				limit_page_length=0,
			)
		}
	for row in rows:
		contact = contacts.get(row.contact_name)
		if contact and cint(contact.unsubscribed):
			row.email = None
			continue
		contact_email = (contact.email_id or "").strip() if contact else ""
		email = contact_email or row.customer_email
		row.email = str(email or "").strip().lower() or None
		row.contact_first_name = contact.first_name if contact else None


def get_recent_items(customer, order_basis, orders=3, limit=10):
	if order_basis not in ORDER_DOCTYPES:
		frappe.throw(_("Invalid order basis {0}").format(order_basis))
	date_field, item_doctype = ORDER_DOCTYPES[order_basis]
	return_clause = "AND is_return = 0" if order_basis == "Sales Invoice" else ""
	parents = frappe.db.sql_list(
		f"""SELECT name FROM `tab{order_basis}`
		WHERE customer = %s AND docstatus = 1 {return_clause}
		ORDER BY {date_field} DESC, name DESC LIMIT %s""",
		(customer, orders),
	)
	if not parents:
		return []
	return frappe.db.sql(
		f"""SELECT item_code, item_name, SUM(qty) AS qty, uom
		FROM `tab{item_doctype}`
		WHERE parenttype = %s AND parent IN %s
		GROUP BY item_code, item_name, uom
		ORDER BY SUM(base_net_amount) DESC
		LIMIT %s""",
		(order_basis, tuple(parents), limit),
		as_dict=True,
	)


def _field(result, name):
	if result is None:
		return None
	return result.get(name) if isinstance(result, dict) else getattr(result, name, None)


def draft_inactive_email(row, setting):
	from finbyzai.ai.agent.agent_service import AgentService

	items = get_recent_items(row["customer"], row["order_basis"])
	item_summary = "\n".join(
		f"- {i.item_name} ({float(i.qty or 0):g} {i.uom or ''})".rstrip() for i in items
	)
	result = AgentService(setting.inactive_email_agent).invoke(
		customer_name=row.get("customer_name") or "",
		contact_first_name=row.get("contact_first_name") or "",
		customer_group=row.get("customer_group") or "",
		territory=row.get("territory") or "",
		last_order_date=formatdate(row.get("last_order_date"), "d MMMM yyyy"),
		days_since_last_order=row.get("days_since_last_order") or "",
		num_orders=row.get("num_orders") or 0,
		recent_items=item_summary or "No item details.",
		today=formatdate(today(), "d MMMM yyyy"),
	)
	subject = _field(result, "subject")
	body = _field(result, "body")
	if not (str(subject or "").strip() and str(body or "").strip()):
		return None
	signature = (
		frappe.db.get_value("Email Account", setting.email_account, "signature")
		if setting.email_account
		else None
	)
	return {
		"subject": subject,
		"body": f"{body}<br><br>{signature}" if signature else body,
	}


def unsubscribe_footer(urls):
	"""A visible opt-out link at the end of the mail (Swiss UWG, GDPR objection)."""
	return (
		'<p style="margin-top:24px;font-size:12px;color:#6b7280">'
		+ frappe.utils.escape_html(_("If you do not want to receive these emails, you can"))
		+ f' <a href="{frappe.utils.escape_html(urls["unsubscribe_url"])}">'
		+ frappe.utils.escape_html(_("unsubscribe here"))
		+ "</a>.</p>"
	)


def send_followup(email, row, draft, sender, email_type):
	"""Create the Communication, then queue the mail with an unsubscribe link and List-Unsubscribe headers.

	The queue carries the email type, so ConsentQueueMixin checks consent again when it is handed to SMTP.

	This is a win-back/marketing flow, never transactional, and an opt-out can happen between the
	initial check (in process_inactive_customer / the review approval) and this final send — e.g. while
	the AI draft was being generated, or while a draft sat awaiting review. So re-check right before send.
	"""
	from finbyzreach.consent import add_list_headers

	if email_type == TRANSACTIONAL:
		frappe.throw(_("Inactive customer follow-up emails cannot use the Transactional email type"))
	email = str(email or "").strip().lower()
	if not email or email in blocked_addresses([email]):
		return None
	reason = consent_exclusion(email, email_type)
	if reason:
		return None

	from finbyzreach.subscription_preferences import address_urls, default_language

	urls = address_urls(email, email_type, language=default_language())
	content = draft["body"] + unsubscribe_footer(urls)
	communication = make(
		recipients=email,
		subject=draft["subject"],
		content=content,
		doctype="Customer",
		name=row["customer"],
		sender=sender,
		send_email=False,
	)
	queue = frappe.sendmail(
		recipients=[email],
		sender=sender,
		subject=draft["subject"],
		content=content,
		reference_doctype="Customer",
		reference_name=row["customer"],
		communication=communication["name"] if communication else None,
		delayed=True,
		add_unsubscribe_link=0,
		unsubscribe_method=UNSUBSCRIBE_METHOD,
		unsubscribe_params={"email_type": email_type},
	)
	if queue:
		add_list_headers(queue, urls["unsubscribe_url"])
	return queue


def review_before_sending(setting):
	"""Whether win-back emails wait for a person. A setting never saved counts as on."""
	value = setting.get("review_before_sending")
	return True if value is None else bool(cint(value))


def has_open_or_recent_draft(customer, cooldown_days=0):
	"""A draft for this customer is waiting, failed, or was reviewed within the cooldown."""
	if not frappe.db.table_exists(DRAFT_DOCTYPE):
		return False
	if frappe.db.exists(DRAFT_DOCTYPE, {"customer": customer, "status": ["in", ["Awaiting Approval", "Failed"]]}):
		return True
	if cint(cooldown_days) > 0:
		return bool(
			frappe.db.exists(
				DRAFT_DOCTYPE,
				{
					"customer": customer,
					"status": ["in", ["Sent", "Rejected", "Blocked"]],
					"creation": [">=", add_days(now_datetime(), -cint(cooldown_days))],
				},
			)
		)
	return False


def create_review_draft(email, row, draft, sender, email_type):
	"""Hold the AI draft for a person. Nothing is sent, and no Communication is made yet."""
	doc = frappe.get_doc(
		{
			"doctype": DRAFT_DOCTYPE,
			"customer": row["customer"],
			"email": email,
			"email_type": email_type,
			"sender": sender,
			"order_basis": row.get("order_basis"),
			"last_order_date": row.get("last_order_date"),
			"days_since_last_order": cint(row.get("days_since_last_order")),
			"subject": draft["subject"],
			"body": draft["body"],
			"status": "Awaiting Approval",
		}
	)
	doc.insert(ignore_permissions=True)
	return doc


def process_inactive_customer(row):
	setting = frappe.get_single("Lead Followup Setting")
	if not cint(setting.enable_inactive_customer_followup):
		return
	email = str(row.get("email") or "").strip().lower()
	# The address may have unsubscribed since the run queued this job.
	if not email or email in blocked_addresses([email]):
		return
	email_type = setting.get("inactive_email_type")
	if not email_type:
		frappe.log_error(
			"Inactive Customer Followup: no email type",
			"Choose an email type in Lead Followup Setting. A win-back email is marketing and needs one, "
			"so it can carry an unsubscribe link and be checked for consent.",
		)
		return
	if email_type == TRANSACTIONAL:
		# Defense in depth: this is a win-back/marketing flow and must never be sent as
		# Transactional (which bypasses consent_exclusion). LeadFollowupSetting.validate()
		# should already reject this, but guard here in case an old record still has it set.
		frappe.log_error(
			"Inactive Customer Followup: Transactional email type rejected",
			f"Customer {row.get('customer')}",
		)
		return
	reason = consent_exclusion(email, email_type)
	if reason:
		return
	review = review_before_sending(setting)
	if review and has_open_or_recent_draft(row.get("customer"), setting.get("followup_cooldown_days")):
		# One draft per customer: do not pay for another AI draft while one waits.
		return
	try:
		draft = draft_inactive_email(row, setting)
		if not draft:
			frappe.log_error(
				"Inactive Customer Followup: empty AI draft", f"Customer {row.get('customer')}"
			)
			return
		sender = (
			frappe.db.get_value("Email Account", setting.email_account, "email_id")
			if setting.email_account
			else None
		)
		if review:
			create_review_draft(email, row, draft, sender, email_type)
			return
		send_followup(email, row, draft, sender, email_type)
	except Exception:
		frappe.log_error(
			"Inactive Customer Followup failed", f"Customer {row.get('customer')}\n{frappe.get_traceback()}"
		)


@frappe.whitelist()
def preview_inactive_customers():
	"""Who the next run would email, using the saved settings. Sends nothing."""
	require_role("System Manager", "Social Media Manager", what=_("preview inactive customer follow-ups"))
	require_permission("Customer", "read")
	setting = frappe.get_single("Lead Followup Setting")
	rows = get_inactive_customer_followups(settings_filters(setting))
	return [
		{
			"customer": r.customer,
			"customer_name": r.customer_name,
			"email": r.email,
			"last_order_date": r.last_order_date,
			"days_since_last_order": r.days_since_last_order,
		}
		for r in rows
	]
