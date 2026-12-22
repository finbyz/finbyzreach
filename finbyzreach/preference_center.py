"""Preference center page design (CS-05, CS-06): texts per language, styles, theme, sections.

Marketing edits a draft in the desk page and publishes it; the public page
/manage_subscriptions renders only the published version. Everything stored here is
validated to plain values, because the public page renders it to anonymous visitors.
"""
from __future__ import annotations

import copy
import json
import re

import frappe
from finbyzreach.permission_messages import require_permission
from frappe import _
from frappe.utils import cint, get_url, now_datetime

from finbyzreach.subscription_preferences import (
	DOI_COPY,
	LANGUAGE_CODE,
	clean_language,
	default_language,
	language_labels,
	languages,
)

SETTINGS = "Subscription Center Settings"
# Built-in languages with default texts. The languages a site uses come from languages().
LANGUAGES = ("de", "fr", "it", "en")
SECTIONS = ("intro", "types", "topics", "buttons", "foot")
FONTS = {
	"Inter": '"Inter", Arial, sans-serif',
	"Arial": "Arial, Helvetica, sans-serif",
	"Georgia": "Georgia, serif",
	"Roboto": '"Roboto", Arial, sans-serif',
}
WIDTHS = (480, 560, 640, 720)
TAGS = ("H1", "H2", "H3", "P")
ALIGN = ("left", "center", "right")
# "auto" = white or dark text, whichever reads better on the button colour.
NAMED_COLOURS = ("primary", "text", "muted", "white", "auto")
INK = "#1f2933"
# Texts that sit on a button: their style also carries the button background ("bg", empty = theme Button).
BUTTON_KEYS = ("save", "register", "button")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_CUSTOM_BLOCKS = 10

# Editable in place on the page. Message texts (saving, error, ...) are edited in a list.
PAGE_TEXTS = ("h", "s", "mailing", "top", "save", "all", "foot")
MESSAGE_TEXTS = ("language", "current", "waiting", "pending", "saving", "error", "subscribed", "invalid",
	"unsub_h", "unsub_confirm", "unsub_button", "unsub_done", "unsub_done_topic")

DEFAULT_TEXTS = {
	"de": {"h": "E-Mail-Abonnements aktualisieren", "s": "Wählen Sie die Mitteilungen aus, die Sie von {company} erhalten möchten.",
		"mailing": "E-Mail-Arten", "top": "Themen", "save": "Einstellungen speichern", "all": "Von allen Marketing-E-Mails abmelden",
		"foot": "{company}", "language": "Sprache", "current": "Aktuelles Thema", "waiting": "Bestätigung ausstehend",
		"pending": "Neue Abonnements müssen per E-Mail bestätigt werden.", "saving": "Speichern...",
		"error": "Die Einstellungen konnten nicht gespeichert werden.", "subscribed": "Ihre Abonnements wurden aktualisiert.",
		"unsub_h": "Abmelden", "unsub_confirm": "Bitte bestätigen Sie, dass Sie sich abmelden möchten.", "unsub_button": "Abmelden",
		"unsub_done": "Sie wurden abgemeldet. Ihre E-Mail-Einstellungen wurden aktualisiert.", "unsub_done_topic": "Sie wurden von «{topic}» abgemeldet.",
		"invalid": "Dieser Link ist ungültig. Bitte verwenden Sie den Link in Ihrer E-Mail."},
	"fr": {"h": "Mettre à jour vos abonnements", "s": "Choisissez les e-mails que vous souhaitez recevoir de {company}.",
		"mailing": "Types d'e-mails", "top": "Thèmes", "save": "Enregistrer", "all": "Se désabonner de tous les e-mails marketing",
		"foot": "{company}", "language": "Langue", "current": "Thème actuel", "waiting": "Confirmation en attente",
		"pending": "Confirmez les nouveaux abonnements par e-mail.", "saving": "Enregistrement...",
		"error": "Vos préférences n'ont pas pu être enregistrées.", "subscribed": "Vos abonnements ont été mis à jour.",
		"unsub_h": "Se désabonner", "unsub_confirm": "Veuillez confirmer que vous souhaitez vous désabonner.", "unsub_button": "Se désabonner",
		"unsub_done": "Vous êtes désabonné(e). Vos préférences e-mail ont été mises à jour.", "unsub_done_topic": "Vous êtes désabonné(e) de « {topic} ».",
		"invalid": "Ce lien n'est pas valide. Veuillez utiliser le lien de votre e-mail."},
	"it": {"h": "Aggiorna i tuoi abbonamenti email", "s": "Scegli quali email desideri ricevere da {company}.",
		"mailing": "Tipi di email", "top": "Temi", "save": "Salva", "all": "Annulla l'iscrizione a tutte le email di marketing",
		"foot": "{company}", "language": "Lingua", "current": "Tema attuale", "waiting": "Conferma in attesa",
		"pending": "Conferma i nuovi abbonamenti tramite email.", "saving": "Salvataggio...",
		"error": "Impossibile salvare le preferenze.", "subscribed": "I tuoi abbonamenti sono stati aggiornati.",
		"unsub_h": "Annulla l'iscrizione", "unsub_confirm": "Conferma di voler annullare l'iscrizione.", "unsub_button": "Annulla l'iscrizione",
		"unsub_done": "La tua iscrizione è stata annullata. Le tue preferenze email sono state aggiornate.", "unsub_done_topic": "La tua iscrizione a «{topic}» è stata annullata.",
		"invalid": "Questo link non è valido. Usa il link contenuto nella tua email."},
	"en": {"h": "Update your email subscriptions", "s": "Choose the emails you would like to receive from {company}.",
		"mailing": "Email types", "top": "Topics", "save": "Save preferences", "all": "Unsubscribe from all marketing emails",
		"foot": "{company}", "language": "Language", "current": "Current topic", "waiting": "Confirmation pending",
		"pending": "Please confirm new subscriptions using the email we send you.", "saving": "Saving...",
		"error": "Your preferences could not be saved.", "subscribed": "Your subscriptions have been updated.",
		"unsub_h": "Unsubscribe", "unsub_confirm": "Confirm that you want to unsubscribe.", "unsub_button": "Unsubscribe",
		"unsub_done": "You have been unsubscribed. Your email preferences have been updated.", "unsub_done_topic": "You have been unsubscribed from {topic}.",
		"invalid": "This preference link is invalid. Please use the link in your email."},
}
DEFAULT_STYLES = {
	"h": {"tag": "H1", "size": 24, "color": "primary", "bold": True, "align": "left"},
	"s": {"tag": "P", "size": 14, "color": "muted", "bold": False, "align": "left"},
	"mailing": {"tag": "H3", "size": 13, "color": "text", "bold": True, "align": "left"},
	"top": {"tag": "H3", "size": 13, "color": "text", "bold": True, "align": "left"},
	"save": {"tag": "P", "size": 14, "color": "auto", "bold": True, "align": "left", "bg": ""},
	"all": {"tag": "P", "size": 13, "color": "primary", "bold": False, "align": "left"},
	"foot": {"tag": "P", "size": 12, "color": "muted", "bold": False, "align": "left"},
}
CUSTOM_STYLE = {"tag": "P", "size": 14, "color": "text", "bold": False, "align": "left"}
PRESETS = {
	"navy": {"primary": "#0f2f4f", "button": "#0f2f4f", "background": "#f4f6f8", "card": "#ffffff", "text": "#1f2933"},
	"amber": {"primary": "#0f2f4f", "button": "#d98d0c", "background": "#fdf6ea", "card": "#ffffff", "text": "#1f2933"},
	"neutral": {"primary": "#171717", "button": "#171717", "background": "#f3f3f3", "card": "#ffffff", "text": "#171717"},
}


SUBSCRIBE_TEXTS = {
	"de": {"h": "Newsletter und E-Mails abonnieren", "s": "Wählen Sie, welche E-Mails Sie von {company} erhalten möchten.",
		"mailing": "E-Mail-Arten", "top": "Themen", "register": "Abonnieren",
		"legal": "Mit dem Abonnieren akzeptieren Sie unsere Datenschutzerklärung. Sie können sich jederzeit abmelden.", "foot": "{company}",
		"first_name": "Vorname", "last_name": "Nachname", "email": "E-Mail", "language": "Sprache",
		"choose": "Bitte wählen Sie mindestens eine Option.", "pending": "Ihre Anfrage wurde entgegengenommen. Falls eine Bestätigung erforderlich ist, erhalten Sie eine E-Mail.",
		"subscribed": "Vielen Dank, Ihr Abonnement ist aktiv.", "error": "Ihre Anmeldung konnte nicht gespeichert werden. Bitte versuchen Sie es erneut."},
	"fr": {"h": "S'abonner aux e-mails", "s": "Choisissez les e-mails que vous souhaitez recevoir de {company}.",
		"mailing": "Types d'e-mails", "top": "Thèmes", "register": "S'abonner",
		"legal": "En vous abonnant, vous acceptez notre politique de confidentialité. Vous pouvez vous désabonner à tout moment.", "foot": "{company}",
		"first_name": "Prénom", "last_name": "Nom", "email": "E-mail", "language": "Langue",
		"choose": "Veuillez choisir au moins une option.", "pending": "Votre demande a été reçue. Si une confirmation est nécessaire, vous recevrez un e-mail.",
		"subscribed": "Merci, votre abonnement est actif.", "error": "Votre inscription n'a pas pu être enregistrée. Veuillez réessayer."},
	"it": {"h": "Iscriviti alle email", "s": "Scegli quali email desideri ricevere da {company}.",
		"mailing": "Tipi di email", "top": "Temi", "register": "Iscriviti",
		"legal": "Iscrivendoti accetti la nostra informativa sulla privacy. Puoi annullare l'iscrizione in qualsiasi momento.", "foot": "{company}",
		"first_name": "Nome", "last_name": "Cognome", "email": "E-mail", "language": "Lingua",
		"choose": "Scegli almeno un'opzione.", "pending": "La richiesta è stata ricevuta. Se serve una conferma, riceverai un'e-mail.",
		"subscribed": "Grazie, la tua iscrizione è attiva.", "error": "Non è stato possibile salvare l'iscrizione. Riprova."},
	"en": {"h": "Subscribe to our emails", "s": "Choose the emails you would like to receive from {company}.",
		"mailing": "Email types", "top": "Topics", "register": "Subscribe",
		"legal": "By subscribing you accept our privacy policy. You can unsubscribe at any time.", "foot": "{company}",
		"first_name": "First name", "last_name": "Last name", "email": "Email", "language": "Language",
		"choose": "Please choose at least one option.", "pending": "We received your request. If confirmation is needed, you’ll receive an email.",
		"subscribed": "Thank you, your subscription is active.", "error": "Your sign-up could not be saved. Please try again."},
}
CONFIRM_TEXTS = {
	"de": {"h": "Abonnement bestätigen", "s": "Bitte bestätigen Sie, dass Sie diese E-Mails erhalten möchten.", "button": "Abonnement bestätigen",
		"foot": "{company}", "done": "Vielen Dank. Ihr Abonnement ist bestätigt.", "invalid": "Dieser Bestätigungslink ist ungültig oder abgelaufen."},
	"fr": {"h": "Confirmer l'abonnement", "s": "Veuillez confirmer que vous souhaitez recevoir ces e-mails.", "button": "Confirmer l'abonnement",
		"foot": "{company}", "done": "Merci. Votre abonnement est confirmé.", "invalid": "Ce lien de confirmation n'est pas valide ou a expiré."},
	"it": {"h": "Conferma l'iscrizione", "s": "Conferma di voler ricevere queste email.", "button": "Conferma iscrizione",
		"foot": "{company}", "done": "Grazie. La tua iscrizione è confermata.", "invalid": "Questo link di conferma non è valido o è scaduto."},
	"en": {"h": "Confirm your subscription", "s": "Please confirm that you want to receive these emails.", "button": "Confirm subscription",
		"foot": "{company}", "done": "Thank you. Your subscription is confirmed.", "invalid": "This confirmation link is invalid or has expired."},
}
BUTTON_STYLE = {"tag": "P", "size": 14, "color": "auto", "bold": True, "align": "left", "bg": ""}
SMALL_STYLE = {"tag": "P", "size": 12, "color": "muted", "bold": False, "align": "left"}
BODY_STYLE = {"tag": "P", "size": 14, "color": "text", "bold": False, "align": "left"}

# Double opt-in confirmation email: a system email, but its texts are edited like the pages.
# "{topic}" in the text is replaced by the mailing type's label in the email's language.
EMAIL_TEXTS = {lang: {"subject": copy_["subject"], "body": copy_["body"].replace("{0}", "{topic}"),
	"button": copy_["button"], "foot": copy_["ignore"]} for lang, copy_ in DOI_COPY.items()}

# One spec per editable page. The preference center keeps its keys at the top level
# of the design (backwards compatible); the other pages live under their own key.
PAGES = {
	"manage": {"sections": SECTIONS, "page_texts": PAGE_TEXTS, "message_texts": MESSAGE_TEXTS,
		"texts": DEFAULT_TEXTS, "styles": DEFAULT_STYLES},
	"subscribe": {"sections": ("intro", "names", "email", "types", "topics", "legal", "buttons", "foot"),
		"page_texts": ("h", "s", "mailing", "top", "register", "legal", "foot"),
		"message_texts": ("first_name", "last_name", "email", "language", "choose", "pending", "subscribed", "error"),
		"texts": SUBSCRIBE_TEXTS, "required": ("email", "buttons"),
		"styles": {"h": DEFAULT_STYLES["h"], "s": DEFAULT_STYLES["s"], "mailing": DEFAULT_STYLES["mailing"],
			"top": DEFAULT_STYLES["top"], "register": BUTTON_STYLE, "legal": SMALL_STYLE, "foot": SMALL_STYLE}},
	"confirm": {"sections": ("intro", "button", "foot"), "page_texts": ("h", "s", "button", "foot"),
		"message_texts": ("done", "invalid"), "texts": CONFIRM_TEXTS, "required": ("button",),
		"styles": {"h": DEFAULT_STYLES["h"], "s": DEFAULT_STYLES["s"], "button": BUTTON_STYLE, "foot": SMALL_STYLE}},
	"email": {"sections": ("body", "button", "foot"), "page_texts": ("subject", "body", "button", "foot"),
		"message_texts": (), "texts": EMAIL_TEXTS, "required": ("body", "button"),
		"styles": {"subject": BODY_STYLE, "body": BODY_STYLE, "button": BUTTON_STYLE, "foot": SMALL_STYLE}},
}
SUB_PAGES = ("subscribe", "confirm", "email")


def _language_texts(texts, lang):
	"""Default texts of one language; a language added by marketing starts from English."""
	return copy.deepcopy(texts.get(lang) or texts["en"])


def untranslated_pages(config=None):
	"""Languages without built-in texts whose page texts are still the English defaults.

	A language added in Subscription Center Settings starts from English. Marketing translates the
	texts in Subscriptions & consent; until then the unsubscribe, sign-up, confirmation and double
	opt-in pages show English. Returns {language code: [page names still in English]}.
	"""
	config = config or published_config()
	result = {}
	for lang in languages():
		if lang in DEFAULT_TEXTS:
			continue
		pending = []
		for page, spec in PAGES.items():
			stored = (config if page == "manage" else config.get(page, {})).get("texts", {}).get(lang) or {}
			english = spec["texts"]["en"]
			if all(stored.get(key, value) == value for key, value in english.items()):
				pending.append(page)
		if pending:
			result[lang] = pending
	return result


@frappe.whitelist(methods=["GET"])
def untranslated_language_pages():
	_require_editor()
	return untranslated_pages()


def _default_page(page):
	spec = PAGES[page]
	return {"order": list(spec["sections"]), "hidden": [], "custom": [],
		"texts": {lang: _language_texts(spec["texts"], lang) for lang in languages()}, "styles": copy.deepcopy(spec["styles"])}


def default_config():
	return {
		"theme": {**PRESETS["navy"], "font": "Inter", "width": 560, "radius": 6, "logo": ""},
		"show_descriptions": 1,
		"show_topics": 1,
		"order": list(SECTIONS),
		"hidden": [],
		"custom": [],  # ids of extra text blocks, e.g. ["c1"]
		"texts": {lang: _language_texts(DEFAULT_TEXTS, lang) for lang in languages()},
		"styles": copy.deepcopy(DEFAULT_STYLES),
		**{page: _default_page(page) for page in SUB_PAGES},
	}


def _legacy_texts():
	"""Older sites kept page texts in the Subscription Center Translation table."""
	mapping = {"title": "h", "intro": "s", "mailing": "mailing", "topics": "top", "save": "save", "current": "current",
		"pending": "pending", "waiting": "waiting", "saving": "saving", "error": "error"}
	result = {}
	try:
		rows = frappe.get_all("Subscription Center Translation", filters={"parent": SETTINGS},
			fields=["language", *mapping], limit_page_length=0)
	except Exception:
		return result
	for row in rows if isinstance(rows, list) else []:
		if row.language in languages():
			result[row.language] = {mapping[key]: row[key] for key in mapping if row.get(key)}
	return result


def _plain(value, limit=2000):
	return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value or ""))[:limit]


def _clean_page(base, raw, spec):
	"""Order, hidden sections, extra text blocks, texts and styles of one page (in place)."""
	sections, page_texts, message_texts = tuple(spec["sections"]), tuple(spec["page_texts"]), tuple(spec["message_texts"])
	custom = [c for c in (raw.get("custom") or []) if isinstance(c, str) and re.fullmatch(r"c\d{1,3}", c)]
	base["custom"] = list(dict.fromkeys(custom))[:MAX_CUSTOM_BLOCKS]
	allowed_sections = set(sections) | set(base["custom"])
	order = [key for key in (raw.get("order") or []) if key in allowed_sections]
	base["order"] = list(dict.fromkeys(order + [key for key in sections + tuple(base["custom"]) if key not in order]))
	# Sections a page cannot work without (e.g. the email field) can never be hidden.
	base["hidden"] = [key for key in dict.fromkeys(raw.get("hidden") or []) if key in allowed_sections
		and key not in spec.get("required", ())]
	text_keys = page_texts + message_texts + tuple(base["custom"])
	texts = raw.get("texts") if isinstance(raw.get("texts"), dict) else {}
	configured = languages()
	# A language removed from Subscription Center Settings keeps its texts (not shown on the
	# pages), so adding the language back brings them back.
	removed = [lang for lang in texts if lang not in configured and isinstance(lang, str) and LANGUAGE_CODE.match(lang)]
	for lang in (*configured, *removed):
		given = texts.get(lang) if isinstance(texts.get(lang), dict) else {}
		target = base["texts"].setdefault(lang, {})
		for key in text_keys:
			if key in given:
				target[key] = _plain(given[key])
			elif key in base["custom"] and lang in configured:
				target.setdefault(key, "")
	styles = raw.get("styles") if isinstance(raw.get("styles"), dict) else {}
	for key in page_texts + tuple(base["custom"]):
		given = styles.get(key) if isinstance(styles.get(key), dict) else {}
		style = dict(spec["styles"].get(key, CUSTOM_STYLE))
		if given.get("tag") in TAGS:
			style["tag"] = given["tag"]
		if "size" in given:
			style["size"] = max(10, min(cint(given["size"]), 40))
		colour = given.get("color")
		if colour in NAMED_COLOURS or (isinstance(colour, str) and HEX.match(colour)):
			style["color"] = colour
		if "bold" in given:
			style["bold"] = bool(given["bold"])
		if given.get("align") in ALIGN:
			style["align"] = given["align"]
		if key in BUTTON_KEYS:
			bg = given.get("bg")
			style["bg"] = bg if isinstance(bg, str) and HEX.match(bg) else ""
		base["styles"][key] = style
	return base


def clean_config(value):
	"""Accept only known keys and safe values; unknown input falls back to the defaults."""
	raw = frappe.parse_json(value) if isinstance(value, str) else (value or {})
	if not isinstance(raw, dict):
		frappe.throw(_("Invalid preference center design"))
	base = default_config()
	theme = raw.get("theme") if isinstance(raw.get("theme"), dict) else {}
	for key in ("primary", "button", "background", "card", "text"):
		if isinstance(theme.get(key), str) and HEX.match(theme[key]):
			base["theme"][key] = theme[key]
	if theme.get("font") in FONTS:
		base["theme"]["font"] = theme["font"]
	if cint(theme.get("width")) in WIDTHS:
		base["theme"]["width"] = cint(theme["width"])
	base["theme"]["radius"] = max(0, min(cint(theme.get("radius", 6)), 24))
	logo = str(theme.get("logo") or "")
	# Only public files of this site; never arbitrary external URLs.
	base["theme"]["logo"] = logo if re.match(r"^/files/[^\s\"'<>]+$", logo) else ""
	base["show_descriptions"] = 1 if raw.get("show_descriptions", 1) else 0
	base["show_topics"] = 1 if raw.get("show_topics", 1) else 0
	_clean_page(base, raw, PAGES["manage"])
	for page in SUB_PAGES:
		_clean_page(base[page], raw.get(page) if isinstance(raw.get(page), dict) else {}, PAGES[page])
	return base


def _load(stored):
	"""A broken stored design must never break the public page: fall back to defaults."""
	if not isinstance(stored, str) or not stored.strip():
		return None
	try:
		return clean_config(stored)
	except Exception:
		frappe.clear_last_message()
		frappe.log_error(title="Invalid preference center design")
		return None


def published_config():
	config = _load(frappe.db.get_single_value(SETTINGS, "published_config_json"))
	if config:
		return config
	config = default_config()
	for lang, values in _legacy_texts().items():
		config["texts"][lang].update(values)
	return config


def draft_config():
	return _load(frappe.db.get_single_value(SETTINGS, "draft_config_json")) or published_config()


def _require_editor():
	require_permission(SETTINGS, "write")


@frappe.whitelist(methods=["GET"])
def get_editor_state():
	_require_editor()
	draft = frappe.db.get_single_value(SETTINGS, "draft_config_json")
	published = frappe.db.get_single_value(SETTINGS, "published_config_json")
	return {
		"config": draft_config(),
		"unpublished_changes": bool(draft) and clean_config(draft) != (clean_config(published) if published else published_config()),
		"published_on": frappe.db.get_single_value(SETTINGS, "published_on"),
		"fonts": list(FONTS), "widths": list(WIDTHS), "presets": PRESETS, "languages": list(languages()),
		"language_labels": language_labels(), "button_keys": list(BUTTON_KEYS),
		"sections": list(SECTIONS), "page_texts": list(PAGE_TEXTS), "message_texts": list(MESSAGE_TEXTS),
		"pages": {name: {"sections": list(spec["sections"]), "page_texts": list(spec["page_texts"]),
			"message_texts": list(spec["message_texts"]), "required": list(spec.get("required", ()))} for name, spec in PAGES.items()},
	}


@frappe.whitelist(methods=["POST"])
def save_draft(config):
	_require_editor()
	clean = clean_config(config)
	frappe.db.set_single_value(SETTINGS, "draft_config_json", json.dumps(clean, ensure_ascii=False))
	return clean


@frappe.whitelist(methods=["POST"])
def publish(config=None):
	_require_editor()
	clean = clean_config(config) if config else draft_config()
	data = json.dumps(clean, ensure_ascii=False)
	frappe.db.set_single_value(SETTINGS, {"draft_config_json": data, "published_config_json": data, "published_on": now_datetime()})
	return {"published_on": frappe.db.get_single_value(SETTINGS, "published_on")}


@frappe.whitelist(methods=["POST"])
def reset_draft(page=None):
	"""Reset the draft to the built-in defaults: one page, the shared theme, or everything.

	Like any edit this only changes the draft; visitors see it after Publish.
	"""
	_require_editor()
	defaults = default_config()
	if page in (None, "", "all"):
		config = defaults
	elif page == "theme":
		# Shared by all pages: colours, font, width, button radius, logo and display options.
		config = draft_config()
		for key in ("theme", "show_descriptions", "show_topics"):
			config[key] = defaults[key]
	elif page == "manage":
		config = draft_config()
		for key in ("order", "hidden", "custom", "texts", "styles"):
			config[key] = defaults[key]
	elif page in PAGES:
		config = draft_config()
		config[page] = defaults[page]
	else:
		frappe.throw(_("Unknown page"))
	return save_draft(json.dumps(config, ensure_ascii=False))


@frappe.whitelist(methods=["POST"])
def discard_draft():
	_require_editor()
	frappe.db.set_single_value(SETTINGS, "draft_config_json", None)
	return published_config()


def resolve_colour(colour, theme, background=None):
	if colour == "auto":
		return readable_text_colour(background or theme["button"])
	return {"primary": theme["primary"], "text": theme["text"], "muted": "#5d6875", "white": "#ffffff"}.get(colour, colour)


def _luminance(hex_colour):
	value = str(hex_colour or "").lstrip("#")
	if len(value) == 3:
		value = "".join(ch * 2 for ch in value)
	try:
		channels = [int(value[i : i + 2], 16) / 255 for i in (0, 2, 4)]
	except ValueError:
		return None
	linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
	return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def readable_text_colour(background):
	"""White or dark text, whichever has more contrast on the background.

	The chosen button colour is never replaced: a light button gets dark text instead.
	"""
	luminance = _luminance(background)
	if luminance is None:
		return "#ffffff"
	on_white = 1.05 / (luminance + 0.05)
	on_ink = (luminance + 0.05) / (_luminance(INK) + 0.05)
	return "#ffffff" if on_white >= on_ink else INK


def button_border(background):
	"""A very light button keeps its colour but gets a thin outline, so it stays visible on a white card."""
	luminance = _luminance(background)
	return f"1px solid {INK}" if luminance is not None and luminance > 0.85 else "0"


def brand_name():
	"""The name the public pages show: Website Settings app name, else the default company, else the site.

	Only a display name, so a failed lookup gives "" rather than breaking the page.
	"""
	try:
		name = frappe.db.get_single_value("Website Settings", "app_name")
		if isinstance(name, str) and name.strip() and name.strip().lower() != "frappe":
			return name.strip()
		company = frappe.defaults.get_global_default("company") or frappe.db.get_single_value("Global Defaults", "default_company")
		if isinstance(company, str) and company.strip():
			return company.strip()
		site = getattr(frappe.local, "site", "")
		return site if isinstance(site, str) else ""
	except Exception:
		return ""


def with_brand(texts):
	"""Default texts say {company}; fill it with brand_name() without touching the saved design."""
	if not any("{company}" in str(value) for value in (texts or {}).values()):
		return texts
	brand = brand_name()
	return {key: value.replace("{company}", brand) if isinstance(value, str) else value for key, value in texts.items()}


def page_context(config, language, page="manage"):
	"""Values the template needs, with every style already resolved to CSS."""
	language = clean_language(language, default_language())
	shared = config
	config = config if page == "manage" else {**config[page], "show_descriptions": shared["show_descriptions"], "show_topics": shared["show_topics"]}
	theme = dict(shared["theme"])
	theme["font_css"] = FONTS[theme["font"]]
	theme["button_text"] = readable_text_colour(theme["button"])
	theme["button_border"] = button_border(theme["button"])
	css, button_css = {}, {}
	for key, style in config["styles"].items():
		background = (style.get("bg") or theme["button"]) if key in BUTTON_KEYS else None
		css[key] = "font-size:{}px;font-weight:{};color:{};text-align:{}".format(
			style["size"], 700 if style["bold"] else 400, resolve_colour(style["color"], theme, background), style["align"])
		if background:
			button_css[key] = f"background:{background}"
	texts = with_brand(config["texts"].get(language) or _language_texts(PAGES[page]["texts"], language))
	return {
		"pc": config, "pc_theme": theme, "pc_css": css, "pc_button_css": button_css, "text": texts, "pc_brand": brand_name(),
		"tags": {key: style["tag"].lower() if style["tag"] != "P" else "p" for key, style in config["styles"].items()},
		"sections": [key for key in config["order"] if key not in config["hidden"]],
		"language_labels": language_labels(),
	}


def copy_for(language):
	"""Messages for the public pages (subscribe, confirm) from the published design."""
	language = clean_language(language, default_language())
	texts = published_config()["texts"]
	return with_brand(texts.get(language) or _language_texts(DEFAULT_TEXTS, language))


def doi_email(language, label, url, config=None, preview=False):
	"""Subject and HTML body of the double opt-in email from the "Confirmation email" design.

	In the editor preview the texts keep "{topic}" and carry data-pc-text, so they can be edited in place.
	"""
	from html import escape

	ctx = page_context(config or published_config(), language, "email")
	text, css, theme = ctx["text"], ctx["pc_css"], ctx["pc_theme"]

	def fill(key):
		value = escape(text.get(key) or "")
		return value if preview else value.replace("{topic}", escape(label or ""))

	def editable(key):
		return f' class="pc-text" data-pc-text="{key}"' if preview else ""

	parts = []
	if theme.get("logo"):
		parts.append(f'<p style="margin:0 0 18px"><img src="{escape(get_url(theme["logo"]), quote=True)}" alt="{escape(brand_name(), quote=True)}" '
			'style="max-height:40px;max-width:200px"></p>')
	for section in ctx["sections"]:
		if section == "button":
			align = ctx["pc"]["styles"]["button"]["align"]
			parts.append(f'<p style="margin:6px 0 18px;text-align:{align}"><a href="{escape(url or "#", quote=True)}"{editable("button")} '
				f'style="display:inline-block;padding:10px 18px;{ctx["pc_button_css"].get("button", "")};border-radius:{theme["radius"]}px;'
				f'text-decoration:none;{css.get("button", "")}">{fill("button")}</a></p>')
		elif section in ("body", "foot") or section in ctx["pc"]["custom"]:
			parts.append(f'<p{editable(section)} style="margin:0 0 14px;line-height:1.45;{css.get(section, "")}">{fill(section)}</p>')
	html = (f'<div style="max-width:{theme["width"]}px;font-family:{escape(theme["font_css"], quote=True)};color:{theme["text"]}">'
		+ "".join(parts) + "</div>")
	subject = text.get("subject") or EMAIL_TEXTS["en"]["subject"]
	if not preview:
		subject = subject.replace("{topic}", label or "")
	return subject, html


def require_preview():
	"""Editor-only preview of the draft design; guests and readers get a 403."""
	if frappe.session.user == "Guest" or not frappe.has_permission(SETTINGS, "write"):
		raise frappe.PermissionError


def apply_design(context, page, language, preview=False):
	if preview:
		require_preview()
	context.update(page_context(draft_config() if preview else published_config(), language, page))
	context.preview = preview
	# The consent pages stand alone: no website navigation, footer or "Powered by" (set per page).
	context.no_breadcrumbs = 1
	context.show_sidebar = False
