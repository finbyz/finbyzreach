"""Preference center design is rendered to anonymous visitors: only safe values may pass."""
import json
from unittest import TestCase
from unittest.mock import patch

import frappe

from finbyzreach import preference_center as pc
from finbyzreach import subscription_preferences as prefs


class PreferenceCenterConfigTest(TestCase):
	def test_defaults_cover_every_language_and_text(self):
		config = pc.clean_config({})
		for lang in pc.LANGUAGES:
			for key in pc.PAGE_TEXTS + pc.MESSAGE_TEXTS:
				self.assertTrue(config["texts"][lang][key], (lang, key))
		self.assertEqual(config["order"], list(pc.SECTIONS))

	def test_texts_of_a_removed_language_are_kept_but_not_shown(self):
		with patch.object(pc, "languages", return_value=("de", "en")), \
				patch.object(prefs, "languages", return_value=("de", "en")):
			config = pc.clean_config({"texts": {"fr": {"h": "Bonjour", "nope": "x"}, "<x>": {"h": "bad"}}})
			self.assertEqual(config["texts"]["fr"], {"h": "Bonjour"})
			self.assertNotIn("<x>", config["texts"])
			self.assertEqual(pc.page_context(config, "fr")["text"]["h"], config["texts"]["de"]["h"])
		with patch.object(pc, "languages", return_value=("de", "en", "fr")):
			self.assertEqual(pc.clean_config(config)["texts"]["fr"]["h"], "Bonjour")

	def test_unsafe_theme_values_are_dropped(self):
		config = pc.clean_config({"theme": {"primary": "red;background:url(x)", "font": "Comic Sans", "width": 9999,
			"radius": 500, "logo": "https://evil.example/logo.png"}})
		self.assertEqual(config["theme"]["primary"], pc.PRESETS["solar"]["primary"])
		self.assertEqual(config["theme"]["font"], "Inter")
		self.assertEqual(config["theme"]["width"], 560)
		self.assertEqual(config["theme"]["radius"], 24)
		self.assertEqual(config["theme"]["logo"], "")
		self.assertEqual(pc.clean_config({"theme": {"logo": "/files/logo.png"}})["theme"]["logo"], "/files/logo.png")

	def test_styles_are_clamped_and_named_colours_allowed(self):
		config = pc.clean_config({"styles": {"h": {"tag": "SCRIPT", "size": 400, "color": "url(x)", "align": "justify"},
			"s": {"tag": "H2", "size": 18, "color": "primary", "bold": True, "align": "center"}}})
		self.assertEqual(config["styles"]["h"], {**pc.DEFAULT_STYLES["h"], "size": 40})
		self.assertEqual(config["styles"]["s"], {"tag": "H2", "size": 18, "color": "primary", "bold": True, "align": "center"})

	def test_sections_custom_blocks_and_hidden(self):
		config = pc.clean_config({"order": ["types", "c2", "evil", "intro"], "custom": ["c2", "bad id"], "hidden": ["foot", "evil"],
			"texts": {"de": {"c2": "Extra", "h": "x" * 5000}}})
		self.assertEqual(config["custom"], ["c2"])
		self.assertEqual(config["order"], ["types", "c2", "intro", "topics", "buttons", "foot"])
		self.assertEqual(config["hidden"], ["foot"])
		self.assertEqual(config["texts"]["de"]["c2"], "Extra")
		self.assertEqual(config["texts"]["fr"]["c2"], "")
		self.assertEqual(len(config["texts"]["de"]["h"]), 2000)

	def test_broken_stored_design_falls_back_to_defaults(self):
		with patch.object(frappe.db, "get_single_value", return_value="{not json"), patch.object(frappe, "log_error"), \
				patch.object(frappe, "get_all", return_value=[]):
			self.assertEqual(pc.published_config()["texts"]["de"]["h"], pc.DEFAULT_TEXTS["de"]["h"])

	def test_page_context_resolves_css(self):
		config = pc.clean_config({"styles": {"h": {"color": "muted", "size": 20}}})
		ctx = pc.page_context(config, "fr")
		self.assertIn("font-size:20px", ctx["pc_css"]["h"])
		self.assertIn("color:#5d6875", ctx["pc_css"]["h"])
		self.assertEqual(ctx["text"]["h"], pc.DEFAULT_TEXTS["fr"]["h"])
		self.assertEqual(pc.page_context(config, "xx")["text"]["h"], pc.DEFAULT_TEXTS["de"]["h"])


class UntranslatedLanguagesTest(TestCase):
	def test_added_language_is_listed_until_marketing_translates_its_texts(self):
		with patch.object(pc, "languages", return_value=("de", "en", "es")):
			config = pc.clean_config({})
			self.assertEqual(
				set(pc.untranslated_pages(config)["es"]), {"manage", "subscribe", "confirm", "email"}
			)
			config["texts"]["es"]["h"] = "Actualice sus suscripciones"
			config["subscribe"]["texts"]["es"]["h"] = "Suscribirse"
			config["confirm"]["texts"]["es"]["button"] = "Confirmar"
			config["email"]["texts"]["es"]["subject"] = "Confirme su suscripcion"
			self.assertEqual(pc.untranslated_pages(config), {})

	def test_built_in_languages_are_never_listed(self):
		with patch.object(pc, "languages", return_value=("de", "en", "fr", "it")):
			self.assertEqual(pc.untranslated_pages(pc.clean_config({})), {})


class DoubleOptInCopyTest(TestCase):
	def test_message_in_each_language_and_escaped(self):
		with patch.object(prefs, "topic_label", return_value="<b>News</b>"):
			for lang, phrase in (("de", "bestätigen"), ("fr", "confirmer"), ("it", "Conferma"), ("en", "confirm")):
				subject, body = prefs.doi_message("News", "https://x.example/c?a=1&b=2", lang)
				self.assertIn(phrase.lower(), (subject + body).lower())
				self.assertIn("&lt;b&gt;News&lt;/b&gt;", body)
				self.assertIn("a=1&amp;b=2", body)
			self.assertEqual(prefs.doi_message("News", "u", "xx")[0], prefs.DOI_COPY["de"]["subject"])


class SubscribeAndConfirmPagesTest(TestCase):
	def test_each_page_has_complete_defaults(self):
		config = pc.clean_config({})
		for page in ("subscribe", "confirm"):
			spec = pc.PAGES[page]
			self.assertEqual(config[page]["order"], list(spec["sections"]))
			for lang in pc.LANGUAGES:
				for key in spec["page_texts"] + spec["message_texts"]:
					self.assertTrue(config[page]["texts"][lang][key], (page, lang, key))

	def test_required_sections_cannot_be_hidden(self):
		config = pc.clean_config({"subscribe": {"hidden": ["email", "buttons", "names", "legal"]}, "confirm": {"hidden": ["button", "foot"]}})
		self.assertEqual(config["subscribe"]["hidden"], ["names", "legal"])
		self.assertEqual(config["confirm"]["hidden"], ["foot"])

	def test_pages_are_independent_but_share_the_theme(self):
		config = pc.clean_config({"theme": {"primary": "#112233"}, "subscribe": {"texts": {"fr": {"h": "Inscription"}},
			"custom": ["c1"], "order": ["c1", "intro"], "styles": {"register": {"size": 18}}}})
		self.assertEqual(config["subscribe"]["texts"]["fr"]["h"], "Inscription")
		self.assertEqual(config["texts"]["fr"]["h"], pc.DEFAULT_TEXTS["fr"]["h"])
		self.assertEqual(config["confirm"]["custom"], [])
		ctx = pc.page_context(config, "fr", "subscribe")
		self.assertEqual(ctx["text"]["h"], "Inscription")
		self.assertEqual(ctx["sections"][:2], ["c1", "intro"])
		self.assertIn("font-size:18px", ctx["pc_css"]["register"])
		self.assertEqual(ctx["pc_theme"]["primary"], "#112233")
		self.assertEqual(pc.page_context(config, "de", "confirm")["text"]["button"], pc.CONFIRM_TEXTS["de"]["button"])

	def test_preview_requires_an_editor(self):
		with patch.object(frappe, "session", frappe._dict(user="Guest")):
			with self.assertRaises(frappe.PermissionError):
				pc.require_preview()


class NeutralSubscribedMessageTest(TestCase):
	"""The sign-up answer is the same for everyone, so it never claims an active subscription."""

	def _design(self, **messages):
		return json.dumps({"theme": {"width": 640}, "subscribe": {"texts": {
			lang: {"h": "Title", "subscribed": text} for lang, text in messages.items()}}})

	def test_every_language_mentions_a_possible_confirmation(self):
		from finbyzreach.patches.v1_0.neutral_subscribed_message import OLD_TEXTS
		for lang, word in {"de": "Bestätigung", "fr": "confirmation", "it": "conferma", "en": "confirmation"}.items():
			text = pc.SUBSCRIBE_TEXTS[lang]["subscribed"]
			self.assertIn(word, text)
			self.assertNotEqual(text, OLD_TEXTS[lang])

	def test_patch_replaces_only_the_old_standard_text(self):
		from finbyzreach.patches.v1_0.neutral_subscribed_message import OLD_TEXTS, updated_design
		result = json.loads(updated_design(self._design(de=OLD_TEXTS["de"], fr="Merci beaucoup !", es=OLD_TEXTS["en"])))
		texts = result["subscribe"]["texts"]
		self.assertEqual(texts["de"], {"h": "Title", "subscribed": pc.SUBSCRIBE_TEXTS["de"]["subscribed"]})
		self.assertEqual(texts["fr"]["subscribed"], "Merci beaucoup !")
		self.assertEqual(texts["es"]["subscribed"], pc.SUBSCRIBE_TEXTS["en"]["subscribed"])
		self.assertEqual(result["theme"], {"width": 640})
		self.assertIsNone(updated_design(json.dumps(result)))

	def test_patch_leaves_a_missing_or_broken_design(self):
		from finbyzreach.patches.v1_0.neutral_subscribed_message import updated_design
		for stored in (None, "", "{broken", "[]", "{}", '{"subscribe": {"texts": null}}'):
			self.assertIsNone(updated_design(stored))


class ReadableButtonColourTest(TestCase):
	"""The chosen Button colour is kept; only the text colour adapts for contrast (client feedback 25.11)."""

	def test_white_button_keeps_its_colour_and_gets_dark_text(self):
		self.assertEqual(pc.readable_text_colour("#ffffff"), pc.INK)

	def test_dark_button_gets_white_text(self):
		self.assertEqual(pc.readable_text_colour("#0f2f4f"), "#ffffff")

	def test_white_button_gets_an_outline_but_a_coloured_one_does_not(self):
		self.assertNotEqual(pc.button_border("#ffffff"), "0")
		self.assertEqual(pc.button_border("#d98d0c"), "0")

	def test_megasol_amber_button_keeps_readable_text(self):
		self.assertIn(pc.readable_text_colour("#d98d0c"), ("#ffffff", pc.INK))
