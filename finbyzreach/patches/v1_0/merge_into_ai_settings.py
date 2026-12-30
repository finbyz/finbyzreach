"""Followup Settings and Lead Followup Setting become one doctype: AI Settings.

Runs before the model sync. Followup Settings is renamed, so its values, custom fields and links
stay. The follow-up options of Lead Followup Setting are copied in, then that doctype is removed.
A doctype that another installed app still ships (ai_crm has both) is copied and left alone.
"""

import os

import frappe

NEW = "AI Settings"
MAIN = "Followup Settings"
FOLLOWUP = "Lead Followup Setting"
RENAMED = {"is_enable": "enable_opportunity_followup"}
# No code reads these: the emails are written by fixed Flow Agents.
UNUSED = {"email_agent", "enable_check"}
DEFAULTS = {
	"research_on_web": 1,
	"review_before_sending": 1,
	"days_since_last_activity": 5,
	"days_since_last_order": 60,
	"max_days_since_last_order": 365,
	"order_basis": "Sales Order",
	"followup_cooldown_days": 30,
	"max_inactive_per_run": 50,
}
META_FIELDS = {"name", "owner", "creation", "modified", "modified_by", "docstatus", "idx", "doctype"}
FINBYZ_PROFILE = (
	"Finbyz Tech is an ERPNext and Frappe partner in Ahmedabad, India, with an office in Dubai.\n"
	"We sell ERPNext implementation (accounts, buying, selling, stock, manufacturing, projects, HR, India "
	"compliance), rescue of ERPNext setups that do not work well, ERP and code audits, and AI inside ERPNext.\n"
	"We know chemicals and pharma, engineering and manufacturing, import and export, trading, construction, "
	"textile and tiles.\n"
	"A good lead has 20 or more users and fairly structured processes, and wants to replace Excel, Tally, Zoho "
	"or an old ERP. ERP and IT firms can be delivery or reseller partners."
)


def execute():
	followup_values = _stored(FOLLOWUP)
	if frappe.db.exists("DocType", MAIN):
		if _shipped_by_another_app(MAIN) or frappe.db.exists("DocType", NEW):
			_copy(_stored(MAIN))
		else:
			_rename()
	_copy(followup_values)
	# A default is not written to a settings record that already exists.
	if _stored(NEW):
		_copy(DEFAULTS)
	_keep_finbyz_followup_running()

	frappe.db.delete("Singles", {"doctype": NEW, "field": ["in", list(UNUSED)]})
	for doctype in (MAIN, FOLLOWUP):
		if _shipped_by_another_app(doctype):
			continue
		if frappe.db.exists("DocType", doctype):
			frappe.delete_doc("DocType", doctype, force=True, ignore_permissions=True)
		frappe.db.delete("Singles", {"doctype": doctype})
	frappe.clear_cache()


def _rename():
	frappe.rename_doc("DocType", MAIN, NEW, force=True)
	# These carry the doctype in their own name, and a fixture finds its record by that name.
	for doctype, dt_field in (
		("Custom Field", "dt"),
		("Property Setter", "doc_type"),
	):
		for name in frappe.get_all(doctype, filters={dt_field: NEW}, pluck="name"):
			if name.startswith(f"{MAIN}-"):
				table = frappe.qb.DocType(doctype)
				frappe.qb.update(table).set(table.name, NEW + name[len(MAIN) :]).where(table.name == name).run()
	# The rows of a Single's tables carry its name as their parent. Not a Link field either way,
	# so the rename does not reach them.
	for doctype in ("DocField", "Custom Field"):
		parent_field = "parent" if doctype == "DocField" else "dt"
		for child in frappe.get_all(
			doctype,
			filters={parent_field: NEW, "fieldtype": ["in", ["Table", "Table MultiSelect"]]},
			pluck="options",
		):
			frappe.db.sql(
				f"update `tab{child}` set `parent` = %s, `parenttype` = %s where `parent` = %s",
				(NEW, NEW, MAIN),
			)
	version = frappe.qb.DocType("Version")
	frappe.qb.update(version).set(version.docname, NEW).where(
		(version.ref_doctype == NEW) & (version.docname == MAIN)
	).run()
	permission = frappe.qb.DocType("Custom DocPerm")
	frappe.qb.update(permission).set(permission.parent, NEW).where(permission.parent == MAIN).run()


def _stored(doctype):
	return dict(
		frappe.db.sql("select `field`, `value` from `tabSingles` where `doctype` = %s", doctype)
	)


def _copy(values):
	"""Fill what AI Settings does not have yet. A value that is already there wins."""
	present = {field for field, value in _stored(NEW).items() if value not in (None, "")}
	for field, value in values.items():
		field = RENAMED.get(field, field)
		if field in present | META_FIELDS | UNUSED or value in (None, ""):
			continue
		frappe.db.delete("Singles", {"doctype": NEW, "field": field})
		frappe.db.sql(
			"insert into `tabSingles` (`doctype`, `field`, `value`) values (%s, %s, %s)", (NEW, field, value)
		)


def _keep_finbyz_followup_running():
	"""The follow-up email used to be written in FinByz's name on every site. It now needs a company
	profile, so only FinByz's own site gets that text and goes on as before."""
	values = _stored(NEW)
	company = frappe.db.get_default("company") or ""
	if (
		frappe.utils.cint(values.get("enable_opportunity_followup"))
		and not values.get("company_profile")
		and company.lower().startswith("finbyz")
	):
		_copy({"company_profile": FINBYZ_PROFILE})


def _shipped_by_another_app(doctype):
	folder = frappe.scrub(doctype)
	for app in frappe.get_installed_apps():
		if app == "finbyzreach":
			continue
		for module in frappe.get_module_list(app):
			if os.path.exists(frappe.get_app_path(app, frappe.scrub(module), "doctype", folder, f"{folder}.json")):
				return True
	return False
