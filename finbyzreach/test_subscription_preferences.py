import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe

from finbyzreach import subscription_preferences as preferences
from finbyzreach import email_marketing
from finbyzreach import legacy_subscription_reconfirmation as legacy


class TestSubscriptionPreferences(unittest.TestCase):
	def test_public_topic_only_response_is_independent_of_address_state(self):
		from finbyzreach import consent

		request = preferences._request_public_address.__wrapped__
		with (
			patch.object(consent, "suppressed_addresses", side_effect=[{"person@example.com"}, set(), set()]),
			patch.object(preferences, "_topic", return_value=SimpleNamespace(category="Topic", double_opt_in=0)),
			patch.object(preferences, "request_subscription", side_effect=["Subscribed", "Pending"]),
		):
			replies = [request("person@example.com", ["Topic"], None, None, None) for _ in range(3)]
		# The answer follows the chosen types only: a topic needs no confirmation, whoever the address is.
		self.assertEqual(replies, ["Subscribed", "Subscribed", "Subscribed"])

	def test_public_response_for_a_mailing_type_follows_its_double_opt_in_setting(self):
		from finbyzreach import consent

		request = preferences._request_public_address.__wrapped__
		for double_opt_in, expected in ((1, "Pending"), (0, "Subscribed")):
			with (
				patch.object(consent, "suppressed_addresses", return_value={"person@example.com"}),
				patch.object(preferences, "_topic", return_value=SimpleNamespace(category="Mailing Type", double_opt_in=double_opt_in)),
				patch.object(preferences, "request_subscription") as subscribe,
			):
				# A suppressed address gets the same answer as any other, and nothing is stored or sent.
				self.assertEqual(request("person@example.com", ["Press"], None, None, None), expected)
			subscribe.assert_not_called()

	def _call_rate_limited_public_address(self, email, ip):
		"""Exercises the real @rate_limit-decorated function (not __wrapped__), so the
		REACH-L3 regression tests prove the actual composite (ip, email) key, not just the
		business logic behind it."""
		from finbyzreach import consent

		frappe.form_dict.email = email
		frappe.local.request_ip = ip
		with (
			patch.object(consent, "suppressed_addresses", return_value=set()),
			patch.object(preferences, "_topic", return_value=SimpleNamespace(category="Mailing Type", double_opt_in=1)),
			patch.object(preferences, "request_subscription", return_value="Pending"),
			patch.object(frappe, "request", MagicMock(method="POST")),
		):
			return preferences._request_public_address(email, ["News"], None, None, None)

	def test_different_ips_do_not_lock_each_other_out_for_the_same_email(self):
		email = f"reachl3-{frappe.generate_hash(length=8)}@example.com"
		# Two different IPs requesting sign-up for the SAME email: neither blocks the other.
		self.assertEqual(self._call_rate_limited_public_address(email, "10.0.0.1"), "Pending")
		self.assertEqual(self._call_rate_limited_public_address(email, "10.0.0.2"), "Pending")

	def test_same_ip_same_email_twice_is_still_rate_limited(self):
		email = f"reachl3-{frappe.generate_hash(length=8)}@example.com"
		self.assertEqual(self._call_rate_limited_public_address(email, "10.0.1.1"), "Pending")
		# The same IP retrying for the same email within the window is still throttled.
		self.assertRaises(
			frappe.RateLimitExceededError,
			self._call_rate_limited_public_address, email, "10.0.1.1",
		)

	def test_same_ip_different_emails_are_not_rate_limited_against_each_other(self):
		ip = "10.0.2.1"
		email_a = f"reachl3-{frappe.generate_hash(length=8)}@example.com"
		email_b = f"reachl3-{frappe.generate_hash(length=8)}@example.com"
		self.assertEqual(self._call_rate_limited_public_address(email_a, ip), "Pending")
		self.assertEqual(self._call_rate_limited_public_address(email_b, ip), "Pending")

	def test_renewed_confirmation_is_not_expired(self):
		now = datetime(2026, 11, 30, 12)
		doc = SimpleNamespace(
			status="Pending",
			confirmation_expires_on=now + timedelta(days=2),
			confirmation_hash="new-hash",
			is_new=lambda: False,
		)
		with (
			patch.object(preferences, "now_datetime", return_value=now),
			patch.object(preferences, "_topic"),
			patch.object(frappe, "db", new=SimpleNamespace(exists=lambda *args: True)),
			patch.object(frappe, "get_doc", return_value=doc) as get_doc,
		):
			self.assertIsNone(preferences._save("person@example.com", "News", "Expired", "Scheduler"))
			self.assertTrue(get_doc.call_args.kwargs["for_update"])
		self.assertEqual(doc.confirmation_hash, "new-hash")
		self.assertEqual(doc.status, "Pending")

	def _resend(self, option, consent_source="Preference center"):
		doc = SimpleNamespace(status="Expired", email="person@example.com", subscription_topic="News",
			consent_source=consent_source, get=lambda _key: None, check_permission=lambda _ptype: None)
		with (
			patch.object(frappe, "get_doc", return_value=doc),
			patch.object(frappe, "get_roles", return_value=["Marketing Manager"]),
			patch.object(preferences, "_topic", return_value=frappe._dict(option)),
			patch.object(preferences, "default_language", return_value="de"),
			patch.object(preferences, "clean_language", return_value=None),
			patch.object(preferences, "request_subscription", return_value="Pending") as request,
		):
			return preferences.resend_confirmation("PREF-1"), request

	def test_resend_never_subscribes_without_confirmation(self):
		# A topic, or a mailing type whose double opt-in was turned off, would be saved as
		# Subscribed by request_subscription: a resend refuses instead.
		for option in ({"category": "Topic", "double_opt_in": 1}, {"category": "Mailing Type", "double_opt_in": 0}):
			with self.assertRaises(frappe.ValidationError):
				self._resend(option)

	def test_resend_sends_a_new_confirmation_for_double_opt_in(self):
		result, request = self._resend({"category": "Mailing Type", "double_opt_in": 1})
		self.assertEqual(result, "Pending")
		self.assertTrue(request.call_args.kwargs["force"])
		result, request = self._resend({"category": "Mailing Type", "double_opt_in": 1}, "Public registration")
		self.assertEqual(request.call_args.args[2], "Public registration")
		# Without double opt-in there is nothing to confirm, also for a public sign-up.
		with self.assertRaises(frappe.ValidationError):
			self._resend({"category": "Mailing Type", "double_opt_in": 0}, "Public registration")

	def test_compliance_footer_stays_inside_visual_email(self):
		html = email_marketing._insert_email_footer("<html><body>Hello</body></html>", "<a>Preferences</a>")
		self.assertIn("Hello<a>Preferences</a></body>", html)
		self.assertEqual(html.count("Preferences"), 1)

	def test_preference_center_link_keeps_its_signature(self):
		url = "https://example.com/manage_subscriptions?campaign_recipient=one&_signature=signed"
		campaign = SimpleNamespace(
			custom_enable_click_tracking=1,
			custom_utm_source="campaign",
			custom_utm_medium="email",
			custom_utm_campaign="test",
		)
		html = email_marketing.decorate_campaign_links(f'<a href="{url}">Preferences</a>', campaign, "one")
		self.assertIn(url.replace("&", "&amp;"), html)
		self.assertNotIn("utm_source", html)

	@patch.object(preferences, "request_subscription", return_value="Pending")
	@patch.object(preferences, "unsubscribe")
	@patch.object(preferences, "statuses")
	@patch.object(preferences.frappe, "get_all")
	def test_saving_visible_options_preserves_hidden_opt_outs(self, get_all, statuses, unsubscribe, request):
		get_all.return_value = ["Marketing E-Mails", "News"]
		statuses.return_value = {
			"Marketing E-Mails": "Subscribed",
			"Old disabled topic": "Unsubscribed",
		}
		result = preferences.save_selection(
			"person@example.com", ["News"], ["Marketing E-Mails", "News"]
		)
		unsubscribe.assert_called_once_with("person@example.com", "Marketing E-Mails", "Preference center")
		request.assert_called_once_with("person@example.com", "News", "Preference center")
		self.assertEqual(result, {"Marketing E-Mails": "Unsubscribed", "News": "Pending"})

	@patch.object(preferences, "_sign_message", return_value="signed")
	@patch.object(preferences.frappe, "get_doc")
	@patch.object(preferences.frappe, "db", new=SimpleNamespace(exists=lambda *args: True))
	def test_signed_link_uses_actual_recipient_email(self, get_doc, sign):
		get_doc.return_value = SimpleNamespace(custom_normalized_email="Person@Example.com", custom_recipient_email=None)
		recipient, email = preferences.signed_recipient(
			"recipient-1", "campaign_recipient=recipient-1&email=person%40example.com&_signature=signed"
		)
		self.assertEqual(email, "person@example.com")
		self.assertIs(recipient, get_doc.return_value)

	@patch.object(preferences.frappe, "throw", side_effect=PermissionError("bad signature"))
	@patch.object(preferences, "_sign_message", return_value="signed")
	def test_tampered_preference_link_is_rejected(self, sign, throw):
		with self.assertRaises(PermissionError):
			preferences.signed_recipient("recipient-1", "campaign_recipient=recipient-1&_signature=changed")

	@patch.object(preferences.frappe, "throw", side_effect=PermissionError("bad signature"))
	@patch.object(preferences, "_sign_message", return_value="signed")
	def test_non_ascii_signature_is_rejected_cleanly(self, sign, throw):
		"""REACH-L2: a non-ASCII `_signature` must raise the normal PermissionError, not an
		unhandled TypeError from hmac.compare_digest."""
		with self.assertRaises(PermissionError):
			preferences.signed_recipient("recipient-1", "campaign_recipient=recipient-1&_signature=ü")
		with self.assertRaises(PermissionError):
			preferences.signed_address("consent_email=a%40example.com&email_type=News&_signature=ü")

	def test_a_concurrent_insert_is_retried_against_the_row_that_won_the_race(self):
		"""REACH-L7: two requests racing to create the same (email, topic) preference must
		not surface a DuplicateEntryError; the loser retries against the winner's row."""
		now = datetime(2026, 12, 8, 9, 0, 0)
		existing = SimpleNamespace(
			status="Pending", email="person@example.com", subscription_topic="News",
			is_new=lambda: False, meta=SimpleNamespace(has_field=lambda _f: False),
			confirmation_expires_on=None, save=lambda **kwargs: None,
		)
		new_doc = SimpleNamespace(
			is_new=lambda: True, meta=SimpleNamespace(has_field=lambda _f: False),
		)

		def fake_save(**kwargs):
			raise frappe.DuplicateEntryError("already exists")

		new_doc.save = fake_save

		def fake_get_doc(*args, **kwargs):
			if args and args[0] == preferences.PREFERENCE_DOCTYPE:
				return existing
			return SimpleNamespace(insert=lambda **kw: None)

		db = SimpleNamespace(
			exists=MagicMock(side_effect=[False, True]),
			savepoint=MagicMock(),
			rollback=MagicMock(),
			get_value=lambda *a, **k: None,
		)
		with (
			patch.object(preferences, "now_datetime", return_value=now),
			patch.object(preferences, "_topic", return_value=frappe._dict({"modified": now, "description": ""})),
			patch.object(frappe, "db", new=db),
			patch.object(frappe, "new_doc", return_value=new_doc),
			patch.object(frappe, "get_doc", side_effect=fake_get_doc),
		):
			result = preferences._save("person@example.com", "News", "Subscribed", "Preference center")
		self.assertIs(result, existing)
		db.savepoint.assert_called_once()
		db.rollback.assert_called_once_with(save_point="reach_subscription_preference_insert")
		self.assertEqual(db.exists.call_count, 2)

	def test_update_address_preferences_does_not_shadow_translation_function(self):
		"""REACH-L1: `_` must stay bound to frappe's translation function inside
		update_address_preferences, not get shadowed by the unpacked email_type."""
		with (
			patch.object(preferences, "signed_address", return_value=("person@example.com", "News", {})),
			patch.object(preferences, "save_selection") as save_selection,
			patch.object(preferences, "clean_language", return_value="en"),
		):
			with self.assertRaises(frappe.ValidationError):
				preferences.update_address_preferences.__wrapped__(
					selected_topics='"not-a-list"', visible_topics=[], signed_query_string="whatever"
				)
			save_selection.assert_not_called()

	@patch.object(preferences, "statuses", return_value={"News": "Pending"})
	def test_pending_doi_is_not_a_sendable_subscription(self, statuses):
		self.assertFalse(preferences.is_subscribed("person@example.com", "News"))

	@patch.object(preferences, "request_subscription")
	@patch.object(preferences, "unsubscribe")
	@patch.object(preferences, "statuses", return_value={"News": "Pending"})
	@patch.object(preferences.frappe, "get_all", return_value=["News"])
	def test_deselecting_pending_subscription_revokes_token(self, get_all, statuses, unsubscribe, request):
		result = preferences.save_selection("person@example.com", [], ["News"])
		unsubscribe.assert_called_once_with("person@example.com", "News", "Preference center")
		request.assert_not_called()
		self.assertEqual(result, {"News": "Unsubscribed"})

	@patch.object(preferences, "now_datetime", return_value=datetime(2026, 10, 13, 12, 0))
	@patch.object(preferences, "_topic")
	@patch.object(preferences, "statuses", return_value={"News": "Pending"})
	@patch.object(preferences.frappe, "get_all", return_value=["News"])
	@patch.object(preferences.frappe, "db", new=SimpleNamespace(exists=lambda *args: True))
	def test_deselection_invalidates_original_confirmation_token(self, get_all, statuses, topic, now):
		import hashlib

		token = "old-confirmation-token"
		preference = SimpleNamespace(
			status="Pending", confirmation_hash=hashlib.sha256(token.encode()).hexdigest(),
			confirmation_expires_on=now.return_value + timedelta(days=1),
			email="person@example.com", subscription_topic="News", consent_source="Preference center",
			is_new=lambda: False, save=MagicMock(),
		)
		event = MagicMock()
		with (
			patch.object(preferences, "preference_name", return_value="pref-1"),
			patch.object(preferences.frappe, "get_doc", side_effect=lambda *args, **kwargs: preference if args[0] == preferences.PREFERENCE_DOCTYPE else event),
			patch.object(preferences.frappe, "throw", side_effect=PermissionError("revoked")),
		):
			preferences.save_selection("person@example.com", [], ["News"])
			self.assertEqual(preference.status, "Unsubscribed")
			self.assertIsNone(preference.confirmation_hash)
			self.assertIsNone(preference.confirmation_expires_on)
			with self.assertRaises(PermissionError):
				preferences.confirm("pref-1", token)
		preference.save.assert_called_once_with(ignore_permissions=True)

	@patch.object(preferences, "_ensure_public_subscriber_lead")
	@patch.object(preferences, "_save")
	@patch.object(preferences, "now_datetime", return_value=datetime(2026, 10, 12, 12, 0))
	@patch.object(preferences.frappe, "get_doc")
	@patch.object(preferences.frappe, "db", new=SimpleNamespace(exists=lambda *args: True))
	def test_public_confirmation_creates_a_lead_after_consent(self, get_doc, now, save, ensure_lead):
		import hashlib
		token = "valid-token"
		get_doc.return_value = SimpleNamespace(
			status="Pending", confirmation_hash=hashlib.sha256(token.encode()).hexdigest(),
			confirmation_expires_on=now.return_value + timedelta(days=1),
			email="person@example.com", subscription_topic="News", consent_source="Public registration",
		)
		self.assertEqual(preferences.confirm("preference", token), "person@example.com")
		save.assert_called_once_with("person@example.com", "News", "Subscribed", "Double opt-in confirmation")
		ensure_lead.assert_called_once_with("person@example.com", name_key="preference:" + hashlib.sha256(token.encode()).hexdigest())

	@patch.object(preferences.frappe, "sendmail", return_value=None)
	@patch.object(preferences, "_ensure_public_subscriber_lead")
	@patch.object(preferences, "_save", return_value=SimpleNamespace(name="pref-1"))
	@patch.object(preferences, "is_subscribed", return_value=False)
	@patch.object(preferences, "_topic", return_value=SimpleNamespace(category="Topic", double_opt_in=0))
	def test_public_topic_sign_up_needs_no_double_opt_in(self, topic, subscribed, save, ensure_lead, sendmail):
		"""Topics are interests only and never block an email, so even /subscribe needs no confirmation (25.11)."""
		with patch.object(preferences.frappe, "db", new=MagicMock(get_value=MagicMock(return_value=None))), \
				patch("finbyzreach.consent.suppressed_addresses", return_value=[]), \
				patch("finbyzreach.consent.policy_ready", return_value=False), \
				patch.object(preferences, "now_datetime", return_value=datetime(2026, 11, 18, 12, 0)), \
				patch.object(preferences, "get_url", side_effect=lambda path: "https://example.com" + path):
			result = preferences.request_subscription("person@example.com", "News", "Public registration")
		self.assertEqual(result, "Subscribed")
		self.assertEqual(save.call_args.args[2], "Subscribed")
		ensure_lead.assert_not_called()
		sendmail.assert_not_called()

	@patch.object(preferences, "_ensure_public_subscriber_lead")
	@patch.object(preferences, "_save")
	@patch.object(preferences, "is_subscribed", return_value=False)
	@patch.object(preferences, "_topic", return_value=SimpleNamespace(category="Topic", double_opt_in=0))
	def test_preference_center_topic_still_subscribes_at_once(self, topic, subscribed, save, ensure_lead):
		self.assertEqual(preferences.request_subscription("person@example.com", "News", "Preference center"), "Subscribed")
		self.assertEqual(save.call_args.args[2], "Subscribed")
		ensure_lead.assert_not_called()

	def _request(self, existing, source, **kwargs):
		with (
			patch.object(preferences, "_topic", return_value=SimpleNamespace(category="Mailing Type", double_opt_in=1, modified=None, description="")),
			patch.object(preferences, "is_subscribed", return_value=False),
			patch.object(preferences, "_save", return_value=SimpleNamespace(name="pref-1")) as save,
			patch.object(preferences, "_save_reopen_request", return_value=SimpleNamespace(name="pref-1")) as reopen,
			patch.object(preferences, "_queue_confirmation") as queue,
			patch.object(preferences, "doi_message", return_value=("Subject", "Body")),
			patch.object(preferences, "now_datetime", return_value=datetime(2026, 12, 8, 12, 0)),
			patch.object(preferences, "get_url", side_effect=lambda path: "https://example.com" + path),
			patch.object(preferences.frappe, "db", new=MagicMock(get_value=MagicMock(return_value=existing))),
			patch("finbyzreach.consent.suppressed_addresses", return_value=[]),
			patch("finbyzreach.consent.policy_ready", return_value=False),
		):
			result = preferences.request_subscription("person@example.com", "News", source, **kwargs)
		return result, save, reopen, queue

	def test_public_request_never_overwrites_an_unsubscribe(self):
		existing = SimpleNamespace(status="Unsubscribed", requested_on=None, confirmation_hash=None)
		for source, extra in (("Public registration", {}), ("Forms Pro", {"unverified": True})):
			result, save, reopen, queue = self._request(existing, source, **extra)
			self.assertEqual(result, "Pending")
			save.assert_not_called()
			reopen.assert_called_once()
			queue.assert_called_once()

	def _request_without_double_opt_in(self, existing, source, **kwargs):
		with (
			patch.object(preferences, "_topic", return_value=SimpleNamespace(category="Mailing Type", double_opt_in=0, modified=None, description="")),
			patch.object(preferences, "is_subscribed", return_value=False),
			patch.object(preferences, "_save", return_value=SimpleNamespace(name="pref-1")) as save,
			patch.object(preferences, "_save_reopen_request", return_value=SimpleNamespace(name="pref-1")) as reopen,
			patch.object(preferences, "_queue_confirmation") as queue,
			patch.object(preferences, "_ensure_public_subscriber_lead") as lead,
			patch.object(preferences, "remember_name") as remember,
			patch.object(preferences, "doi_message", return_value=("Subject", "Body")),
			patch.object(preferences, "now_datetime", return_value=datetime(2026, 12, 16, 12, 0)),
			patch.object(preferences, "get_url", side_effect=lambda path: "https://example.com" + path),
			patch.object(preferences.frappe, "db", new=MagicMock(get_value=MagicMock(return_value=existing))),
			patch("finbyzreach.consent.suppressed_addresses", return_value=[]),
			patch("finbyzreach.consent.policy_ready", return_value=False),
		):
			result = preferences.request_subscription("person@example.com", "Press", source, **kwargs)
		return result, save, reopen, queue, lead

	def test_mailing_type_without_double_opt_in_subscribes_at_once(self):
		"""Kaya, 15.12: DOI off means Subscribed at once and no confirmation email, also on /subscribe (30.12)."""
		for source, extra in (("Public registration", {"subscriber_names": {"first_name": "Ann"}}), ("Forms Pro", {"unverified": True}), ("Desk: Lead L-1", {}), ("Import OPTIN-1", {})):
			result, save, reopen, queue, lead = self._request_without_double_opt_in(None, source, **extra)
			self.assertEqual(result, "Subscribed")
			self.assertEqual(save.call_args.args[2], "Subscribed")
			reopen.assert_not_called()
			queue.assert_not_called()
			# Only the public page creates the Lead, as confirm() would have done after the link.
			self.assertEqual(lead.call_count, 1 if source == "Public registration" else 0)

	def test_double_opt_in_off_still_never_undoes_an_opt_out(self):
		existing = SimpleNamespace(status="Unsubscribed", requested_on=None, confirmation_hash=None)
		result, save, reopen, queue, lead = self._request_without_double_opt_in(existing, "Public registration")
		self.assertEqual(result, "Pending")
		save.assert_not_called()
		reopen.assert_called_once()
		queue.assert_called_once()

	def test_signed_preference_center_can_still_resubscribe(self):
		existing = SimpleNamespace(status="Unsubscribed", requested_on=None, confirmation_hash=None)
		result, save, reopen, queue = self._request(existing, "Preference center")
		reopen.assert_not_called()
		self.assertEqual(save.call_args.args[2], "Pending")

	def test_confirmation_link_reopens_an_unsubscribed_row(self):
		import hashlib
		token = "valid-token"
		now = datetime(2026, 12, 8, 12, 0)
		doc = SimpleNamespace(
			status="Unsubscribed", confirmation_hash=hashlib.sha256(token.encode()).hexdigest(),
			confirmation_expires_on=now + timedelta(days=1), confirmed_on=None,
			email="person@example.com", subscription_topic="News", consent_source="Forms Pro",
		)
		with (
			patch.object(preferences, "now_datetime", return_value=now),
			patch.object(preferences, "_save") as save,
			patch.object(preferences.frappe, "get_doc", return_value=doc),
			patch.object(preferences.frappe, "db", new=SimpleNamespace(exists=lambda *args: True)),
		):
			self.assertEqual(preferences.confirm("preference", token), "person@example.com")
			save.assert_called_once_with("person@example.com", "News", "Subscribed", "Double opt-in confirmation")
			doc.confirmation_expires_on = now - timedelta(minutes=1)
			with self.assertRaises(frappe.PermissionError):
				preferences.confirm("preference", token)

	def test_confirm_page_does_not_confirm_on_load(self):
		from pathlib import Path
		html = (Path(preferences.__file__).parent / "www" / "confirm_subscription.html").read_text()
		self.assertNotIn("addEventListener('load'", html)
		self.assertIn("button.addEventListener('click', confirmNow)", html)

	@patch.object(preferences, "_newsletter_signup_source", return_value="Newsletter Sign-up")
	@patch.object(preferences.frappe, "get_doc")
	@patch.object(preferences.frappe, "db", new=MagicMock())
	def test_public_subscriber_lead_is_created_only_when_missing(self, get_doc, source):
		db = preferences.frappe.db
		db.exists.return_value = None
		lead = MagicMock()
		get_doc.return_value = lead
		preferences._ensure_public_subscriber_lead("person@example.com")
		# The UTM source keeps newsletter subscribers out of AI sales outreach.
		get_doc.assert_called_once_with({"doctype": "Lead", "email_id": "person@example.com", "status": "Lead", "utm_source": "Newsletter Sign-up"})
		lead.insert.assert_called_once_with(ignore_permissions=True)
		db.exists.return_value = "CRM-LEAD-1"
		preferences._ensure_public_subscriber_lead("person@example.com")
		self.assertEqual(get_doc.call_count, 1)

	def test_disabled_content_topic_does_not_gate_scheduled_delivery(self):
		recipient = frappe._dict(custom_unsubscribed=0, custom_recipient_email="person@example.com", recipient="LEAD-1", email_campaign_for="Lead")
		campaign = frappe._dict(custom_subscription_topic="Marketing E-Mails", custom_content_topic="News")
		with patch.object(email_marketing, "email_policy", return_value=frappe._dict(available=True, consent_required=1)), \
			patch.object(email_marketing, "consent_exclusion", return_value=None), \
			patch.object(frappe.db, "get_value", return_value=frappe._dict(disabled=0, unsubscribed=0, status="Lead")) as get_value, \
			patch.object(frappe.db, "exists", return_value=False), \
			patch.object(email_marketing, "_linked_unsubscribed_leads", return_value=set()), \
			patch.object(email_marketing, "_globally_unsubscribed_emails", return_value=set()), \
			patch.object(email_marketing, "_reference_unsubscribed_pairs", return_value=set()):
			self.assertIsNone(email_marketing._current_recipient_exclusion(recipient, campaign))
			self.assertFalse(any(call.args[0] == "Subscription Topic" for call in get_value.call_args_list))

	@patch.object(email_marketing, "_mark_campaign_recipient_unsubscribed")
	@patch.object(preferences, "signed_recipient", return_value=(SimpleNamespace(campaign_name="Campaign-1"), "person@example.com"))
	@patch.object(preferences, "unsubscribe")
	@patch.object(email_marketing.frappe, "respond_as_web_page")
	@patch.object(email_marketing.frappe, "db", new=MagicMock())
	@patch.object(email_marketing.frappe, "request", new=SimpleNamespace(method="POST", query_string=b"campaign_recipient=EC-1&_signature=valid"), create=True)
	@patch.object(email_marketing.frappe, "form_dict", new=SimpleNamespace(campaign_recipient="EC-1", get=lambda key: "EC-1"))
	def test_post_unsubscribe_updates_preference_and_campaign_without_explicit_commit(
		self, respond, unsubscribe, signed_recipient, mark
	):
		db = email_marketing.frappe.db
		db.get_value.return_value = "Marketing E-Mails"
		email_marketing.unsubscribe_marketing()
		unsubscribe.assert_called_once_with("person@example.com", "Marketing E-Mails")
		mark.assert_called_once_with(signed_recipient.return_value[0])
		db.commit.assert_not_called()
		respond.assert_called_once()

	@patch.object(legacy, "request_subscription")
	@patch.object(legacy, "test_recipient_exclusion", return_value=None)
	@patch.object(legacy, "statuses", return_value={})
	@patch.object(legacy.frappe, "get_all")
	@patch.object(legacy.frappe, "db", new=SimpleNamespace(
		get_value=lambda *args, **kwargs: SimpleNamespace(
			email_id="PERSON@example.com", unsubscribed=0, disabled=0, status="Open"
		),
		exists=lambda *args, **kwargs: False,
	))
	def test_legacy_preview_requires_reconfirmation(self, get_all, statuses, exclusion, request):
		get_all.side_effect = [["News"], [SimpleNamespace(parent="LEAD-1", subscription="Old News")]]
		result = legacy.reconfirm_legacy_leads(topic_mapping={"Old News": "News"})
		self.assertEqual(result["eligible"], 1)
		self.assertEqual(result["confirmation_requested"], 0)
		request.assert_not_called()


class TestPublicSignUpDoubleOptIn(unittest.TestCase):
	"""On the site: /subscribe follows the double opt-in setting of each mailing type."""

	def setUp(self):
		self.email = f"_test-public-doi-{frappe.generate_hash(length=8)}@example.com"
		suffix = frappe.generate_hash(length=6)
		self.off, self.on = f"_Test Public DOI Off {suffix}", f"_Test Public DOI On {suffix}"
		self.addCleanup(self._clean_up)
		for name, double_opt_in in ((self.off, 0), (self.on, 1)):
			frappe.get_doc({"doctype": "Subscription Topic", "topic_name": name,
				"category": "Mailing Type", "double_opt_in": double_opt_in}).insert(ignore_permissions=True)

	def _clean_up(self):
		frappe.db.rollback()
		frappe.db.delete("Lead", {"email_id": self.email})
		frappe.db.delete(preferences.PREFERENCE_DOCTYPE, {"email": self.email})
		frappe.db.delete("Email Subscription Event", {"email": self.email})
		frappe.db.delete("Subscription Topic", {"name": ["in", [self.off, self.on]]})
		frappe.db.commit()

	def _sign_up(self, *topics):
		with patch.object(preferences.frappe, "sendmail", return_value=None) as sendmail:
			answer = preferences._request_public_address.__wrapped__(self.email, list(topics), "de", "Ann", "Test")
		return answer, sendmail

	def _status(self, topic):
		return frappe.db.get_value(preferences.PREFERENCE_DOCTYPE, preferences.preference_name(self.email, topic), "status")

	def test_double_opt_in_off_subscribes_at_once_and_creates_the_lead(self):
		answer, sendmail = self._sign_up(self.off)
		self.assertEqual((answer, self._status(self.off)), ("Subscribed", "Subscribed"))
		sendmail.assert_not_called()
		lead = frappe.db.get_value("Lead", {"email_id": self.email}, ["first_name", "last_name"], as_dict=True)
		self.assertEqual((lead.first_name, lead.last_name), ("Ann", "Test"))

	def test_double_opt_in_on_waits_for_the_confirmation_link(self):
		import re

		answer, sendmail = self._sign_up(self.on)
		self.assertEqual((answer, self._status(self.on)), ("Pending", "Pending"))
		sendmail.assert_called_once()
		self.assertFalse(frappe.db.exists("Lead", {"email_id": self.email}))

		token = re.search(r"token=([A-Za-z0-9_-]+)", sendmail.call_args.kwargs["message"]).group(1)
		self.assertEqual(preferences.confirm(preferences.preference_name(self.email, self.on), token), self.email)
		self.assertEqual(self._status(self.on), "Subscribed")
		self.assertTrue(frappe.db.exists("Lead", {"email_id": self.email}))

	def test_both_types_together_confirm_only_the_one_with_double_opt_in(self):
		answer, sendmail = self._sign_up(self.off, self.on)
		self.assertEqual(answer, "Pending")
		self.assertEqual((self._status(self.off), self._status(self.on)), ("Subscribed", "Pending"))
		sendmail.assert_called_once()
		self.assertIn(self.on, sendmail.call_args.kwargs["message"])
		self.assertNotIn(self.off, sendmail.call_args.kwargs["message"])

	def test_switching_the_setting_changes_the_next_sign_up(self):
		frappe.db.set_value("Subscription Topic", self.off, "double_opt_in", 1)
		self.assertEqual(self._sign_up(self.off)[0], "Pending")
		self.assertEqual(self._status(self.off), "Pending")
		frappe.db.set_value("Subscription Topic", self.off, "double_opt_in", 0)
		self.assertEqual(self._sign_up(self.off)[0], "Subscribed")
		self.assertEqual(self._status(self.off), "Subscribed")

	def test_an_opt_out_still_needs_the_link(self):
		self._sign_up(self.off)
		preferences.unsubscribe(self.email, self.off)
		_answer, sendmail = self._sign_up(self.off)
		self.assertEqual(self._status(self.off), "Unsubscribed")
		sendmail.assert_called_once()


if __name__ == "__main__":
	unittest.main()
