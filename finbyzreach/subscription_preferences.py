"""Email-address-scoped, purpose-specific marketing consent."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import timedelta

import frappe
from finbyzreach.permission_messages import check_doc_permission, require_role
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import get_datetime, get_url, now_datetime, validate_email_address
from frappe.utils.verified_command import _sign_message, get_signed_params

PREFERENCE_DOCTYPE = "Email Subscription Preference"
SETTINGS = "Subscription Center Settings"
LANGUAGE_DOCTYPE = "Subscription Center Language"
# Built-in language, used until marketing configures its own list in Subscription Center Settings.
# The consent pages also carry built-in texts for de, fr and it, used once those languages are added there.
DEFAULT_LANGUAGES = (("en", "English"),)
LANGUAGES = tuple(code for code, _label in DEFAULT_LANGUAGES)
FALLBACK_LANGUAGE = "en"
LANGUAGE_CODE = re.compile(r"^[a-z]{2,3}(-[a-z]{2,4})?$")
LANGUAGE_CACHE = "finbyzreach:subscription_languages"


def _load_language_options():
	rows = frappe.get_all(LANGUAGE_DOCTYPE, filters={"parent": SETTINGS, "parenttype": SETTINGS},
		fields=["code", "label"], order_by="idx asc", limit_page_length=0)
	options = []
	for row in rows if isinstance(rows, list) else []:
		code = str((row.get("code") if isinstance(row, dict) else "") or "").strip().lower()
		if LANGUAGE_CODE.match(code) and code not in dict(options):
			options.append((code, str(row.get("label") or code.upper()).strip()[:60]))
	return options


def language_options():
	"""[(code, label)] configured in Subscription Center Settings, else the built-in four."""
	options = frappe.cache.get_value(LANGUAGE_CACHE)
	if not options:
		try:
			options = _load_language_options()
		except Exception:
			# Before the migration that adds the language table: use the built-in list, do not cache it.
			return list(DEFAULT_LANGUAGES)
		options = options or list(DEFAULT_LANGUAGES)
		frappe.cache.set_value(LANGUAGE_CACHE, options)
	return [tuple(row) for row in options]


def clear_language_cache():
	frappe.cache.delete_value(LANGUAGE_CACHE)


def languages():
	return tuple(code for code, _label in language_options())


def language_labels():
	return dict(language_options())


def default_language():
	"""The site's System Settings language if configured here, else English, else the first configured one."""
	codes = languages()
	system = clean_language(frappe.db.get_single_value("System Settings", "language")) if codes else None
	if system in codes:
		return system
	return FALLBACK_LANGUAGE if FALLBACK_LANGUAGE in codes else codes[0]


def clean_language(value, fallback=None):
	"""A configured language code for value ("DE", "de-CH" -> "de"), else fallback."""
	text = str(value or "").strip().lower().replace("_", "-")
	codes = languages()
	if text in codes:
		return text
	if text[:2] in codes:
		return text[:2]
	return fallback


def normalize_email(email):
	email = str(email or "").strip().lower()
	validate_email_address(email, throw=True)
	return email


def preference_name(email, topic):
	return hashlib.sha256(f"{normalize_email(email)}\0{topic}".encode()).hexdigest()


def _topic(topic, active=True):
	fields = ["name", "category", "disabled", "description", "modified"]
	if frappe.db.has_column("Subscription Topic", "consent_required"):
		fields += ["consent_required", "double_opt_in", "deliver_while_pending"]
	row = frappe.db.get_value("Subscription Topic", topic, fields, as_dict=True)
	if row and "double_opt_in" not in row:
		row.update(consent_required=1, double_opt_in=1, deliver_while_pending=0)
	if not row or (active and row.disabled):
		frappe.throw(_("Subscription option is unavailable"))
	return row


def statuses(email):
	return {
		row.subscription_topic: row.status
		for row in frappe.get_all(
			PREFERENCE_DOCTYPE,
			filters={"email": normalize_email(email)},
			fields=["subscription_topic", "status"],
			limit_page_length=0,
		)
	}


def is_subscribed(email, topic):
	return statuses(email).get(topic) == "Subscribed"


def _save(email, topic, status, source, *, token_hash=None, expires=None, language=None):
	email = normalize_email(email)
	source = str(source or "")[:140]
	option = _topic(topic, active=status not in ("Unsubscribed", "Expired"))
	if option.category == "Topic":
		# Topics are preferences only: Subscribed or Unsubscribed, never Pending or Expired.
		if status == "Expired":
			return None
		if status == "Pending":
			status = "Subscribed"
	name = preference_name(email, topic)
	doc = frappe.get_doc(PREFERENCE_DOCTYPE, name, for_update=True) if frappe.db.exists(PREFERENCE_DOCTYPE, name) else frappe.new_doc(PREFERENCE_DOCTYPE)
	is_new = doc.is_new()
	if status == "Expired" and (
		is_new
		or doc.status != "Pending"
		or not doc.confirmation_expires_on
		or get_datetime(doc.confirmation_expires_on) >= now_datetime()
	):
		return None
	if is_new:
		doc.email = email
		doc.subscription_topic = topic
	# A new record defaults to Pending, so check is_new too: a direct subscribe must keep its consent text.
	if status == "Pending" or (status == "Subscribed" and (is_new or doc.status != "Pending")):
		doc.consent_version = str(option.get("modified") or "")
		doc.consent_text = option.get("description") or ""
		if language in languages():
			translated = frappe.db.get_value("Subscription Topic Translation", {"parent": topic, "language": language}, ["label", "description"], as_dict=True)
			if translated:
				doc.consent_text = "\n".join(value for value in [translated.label, translated.description] if value)
	doc.status = status
	if status != "Expired":
		# Keep where the request came from: a resend of a public sign-up still creates the Lead on confirm.
		doc.consent_source = source
	if language in languages() and doc.meta.has_field("language"):
		doc.language = language
	now = now_datetime()
	if status == "Pending":
		doc.requested_on = now
		doc.confirmation_hash = token_hash
		doc.confirmation_expires_on = expires
	elif status == "Subscribed":
		doc.confirmed_on = now
		# The hash stays so that opening the confirmation link again is checked against it.
		doc.confirmation_expires_on = None
	elif status == "Expired":
		# The link can no longer be used; confirmation_expires_on stays to show when it ran out.
		doc.confirmation_hash = None
	else:
		doc.unsubscribed_on = now
		doc.confirmation_hash = None
		doc.confirmation_expires_on = None
	if is_new:
		savepoint = "reach_subscription_preference_insert"
		frappe.db.savepoint(savepoint)
		try:
			doc.save(ignore_permissions=True)
		except frappe.DuplicateEntryError:
			# A concurrent request already inserted this (email, topic) row: discard this
			# insert attempt and retry against the now-existing row instead of erroring out.
			frappe.db.rollback(save_point=savepoint)
			return _save(email, topic, status, source, token_hash=token_hash, expires=expires, language=language)
	else:
		doc.save(ignore_permissions=True)
	frappe.get_doc({
		"doctype": "Email Subscription Event",
		"email": email,
		"subscription_topic": topic,
		"status": status,
		"source": source,
		"event_time": now,
		"consent_version": getattr(doc, "consent_version", None),
		"consent_text": getattr(doc, "consent_text", None),
	}).insert(ignore_permissions=True)
	return doc


def _save_reopen_request(email, topic, source, token, language=None):
	"""Store a confirmation token on an Unsubscribed row without changing its status.

	The opt-out keeps blocking mail (also for types that deliver while pending) until confirm()
	succeeds. A new request replaces the previous token.
	"""
	name = preference_name(email, topic)
	doc = frappe.get_doc(PREFERENCE_DOCTYPE, name, for_update=True)
	if doc.status != "Unsubscribed":
		return _save(email, topic, "Pending", source, token_hash=hashlib.sha256(token.encode()).hexdigest(),
			expires=now_datetime() + timedelta(days=2), language=language)
	doc.requested_on = now_datetime()
	doc.confirmation_hash = hashlib.sha256(token.encode()).hexdigest()
	doc.confirmation_expires_on = now_datetime() + timedelta(days=2)
	doc.consent_source = str(source or "")[:140]
	if language in languages() and doc.meta.has_field("language"):
		doc.language = language
	doc.save(ignore_permissions=True)
	return doc


DOI_COPY = {
	"de": {"subject": "Bitte bestätigen Sie Ihr Abonnement", "body": "Bitte bestätigen Sie Ihr Abonnement für «{0}».", "button": "Abonnement bestätigen",
		"ignore": "Wenn Sie sich nicht angemeldet haben, können Sie diese E-Mail ignorieren."},
	"fr": {"subject": "Veuillez confirmer votre abonnement", "body": "Veuillez confirmer votre abonnement à « {0} ».", "button": "Confirmer l'abonnement",
		"ignore": "Si vous ne vous êtes pas inscrit, vous pouvez ignorer cet e-mail."},
	"it": {"subject": "Conferma la tua iscrizione", "body": "Conferma la tua iscrizione a «{0}».", "button": "Conferma iscrizione",
		"ignore": "Se non ti sei iscritto, puoi ignorare questa email."},
	"en": {"subject": "Please confirm your subscription", "body": "Please confirm your subscription to “{0}”.", "button": "Confirm subscription",
		"ignore": "If you did not sign up, you can ignore this email."},
}


def topic_label(topic, language):
	label = frappe.db.get_value("Subscription Topic Translation", {"parent": topic, "language": language}, "label") if language else None
	return label or topic


def doi_message(topic, url, language):
	"""Double opt-in email in the subscriber's language (falls back to German).

	Subject, text, button and footer come from the published "Confirmation email" design,
	which marketing edits per language in Subscriptions & consent.
	"""
	from finbyzreach.preference_center import doi_email
	language = clean_language(language, default_language())
	return doi_email(language, topic_label(topic, language), url)


NAME_CACHE = "finbyzreach:pending_subscriber_name:"


def remember_name(email, first_name=None, last_name=None):
	"""Names typed on /subscribe wait in cache until the double opt-in is confirmed."""
	first_name, last_name = str(first_name or "").strip()[:140], str(last_name or "").strip()[:140]
	if first_name or last_name:
		frappe.cache.set_value(NAME_CACHE + email, {"first_name": first_name, "last_name": last_name}, expires_in_sec=3 * 86400)


def unsubscribe(email, topic, source="Email unsubscribe link"):
	if _topic(topic, active=False).category == "System":
		return None
	return _save(email, topic, "Unsubscribed", source)


def needs_confirmation(option, source=None, unverified=False):
	"""Whether subscribing needs the double opt-in email.

	Topics are preferences only: they never block an email, so they never need a confirmation.
	The public /subscribe page ("Public registration") always needs one for a mailing type,
	whatever its "Double opt-in" setting: a guest can type any address (decision 18.12).
	Elsewhere the setting decides: off means Subscribed at once, with no confirmation email
	(client decision, UAT retest 15.12). An address that opted out is the exception, see
	``request_subscription``: an anonymous request can never undo an opt-out. ``unverified``
	stays in the signature so callers do not change; it does not decide.
	"""
	if option.category == "Topic":
		return False
	return source == "Public registration" or bool(frappe.utils.cint(option.double_opt_in))


def request_subscription(email, topic, source="Preference center", language=None, *, confirmation_batch=None, subscriber_names=None, force=False, unverified=False):
	email = normalize_email(email)
	if language is not None and language not in languages():
		frappe.throw(_("Unsupported subscription language"))
	consent_metadata = {"language": language} if language else {}
	option = _topic(topic)
	if option.category == "System":
		frappe.throw(_("System email types are not subscription preferences"))
	if is_subscribed(email, topic):
		return "Subscribed"
	existing = frappe.db.get_value(
		PREFERENCE_DOCTYPE, preference_name(email, topic),
		["status", "requested_on", "confirmation_hash"], as_dict=True,
	)
	# Anyone can type any address on a public form, so such a request must never undo an opt-out.
	# The row stays Unsubscribed until the owner of the mailbox opens the confirmation link.
	reopen = bool(existing and existing.status == "Unsubscribed" and (unverified or source == "Public registration"))
	if not reopen and not needs_confirmation(option, source, unverified):
		_save(email, topic, "Subscribed", source, **consent_metadata)
		return "Subscribed"

	waiting = existing and (existing.status == "Pending" or (reopen and existing.confirmation_hash))
	if not force and waiting and existing.requested_on and now_datetime() - get_datetime(existing.requested_on) < timedelta(minutes=10):
		return "Pending"
	from finbyzreach.consent import suppressed_addresses, policy_ready
	if suppressed_addresses([email]):
		frappe.throw(_("A confirmation email cannot be sent to this address"))
	token = secrets.token_urlsafe(32)
	if reopen:
		doc = _save_reopen_request(email, topic, source, token, **consent_metadata)
	else:
		doc = _save(
			email, topic, "Pending", source,
			token_hash=hashlib.sha256(token.encode()).hexdigest(),
			expires=now_datetime() + timedelta(days=2),
			**consent_metadata,
		)
	if subscriber_names:
		remember_name(doc.name + ":" + hashlib.sha256(token.encode()).hexdigest(), **subscriber_names)
	url = get_url(f"/confirm_subscription?preference={doc.name}&token={token}&lang={clean_language(language, default_language())}")
	subject, message = doi_message(topic, url, language)
	if confirmation_batch is not None:
		confirmation_batch.append((subject, message))
		return "Pending"
	_queue_confirmation(email, subject, message)
	return "Pending"


def confirmation_document(message):
	"""A complete HTML email, sent as raw HTML so Frappe adds no "Sent via ERPNext" footer."""
	# Raw HTML passes through Jinja; the texts are escaped already, so braces only need neutralising.
	body = str(message or "").replace("{", "&#123;").replace("}", "&#125;")
	return ('<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
		'</head><body style="margin:0;padding:24px 16px;background:#ffffff">' + body + "</body></html>")


def _queue_confirmation(email, subject, message):
	from finbyzreach.consent import policy_ready
	queue_options = {}
	if policy_ready():
		queue_options = {"add_unsubscribe_link": 0,
			"unsubscribe_method": "/api/method/finbyzreach.subscription_preferences.unsubscribe_address",
			"unsubscribe_params": {"email_type": "Transactional"}}
	queue = frappe.sendmail(
		**queue_options,
		delayed=True,
		recipients=[email],
		subject=subject,
		message=confirmation_document(message),
		raw_html=True,
	)
	if queue and isinstance(getattr(queue, "name", None), str):
		frappe.enqueue_doc("Email Queue", queue.name, "send", queue="short", enqueue_after_commit=True)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=5, seconds=600)
def request_public_subscriptions(email, selected_topics, language=None, first_name=None, last_name=None):
	selected = frappe.parse_json(selected_topics) if isinstance(selected_topics, str) else selected_topics
	if not isinstance(selected, list) or not selected or len(selected) > 20 or not all(isinstance(topic, str) for topic in selected) or len(set(selected)) != len(selected):
		frappe.throw(_("Choose one or more subscription options"), frappe.ValidationError)
	email = normalize_email(email)
	frappe.form_dict.email = email
	return _request_public_address(email, selected, language, first_name, last_name)


@rate_limit(key="email", limit=1, seconds=600)
def _request_public_address(email, selected, language, first_name, last_name):
	# Quota keyed on (ip, email): the same requester retrying for the same address is still
	# throttled, but a third party on another IP can no longer single-shot-lock a victim's
	# email out of signing up merely by knowing it (REACH-L3).
	from finbyzreach.consent import suppressed_addresses
	# The answer depends on the chosen mailing types only (public information), never on the
	# address: its consent and suppression status stay private.
	answer = "Pending" if any(needs_confirmation(_topic(topic), "Public registration") for topic in selected) else "Subscribed"
	if suppressed_addresses([email]):
		return answer
	batch = []
	for topic in selected:
		request_subscription(email, topic, "Public registration", language=language,
			confirmation_batch=batch, subscriber_names={"first_name": first_name, "last_name": last_name})
	if batch:
		_queue_confirmation(email, batch[0][0], "<hr>".join(message for _, message in batch))
	return answer


def _ensure_public_subscriber_lead(email, name_key=None):
	"""Make a confirmed public subscriber available to Lead-based campaigns."""
	if frappe.db.exists("Lead", {"email_id": email}):
		return
	names = frappe.cache.get_value(NAME_CACHE + (name_key or email)) or {}
	lead = {"doctype": "Lead", "email_id": email, "status": "Lead", "utm_source": _newsletter_signup_source()}
	lead.update({key: value for key, value in names.items() if key in ("first_name", "last_name") and value})
	frappe.get_doc(lead).insert(ignore_permissions=True)
	frappe.cache.delete_value(NAME_CACHE + (name_key or email))


NEWSLETTER_SIGNUP_SOURCE = "Newsletter Sign-up"


def _newsletter_signup_source():
	"""UTM source for Leads from /subscribe, so sales automation can leave them out."""
	if not frappe.db.exists("UTM Source", NEWSLETTER_SIGNUP_SOURCE):
		frappe.get_doc({"doctype": "UTM Source", "name": NEWSLETTER_SIGNUP_SOURCE}).insert(ignore_permissions=True)
	return NEWSLETTER_SIGNUP_SOURCE


def confirm(preference, token):
	# A guest sends both values. Anything but a plain string (a dict would be read as filters) is refused,
	# and a missing record gets the same answer as a wrong token, so the link reveals nothing.
	if not isinstance(preference, str) or not isinstance(token, str) or not preference or not token:
		frappe.throw(_("This confirmation link is invalid or expired"), frappe.PermissionError)
	if not frappe.db.exists(PREFERENCE_DOCTYPE, preference):
		frappe.throw(_("This confirmation link is invalid or expired"), frappe.PermissionError)
	doc = frappe.get_doc(PREFERENCE_DOCTYPE, preference, for_update=True)
	token_matches = bool(doc.confirmation_hash) and hmac.compare_digest(
		doc.confirmation_hash, hashlib.sha256(token.encode()).hexdigest()
	)
	if doc.status == "Subscribed" and doc.confirmed_on and token_matches:
		# Opening the link again (or a second tab) after confirming is not an error.
		return doc.email
	if doc.status not in ("Pending", "Unsubscribed") or not doc.confirmation_hash or not doc.confirmation_expires_on:
		frappe.throw(_("This confirmation link is invalid or expired"), frappe.PermissionError)
	if now_datetime() > get_datetime(doc.confirmation_expires_on) or not token_matches:
		frappe.throw(_("This confirmation link is invalid or expired"), frappe.PermissionError)
	name_key = preference + ":" + doc.confirmation_hash
	_save(doc.email, doc.subscription_topic, "Subscribed", "Double opt-in confirmation")
	if doc.consent_source == "Public registration":
		_ensure_public_subscriber_lead(doc.email, name_key=name_key)
	return doc.email


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=20, seconds=600)
def confirm_subscription(preference, token):
	# The page does not need the address, so a guest never gets it back.
	confirm(preference, token)


def signed_recipient(campaign_recipient, signed_query_string):
	"""Bind a public request to the email actually used for this campaign row."""
	from urllib.parse import parse_qs

	try:
		params, signature = str(signed_query_string or "").rsplit("&_signature=", 1)
	except ValueError:
		frappe.throw(_("Invalid preference link"), frappe.PermissionError)
	if not signature.isascii() or not hmac.compare_digest(signature, _sign_message(params)):
		frappe.throw(_("Invalid preference link"), frappe.PermissionError)
	parsed = parse_qs(params)
	if parsed.get("campaign_recipient", [None])[0] != campaign_recipient:
		frappe.throw(_("Invalid preference link"), frappe.PermissionError)
	if not frappe.db.exists("Email Campaign", campaign_recipient):
		frappe.throw(_("Campaign recipient not found"), frappe.DoesNotExistError)
	recipient = frappe.get_doc("Email Campaign", campaign_recipient)
	email = normalize_email(recipient.custom_normalized_email or recipient.custom_recipient_email)
	if parsed.get("email") and normalize_email(parsed["email"][0]) != email:
		frappe.throw(_("Invalid preference link"), frappe.PermissionError)
	return recipient, email


def email_language(campaign_name):
	"""Language of the email that was sent, taken from its template (CS-05)."""
	template = frappe.db.get_value("Campaign", campaign_name, "custom_email_template") if campaign_name else None
	if template and frappe.db.has_column("Email Template", "custom_language"):
		return clean_language(frappe.db.get_value("Email Template", template, "custom_language"))
	return None


def recipient_language(recipient):
	"""The person's own language for a campaign row: the Contact first, then the Lead / Customer."""
	doctype = recipient.get("email_campaign_for") or "Lead"
	records = []
	if recipient.get("custom_contact"):
		records.append(("Contact", recipient.get("custom_contact")))
	if doctype in ("Lead", "Contact", "Customer") and recipient.get("recipient"):
		records.append((doctype, recipient.get("recipient")))
	for record_doctype, name in records:
		fields = [field for field in ("custom_preferred_language", "language") if frappe.db.has_column(record_doctype, field)]
		values = frappe.db.get_value(record_doctype, name, fields, as_dict=True) if fields else None
		for field in fields:
			language = clean_language((values or {}).get(field))
			if language:
				return language
	return None


def recipient_urls(recipient):
	"""Links in a campaign email use the email's language, else the recipient's, else German."""
	params = {"campaign_recipient": recipient.name, "email": normalize_email(recipient.custom_normalized_email or recipient.custom_recipient_email)}
	params["lang"] = email_language(recipient.get("campaign_name")) or recipient_language(recipient) or default_language()
	signed = get_signed_params(params)
	return {
		"unsubscribe_url": get_url(f"/api/method/finbyzreach.email_marketing.unsubscribe_marketing?{signed}"),
		"email_preference_center_url": get_url(f"/manage_subscriptions?{signed}"),
	}


def topic_rows(email, language="en"):
	language = clean_language(language, default_language())
	state = statuses(email) if email else {}
	rows = []
	doi_field = ["double_opt_in"] if frappe.db.has_column("Subscription Topic", "double_opt_in") else []
	for topic in frappe.get_all("Subscription Topic", filters={"disabled": 0, "category": ["in", ["Mailing Type", "Topic"]]}, fields=["name", "description", "category", *doi_field], order_by="category asc, name asc", limit_page_length=0):
		translation = frappe.db.get_value("Subscription Topic Translation", {"parent": topic.name, "language": language}, ["label", "description"], as_dict=True)
		rows.append({
			"name": topic.name,
			"label": translation.label if translation and translation.label else topic.name,
			"description": translation.description if translation and translation.description else topic.description,
			"category": topic.category or "Mailing Type",
			"status": state.get(topic.name, "Unknown"),
			# Subscribing to these sends a confirmation email, so Desk asks for its language first.
			"double_opt_in": int((topic.category or "Mailing Type") == "Mailing Type" and frappe.utils.cint(topic.get("double_opt_in"))),
		})
	return rows


def save_selection(email, selected, visible, source="Preference center", language=None):
	"""Only modify the active options shown to the user; preserve disabled ones."""
	if not all(isinstance(topic, str) for topic in selected + visible):
		frappe.throw(_("Invalid subscription selection"), frappe.ValidationError)
	selected, visible = set(selected), set(visible)
	active = set(frappe.get_all("Subscription Topic", filters={"disabled": 0, "category": ["in", ["Mailing Type", "Topic"]]}, pluck="name", limit_page_length=0))
	if visible != active or not selected <= visible:
		frappe.throw(_("Subscription options changed. Please reload the page."), frappe.ValidationError)
	before = statuses(email)
	result = {}
	for topic in active:
		if topic in selected:
			if before.get(topic) != "Subscribed":
				result[topic] = request_subscription(email, topic, source, **({"language": language} if language else {}))
		else:
			if before.get(topic) in ("Subscribed", "Pending"):
				unsubscribe(email, topic, source)
				result[topic] = "Unsubscribed"
	return result


@frappe.whitelist()
def get_person_preferences(doctype, name, email=None):
	if doctype not in ("Lead", "Contact"):
		frappe.throw(_("Unsupported record"), frappe.PermissionError)
	doc = frappe.get_doc(doctype, name)
	check_doc_permission(doc, "read")
	emails = [doc.email_id] if doctype == "Lead" else [row.email_id for row in doc.get("email_ids") or []]
	emails = list(dict.fromkeys(normalize_email(value) for value in emails if value))
	chosen = normalize_email(email) if email else (emails[0] if emails else None)
	if chosen and chosen not in emails:
		frappe.throw(_("Email is not on this record"), frappe.PermissionError)
	return {"email": chosen, "emails": emails, "topics": topic_rows(chosen) if chosen else [], "language": record_language(doc)}


def record_language(doc):
	"""The person's language for consent emails: preferred, then record language, else default_language()."""
	return clean_language(doc.get("custom_preferred_language") or doc.get("language"), default_language())


@frappe.whitelist(methods=["POST"])
def set_person_preference(doctype, name, topic, subscribed, email=None, language=None):
	if doctype not in ("Lead", "Contact"):
		frappe.throw(_("Unsupported record"), frappe.PermissionError)
	doc = frappe.get_doc(doctype, name)
	check_doc_permission(doc, "write")
	require_role("Marketing Manager", "System Manager", what=_("change a person's subscriptions"))
	person = get_person_preferences(doctype, name, email)
	if not person["email"]:
		frappe.throw(_("This record has no email address"))
	if frappe.utils.cint(subscribed):
		# The confirmation email goes out in the language chosen in Desk, else the person's own.
		language = clean_language(language) or person.get("language") or default_language()
		return request_subscription(person["email"], topic, "Desk: " + doctype + " " + name, language=language)
	unsubscribe(person["email"], topic, "Desk: " + doctype + " " + name)
	return "Unsubscribed"


def address_urls(email, email_type, language=None):
	params = {"consent_email": normalize_email(email), "email_type": email_type, "lang": clean_language(language, default_language())}
	signed = get_signed_params(params)
	return {
		"unsubscribe_url": get_url(f"/api/method/finbyzreach.subscription_preferences.unsubscribe_address?{signed}"),
		"email_preference_center_url": get_url(f"/manage_subscriptions?{signed}"),
		"unsubscribe_all_url": get_url("/api/method/finbyzreach.subscription_preferences.unsubscribe_address?" + get_signed_params({**params, "scope": "all"})),
	}


def signed_address(signed_query_string):
	from urllib.parse import parse_qs
	try:
		params, signature = str(signed_query_string or "").rsplit("&_signature=", 1)
	except ValueError:
		frappe.throw(_("Invalid preference link"), frappe.PermissionError)
	if not signature.isascii() or not hmac.compare_digest(signature, _sign_message(params)):
		frappe.throw(_("Invalid preference link"), frappe.PermissionError)
	values = parse_qs(params)
	if any(len(values.get(key, [])) != 1 for key in ("consent_email", "email_type")):
		frappe.throw(_("Invalid preference link"), frappe.PermissionError)
	return normalize_email(values["consent_email"][0]), values["email_type"][0], values


UNSUBSCRIBE_PAGE = "unsubscribe_status"


def _unsubscribe_language(language=None):
	return clean_language(language or frappe.form_dict.get("lang"), default_language())


def confirm_unsubscribe_page(language=None):
	"""A scanner opening GET cannot change preferences; a person submits POST.

	Shown in the email's language (lang in the signed link) with the preference center design.
	"""
	from frappe.sessions import get_csrf_token
	language = _unsubscribe_language(language)
	frappe.respond_as_web_page(_("Unsubscribe"), "", indicator_color="blue", template=UNSUBSCRIBE_PAGE,
		context={"unsubscribe_mode": "confirm", "language": language, "csrf_token": get_csrf_token()})


def unsubscribed_page(language=None, topic=None):
	"""Result page after the unsubscribe, in the email's language and the preference center design."""
	language = _unsubscribe_language(language)
	frappe.respond_as_web_page(_("Unsubscribed"), "", indicator_color="green", template=UNSUBSCRIBE_PAGE,
		context={"unsubscribe_mode": "done", "language": language,
			"topic_label": topic_label(topic, language) if topic else ""})


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def unsubscribe_address(**kwargs):
	raw = frappe.safe_decode(getattr(frappe.request, "query_string", b""))
	email, email_type, values = signed_address(raw)
	if frappe.request.method == "GET":
		return confirm_unsubscribe_page()
	types = frappe.get_all("Subscription Topic", filters={"category": "Mailing Type"}, pluck="name", limit_page_length=0) if values.get("scope") == ["all"] else [email_type]
	for topic in types:
		if _topic(topic, active=False).category != "System":
			unsubscribe(email, topic)
	unsubscribed_page(values.get("lang", [None])[0])
	return "success"


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=10, seconds=600)
def update_address_preferences(selected_topics, visible_topics, signed_query_string, **kwargs):
	email, _email_type, values = signed_address(signed_query_string)
	selected = frappe.parse_json(selected_topics) if isinstance(selected_topics, str) else selected_topics
	visible = frappe.parse_json(visible_topics) if isinstance(visible_topics, str) else visible_topics
	if not isinstance(selected, list) or not isinstance(visible, list):
		frappe.throw(_("Invalid subscription selection"), frappe.ValidationError)
	save_selection(email, selected, visible, language=clean_language(values.get("lang", [None])[0], default_language()))
	return "success"


EXPIRED_SOURCE = "Confirmation link expired"


def expire_pending_confirmations():
	"""Daily: a pending double opt-in whose link ran out becomes Expired (never counts as subscribed)."""
	rows = frappe.get_all(PREFERENCE_DOCTYPE, filters={"status": "Pending", "confirmation_expires_on": ["<", now_datetime()]},
		fields=["name", "email", "subscription_topic"], limit_page_length=0)
	expired = 0
	for row in rows:
		frappe.db.savepoint("expire_subscription")
		try:
			if _save(row.email, row.subscription_topic, "Expired", EXPIRED_SOURCE):
				expired += 1
		except Exception:
			frappe.db.rollback(save_point="expire_subscription")
			frappe.log_error(title="Could not expire pending subscription", message=row.name)
	return expired


@frappe.whitelist(methods=["POST"])
def resend_confirmation(name, language=None):
	"""Desk: send a new confirmation email for a pending or expired double opt-in."""
	doc = frappe.get_doc(PREFERENCE_DOCTYPE, name)
	check_doc_permission(doc, "write")
	require_role("Marketing Manager", "System Manager", what=_("resend a confirmation email"))
	if doc.status not in ("Pending", "Expired"):
		frappe.throw(_("Only a pending or expired confirmation can be sent again"))
	language = clean_language(language) or clean_language(doc.get("language")) or default_language()
	# A public sign-up keeps its source, so the Lead is still created when the person confirms.
	source = doc.consent_source if doc.consent_source == "Public registration" else "Desk: resend confirmation"
	# A resend must only ever send an email. For an option that no longer uses a confirmation
	# (a topic, or double opt-in turned off since), request_subscription would mark the person
	# Subscribed at once, although they never confirmed.
	if not needs_confirmation(_topic(doc.subscription_topic, active=False), source):
		frappe.throw(_("{0} does not use a confirmation email, so there is nothing to send again.").format(
			doc.subscription_topic))
	return request_subscription(doc.email, doc.subscription_topic, source, language=language, force=True)


@frappe.whitelist(methods=["GET"])
def language_choices():
	"""[(code, label)] of the configured languages, for Desk dialogs."""
	return language_options()
