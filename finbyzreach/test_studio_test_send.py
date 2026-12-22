"""EM-28: test emails to several addresses; the send guard still applies."""
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from finbyzreach.finbyzreach.page.email_campaign_studio import email_campaign_studio as studio


class StudioTestSendTest(TestCase):
	def test_recipient_list_merges_json_text_and_dedupes(self):
		emails = studio._test_recipient_list('["Lena@Example.com", "team@example.com"]', "lena@example.com, other@example.com\nthird@example.com")
		self.assertEqual(emails, ["lena@example.com", "team@example.com", "other@example.com", "third@example.com"])

	def test_recipient_list_limits_and_validates(self):
		with self.assertRaises(frappe.ValidationError):
			studio._test_recipient_list([], "")
		with self.assertRaises(frappe.ValidationError):
			studio._test_recipient_list([f"user{i}@example.com" for i in range(11)])
		with self.assertRaises(frappe.ValidationError):
			studio._test_recipient_list(["not-an-address"])

	def test_blocked_addresses_are_skipped_and_others_still_receive_the_test(self):
		reasons = {"bounced@example.com": "Hard bounce"}
		sent = {}
		def fake_sendmail(**kwargs):
			sent.update(kwargs)
			return frappe._dict(name="EQ-1")
		account = frappe._dict(email_id="marketing@example.com", enable_outgoing=1, check_permission=lambda *_: None)
		lead = frappe._dict(doctype="Lead", name="LEAD-1")
		with patch.object(studio, "_check_permission"), \
				patch.object(studio.email_marketing, "test_recipient_exclusion", side_effect=lambda email, *_: reasons.get(email)), \
				patch.object(studio, "_check_test_email_rate_limit"), \
				patch.object(frappe, "get_doc", return_value=account), \
				patch.object(studio, "_sample_document", return_value=(lead, {})), \
				patch.object(studio, "get_campaign_snapshot", return_value=frappe._dict(mode="Visual", subject="S", html="<p>x</p>", reference_doctype=None)), \
				patch.object(studio, "render_campaign_snapshot", return_value=frappe._dict(subject="S", html="<p>x</p>")), \
				patch.object(studio.email_marketing, "decorate_campaign_links", side_effect=lambda html, *a, **k: html), \
				patch.object(studio, "get_url", return_value="https://example.com/view"), \
				patch.object(frappe, "sendmail", side_effect=fake_sendmail):
			result = studio.send_test(
				payload={"email_account": "Marketing", "email_template": "T", "campaign_title": "Test", "audience_doctype": "Lead"},
				recipients='["ok@example.com", "bounced@example.com"]', sample_lead="LEAD-1",
			)
		self.assertEqual(sent["recipients"], ["ok@example.com"])
		self.assertEqual(result["recipients"], ["ok@example.com"])
		self.assertEqual(result["blocked"], [{"email": "bounced@example.com", "reason": "Hard bounce"}])


	def test_marketing_test_gives_each_tester_the_links_of_their_own_address(self):
		"""EM-11: the template's unsubscribe link works in the test and only touches the tester."""
		sends, contexts = [], []
		def fake_sendmail(**kwargs):
			sends.append(kwargs)
			return frappe._dict(name=f"EQ-{len(sends)}")
		def fake_render(subject, html, lead, extra_context=None):
			contexts.append(extra_context or {})
			return frappe._dict(subject=subject, html=f'<a href="{extra_context.get("unsubscribe_url")}">Abmelden</a>')
		def fake_urls(email, topic, language=None):
			return {"unsubscribe_url": f"https://example.com/u/{email}/{topic}/{language}",
				"email_preference_center_url": f"https://example.com/p/{email}"}
		account = frappe._dict(email_id="marketing@example.com", enable_outgoing=1, check_permission=lambda *_: None)
		lead = frappe._dict(doctype="Lead", name="LEAD-1")
		with patch.object(studio, "_check_permission"), \
				patch.object(studio.email_marketing, "test_recipient_exclusion", return_value=None), \
				patch.object(studio, "_check_test_email_rate_limit"), \
				patch.object(frappe, "get_doc", return_value=account), \
				patch.object(studio, "_sample_document", return_value=(lead, {})), \
				patch.object(studio, "get_campaign_snapshot", return_value=frappe._dict(mode="Visual", subject="S", html="x", reference_doctype=None)), \
				patch.object(studio, "render_campaign_snapshot", side_effect=fake_render), \
				patch.object(studio.email_marketing, "decorate_campaign_links", side_effect=lambda html, *a, **k: html), \
				patch.object(studio, "_test_email_language", return_value="de"), \
				patch("finbyzreach.subscription_preferences.address_urls", side_effect=fake_urls), \
				patch.object(studio, "get_url", return_value="https://example.com/view"), \
				patch.object(frappe, "sendmail", side_effect=fake_sendmail):
			result = studio.send_test(
				payload={"email_account": "Marketing", "email_template": "T", "campaign_title": "Test",
					"audience_doctype": "Lead", "subscription_topic": "Monthly Newsletter"},
				recipients='["a@example.com", "b@example.com"]', sample_lead="LEAD-1",
			)
		self.assertEqual([send["recipients"] for send in sends], [["a@example.com"], ["b@example.com"]])
		self.assertIn("https://example.com/u/a@example.com/Monthly Newsletter/de", sends[0]["content"])
		self.assertIn("https://example.com/u/b@example.com/Monthly Newsletter/de", sends[1]["content"])
		self.assertEqual(contexts[1]["email_preference_center_url"], "https://example.com/p/b@example.com")
		self.assertEqual(result["email_queues"], ["EQ-1", "EQ-2"])
		self.assertEqual(result["email_queue"], "EQ-1")


class StudioTimezoneTest(TestCase):
	def test_studio_times_use_the_system_timezone_unless_site_config_overrides(self):
		with patch.object(frappe, "conf", frappe._dict()), \
			patch("finbyzreach.marketing_time.get_system_timezone", return_value="Asia/Kolkata"):
			self.assertEqual(studio._studio_timezone().key, "Asia/Kolkata")
		with patch.object(frappe, "conf", frappe._dict(marketing_timezone="Europe/Berlin")):
			self.assertEqual(studio._studio_timezone().key, "Europe/Berlin")
