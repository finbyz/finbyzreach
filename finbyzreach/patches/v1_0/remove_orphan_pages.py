"""Delete standard Desk pages of this app whose code folder is gone (a renamed or removed page)."""
import os

import frappe
from frappe.modules import get_module_path, scrub


def execute():
	modules = frappe.get_all("Module Def", filters={"app_name": "finbyzreach"}, pluck="name")
	for page in frappe.get_all("Page", filters={"module": ["in", modules], "standard": "Yes"}, fields=["name", "module"]):
		folder = os.path.join(get_module_path(page.module), "page", scrub(page.name))
		if not os.path.isdir(folder):
			frappe.delete_doc("Page", page.name, force=True, ignore_permissions=True)
