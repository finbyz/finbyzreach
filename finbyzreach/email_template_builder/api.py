from __future__ import annotations

import hashlib
import json
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frappe
from finbyzreach.permission_messages import check_doc_permission, require_permission, require_role
from frappe.email.email_body import get_formatted_html
from frappe import _
from frappe.utils import cint, get_datetime, get_system_timezone, get_url, validate_email_address
from frappe.utils.verified_command import get_signed_params
from frappe.utils.jinja import validate_template

from finbyzreach.consent import TRANSACTIONAL, suppressed_addresses

from .compiler import compile_schema
from .constants import EMAIL_TEMPLATE_DOCTYPE, EMAIL_TEMPLATE_MASTER_DOCTYPE, MAX_COMPONENT_BYTES, MAX_METADATA_BYTES
from .reference_fields import (
	app_variable_samples,
	is_permitted_reference_path,
	link_target_doctype,
	permitted_reference_fields,
	reference_field_rows,
)
from .realtime import publish_builder_revision_created, publish_builder_saved
from .shared_sections import refresh_shared_sections
from .schema import validate_component, validate_schema
from .targets import builder_route, normalize_template_doctype, reference_matches, target_reference_filters
from .tokens import compile_tokens, token_fields, validate_semantic_tokens


def _require_designer():
	require_role("Email Designer", "System Manager", what=_("use the email builder"))


def _template(name, ptype="read", for_update=False, template_doctype=None):
	_require_designer()
	doctype = normalize_template_doctype(template_doctype)
	doc = frappe.get_doc(doctype, name, for_update=for_update)
	check_doc_permission(doc, ptype)
	return doc


def _builder_permissions(doc):
	"""What this user may do from inside the builder. The buttons follow it."""
	return {
		"write": bool(doc.has_permission("write")),
		"email": bool(doc.has_permission("email")),
		"create_component": bool(frappe.has_permission("Email Builder Component", "create")),
		"create_theme": bool(frappe.has_permission("Email Builder Theme", "create")),
		"delete_theme": bool(frappe.has_permission("Email Builder Theme", "delete")),
	}


def _check_modified(doc, expected_modified):
	if not expected_modified:
		frappe.throw(_("The template version is required. Reload the builder and try again."), frappe.TimestampMismatchError)
	if str(doc.modified) != str(expected_modified):
		frappe.throw(_("This template changed in another window. Reload before continuing."), frappe.TimestampMismatchError)


def _payload(value, max_bytes=None, label="builder request payload"):
	if isinstance(value, dict):
		if max_bytes is not None and len(json.dumps(value, separators=(",", ":")).encode()) > max_bytes:
			frappe.throw(_("{0} is too large").format(label.title()))
		return dict(value)
	raw = "" if value is None else str(value)
	if max_bytes is not None and len(raw.encode()) > max_bytes:
		frappe.throw(_("{0} is too large").format(label.title()))
	try:
		parsed = json.loads(raw or "{}")
	except (TypeError, ValueError):
		frappe.throw(_("Invalid {0}").format(label))
	if not isinstance(parsed, dict):
		frappe.throw(_("{0} must be an object").format(label.title()))
	return parsed


def _metadata_payload(value):
	return _payload(value, max_bytes=MAX_METADATA_BYTES, label="builder metadata")


def _builder_timezone():
	return get_system_timezone() or "UTC"


def _timezone_payload(value):
	timezone = _builder_timezone()
	try:
		tzinfo = ZoneInfo(timezone)
	except ZoneInfoNotFoundError:
		timezone = "UTC"
		tzinfo = ZoneInfo("UTC")
	if not value:
		return {"creation": "", "creation_epoch": 0, "timezone": timezone}
	dt = get_datetime(value)
	if dt.tzinfo is None:
		dt = dt.replace(tzinfo=tzinfo)
	else:
		dt = dt.astimezone(tzinfo)
	return {"creation": dt.isoformat(), "creation_epoch": int(dt.timestamp() * 1000), "timezone": timezone}


def _permitted_reference_fields(doctype):
	return permitted_reference_fields(doctype)


def _reference_context(doctype, name=None):
	if not doctype:
		return {}
	require_permission(doctype, "read", action=_("read the fields of"))
	if name:
		doc = frappe.get_doc(doctype, name)
		check_doc_permission(doc, "read")
		values = frappe._dict({fieldname: doc.get(fieldname) for fieldname in _permitted_reference_fields(doctype)})
		values.update({"name": doc.name, "doctype": doc.doctype})
	else:
		values = frappe._dict(doctype=doctype)
	return frappe._dict({**app_variable_samples(doctype), **values, "doc": values})


def _collect_token_fields(value):
	fields = set()
	if isinstance(value, dict):
		items = value.values()
	elif isinstance(value, list):
		items = value
	elif isinstance(value, str):
		return token_fields(value)
	else:
		return fields
	for item in items:
		fields.update(_collect_token_fields(item))
	return fields


def _validate_reference_usage(schema, subject, preheader, reference_doctype, validate_dynamic_fields=True):
	# Membership conditions are references too: validate before a template can
	# reach a background sender, rather than failing on the first recipient.
	visibilities = []
	for section in schema.get("sections", []):
		visibilities.append(section.get("visibility") or {})
		for column in section.get("columns", []):
			visibilities.extend(block.get("visibility") or {} for block in column.get("blocks", []))
	for visibility in visibilities:
		for condition in visibility.get("segment_conditions") or []:
			segment = frappe.get_doc("Reach Segment", condition["segment"])
			check_doc_permission(segment, "read")
			if segment.get("archived") or segment.audience_doctype != reference_doctype:
				frappe.throw(_("Visibility segments must be active and match the Reference DocType"))

	fields = _collect_token_fields(schema) | token_fields(subject) | token_fields(preheader)
	condition_fields = set()
	for section in schema.get("sections", []):
		visibility = section.get("visibility") or {}
		for condition in visibility.get("conditions") or []:
			fieldname = condition.get("fieldname") if isinstance(condition, dict) else None
			if fieldname:
				condition_fields.add(fieldname)
		for column in section.get("columns", []):
			for block in column.get("blocks", []):
				visibility = block.get("visibility") or {}
				for condition in visibility.get("conditions") or []:
					fieldname = condition.get("fieldname") if isinstance(condition, dict) else None
					if fieldname:
						condition_fields.add(fieldname)
	fields |= condition_fields
	if not validate_dynamic_fields:
		return
	if fields and not reference_doctype:
		frappe.throw(_("Choose a Reference DocType before validating personalization or record conditions."))
	if not reference_doctype:
		return
	denied = sorted(fieldname for fieldname in fields if not is_permitted_reference_path(reference_doctype, fieldname))
	if denied:
		frappe.local.response["builder_validation"] = {
			"code": "invalid_dynamic_fields",
			"reference_doctype": reference_doctype,
			"invalid_fields": denied,
		}
		frappe.throw(_("These dynamic fields are not readable for {0}: {1}").format(reference_doctype, ", ".join(denied)))


def _content_hash(value):
	return hashlib.sha256(str(value or "").encode()).hexdigest()


def _subject_source(doc):
	return doc.get("custom_builder_subject_source") or doc.subject or ""


def _compiled_subject(value):
	value = validate_semantic_tokens(str(value or ""))
	if len(value) > 140:
		frappe.throw(_("Email subjects cannot exceed 140 characters"))
	compiled = compile_tokens(value, "ebt")
	if len(compiled) > 140:
		frappe.throw(_("Subject personalization is too complex; use fewer or shorter merge fields"))
	return compiled


def _compile_builder_request(schema, metadata=None, *, fallback_subject="", reference_doctype=None, reference_name=None):
	metadata = _metadata_payload(metadata)
	preheader = validate_semantic_tokens(str(metadata.get("preheader") or "")[:500])
	subject_source = validate_semantic_tokens(str(metadata.get("subject") or fallback_subject or "")[:500])
	validated = refresh_shared_sections(validate_schema(schema))
	resolved_reference_doctype = str(reference_doctype if reference_doctype is not None else metadata.get("reference_doctype") or "").strip()
	resolved_reference_name = str(reference_name if reference_name is not None else metadata.get("preview_document") or "").strip()
	if not resolved_reference_doctype:
		resolved_reference_name = ""
	validate_dynamic_fields = bool(resolved_reference_doctype) or bool(cint(metadata.get("validate_dynamic_fields", 0)))
	context = frappe._dict()
	if resolved_reference_doctype:
		context = _reference_context(resolved_reference_doctype, resolved_reference_name or None)
	_validate_reference_usage(validated, subject_source, preheader, resolved_reference_doctype, validate_dynamic_fields)
	compiled = compile_schema(validated, preheader, normalized=True)
	compiled_subject = _compiled_subject(subject_source)
	validate_template(compiled_subject)
	validate_template(compiled["html"])
	return {
		"schema": validated,
		"compiled": compiled,
		"compiled_subject": compiled_subject,
		"subject_source": subject_source,
		"preheader": preheader,
		"reference_doctype": resolved_reference_doctype,
		"preview_document": resolved_reference_name,
		"validate_dynamic_fields": validate_dynamic_fields,
		"context": context,
	}


def _render_builder_request(
	schema,
	metadata=None,
	*,
	fallback_subject="",
	reference_doctype=None,
	reference_name=None,
	email_preview_url=None,
	compliance_urls=None,
):
	state = _compile_builder_request(
		schema,
		metadata,
		fallback_subject=fallback_subject,
		reference_doctype=reference_doctype,
		reference_name=reference_name,
	)
	context = frappe._dict(state["context"])
	if email_preview_url is not None:
		context["email_preview_url"] = email_preview_url
	elif "email_preview_url" not in context:
		context["email_preview_url"] = "#"
	if compliance_urls:
		context.update(compliance_urls)
	from finbyzreach.segment_service import email_render

	with email_render():
		state["subject"] = frappe.render_template(state["compiled_subject"], context)
		state["html_content"] = frappe.render_template(state["compiled"]["html"], context)
		state["plain_text"] = frappe.render_template(state["compiled"]["plain_text"], context)
	return state


def _revision_compiled(revision):
	schema = validate_schema(revision.schema_json)
	compiled = compile_schema(schema, revision.preheader, normalized=True)
	stored_html = revision.compiled_html or ""
	if not stored_html:
		frappe.throw(_("This revision has no compiled HTML to restore."))
	if revision.content_hash and revision.content_hash != _content_hash(stored_html):
		frappe.throw(_("This revision's compiled HTML does not match its stored hash."))
	issues = list(compiled.get("issues") or [])
	if _content_hash(compiled["html"]) != _content_hash(stored_html):
		issues.append(
			{
				"severity": "warning",
				"code": "revision_html_mismatch",
				"node_id": None,
				"message": _("This older revision uses stored HTML that differs from the current compiler output."),
			}
		)
	compiled["html"] = stored_html
	compiled["bytes"] = len(stored_html.encode())
	compiled["issues"] = issues
	compiled["warnings"] = [issue["message"] for issue in issues if issue.get("severity") == "warning"]
	compiled_subject = _compiled_subject(revision.subject)
	validate_template(compiled_subject)
	validate_template(compiled["html"])
	return schema, compiled, compiled_subject


def _normalized_component_payload(doc):
	definition = validate_component(doc.definition_json)
	return {
		"name": doc.name,
		"component_name": doc.component_name,
		"component_type": doc.component_type,
		"category": doc.category,
		"schema_version": doc.schema_version or 1,
		"definition": definition,
		"definition_json": json.dumps(definition, separators=(",", ":")),
	}


def _format_preview_html(subject, html_content):
	"""Render preview through Frappe's final raw-HTML email formatter.

	The visual compiler returns the source stored on Email Template. Actual sends go
	through Email Queue and Premailer, so builder preview should use the same final
	formatting path whenever the asset manifest is available.
	"""
	add_css = getattr(frappe.local, "bundled_assets", None) is not None
	return get_formatted_html(subject, html_content, raw_html=True, add_css=add_css)


def _manual_html_state(doc):
	mode = doc.get("custom_builder_mode") or "Raw HTML"
	current_html = doc.response_html if doc.use_html else doc.response
	has_content = bool((current_html or "").strip())
	stored_hash = doc.get("custom_builder_content_hash") or ""
	conflict = bool(mode == "Visual" and stored_hash and _content_hash(current_html) != stored_hash)
	return {
		"has_manual_html": bool(mode == "Raw HTML" and has_content),
		"html_conflict": conflict,
		"requires_overwrite_confirmation": bool((mode == "Raw HTML" and has_content) or conflict),
	}


@frappe.whitelist(methods=["POST"])
def create_visual_template(template_name, subject=None, template_doctype=None, folder=None, email_type=None, language=None):
	_require_designer()
	template_doctype = normalize_template_doctype(template_doctype)
	require_permission(template_doctype, "create")
	template_name = str(template_name or "").strip()[:140]
	subject_source = validate_semantic_tokens(str(subject or template_name or "").strip()[:140])
	if not template_name:
		frappe.throw(_("Template name is required"))
	if not subject_source:
		frappe.throw(_("Subject is required"))
	if frappe.db.exists(template_doctype, template_name):
		frappe.throw(_("{0} {1} already exists").format(template_doctype, frappe.bold(template_name)))
	schema = validate_schema(None)
	compiled = compile_schema(schema, "", normalized=True)
	compiled_subject = _compiled_subject(subject_source)
	validate_template(compiled_subject)
	validate_template(compiled["html"])
	doc = frappe.get_doc({
		"doctype": template_doctype,
		"name": template_name,
		"subject": compiled_subject,
		"use_html": 1,
		"response_html": compiled["html"],
		"custom_builder_mode": "Visual",
		"custom_builder_schema": json.dumps(compiled["schema"], separators=(",", ":")),
		"custom_builder_schema_version": 1,
		"custom_builder_content_hash": _content_hash(compiled["html"]),
		"custom_builder_subject_source": subject_source,
	})
	if template_doctype == EMAIL_TEMPLATE_MASTER_DOCTYPE:
		doc.folder = folder or None
		doc.enabled = 1
		# The email type is mandatory on a master (it decides who may receive the emails made from it).
		email_type = str(email_type or "").strip()
		if not email_type:
			frappe.throw(_("Choose an email type"))
		from finbyzreach.consent import email_policy
		if not email_policy(email_type).available:
			frappe.throw(_("Choose an active email type"))
		doc.custom_email_type = email_type
	else:
		# EM-16: the New Email dialog also sets the email type, language and folder.
		email_type = str(email_type or "").strip()
		language = str(language or "").strip()
		folder = str(folder or "").strip()
		from finbyzreach.email_template_builder.languages import email_languages

		if language and language not in email_languages():
			frappe.throw(_("Choose a language from the language list"))
		if email_type:
			from finbyzreach.consent import email_policy
			if not email_policy(email_type).available:
				frappe.throw(_("Choose an active email type"))
			doc.custom_email_type = email_type
		if language:
			doc.custom_language = language
		if folder:
			if not frappe.db.exists("Email Folder", folder):
				frappe.throw(_("Folder {0} does not exist").format(folder))
			doc.custom_folder = folder
	doc.insert()
	return {"name": doc.name, "modified": doc.modified, "route": builder_route(doc.name, template_doctype)}


@frappe.whitelist(methods=["GET"])
def get_merge_fields(reference_doctype):
	_require_designer()
	if not reference_doctype:
		frappe.throw(_("Choose a document type first"))
	require_permission(reference_doctype, "read", action=_("read the fields of"))
	return reference_field_rows(reference_doctype)


@frappe.whitelist(methods=["GET"])
def get_link_merge_fields(reference_doctype, link_fieldname):
	"""Return one level of readable fields from a static Frappe Link.

	The root Link itself remains available as its record ID. Related fields are
	returned with a dotted path such as ``lead_owner.full_name``.
	"""
	_require_designer()
	if not reference_doctype:
		frappe.throw(_("Choose a document type first"))
	require_permission(reference_doctype, "read", action=_("read the fields of"))
	target_doctype = link_target_doctype(reference_doctype, str(link_fieldname or "").strip())
	if not target_doctype:
		frappe.throw(
			"<br>".join(
				[
					_("This Link field is not available, or your account cannot read the document type it links to."),
					_("Ask your administrator to grant you access."),
				]
			),
			frappe.PermissionError,
			title=_("Not Permitted"),
		)
	root = str(link_fieldname or "").strip()
	from .latest_documents import is_virtual_root, virtual_child_rows
	return {
		"link_fieldname": root,
		"target_doctype": target_doctype,
		"fields": virtual_child_rows(root) if is_virtual_root(reference_doctype, root) else reference_field_rows(target_doctype, prefix=root),
	}


IMAGE_EXTENSIONS = (".apng", ".avif", ".gif", ".jpg", ".jpeg", ".png", ".webp")
IMAGE_FILE_TYPES = {"image", "png", "jpg", "jpeg", "gif", "webp", "avif", "apng"}


def _is_public_image_file(row):
	file_url = str(row.get("file_url") or "").strip()
	file_name = str(row.get("file_name") or "").strip()
	file_type = str(row.get("file_type") or "").strip().lower()
	if cint(row.get("is_private")) or not file_url or file_url.startswith("/private/") or "/private/files/" in file_url:
		return False
	return file_type in IMAGE_FILE_TYPES or file_url.lower().split("?", 1)[0].endswith(IMAGE_EXTENSIONS) or file_name.lower().endswith(IMAGE_EXTENSIONS)


def _public_image_or_filters():
	"""SQL-level OR-chain with verified parity to `_is_public_image_file` (REACH-L6).

	`is_private`/`/private/` exclusion is handled by the caller's own AND-filters
	(`is_private=0`); this only reproduces the "is this an image" half of the predicate:
	an exact `file_type` match, or an image extension at the end of `file_url` (with or
	without a trailing `?query`, matching the Python helper's `split("?", 1)[0]` step), or
	at the end of `file_name` (which never carries a query string).
	"""
	or_filters = [["File", "file_type", "in", sorted(IMAGE_FILE_TYPES)]]
	for ext in IMAGE_EXTENSIONS:
		or_filters.append(["File", "file_url", "like", f"%{ext}"])
		or_filters.append(["File", "file_url", "like", f"%{ext}?%"])
		or_filters.append(["File", "file_name", "like", f"%{ext}"])
	return or_filters


def _image_file_payload(row, template_name, template_doctype=EMAIL_TEMPLATE_DOCTYPE):
	return {
		"name": row.get("name"),
		"file_name": row.get("file_name") or row.get("name"),
		"file_url": row.get("file_url"),
		"thumbnail_url": row.get("thumbnail_url") or row.get("file_url"),
		"file_size": cint(row.get("file_size") or 0),
		"file_type": row.get("file_type") or "",
		"attached_to_doctype": row.get("attached_to_doctype") or "",
		"attached_to_name": row.get("attached_to_name") or "",
		"is_attached_to_template": bool(row.get("attached_to_doctype") == template_doctype and row.get("attached_to_name") == template_name),
	}


@frappe.whitelist(methods=["GET", "POST"])
def list_builder_images(template_name, scope="template", search="", start=0, page_length=24, template_doctype=None):
	template_doctype = normalize_template_doctype(template_doctype)
	_template(template_name, "read", template_doctype=template_doctype)
	require_permission("File", "read")
	scope = str(scope or "template").strip().lower()
	search = str(search or "").strip()[:120]
	page_length = max(1, min(cint(page_length) or 24, 60))
	start = max(0, cint(start))
	filters = {"is_folder": 0, "is_private": 0}
	if scope != "public":
		filters.update({"attached_to_doctype": template_doctype, "attached_to_name": template_name})
	if search:
		filters["file_name"] = ["like", f"%{search}%"]
	# For the public picker, push the "is this an image" predicate into the query itself
	# instead of scanning every public file in Python (REACH-L6). `_is_public_image_file`
	# stays as the defensive, authoritative check in the loop below for every scope.
	or_filters = _public_image_or_filters() if scope == "public" else None

	fields = ["name", "file_name", "file_url", "thumbnail_url", "file_size", "file_type", "is_private", "attached_to_doctype", "attached_to_name"]
	rows = []
	seen_images = 0
	row_start = 0
	batch_size = min(240, max(80, page_length * 4))
	has_more = False
	while len(rows) < page_length + 1:
		batch = frappe.get_list(
			"File",
			filters=filters,
			or_filters=or_filters,
			fields=fields,
			order_by="modified desc",
			offset=row_start,
			limit=batch_size,
		)
		if not batch:
			break
		for row in batch:
			if not _is_public_image_file(row):
				continue
			if seen_images < start:
				seen_images += 1
				continue
			rows.append(_image_file_payload(row, template_name, template_doctype))
			seen_images += 1
			if len(rows) >= page_length + 1:
				has_more = True
				break
		if has_more or len(batch) < batch_size:
			break
		row_start += len(batch)

	return {
		"rows": rows[:page_length],
		"has_more": has_more,
		"next_start": start + min(len(rows), page_length),
		"start": start,
		"page_length": page_length,
	}


@frappe.whitelist(methods=["GET"])
def list_builder_files(template_name, search="", page_length=30, template_doctype=None):
	"""EM-06: public files for a "Public file" button. Private files are never listed."""
	template_doctype = normalize_template_doctype(template_doctype)
	_template(template_name, "read", template_doctype=template_doctype)
	require_permission("File", "read")
	search = str(search or "").strip()[:120]
	page_length = max(1, min(cint(page_length) or 30, 60))
	filters = {"is_folder": 0, "is_private": 0, "file_url": ["like", "/files/%"]}
	if search:
		filters["file_name"] = ["like", f"%{search}%"]
	rows = frappe.get_list(
		"File",
		filters=filters,
		fields=["name", "file_name", "file_url", "file_size", "file_type"],
		order_by="modified desc",
		limit=page_length,
	)
	return [row for row in rows if not cint(row.get("is_private")) and str(row.get("file_url") or "").startswith("/files/")]


@frappe.whitelist(methods=["POST"])
def attach_builder_image(template_name, file_name, template_doctype=None):
	template_doctype = normalize_template_doctype(template_doctype)
	_template(template_name, "write", for_update=True, template_doctype=template_doctype)
	if not file_name:
		frappe.throw(_("Choose an image first"))
	file_doc = frappe.get_doc("File", file_name)
	check_doc_permission(file_doc, "read")
	row = file_doc.as_dict()
	if not _is_public_image_file(row):
		frappe.throw(_("Only public image files can be used in email templates"))
	if file_doc.attached_to_doctype == template_doctype and file_doc.attached_to_name == template_name:
		return _image_file_payload(row, template_name, template_doctype)
	existing = frappe.db.get_value(
		"File",
		{
			"attached_to_doctype": template_doctype,
			"attached_to_name": template_name,
			"file_url": file_doc.file_url,
			"is_private": 0,
		},
		"name",
	)
	if existing:
		return _image_file_payload(frappe.get_doc("File", existing).as_dict(), template_name, template_doctype)
	attached = frappe.get_doc(
		{
			"doctype": "File",
			"attached_to_doctype": template_doctype,
			"attached_to_name": template_name,
			"folder": file_doc.folder or "Home/Attachments",
			"file_name": file_doc.file_name,
			"file_url": file_doc.file_url,
			"is_private": 0,
		}
	)
	attached.insert()
	return _image_file_payload(attached.as_dict(), template_name, template_doctype)


@frappe.whitelist(methods=["GET"])
def load_builder(template_name, template_doctype=None):
	template_doctype = normalize_template_doctype(template_doctype)
	doc = _template(template_name, template_doctype=template_doctype)
	state = _manual_html_state(doc)
	mode = doc.get("custom_builder_mode") or "Raw HTML"
	schema_status = "valid"
	schema_error = ""
	can_save = True
	try:
		schema = refresh_shared_sections(validate_schema(doc.get("custom_builder_schema")))
	except Exception as exc:
		if mode == "Visual":
			schema_status = "invalid"
			schema_error = str(exc)
			can_save = False
		schema = validate_schema(None)
	return {
		"name": doc.name,
		"template_doctype": template_doctype,
		"subject": _subject_source(doc),
		"mode": mode,
		"schema": schema,
		"schema_status": schema_status,
		"schema_error": schema_error,
		"can_save": can_save,
		# Write permission on this one email. Without it the builder opens read-only.
		"can_write": bool(doc.has_permission("write")),
		"permissions": _builder_permissions(doc),
		"schema_version": doc.get("custom_builder_schema_version") or 1,
		"content_hash": doc.get("custom_builder_content_hash") or "",
		"preheader": doc.get("custom_preheader_text") or "",
		"reference_doctype": doc.get("custom_reference_doctype") or "",
		"preview_document": doc.get("custom_preview_document") or "",
		"validate_dynamic_fields": bool(doc.get("custom_reference_doctype")),
		"modified": doc.modified,
		"timezone": _builder_timezone(),
		"html": doc.response_html if doc.use_html else doc.response,
		**state,
	}


def _revision(template, compiled, save_note=None):
	filters = target_reference_filters(template.doctype, template.name)
	last = frappe.db.get_value("Email Builder Revision", filters, "revision_number", order_by="revision_number desc") or 0
	revision = frappe.get_doc(
		{
			"doctype": "Email Builder Revision",
			"template_doctype": template.doctype,
			"template": template.name,
			"revision_number": int(last) + 1,
			"content_hash": _content_hash(compiled["html"]),
			"subject": _subject_source(template),
			"preheader": template.get("custom_preheader_text") or "",
			"schema_json": json.dumps(compiled["schema"], separators=(",", ":")),
			"compiled_html": compiled["html"],
			"html_bytes": len(compiled["html"].encode()),
			"save_note": str(save_note or "")[:500],
		}
	)
	revision.insert(ignore_permissions=True)
	names = frappe.get_all(
		"Email Builder Revision",
		filters=filters,
		pluck="name",
		order_by="revision_number desc",
		limit=0,
	)
	for name in names[20:]:
		try:
			old = frappe.get_doc("Email Builder Revision", name)
			old.flags.email_builder_retention = True
			old.delete(ignore_permissions=True)
		except Exception:
			frappe.log_error(title="Email Builder revision retention failed", message=frappe.get_traceback())
	return revision


def _revision_changed(template, compiled):
	last = frappe.get_all(
		"Email Builder Revision",
		filters=target_reference_filters(template.doctype, template.name),
		fields=["content_hash", "subject", "preheader"],
		order_by="revision_number desc",
		limit=1,
	)
	if not last:
		return True
	return any(
		(
			last[0].content_hash != _content_hash(compiled["html"]),
			last[0].subject != _subject_source(template),
			last[0].preheader != (template.get("custom_preheader_text") or ""),
		)
	)


@frappe.whitelist(methods=["POST"])
def save_builder(template_name, expected_modified=None, schema=None, metadata=None, save_note=None, allow_overwrite_html=0, client_id=None, template_doctype=None):
	# Hold the template row while compiling and saving. This serializes visual-builder
	# mutations so two requests with the same version cannot both pass the version check.
	template_doctype = normalize_template_doctype(template_doctype)
	doc = _template(template_name, "write", for_update=True, template_doctype=template_doctype)
	_check_modified(doc, expected_modified)
	manual_state = _manual_html_state(doc)
	if manual_state["requires_overwrite_confirmation"] and not cint(allow_overwrite_html):
		frappe.throw(_("Confirm that the visual builder may replace the current manual HTML."))
	state = _compile_builder_request(schema, metadata, fallback_subject=_subject_source(doc))
	validated = state["schema"]
	compiled = state["compiled"]
	compiled_subject = state["compiled_subject"]
	subject_source = state["subject_source"]
	preheader = state["preheader"]
	reference_doctype = state["reference_doctype"]
	preview_document = state["preview_document"]
	validate_dynamic_fields = state["validate_dynamic_fields"]
	doc.subject = compiled_subject
	doc.custom_builder_subject_source = subject_source
	doc.custom_builder_mode = "Visual"
	doc.custom_builder_schema = json.dumps(compiled["schema"], separators=(",", ":"))
	doc.custom_builder_schema_version = 1
	doc.custom_builder_content_hash = _content_hash(compiled["html"])
	doc.custom_preheader_text = preheader
	doc.custom_reference_doctype = reference_doctype
	doc.custom_preview_document = preview_document
	doc.use_html = 1
	doc.response_html = compiled["html"]
	doc.save()
	revision = _revision(doc, compiled, save_note) if _revision_changed(doc, compiled) else None
	publish_builder_saved(doc, revision=revision, client_id=client_id)
	publish_builder_revision_created(doc.name, revision, template_doctype=template_doctype, client_id=client_id)
	return {
		"name": doc.name,
		"modified": doc.modified,
		"revision": revision.name if revision else None,
		"revision_number": revision.revision_number if revision else None,
		"content_hash": doc.custom_builder_content_hash,
		"bytes": compiled["bytes"],
		"warnings": compiled["warnings"],
		"issues": compiled["issues"],
		"schema": compiled["schema"],
		"metadata": {
			"subject": subject_source,
			"preheader": preheader,
			"reference_doctype": reference_doctype,
			"preview_document": preview_document,
			"validate_dynamic_fields": validate_dynamic_fields,
		},
	}


@frappe.whitelist(methods=["POST"])
def render_preview(schema, metadata=None, reference_doctype=None, reference_name=None):
	_require_designer()
	state = _render_builder_request(
		schema,
		metadata,
		reference_doctype=reference_doctype,
		reference_name=reference_name,
	)
	formatted_html = _format_preview_html(state["subject"], state["html_content"])
	return {
		"subject": state["subject"],
		"html": formatted_html,
		"plain_text": state["plain_text"],
		"warnings": state["compiled"]["warnings"],
		"issues": state["compiled"]["issues"],
		"bytes": len(formatted_html.encode()),
	}


TEST_PREVIEW_LINK_TTL_SECONDS = 30 * 24 * 60 * 60  # 30 days


def _check_test_email_rate_limit():
	window = 600
	window_number = int(time.time()) // window
	key = frappe.cache.make_key(f"email-builder-test:{frappe.session.user}:{window_number}")
	# Atomic increment-then-expire: incrby creates the key at 1 if it does not exist,
	# and we only (re)set the expiry when we are the caller that created it (count == 1).
	# This avoids a check-then-setex-then-incrby race where a concurrent request could
	# reset the counter back to 0 inside the same window.
	count = frappe.cache.incrby(key, 1)
	if count == 1:
		frappe.cache.expire(key, window)
	if count > 10:
		frappe.throw(_("You can send at most 10 test emails every 10 minutes."), frappe.RateLimitExceededError)


@frappe.whitelist(methods=["POST"])
def send_test_email(
	template_name: str,
	schema: dict | str | None,
	metadata: dict | str | None = None,
	recipient: str | None = None,
	reference_doctype: str | None = None,
	reference_name: str | None = None,
	template_doctype: str | None = None,
):
	template_doctype = normalize_template_doctype(template_doctype)
	template = _template(template_name, "email", template_doctype=template_doctype)
	recipient = str(recipient or "").strip()
	if not recipient:
		frappe.throw(_("A test recipient is required"))
	if any(character in recipient for character in (",", ";", "\n", "\r")):
		frappe.throw(_("Send a test to one email address at a time"))
	validate_email_address(recipient, throw=True)
	if suppressed_addresses([recipient]):
		frappe.throw(_("This recipient has unsubscribed or is suppressed and cannot receive test emails."))
	_check_test_email_rate_limit()
	test_params = {
		"is_test": "1",
		"template": template.name,
		"template_doctype": template_doctype,
		# REACH-L4: test preview links expire (default 30 days) instead of staying valid forever.
		"exp": str(int(time.time()) + TEST_PREVIEW_LINK_TTL_SECONDS),
	}
	if reference_doctype:
		test_params["reference_doctype"] = reference_doctype
		if reference_name:
			test_params["reference_name"] = reference_name
	preview_url = get_url(f"/view_email?{get_signed_params(test_params)}")
	email_type = template.get("custom_email_type")
	compliance_urls = None
	if email_type and email_type != TRANSACTIONAL:
		from finbyzreach.subscription_preferences import address_urls

		compliance_urls = address_urls(recipient, email_type, language=template.get("custom_language"))
	state = _render_builder_request(
		schema,
		metadata,
		fallback_subject=_subject_source(template),
		reference_doctype=reference_doctype,
		reference_name=reference_name,
		email_preview_url=preview_url,
		compliance_urls=compliance_urls,
	)
	frappe.sendmail(
		recipients=[recipient],
		subject=state["subject"],
		content=state["html_content"],
		raw_html=True,
		delayed=True,
		add_unsubscribe_link=0,
		reference_doctype=template_doctype,
		reference_name=template.name,
	)
	return {"status": "queued", "recipient": recipient, "warnings": state["compiled"]["warnings"], "issues": state["compiled"]["issues"]}


@frappe.whitelist(methods=["GET"])
def list_components(start=0, page_length=20, category=None):
	_require_designer()
	require_permission("Email Builder Component", "read")
	filters = {"enabled": 1}
	if category:
		filters["category"] = category
	return frappe.get_list(
		"Email Builder Component",
		filters=filters,
		fields=["name", "component_name", "component_type", "category", "schema_version", "modified"],
		offset=max(0, cint(start)),
		limit=max(1, min(cint(page_length) or 20, 50)),
		order_by="modified desc",
	)


@frappe.whitelist(methods=["GET", "POST"])
def load_component(component_name):
	_require_designer()
	require_permission("Email Builder Component", "read")
	doc = frappe.get_doc("Email Builder Component", component_name)
	check_doc_permission(doc, "read")
	if not cint(doc.enabled):
		frappe.throw(_("This saved component is disabled."))
	return _normalized_component_payload(doc)


@frappe.whitelist(methods=["GET"])
def list_revisions(template_name, start=0, page_length=50, template_doctype=None):
	template_doctype = normalize_template_doctype(template_doctype)
	_template(template_name, "read", template_doctype=template_doctype)
	require_permission("Email Builder Revision", "read")
	revisions = frappe.get_list(
		"Email Builder Revision",
		filters=target_reference_filters(template_doctype, template_name),
		fields=["name", "revision_number", "subject", "preheader", "save_note", "creation", "content_hash", "html_bytes"],
		offset=max(0, cint(start)),
		limit=max(1, min(cint(page_length) or 50, 50)),
		order_by="revision_number desc",
	)
	for revision in revisions:
		revision["html_bytes"] = cint(revision.get("html_bytes") or 0)
		revision["content_hash"] = (revision.get("content_hash") or "")[:12]
		revision.update(_timezone_payload(revision.get("creation")))
	return revisions


THEME_KEYS = {
	"content_width", "body_background", "content_background", "font_family", "font_size", "text_color", "link_color",
	"link_decoration", "button_background", "button_text_color", "button_radius", "section_padding",
	"dark_mode", "dark_body_background", "dark_content_background", "dark_text_color", "dark_link_color",
} | {f"{tag}_{part}" for tag in ("h1", "h2", "h3", "p") for part in ("font_family", "font_size", "font_weight")}


@frappe.whitelist(methods=["GET"])
def list_themes():
	"""EM-14: saved design settings (colours, fonts, buttons) that can be applied to any e-mail."""
	_require_designer()
	require_permission("Email Builder Theme", "read")
	rows = frappe.get_list("Email Builder Theme", fields=["name", "theme_name", "settings_json", "modified"], order_by="theme_name asc", limit=100)
	for row in rows:
		row["settings"] = json.loads(row.pop("settings_json") or "{}")
		# Replacing an existing theme needs Write on it (see save_theme), not Create.
		row["can_write"] = bool(frappe.has_permission("Email Builder Theme", "write", doc=row["name"]))
	return rows


@frappe.whitelist(methods=["POST"])
def save_theme(theme_name, settings):
	"""Create or update a theme with this name. Only design keys are kept, and each value is validated like a template's."""
	_require_designer()
	name = str(theme_name or "").strip()[:140]
	if not name:
		frappe.throw(_("Theme name is required"))
	payload = _payload(settings, max_bytes=20_000, label="theme settings")
	cleaned = validate_schema({"version": 1, "settings": {key: value for key, value in payload.items() if key in THEME_KEYS}, "sections": []})["settings"]
	cleaned = {key: cleaned[key] for key in THEME_KEYS if key in cleaned and key in payload}
	if frappe.db.exists("Email Builder Theme", name):
		doc = frappe.get_doc("Email Builder Theme", name, for_update=True)
		check_doc_permission(doc, "write")
	else:
		require_permission("Email Builder Theme", "create")
		doc = frappe.new_doc("Email Builder Theme")
		doc.theme_name = name
	doc.settings_json = json.dumps(cleaned, separators=(",", ":"))
	doc.save()
	return {"name": doc.name, "theme_name": doc.theme_name, "settings": cleaned}


@frappe.whitelist(methods=["POST"])
def delete_theme(name):
	_require_designer()
	doc = frappe.get_doc("Email Builder Theme", name)
	check_doc_permission(doc, "delete")
	frappe.delete_doc("Email Builder Theme", name)
	return {"deleted": name}


@frappe.whitelist(methods=["POST"])
def save_component(component):
	_require_designer()
	component = _payload(component, max_bytes=MAX_COMPONENT_BYTES, label="builder component")
	validated = validate_component(component)
	name = component.get("name")
	if name:
		doc = frappe.get_doc("Email Builder Component", name)
		check_doc_permission(doc, "write")
	else:
		require_permission("Email Builder Component", "create")
		doc = frappe.new_doc("Email Builder Component")
	doc.component_name = str(component.get("component_name") or "")[:140]
	if not doc.component_name:
		frappe.throw(_("Component name is required"))
	# EM-17: a clear message instead of the raw duplicate-entry error.
	existing = frappe.db.get_value("Email Builder Component", {"component_name": doc.component_name}, "name")
	if existing and existing != doc.name:
		frappe.throw(
			_("A saved block named “{0}” already exists. Choose another name, or edit that block under Templates → Saved blocks.").format(doc.component_name),
			title=_("Block name already used"),
		)
	doc.component_type = validated["component_type"]
	doc.category = validated["category"]
	doc.enabled = cint(component.get("enabled", 1))
	doc.definition_json = json.dumps(validated, separators=(",", ":"))
	doc.save()
	return {"name": doc.name, "component_name": doc.component_name, "definition": validated}


@frappe.whitelist(methods=["POST"])
def render_revision_preview(template_name, revision_name, template_doctype=None):
	template_doctype = normalize_template_doctype(template_doctype)
	_template(template_name, "read", template_doctype=template_doctype)
	revision = frappe.get_doc("Email Builder Revision", revision_name)
	check_doc_permission(revision, "read")
	if not reference_matches(revision, template_doctype, template_name):
		frappe.throw(_("The revision does not belong to this template"))
	schema, compiled, compiled_subject = _revision_compiled(revision)
	template = frappe.get_doc(template_doctype, template_name)
	context = _reference_context(template.get("custom_reference_doctype"), template.get("custom_preview_document"))
	from finbyzreach.segment_service import email_render

	with email_render():
		subject = frappe.render_template(compiled_subject, context)
		html_content = frappe.render_template(compiled["html"], context)
		preheader = frappe.render_template(revision.preheader or "", context)
		plain_text = frappe.render_template(compiled["plain_text"], context)
	formatted_html = _format_preview_html(subject, html_content)
	return {
		"revision_number": revision.revision_number,
		"subject": subject,
		"preheader": preheader,
		"html": formatted_html,
		"plain_text": plain_text,
		"warnings": compiled["warnings"],
		"issues": compiled["issues"],
		"bytes": len(formatted_html.encode()),
		**_timezone_payload(revision.creation),
		"schema": schema,
	}


@frappe.whitelist(methods=["POST"])
def restore_revision(template_name, revision_name, expected_modified=None, client_id=None, template_doctype=None):
	template_doctype = normalize_template_doctype(template_doctype)
	doc = _template(template_name, "write", for_update=True, template_doctype=template_doctype)
	_check_modified(doc, expected_modified)
	revision = frappe.get_doc("Email Builder Revision", revision_name)
	check_doc_permission(revision, "read")
	if not reference_matches(revision, template_doctype, template_name):
		frappe.throw(_("The revision does not belong to this template"))
	schema, compiled, compiled_subject = _revision_compiled(revision)
	_validate_reference_usage(
		schema,
		revision.subject,
		revision.preheader,
		doc.get("custom_reference_doctype") or "",
		bool(doc.get("custom_reference_doctype")),
	)
	doc.custom_builder_mode = "Visual"
	doc.custom_builder_schema = json.dumps(schema, separators=(",", ":"))
	doc.custom_builder_schema_version = 1
	doc.custom_builder_content_hash = _content_hash(compiled["html"])
	doc.custom_preheader_text = revision.preheader
	doc.custom_builder_subject_source = revision.subject
	doc.subject = compiled_subject
	doc.use_html = 1
	doc.response_html = compiled["html"]
	doc.save()
	new_revision = _revision(doc, compiled, _("Restored from revision {0}").format(revision.revision_number))
	publish_builder_saved(doc, revision=new_revision, client_id=client_id)
	publish_builder_revision_created(doc.name, new_revision, template_doctype=template_doctype, client_id=client_id)
	return {"name": doc.name, "modified": doc.modified, "revision": new_revision.name, "revision_number": new_revision.revision_number}


@frappe.whitelist(methods=["POST"])
def switch_to_raw_html(template_name, expected_modified=None, template_doctype=None):
	doc = _template(
		template_name,
		"write",
		for_update=True,
		template_doctype=normalize_template_doctype(template_doctype),
	)
	_check_modified(doc, expected_modified)
	doc.custom_builder_mode = "Raw HTML"
	doc.save()
	return {"name": doc.name, "modified": doc.modified, "mode": "Raw HTML"}
