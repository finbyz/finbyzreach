"""EM-11 (Kaya, UAT retest 15.12.2026): an email that has its own unsubscribe block gets no second one from the system."""
import email
import re

import frappe
from frappe.tests import IntegrationTestCase

HTML = '<html><body><p>Hello</p><p><a href="https://example.com/unsubscribe?sig=1">Unsubscribe</a></p></body></html>'


class TestEmailFooter(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def _queued_body(self, raw_html):
		"""Queue the mail like a campaign does and read back what would be sent. Nothing is committed or sent."""
		queue = frappe.sendmail(recipients=["nobody@example.invalid"], sender="sender@example.invalid", subject="t", content=HTML,
			raw_html=raw_html, add_css=not raw_html, add_unsubscribe_link=0, delayed=True)
		message = email.message_from_string(frappe.db.get_value("Email Queue", queue.name, "message"))
		return "".join(part.get_payload(decode=True).decode("utf8", "ignore") for part in message.walk() if part.get_content_type() == "text/html")

	def test_a_visual_email_is_sent_as_designed(self):
		body = self._queued_body(raw_html=True)
		self.assertEqual(body.count("<a "), 1)
		self.assertNotIn("Sent via", body)

	def test_a_standard_email_gets_no_second_unsubscribe_link(self):
		body = self._queued_body(raw_html=False)
		self.assertEqual(body.count('href="https://example.com/unsubscribe?sig=1"'), 1)
		# The standard Frappe footer ("Sent via ERPNext") is its own link, never an unsubscribe link.
		self.assertEqual(len(re.findall(r'<a [^>]*href="[^"]*unsubscribe', body, flags=re.I)), 1)
		self.assertNotIn("/api/method/frappe.email.queue.unsubscribe", body)
