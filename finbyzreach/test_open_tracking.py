from unittest import TestCase
from unittest.mock import MagicMock, patch

from finbyzreach import open_tracking as tracking

GMAIL = "Mozilla/5.0 (Windows NT 5.1; rv:11.0) Gecko Firefox/11.0 (via ggpht.com GoogleImageProxy)"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
MAC_MAIL = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)"
CHROME_MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
OUTLOOK = "Microsoft Office/16.0 (Windows NT 10.0; Microsoft Outlook 16.0.1; Pro)"
ANDROID = "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"


class TestClassify(TestCase):
	def test_known_mail_apps_and_devices(self):
		self.assertEqual(tracking.classify(GMAIL), ("Gmail", "Unknown"))
		self.assertEqual(tracking.classify("YahooMailProxy"), ("Yahoo Mail", "Unknown"))
		self.assertEqual(tracking.classify(IPHONE), ("Apple Mail", "Mobile"))
		self.assertEqual(tracking.classify(MAC_MAIL), ("Apple Mail", "Desktop"))
		self.assertEqual(tracking.classify(OUTLOOK), ("Outlook", "Desktop"))
		self.assertEqual(tracking.classify(ANDROID), ("Android mail app", "Mobile"))

	def test_a_desktop_browser_is_not_taken_for_apple_mail(self):
		self.assertEqual(tracking.classify(CHROME_MAC), ("Other", "Desktop"))

	def test_empty_and_odd_values_never_raise(self):
		self.assertEqual(tracking.classify(None), ("Unknown", "Unknown"))
		self.assertEqual(tracking.classify(""), ("Unknown", "Unknown"))
		self.assertEqual(tracking.classify("curl/8.0"), ("Other", "Unknown"))


class TestNoteClient(TestCase):
	def test_the_first_open_records_the_mail_app_and_nothing_raw(self):
		with patch.object(tracking.frappe, "get_all", return_value=["EC-1"]) as get_all, \
			patch.object(tracking.frappe, "db", new_callable=MagicMock) as db:
			self.assertTrue(tracking.note_client("COMM-1", IPHONE))
		self.assertEqual(get_all.call_args.kwargs["filters"], {"custom_communication": "COMM-1", "custom_open_client": ["is", "not set"]})
		db.set_value.assert_called_once_with(
			"Email Campaign", "EC-1", {"custom_open_client": "Apple Mail", "custom_open_device": "Mobile"}, update_modified=False
		)
		db.commit.assert_called_once()

	def test_a_later_open_or_a_mail_outside_a_campaign_changes_nothing(self):
		with patch.object(tracking.frappe, "get_all", return_value=[]), patch.object(tracking.frappe, "db", new_callable=MagicMock) as db:
			self.assertFalse(tracking.note_client("COMM-1", IPHONE))
		db.set_value.assert_not_called()
		for bad in (None, "", 5):
			self.assertFalse(tracking.note_client(bad, IPHONE))


class TestBeforeRequest(TestCase):
	def request(self, path):
		return MagicMock(path=path, headers={"User-Agent": IPHONE})

	def test_only_the_tracking_image_request_is_looked_at(self):
		with patch.object(tracking.frappe.local, "request", self.request("/api/method/frappe.ping"), create=True), \
			patch.object(tracking, "note_client") as note:
			tracking.before_request()
		note.assert_not_called()

	def test_the_tracking_image_request_records_the_client(self):
		with patch.object(tracking.frappe.local, "request", self.request(tracking.PIXEL_PATH), create=True), \
			patch.object(tracking.frappe, "form_dict", {"name": "COMM-1"}), \
			patch.object(tracking, "note_client") as note:
			tracking.before_request()
		note.assert_called_once_with("COMM-1", IPHONE)

	def test_a_failure_never_breaks_the_tracking_image(self):
		with patch.object(tracking.frappe.local, "request", self.request(tracking.PIXEL_PATH), create=True), \
			patch.object(tracking.frappe, "form_dict", {"name": "COMM-1"}), \
			patch.object(tracking, "note_client", side_effect=RuntimeError("db down")), \
			patch.object(tracking.frappe, "log_error") as log_error:
			tracking.before_request()
		log_error.assert_called_once()
