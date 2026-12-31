"""Replace the old "your subscription is active" message in the stored sign-up page texts.

The page answers everyone alike, so it cannot say who still has to confirm by email (an address
that unsubscribed earlier). A text that marketing wrote itself is never touched.
"""
import json

import frappe

from finbyzreach.preference_center import SETTINGS, SUBSCRIBE_TEXTS

OLD_TEXTS = {
	"de": "Vielen Dank, Ihr Abonnement ist aktiv.",
	"fr": "Merci, votre abonnement est actif.",
	"it": "Grazie, la tua iscrizione è attiva.",
	"en": "Thank you, your subscription is active.",
}


def updated_design(stored):
	"""The stored design with the old standard messages replaced, or None when nothing changes."""
	try:
		design = json.loads(stored or "")
		texts = design["subscribe"]["texts"]
		changed = False
		for page_texts in texts.values():
			# An added language starts from the English text, so compare with every old text.
			for language, old in OLD_TEXTS.items():
				if page_texts.get("subscribed") == old:
					page_texts["subscribed"] = SUBSCRIBE_TEXTS[language]["subscribed"]
					changed = True
	except (ValueError, TypeError, KeyError, AttributeError):
		# No design stored yet, or a broken one: the page uses the defaults then.
		return None
	return json.dumps(design, ensure_ascii=False) if changed else None


def execute():
	for field in ("draft_config_json", "published_config_json"):
		design = updated_design(frappe.db.get_single_value(SETTINGS, field))
		if design:
			frappe.db.set_single_value(SETTINGS, field, design)
