"""Resolve saved rows and blocks in editable email designs."""
from __future__ import annotations

import copy
import json

import frappe

from .constants import COMPONENT_CATEGORIES


def is_linked(section: dict) -> bool:
	return bool(
		section.get("saved_component")
		and section.get("saved_component_category") in COMPONENT_CATEGORIES
		and not section.get("component_customised")
	)


def _shared_definition(component_name: str, kind: str, category: str | None = None) -> dict | None:
	row = frappe.db.get_value(
		"Email Builder Component", component_name, ["definition_json", "category", "component_type", "enabled"], as_dict=True
	)
	if not row or not frappe.utils.cint(row.enabled) or row.component_type != kind or (category and row.category != category):
		return None
	try:
		payload = json.loads(row.definition_json or "{}")
	except ValueError:
		return None
	definition = payload.get("definition") if isinstance(payload.get("definition"), dict) else payload
	return definition if isinstance(definition, dict) and definition.get("columns" if kind == "Section" else "type") else None


def _blocks(section):
	for column in section.get("columns") or []:
		yield from column.get("blocks") or []


def _uses_component(schema, component):
	return any(
		(is_linked(section) and section["saved_component"] == component)
		or any(block.get("saved_component") == component for block in _blocks(section))
		for section in schema.get("sections") or []
	)


def refresh_shared_sections(schema: dict) -> dict:
	"""Load the current library content while preserving each email's instance IDs."""
	from .schema import validate_schema

	resolved = copy.deepcopy(schema)
	for section in resolved.get("sections") or []:
		if is_linked(section):
			definition = _shared_definition(section["saved_component"], "Section", section["saved_component_category"])
			if definition:
				reference = {key: section[key] for key in ("id", "saved_component", "saved_component_category")}
				section.clear()
				section.update(copy.deepcopy(definition), **reference, component_customised=False)
		for block in _blocks(section):
			component = block.get("saved_component")
			if not component:
				continue
			definition = _shared_definition(component, "Block")
			if definition:
				block_id = block["id"]
				block.clear()
				block.update(copy.deepcopy(definition), id=block_id, saved_component=component)
	return validate_schema(resolved) if resolved != schema else schema


def propagate_component_change(doc, method=None) -> None:
	"""EM-17: a changed saved row or block reaches every unsent e-mail still linked to it.

	Without this, linked rows refreshed only when an e-mail was opened in the builder, so an
	e-mail scheduled or used in a workflow kept sending the old section. Sent campaigns keep
	their frozen snapshot and do not change.
	"""
	if doc.get("component_type") not in ("Section", "Block") or doc.get("category") not in COMPONENT_CATEGORIES:
		return
	before = doc.get_doc_before_save()
	if before and before.get("definition_json") == doc.get("definition_json") and before.get("enabled") == doc.get("enabled"):
		return
	frappe.enqueue(
		"finbyzreach.email_template_builder.shared_sections.recompile_linked_templates",
		component=doc.name,
		queue="long",
		enqueue_after_commit=True,
		# Every committed revision needs a pass, including edits during a running job.
		job_id=f"shared-section:{doc.name}:{frappe.generate_hash(length=16)}",
	)


def recompile_linked_templates(component: str | None = None) -> list[str]:
	"""Recompile visual templates and masters whose linked rows use this saved section.

	With no component, every visual template and master is recompiled from its stored design,
	so compiler improvements (dark mode, Outlook markup, alt text) reach e-mails nobody re-saved.
	"""
	import hashlib

	from .compiler import compile_schema
	from .constants import BUILDER_TARGET_DOCTYPES
	from .schema import validate_schema

	updated = []
	needles = {component} if component else set()
	if component:
		needles.update(frappe.get_all(
			"Email Builder Component",
			filters={"component_type": "Section", "enabled": 1, "definition_json": ["like", f"%{json.dumps(component)}%"]},
			pluck="name",
		))
	for doctype in sorted(BUILDER_TARGET_DOCTYPES):
		meta = frappe.get_meta(doctype)
		if not meta.has_field("custom_builder_schema"):
			continue
		names = frappe.get_all(
			doctype,
			filters={"custom_builder_mode": "Visual"},
			or_filters=[["custom_builder_schema", "like", f"%{json.dumps(name)}%"] for name in sorted(needles)],
			pluck="name",
			limit_page_length=0,
		)
		for name in names:
			doc = frappe.get_doc(doctype, name, for_update=True)
			try:
				schema = validate_schema(doc.get("custom_builder_schema"))
				if needles and not any(_uses_component(schema, name) for name in needles):
					continue
				compiled = compile_schema(refresh_shared_sections(schema), doc.get("custom_preheader_text") or "", normalized=True)
				if compiled["html"] == doc.get("response_html"):
					continue
				doc.custom_builder_schema = json.dumps(compiled["schema"], separators=(",", ":"))
				doc.custom_builder_content_hash = hashlib.sha256(str(compiled["html"]).encode()).hexdigest()
				doc.response_html = compiled["html"]
				doc.use_html = 1
				doc.flags.ignore_permissions = True
				doc.save()
				updated.append(f"{doctype}:{name}")
			except Exception:
				frappe.log_error(title=f"Visual e-mail {doctype} {name} not recompiled", message=frappe.get_traceback())
	return updated
