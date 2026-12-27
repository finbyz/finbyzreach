from __future__ import annotations

import frappe
from frappe.model import get_permitted_fields

from . import latest_documents


REFERENCE_EXCLUDED_FIELDS = {
	"Section Break",
	"Column Break",
	"Tab Break",
	"Table",
	"Table MultiSelect",
	"Password",
	"HTML",
	"Code",
	"Attach Image",
}


def _is_safe_field(df) -> bool:
	return bool(
		df
		and df.fieldname
		and df.fieldtype not in REFERENCE_EXCLUDED_FIELDS
		and not df.hidden
		and not df.is_virtual
	)


def permitted_reference_fields(doctype: str) -> set[str]:
	"""Return scalar fields the current user may use for personalization."""
	meta = frappe.get_meta(doctype)
	permitted = set(get_permitted_fields(doctype, ignore_virtual=True))
	fields = {"name"}
	fields.update(df.fieldname for df in meta.fields if df.fieldname in permitted and _is_safe_field(df))
	return fields


def app_variables(doctype: str) -> list[dict]:
	"""Values an app passes in itself when it sends an email about this DocType.

	Declared in the app's hooks.py, so the builder can offer, check and preview them:

		email_builder_variables = {
			"Contact": [{"fieldname": "portal_link", "label": "Sign-in link", "sample": "/portal"}]
		}

	``sample`` is only shown in previews and test emails. A real field of the same name wins.
	"""
	declared = (frappe.get_hooks("email_builder_variables") or {}).get(doctype) or []
	fields = permitted_reference_fields(doctype)
	return [row for row in declared if row.get("fieldname") and row["fieldname"] not in fields]


def app_variable_samples(doctype: str) -> dict:
	"""Preview values of the app variables. A sample path becomes a full URL, so its link works in a test email."""
	samples = {}
	for row in app_variables(doctype):
		sample = str(row.get("sample") or "")
		samples[row["fieldname"]] = frappe.utils.get_url(sample) if sample.startswith("/") else sample
	return samples


def reference_field_rows(doctype: str, *, prefix: str = "") -> list[dict]:
	"""Return safe, readable field metadata for a personalization picker."""
	meta = frappe.get_meta(doctype)
	permitted = permitted_reference_fields(doctype)
	rows = [
		{
			"fieldname": f"{prefix}.name" if prefix else "name",
			"label": frappe._("ID"),
			"fieldtype": "Data",
			"options": "",
		}
	]
	if not prefix:
		# EM-04: Record owner, latest sales order and latest quotation come first, so marketing
		# users find them without scrolling through every technical field.
		rows.extend(latest_documents.virtual_link_rows(doctype))
		rows.extend(
			{
				"fieldname": row["fieldname"],
				"label": frappe._(row.get("label") or row["fieldname"]),
				"fieldtype": "Data",
				"options": "",
			}
			for row in app_variables(doctype)
		)
	rows.extend(
		{
			"fieldname": f"{prefix}.{df.fieldname}" if prefix else df.fieldname,
			"label": df.label or df.fieldname,
			"fieldtype": df.fieldtype,
			# Link options identify the related DocType. Select-like options
			# provide useful value metadata to the condition/token UI.
			"options": (df.options or "")
			if df.fieldtype in {"Link", "Select", "Autocomplete", "MultiSelect"}
			else "",
		}
		for df in meta.fields
		if df.fieldname in permitted and _is_safe_field(df)
	)
	return rows


def link_target_doctype(reference_doctype: str, link_fieldname: str, *, require_permission: bool = True) -> str:
	"""Validate one static Frappe Link and return its target DocType."""
	if "." in str(link_fieldname or ""):
		return ""
	if latest_documents.is_virtual_root(reference_doctype, link_fieldname):
		return latest_documents.VIRTUAL_LINKS[link_fieldname]["doctype"]
	if require_permission and link_fieldname not in permitted_reference_fields(reference_doctype):
		return ""
	df = frappe.get_meta(reference_doctype).get_field(link_fieldname)
	if not _is_safe_field(df) or df.fieldtype != "Link":
		return ""
	target = str(df.options or "").strip()
	if not target or not frappe.db.exists("DocType", target):
		return ""
	if require_permission and not frappe.has_permission(target, "read"):
		return ""
	return target


def is_permitted_reference_path(reference_doctype: str, field_path: str) -> bool:
	"""Allow a root field or one explicitly declared Link traversal."""
	parts = str(field_path or "").split(".")
	if len(parts) == 1:
		return parts[0] in permitted_reference_fields(reference_doctype) or any(
			row["fieldname"] == parts[0] for row in app_variables(reference_doctype)
		)
	if len(parts) != 2:
		return False
	link_fieldname, target_fieldname = parts
	if latest_documents.is_virtual_root(reference_doctype, link_fieldname):
		if not latest_documents.is_virtual_path(reference_doctype, link_fieldname, target_fieldname):
			return False
		# Same rule as a real Link field: the author needs read access to the linked DocType.
		target = latest_documents.VIRTUAL_LINKS[link_fieldname]["doctype"]
		return link_fieldname == "record_owner" or bool(frappe.has_permission(target, "read"))
	target = link_target_doctype(reference_doctype, link_fieldname)
	return bool(target and target_fieldname in permitted_reference_fields(target))


def resolve_linked_value(source_doctype: str, field_path: str, source: dict):
	"""Resolve a validated one-level Link path while rendering an email.

	Permissions are enforced when the template is authored/saved. Rendering can
	run in a queue worker under a different user, so this runtime guard validates
	the DocField relationship and safe scalar target field without depending on
	the worker's role set.
	"""
	parts = str(field_path or "").split(".")
	if len(parts) != 2:
		return None, False
	link_fieldname, target_fieldname = parts
	from finbyzreach.segment_service import EMAIL_RENDER_FLAG

	interactive = not frappe.flags.get(EMAIL_RENDER_FLAG)
	if latest_documents.is_virtual_root(source_doctype, link_fieldname):
		if not latest_documents.is_virtual_path(source_doctype, link_fieldname, target_fieldname):
			return None, False
		if interactive and link_fieldname != "record_owner":
			target_doctype = latest_documents.VIRTUAL_LINKS[link_fieldname]["doctype"]
			if not frappe.has_permission(target_doctype, "read"):
				return None, False
		return latest_documents.latest_value(source_doctype, link_fieldname, target_fieldname, source), True
	if interactive and not is_permitted_reference_path(source_doctype, field_path):
		return None, False
	source_df = frappe.get_meta(source_doctype).get_field(link_fieldname)
	if not _is_safe_field(source_df) or source_df.fieldtype != "Link":
		return None, False
	target_doctype = str(source_df.options or "").strip()
	if not target_doctype or not frappe.db.exists("DocType", target_doctype):
		return None, False
	target_name = source.get(link_fieldname)
	if not target_name:
		return None, True
	if target_fieldname == "name":
		return target_name, True
	target_df = frappe.get_meta(target_doctype).get_field(target_fieldname)
	if not _is_safe_field(target_df):
		return None, False
	return frappe.db.get_value(target_doctype, target_name, target_fieldname), True
