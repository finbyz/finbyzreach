import re
from urllib.parse import urlsplit

import frappe
from frappe import _
from frappe.model.document import Document


def parse_embed_origins(value):
	origins = []
	for line in (value or "").splitlines():
		origin = line.strip().rstrip("/")
		if not origin:
			continue
		parts = urlsplit(origin)
		try:
			port = parts.port
		except ValueError:
			port = None
		if (
			parts.scheme != "https"
			or not parts.hostname
			or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", parts.hostname)
			or (":" in parts.netloc and port is None)
			or parts.username
			or parts.password
			or parts.path
			or parts.query
			or parts.fragment
			or parts.netloc != parts.hostname + (f":{port}" if port else "")
		):
			frappe.throw(_("Allowed Embed Origins must contain HTTPS origins only, one per line"))
		if origin not in origins:
			origins.append(origin)
	return origins


def clean_language_rows(rows):
	"""Validate the configured languages: lower-case codes, unique, German kept as the fallback."""
	from finbyzreach.subscription_preferences import FALLBACK_LANGUAGE, LANGUAGE_CODE

	codes = []
	for row in rows:
		row.code = str(row.code or "").strip().lower().replace("_", "-")
		row.label = str(row.label or "").strip() or row.code.upper()
		if not LANGUAGE_CODE.match(row.code):
			frappe.throw(_("Row {0}: {1} is not a language code. Use a short code such as de, en or es.").format(row.idx, row.code))
		if row.code in codes:
			frappe.throw(_("Language {0} is listed twice").format(row.code))
		codes.append(row.code)
	if codes and FALLBACK_LANGUAGE not in codes:
		frappe.throw(_("German (de) is the fallback language and cannot be removed"))
	return codes


class SubscriptionCenterSettings(Document):
	def validate(self):
		parse_embed_origins(self.allowed_embed_origins)
		codes = clean_language_rows(self.get("languages") or [])
		from finbyzreach.subscription_preferences import LANGUAGES as BUILT_IN
		allowed = set(codes or BUILT_IN)
		languages = [row.language for row in self.translations or []]
		if len(languages) != len(set(languages)):
			frappe.throw(_("Add only one translation per language"))
		before = self.get_doc_before_save()
		if before and codes:
			removed = {row.code for row in before.get("languages") or []} - set(codes)
			from finbyzreach.email_template_builder.languages import languages_in_use

			in_use = languages_in_use(removed) if removed else set()
			if in_use:
				frappe.throw(_("Language {0} is still used by emails or masters. Change those first, then remove it.").format(", ".join(sorted(in_use))))
		stored = {row.language for row in (before.translations if before else []) or []}
		# Translations saved before their language was removed are kept; only new ones are checked.
		if set(languages) - allowed - stored:
			frappe.throw(_("Translations use a language that is not in the language list: {0}").format(", ".join(sorted(set(languages) - allowed - stored))))

	def on_update(self):
		from finbyzreach.subscription_preferences import clear_language_cache

		clear_language_cache()
		from finbyzreach.email_template_builder.languages import sync_language_options

		sync_language_options()
