import frappe
from finbyzreach.permission_messages import can_list, require_permission


@frappe.whitelist(methods=["GET"])
def overview():
	require_permission("Subscription Topic", "read")
	from finbyzreach.consent import policy_ready
	if not policy_ready():
		frappe.throw("Apply the consent policy migration to enable this page")
	types = frappe.get_list("Subscription Topic", fields=["name", "category", "disabled", "description", "consent_required", "double_opt_in", "deliver_while_pending"], order_by="category asc, name asc", limit_page_length=500)
	can_count = frappe.has_permission("Email Subscription Preference", "read")
	counts = {}
	if can_count and types:
		for row in frappe.get_list("Email Subscription Preference", filters={"subscription_topic": ["in", [t.name for t in types]]}, fields=["subscription_topic", "status", {"COUNT": "name", "as": "total"}], group_by="subscription_topic, status", limit_page_length=1500):
			counts.setdefault(row.subscription_topic, {})[row.status] = row.total
	labels = {}
	if types:
		for row in frappe.get_all("Subscription Topic Translation", filters={"parent": ["in", [t.name for t in types]], "parenttype": "Subscription Topic"},
				fields=["parent", "language", "label"], limit_page_length=0):
			labels.setdefault(row.parent, {})[row.language] = row.label
	from finbyzreach.subscription_preferences import language_options
	return {"types": types, "labels": labels, "languages": language_options(), "can_design": frappe.has_permission("Subscription Center Settings", "write"), "counts": counts if can_count else None, "can_edit": frappe.has_permission("Subscription Topic", "write"), "can_create": frappe.has_permission("Subscription Topic", "create"), "can_delete": frappe.has_permission("Subscription Topic", "delete"), "can_log": frappe.has_permission("Email Subscription Event", "read"), "can_preview": can_count}


@frappe.whitelist(methods=["GET"])
def address_preview(email):
	"""Per mailing type: would this address receive it? Then the topic preferences, which never block."""
	require_permission("Email Subscription Preference", "read")
	from frappe import _
	from frappe.utils import cint
	from finbyzreach.subscription_preferences import normalize_email
	from finbyzreach.consent import consent_exclusion, suppressed_addresses, POLICY_FIELDS
	email = normalize_email(email)
	state = {row.subscription_topic: row.status for row in frappe.get_list("Email Subscription Preference", filters={"email": email}, fields=["subscription_topic", "status"], limit_page_length=500)}
	blocks = suppressed_addresses([email])
	rows = frappe.get_list("Subscription Topic", filters={"disabled": 0, "category": ["in", ["Mailing Type", "System"]]}, fields=POLICY_FIELDS, order_by="name asc", limit_page_length=500)
	result = []
	for row in rows:
		row.available = True
		status = state.get(row.name)
		# A type that needs no consent (Transactional, or a mailing type without consent) has no subscription to show.
		shown = status or (_("No subscription needed") if row.category == "System" or not cint(row.consent_required) else _("Not subscribed"))
		result.append({"name": row.name, "category": row.category, "status": shown,
			"reason": consent_exclusion(email, row.name, policy=row, suppressions=blocks, status=status, status_loaded=True)})
	topics = frappe.get_list("Subscription Topic", filters={"disabled": 0, "category": "Topic"}, fields=["name"], order_by="name asc", limit_page_length=500)
	for topic in topics:
		# Topics are preferences only: Subscribed or Unsubscribed, never a reason to block an email.
		result.append({"name": topic.name, "category": "Topic", "status": state.get(topic.name) or _("Not chosen"), "reason": None})
	return result


LOG_FIELDS = ["name", "event_time", "email", "subscription_topic", "status", "source", "consent_version", "consent_text"]

# Sources that carry a record or a batch name are shown as one group, so the filter stays short.
SOURCE_GROUPS = (("Desk: ", "Manual (Desk)"), ("Import ", "Import"))


def source_group(source):
	"""'Desk: Lead CRM-LEAD-1' -> 'Manual (Desk)'. Other sources stay as they are."""
	source = str(source or "")
	for prefix, label in SOURCE_GROUPS:
		if source.startswith(prefix):
			return label
	return source


def _log_filters(search=None, status=None, topic=None, source=None):
	filters, or_filters = {}, None
	if status:
		filters["status"] = status
	if topic:
		filters["subscription_topic"] = topic
	if source:
		source = str(source)[:140]
		prefix = next((prefix for prefix, label in SOURCE_GROUPS if label == source), None)
		filters["source"] = ["like", prefix.replace("%", "") + "%"] if prefix else source
	if search:
		or_filters = {"email": ["like", f"%{str(search).strip().lower()[:140]}%"]}
	return filters, or_filters


def _source_options():
	"""The groups that exist, then the other distinct sources."""
	options = []
	for prefix, label in SOURCE_GROUPS:
		if frappe.db.exists("Email Subscription Event", {"source": ["like", prefix + "%"]}):
			options.append(label)
	own = [prefix + "%" for prefix, _ in SOURCE_GROUPS]
	filters = [["source", "not like", pattern] for pattern in own] + [["source", "is", "set"]]
	rows = frappe.get_all(
		"Email Subscription Event", filters=filters, pluck="source", distinct=True, order_by="source asc", limit_page_length=200
	)
	return sorted(set(options)) + [value for value in rows if value]


def _desk_record(source):
	"""('Lead', 'CRM-LEAD-1') for 'Desk: Lead CRM-LEAD-1', else None."""
	parts = str(source or "").split(" ", 2)
	if len(parts) == 3 and parts[0] == "Desk:" and parts[1] in ("Lead", "Contact"):
		return {"doctype": parts[1], "name": parts[2]}
	return None


def _version_label(row):
	"""What a reader needs from the raw version stamp: the mailing type and the date the text was valid from."""
	if not row.get("consent_version"):
		return ""
	try:
		stamp = str(frappe.utils.get_datetime(row.consent_version))[:16]
	except Exception:
		return str(row.consent_version)
	return f"{row.subscription_topic} · {stamp}"


def _people(emails):
	"""Contact or lead behind each address, limited to records the user may read."""
	people = {}
	if not emails:
		return people
	# Names are a convenience: skip a type the user may not list instead of failing the whole log.
	leads = frappe.get_list("Lead", filters={"email_id": ["in", list(emails)]}, fields=["name", "lead_name", "email_id"], limit_page_length=0) if can_list("Lead") else []
	contacts = frappe.get_list("Contact", filters={"email_id": ["in", list(emails)]}, fields=["name", "full_name", "email_id"], limit_page_length=0) if can_list("Contact") else []
	for row in leads:
		people.setdefault((row.email_id or "").lower(), {"doctype": "Lead", "name": row.name, "label": row.lead_name or row.name})
	for row in contacts:
		people[(row.email_id or "").lower()] = {"doctype": "Contact", "name": row.name, "label": row.full_name or row.name}
	return people


@frappe.whitelist(methods=["GET"])
def consent_log(search=None, status=None, topic=None, source=None, start=0):
	"""CS-10: consent log with search, filters and the matching contact or lead."""
	require_permission("Email Subscription Event", "read")
	filters, or_filters = _log_filters(search, status, topic, source)
	start = max(0, frappe.utils.cint(start))
	rows = frappe.get_list("Email Subscription Event", filters=filters, or_filters=or_filters, fields=LOG_FIELDS,
		order_by="event_time desc, name desc", start=start, limit_page_length=51)
	people = _people({row.email for row in rows[:50]})
	for row in rows:
		row["person"] = people.get(row.email)
		row["source_group"] = source_group(row.source)
		row["source_record"] = _desk_record(row.source)
		row["version_label"] = _version_label(row)
	return {"rows": rows[:50], "has_more": len(rows) > 50,
		"can_export": frappe.has_permission("Email Subscription Event", "export"),
		"sources": _source_options()}


@frappe.whitelist(methods=["GET"])
def export_consent_log(search=None, status=None, topic=None, source=None):
	require_permission("Email Subscription Event", "export")
	from frappe.utils.csvutils import to_csv
	filters, or_filters = _log_filters(search, status, topic, source)
	rows = frappe.get_list("Email Subscription Event", filters=filters, or_filters=or_filters, fields=LOG_FIELDS,
		order_by="event_time desc, name desc", limit_page_length=50000)
	people = _people({row.email for row in rows})
	safe = lambda value: "'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")) else value
	data = [["Date and time", "Contact / lead", "Email", "Mailing type / topic", "Action", "Source", "Text version", "Consent text"]]
	for row in rows:
		person = people.get(row.email) or {}
		data.append([str(row.event_time or ""), safe(person.get("label") or ""), safe(row.email), safe(row.subscription_topic),
			row.status, safe(row.source), safe(_version_label(row)), safe(row.consent_text or "")])
	frappe.response["filecontent"] = to_csv(data)
	frappe.response["type"] = "download"
	frappe.response["filename"] = "consent_log.csv"


@frappe.whitelist(methods=["POST"])
def save_languages(languages):
	"""CS: marketing manages the languages of the consent pages here, without a developer.

	Each row is {code, label}; codes are ISO style ("de", "fr", "de-ch"). Existing translations of
	removed languages are kept, so adding a language back brings its texts back.
	"""
	require_permission("Subscription Center Settings", "write")
	from finbyzreach.subscription_preferences import LANGUAGE_CODE, SETTINGS, clear_language_cache, language_options

	try:
		rows = frappe.parse_json(languages) if isinstance(languages, str) else languages
	except ValueError:
		rows = None
	if not isinstance(rows, list):
		frappe.throw(frappe._("Invalid language list"))
	cleaned, seen = [], set()
	for row in rows[:30]:
		if not isinstance(row, dict):
			continue
		code = str(row.get("code") or "").strip().lower()
		label = str(row.get("label") or "").strip()[:60]
		if not code and not label:
			continue
		if not LANGUAGE_CODE.match(code):
			frappe.throw(frappe._("{0} is not a language code. Use two letters, for example de, fr, it or en.").format(frappe.bold(code or label)))
		if code in seen:
			frappe.throw(frappe._("The language {0} is in the list twice.").format(frappe.bold(code)))
		seen.add(code)
		cleaned.append({"code": code, "label": label or code.upper()})
	if not cleaned:
		frappe.throw(frappe._("Keep at least one language."))
	settings = frappe.get_doc(SETTINGS)
	settings.set("languages", [])
	for row in cleaned:
		settings.append("languages", row)
	settings.save()
	clear_language_cache()
	return {"languages": language_options()}
