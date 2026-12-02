"""Configurable languages and button text colours for the consent pages.

- Fill Subscription Center Settings > Languages with the four built-in languages, so the
  list marketing can extend starts with what the pages offered before (de, fr, it, en).
- Button texts were forced to white; they now use "auto" (white or dark, whichever reads
  better on the chosen button colour), so a light button colour is kept instead of replaced.
"""
import json

import frappe

from finbyzreach.subscription_preferences import DEFAULT_LANGUAGES, SETTINGS, clear_language_cache

BUTTONS = ((None, "save"), ("subscribe", "register"), ("confirm", "button"))


def _auto_button_text(stored):
	if not stored:
		return stored
	try:
		config = json.loads(stored)
	except ValueError:
		return stored
	if not isinstance(config, dict):
		return stored
	for page, key in BUTTONS:
		holder = config if page is None else config.get(page)
		style = holder.get("styles", {}).get(key) if isinstance(holder, dict) and isinstance(holder.get("styles"), dict) else None
		if isinstance(style, dict) and style.get("color") in (None, "white"):
			style["color"] = "auto"
	return json.dumps(config, ensure_ascii=False)


def execute():
	frappe.reload_doc("finbyzreach", "doctype", "subscription_center_language")
	frappe.reload_doc("finbyzreach", "doctype", "subscription_center_settings")
	settings = frappe.get_single(SETTINGS)
	if not settings.get("languages"):
		for code, label in DEFAULT_LANGUAGES:
			settings.append("languages", {"code": code, "label": label})
		settings.flags.ignore_permissions = True
		# The rows are the known-good built-in list. Full validation also checks older settings
		# (embed origins, translations), and bad old data there must not stop the migration.
		settings.flags.ignore_validate = True
		settings.save()
	updates = {field: _auto_button_text(settings.get(field)) for field in ("draft_config_json", "published_config_json")}
	frappe.db.set_single_value(SETTINGS, {key: value for key, value in updates.items() if value})
	clear_language_cache()
