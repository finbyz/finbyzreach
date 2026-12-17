import hashlib
import hmac
import time
from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from finbyzreach import mailgun
from finbyzreach.mailgun import auth, config, counters, events, headers

KEY = "test-signing-key"


def sign(timestamp=None, token="tok123", key=KEY):
	timestamp = str(timestamp or int(time.time()))
	return {"timestamp": timestamp, "token": token, "signature": hmac.new(key.encode(), (timestamp + token).encode(), hashlib.sha256).hexdigest()}


ORIGINAL_SENDER_ID = headers.sender_id


class TestMailgunSignature(TestCase):
	def test_valid_signature_is_accepted(self):
		self.assertTrue(auth.signature_valid(KEY, sign(), 1440))

	def test_wrong_key_missing_parts_and_garbage_are_refused(self):
		self.assertFalse(auth.signature_valid(KEY, sign(key="other"), 1440))
		self.assertFalse(auth.signature_valid("", sign(), 1440))
		self.assertFalse(auth.signature_valid(KEY, None, 1440))
		self.assertFalse(auth.signature_valid(KEY, {"timestamp": "x", "token": "t", "signature": "s"}, 1440))

	def test_old_and_future_events_are_refused(self):
		self.assertFalse(auth.signature_valid(KEY, sign(timestamp=int(time.time()) - 3 * 86400), 1440))
		self.assertFalse(auth.signature_valid(KEY, sign(timestamp=int(time.time()) + 3600), 1440))
		# Mailgun repeats events for 8 hours, so a 6 hour old one is still taken.
		self.assertTrue(auth.signature_valid(KEY, sign(timestamp=int(time.time()) - 6 * 3600), 1440))


class TestMailgunReplay(TestCase):
	def test_duplicate_signature_does_not_run_delivery_or_count_again(self):
		stored = set()
		payload = {"signature": sign(), "event-data": {"event": "delivered"}}
		settings = MagicMock(signature_max_age_minutes=480)

		def receipt(**data):
			def insert():
				if data["name"] in stored:
					raise frappe.DuplicateEntryError
				stored.add(data["name"])
			return MagicMock(db_insert=insert)

		with (
			patch.object(frappe.local, "request", MagicMock(args={"account": "aaa"}, **{"get_json.return_value": payload}), create=True),
			patch.object(config, "enabled", return_value=True),
			patch.object(frappe, "get_cached_doc", return_value=settings),
			patch.object(auth, "signing_account", return_value="R-1") as signing_account,
			patch.object(auth, "now_datetime", return_value=datetime(2026, 1, 1)),
			patch.object(frappe, "get_doc", side_effect=receipt),
			patch.object(frappe, "set_user"),
			patch.object(frappe.db, "get_value", return_value="Account A") as get_value,
			patch.object(events, "apply_event", return_value="Delivered") as apply_event,
			patch.object(counters, "note_event") as note_event,
			patch.object(frappe.db, "commit") as commit,
			patch.object(frappe.db, "rollback") as rollback,
		):
			self.assertEqual(mailgun.webhook(), {"result": "Delivered"})
			self.assertEqual(mailgun.webhook(), {"result": "already recorded"})
		# The event may only change mail sent from the Email Account of the row that signed it.
		get_value.assert_called_once_with(config.ACCOUNT, "R-1", "email_account")
		apply_event.assert_called_once_with(payload["event-data"], "Account A")
		note_event.assert_called_once_with("delivered", "R-1")
		self.assertEqual(signing_account.call_args.args[2], "aaa")
		commit.assert_called_once()
		rollback.assert_called_once_with(save_point="mailgun_event_receipt")


class TestMailgunOutcome(TestCase):
	def test_events_map_to_statuses(self):
		self.assertEqual(events.outcome({"event": "delivered"}), ("delivered", None))
		self.assertEqual(events.outcome({"event": "failed", "severity": "permanent"}), ("feedback", "Bounced"))
		self.assertEqual(events.outcome({"event": "failed", "severity": "temporary"}), ("feedback", "Soft-Bounced"))
		self.assertEqual(events.outcome({"event": "complained"}), ("feedback", "Marked As Spam"))

	def test_other_events_are_ignored(self):
		for event in ("opened", "clicked", "accepted", "unsubscribed", "stored", ""):
			self.assertIsNone(events.outcome({"event": event}), event)


class TestMailgunApply(TestCase):
	def communication(self, status=None):
		doc = MagicMock()
		doc.name = "C-1"
		doc.delivery_status = status
		return doc

	def apply(self, event, status=None, rows=None):
		doc = self.communication(status)
		with patch.object(events, "find_communication", return_value="C-1"), \
			patch.object(events, "event_time", return_value=datetime(2026, 12, 7, 12, 0, 0)), \
			patch.object(frappe, "get_doc", return_value=doc), \
			patch.object(events, "addresses", return_value=["x@example.com"]), \
			patch.object(frappe, "get_all", return_value=rows or []), \
			patch.object(frappe, "db", new_callable=MagicMock) as db, \
			patch("finbyzreach.consent.capture_delivery_failure") as capture, \
			patch("finbyzreach.email_marketing.mark_campaign_metrics_dirty") as dirty:
			result = events.apply_event(event)
		return result, doc, db, capture, dirty

	def test_permanent_failure_sets_bounced_and_runs_the_suppression_hook(self):
		result, doc, _db, capture, _dirty = self.apply({"event": "failed", "severity": "permanent"})
		self.assertEqual(result, "Bounced")
		doc.db_set.assert_called_once_with("delivery_status", "Bounced", update_modified=True)
		capture.assert_called_once_with(doc)

	def test_apply_event_locks_the_communication_row_for_update(self):
		"""REACH-L7: two webhook deliveries for the same mail must not race on
		`delivery_status`; the Communication row is fetched with for_update=True."""
		doc = self.communication()
		with patch.object(events, "find_communication", return_value="C-1"), \
			patch.object(events, "event_time", return_value=datetime(2026, 12, 7, 12, 0, 0)), \
			patch.object(frappe, "get_doc", return_value=doc) as get_doc, \
			patch.object(events, "addresses", return_value=["x@example.com"]), \
			patch.object(frappe, "get_all", return_value=[]), \
			patch.object(frappe, "db", new_callable=MagicMock), \
			patch("finbyzreach.consent.capture_delivery_failure"), \
			patch("finbyzreach.email_marketing.mark_campaign_metrics_dirty"):
			events.apply_event({"event": "failed", "severity": "permanent"})
		self.assertEqual(get_doc.call_args.args, ("Communication", "C-1"))
		self.assertTrue(get_doc.call_args.kwargs.get("for_update"))

	def test_a_weaker_event_never_replaces_a_stronger_one(self):
		result, doc, _db, capture, _dirty = self.apply({"event": "failed", "severity": "temporary"}, status="Bounced")
		self.assertEqual(result, "already recorded")
		doc.db_set.assert_not_called()
		capture.assert_not_called()

	def test_one_bounce_of_a_mail_with_several_recipients_suppresses_only_that_address(self):
		doc = self.communication("Sent")
		inserted = []
		with patch.object(events, "find_communication", return_value="C-1"), \
			patch.object(frappe, "get_doc", side_effect=lambda *args, **kw: doc if args and args[0] == "Communication" else (inserted.append(args[0]) or MagicMock())), \
			patch.object(events, "addresses", return_value=["a@example.com", "b@example.com"]), \
			patch.object(events, "now_datetime", return_value=datetime(2026, 12, 7, 12, 0, 0)), \
			patch.object(frappe, "db", new_callable=MagicMock) as db, \
			patch("finbyzreach.consent.capture_delivery_failure") as capture:
			db.get_value.return_value = ""
			result = events.apply_event({"event": "failed", "severity": "permanent", "recipient": "B@Example.com"})
		self.assertEqual(result, "Hard bounce")
		self.assertEqual(inserted[0]["email"], "b@example.com")
		doc.db_set.assert_not_called()
		capture.assert_not_called()

	def test_a_temporary_failure_or_unknown_address_of_a_shared_mail_changes_nothing(self):
		doc = self.communication("Sent")
		with patch.object(events, "find_communication", return_value="C-1"), \
			patch.object(frappe, "get_doc", return_value=doc), \
			patch.object(events, "addresses", return_value=["a@example.com", "b@example.com"]), \
			patch.object(frappe, "db", new_callable=MagicMock):
			self.assertEqual(events.apply_event({"event": "failed", "severity": "temporary", "recipient": "a@example.com"}), "not applied (several recipients)")
			self.assertEqual(events.apply_event({"event": "failed", "severity": "permanent", "recipient": "z@example.com"}), "not applied (several recipients)")
		doc.db_set.assert_not_called()

	def test_repeated_event_is_harmless(self):
		result, doc, *_ = self.apply({"event": "complained"}, status="Marked As Spam")
		self.assertEqual(result, "already recorded")
		doc.db_set.assert_not_called()

	def test_delivered_marks_the_recipient_row_once(self):
		rows = [frappe._dict(name="EC-1", campaign_name="Camp", custom_delivery_status="Sent", custom_delivered=0),
			frappe._dict(name="EC-2", campaign_name="Camp", custom_delivery_status="Sent", custom_delivered=1)]
		result, _doc, db, _capture, dirty = self.apply({"event": "delivered", "timestamp": time.time()}, status="Sent", rows=rows)
		self.assertEqual(result, "Delivered")
		self.assertEqual(db.set_value.call_count, 1)
		self.assertEqual(db.set_value.call_args.args[:2], ("Email Campaign", "EC-1"))
		self.assertEqual(db.set_value.call_args.args[2]["custom_delivered"], 1)
		dirty.assert_called_once_with("Camp")

	def test_delivered_after_a_temporary_failure_takes_the_soft_bounce_back(self):
		rows = [frappe._dict(name="EC-1", campaign_name="Camp", custom_delivery_status="Soft-Bounced", custom_delivered=0)]
		result, doc, db, capture, _dirty = self.apply({"event": "delivered"}, status="Soft-Bounced", rows=rows)
		self.assertEqual(result, "Delivered")
		doc.db_set.assert_called_once_with("delivery_status", "Sent", update_modified=True)
		capture.assert_called_once_with(doc)
		db.set_value.assert_any_call("Email Campaign", "EC-1", "custom_delivery_status", "Sent", update_modified=False)

	def test_delivered_after_a_hard_bounce_is_not_counted(self):
		rows = [frappe._dict(name="EC-1", campaign_name="Camp", custom_delivery_status="Bounced", custom_delivered=0)]
		result, _doc, db, *_ = self.apply({"event": "delivered"}, status="Bounced", rows=rows)
		self.assertEqual(result, "already recorded")
		db.set_value.assert_not_called()

	def test_a_late_temporary_failure_does_not_undo_a_delivery(self):
		with patch.object(events.CommunicationEvent, "_delivered_since", return_value=True):
			result, doc, _db, capture, _dirty = self.apply({"event": "failed", "severity": "temporary"}, status="Sent")
		self.assertEqual(result, "already recorded")
		doc.db_set.assert_not_called()
		capture.assert_not_called()

	def test_a_temporary_failure_before_any_delivery_is_still_recorded(self):
		with patch.object(events.CommunicationEvent, "_delivered_since", return_value=False):
			result, doc, _db, _capture, _dirty = self.apply({"event": "failed", "severity": "temporary"}, status="Sent")
		self.assertEqual(result, "Soft-Bounced")
		doc.db_set.assert_called_once_with("delivery_status", "Soft-Bounced", update_modified=True)

	def test_a_late_permanent_failure_is_still_recorded_after_a_delivery(self):
		with patch.object(events.CommunicationEvent, "_delivered_since", return_value=True):
			result, doc, *_ = self.apply({"event": "failed", "severity": "permanent"}, status="Sent")
		self.assertEqual(result, "Bounced")

	def test_delivered_since_asks_for_a_delivery_at_or_after_the_event_with_a_locking_read(self):
		doc = self.communication()
		when = datetime(2026, 12, 7, 12, 0, 0)
		with patch.object(events, "addresses", return_value=["x@example.com"]):
			event = events.CommunicationEvent(doc, {})
		event.when = when
		with patch.object(frappe.db, "get_value", return_value="EC-1") as get_value:
			self.assertTrue(event._delivered_since())
		get_value.assert_called_once_with(
			"Email Campaign",
			{"custom_communication": "C-1", "custom_delivered": 1, "custom_delivered_on": [">=", when]},
			"name",
			for_update=True,
		)

	def test_the_sending_account_comes_from_the_email_queue_first(self):
		with patch.object(frappe, "db", new_callable=MagicMock) as db:
			db.get_value.side_effect = lambda doctype, *args, **kw: {"Email Queue": "Queue Account", "Communication": "Comm Account"}[doctype]
			self.assertEqual(events.sent_from("C-1"), "Queue Account")
			db.get_value.side_effect = lambda doctype, *args, **kw: {"Email Queue": None, "Communication": "Comm Account"}[doctype]
			self.assertEqual(events.sent_from("C-1"), "Comm Account")

	def test_an_event_cannot_change_a_mail_sent_from_another_email_account(self):
		doc = self.communication("Sent")
		with patch.object(events, "find_communication", return_value="C-1"), \
			patch.object(frappe, "get_doc", return_value=doc), \
			patch.object(frappe, "db", new_callable=MagicMock) as db:
			db.get_value.return_value = "Account B"
			result = events.apply_event({"event": "failed", "severity": "permanent"}, "Account A")
		self.assertEqual(result, "other account")
		doc.db_set.assert_not_called()

	def test_an_event_for_a_mail_of_an_unknown_account_is_refused(self):
		# The signing key of one Mailgun account must not change a mail it cannot be tied to.
		for sent_from in (None, ""):
			doc = self.communication("Sent")
			with patch.object(events, "find_communication", return_value="C-1"), \
				patch.object(frappe, "get_doc", return_value=doc), \
				patch.object(frappe, "db", new_callable=MagicMock) as db:
				db.get_value.return_value = sent_from
				result = events.apply_event({"event": "failed", "severity": "permanent"}, "Account A")
			self.assertEqual(result, "other account")
			doc.db_set.assert_not_called()

	def test_an_event_for_a_mail_of_the_same_account_is_applied(self):
		for sent_from in ("Account A",):
			doc = self.communication("Sent")
			with patch.object(events, "find_communication", return_value="C-1"), \
				patch.object(frappe, "get_doc", return_value=doc), \
				patch.object(events, "addresses", return_value=["x@example.com"]), \
				patch.object(frappe, "db", new_callable=MagicMock) as db, \
				patch("finbyzreach.consent.capture_delivery_failure"):
				db.get_value.return_value = sent_from
				result = events.apply_event({"event": "failed", "severity": "permanent"}, "Account A")
			self.assertEqual(result, "Bounced")

	def test_unknown_message_and_unused_event_do_nothing(self):
		with patch.object(events, "find_communication", return_value=None):
			self.assertEqual(events.apply_event({"event": "delivered"}), "unknown message")
		self.assertEqual(events.apply_event({"event": "opened"}), "ignored")


class TestMailgunAddresses(TestCase):
	def test_cc_and_bcc_count_as_recipients(self):
		doc = frappe._dict(recipients="To <a@example.com>", cc="b@example.com, A@Example.com", bcc="c@example.com")
		self.assertEqual(events.addresses(doc), ["a@example.com", "b@example.com", "c@example.com"])


class TestMailgunSharedMail(TestCase):
	def communication(self, status):
		doc = MagicMock()
		doc.name = "C-1"
		doc.delivery_status = status
		return doc

	def deliver(self, doc, addresses, email, rows):
		with patch.object(events, "addresses", return_value=addresses), \
			patch.object(events, "event_time", return_value=datetime(2026, 12, 8)), \
			patch.object(frappe, "get_all", return_value=rows), \
			patch.object(frappe, "db", new_callable=MagicMock) as db, \
			patch("finbyzreach.consent.capture_delivery_failure") as capture, \
			patch("finbyzreach.email_marketing.mark_campaign_metrics_dirty"):
			db.table_exists.return_value = True
			result = events.CommunicationEvent(doc, {"recipient": email}).delivered()
		return result, db, capture

	def test_delivered_for_one_address_keeps_the_mail_soft_bounced_for_the_others(self):
		doc = self.communication("Soft-Bounced")
		rows = [frappe._dict(name="EC-A", campaign_name="Camp", custom_delivery_status="Soft-Bounced", custom_delivered=0, custom_recipient_email="a@example.com"),
			frappe._dict(name="EC-B", campaign_name="Camp", custom_delivery_status="Soft-Bounced", custom_delivered=0, custom_recipient_email="b@example.com")]
		result, db, capture = self.deliver(doc, ["a@example.com", "b@example.com"], "a@example.com", rows)
		self.assertEqual(result, "Delivered")
		doc.db_set.assert_not_called()
		capture.assert_not_called()
		db.delete.assert_called_once_with("Email Soft Bounce Recipient", {"communication": "C-1", "email": "a@example.com"})
		# Only the delivered address's row is marked delivered; the soft-bounced status of B is untouched.
		marked = [call.args[1] for call in db.set_value.call_args_list]
		self.assertEqual(marked, ["EC-A"])

	def test_delivered_for_a_single_recipient_mail_still_takes_the_soft_bounce_back(self):
		doc = self.communication("Soft-Bounced")
		rows = [frappe._dict(name="EC-A", campaign_name="Camp", custom_delivery_status="Soft-Bounced", custom_delivered=0, custom_recipient_email="a@example.com")]
		result, db, capture = self.deliver(doc, ["a@example.com"], "a@example.com", rows)
		self.assertEqual(result, "Delivered")
		doc.db_set.assert_called_once_with("delivery_status", "Sent", update_modified=True)
		capture.assert_called_once_with(doc)
		db.delete.assert_not_called()


class TestMailgunCounter(TestCase):
	def test_event_counter_uses_portable_query_builder_not_raw_backend_sql(self):
		"""REACH-L5: counting must not use raw-SQL `cast(... as unsigned)` / backtick syntax
		that only works on MariaDB; it must go through frappe.db helpers instead."""
		with patch.object(frappe, "db", new_callable=MagicMock) as db, \
			patch.object(counters, "_locked_total", return_value=1), \
			patch.object(counters, "now_datetime", return_value=datetime(2026, 12, 8)):
			counters.note_event("delivered")
		db.sql.assert_not_called()
		count_call = next(call for call in db.set_single_value.call_args_list if call.args[1] == "events_received")
		self.assertEqual(count_call.args[2], 2)
		fields_call = next(call for call in db.set_single_value.call_args_list if isinstance(call.args[1], dict))
		self.assertEqual(fields_call.args[1]["last_event_type"], "delivered")
		for call in db.set_single_value.call_args_list:
			self.assertIs(call.kwargs.get("update_modified"), False)

	def test_the_total_is_read_with_a_locking_read_because_frappe_ignores_for_update_on_a_single(self):
		"""Twelve events at once on the dev site lost eleven counts when the total was read with
		frappe.db.get_value(..., for_update=True), which Frappe drops for a Single DocType."""
		queries = []

		def run():
			return [["7"]]

		query = MagicMock()
		query.select.return_value = query
		query.where.return_value = query
		query.for_update.side_effect = lambda: queries.append("for update") or query
		query.run.side_effect = run
		with patch.object(frappe.qb, "from_", return_value=query), \
			patch.object(frappe.qb, "DocType", return_value=MagicMock()):
			total = counters._locked_total()
		self.assertEqual(total, 7)
		# One lock on the 'enabled' row, one locking read of the counter.
		self.assertEqual(len(queries), 2)

	def test_missing_counter_row_counts_from_zero(self):
		query = MagicMock()
		query.select.return_value = query
		query.where.return_value = query
		query.for_update.return_value = query
		query.run.return_value = []
		with patch.object(frappe.qb, "from_", return_value=query), \
			patch.object(frappe.qb, "DocType", return_value=MagicMock()):
			self.assertEqual(counters._locked_total(), 0)


def account_row(name, webhook_key, key, email_account, enabled=1):
	row = MagicMock(webhook_key=webhook_key, email_account=email_account, enabled=enabled)
	row.name = name
	row.get_password.return_value = key
	return row


class TestMailgunAccounts(TestCase):
	def settings(self):
		rows = [
			account_row("R-1", "aaa", "key-one", "Sales"),
			account_row("R-2", "bbb", "key-two", "Support"),
			account_row("R-3", "ccc", "key-three", "Old", enabled=0),
		]
		settings = MagicMock(signature_max_age_minutes=480)
		settings.get.side_effect = lambda field, default=None: rows if field == "accounts" else default
		return settings

	def match(self, signature, webhook_key):
		with patch.object(frappe, "get_cached_doc", return_value=self.settings()):
			return auth.signing_account(signature, 480, webhook_key)

	def test_row_url_accepts_its_own_key(self):
		self.assertEqual(self.match(sign(key="key-one"), "aaa"), "R-1")
		self.assertEqual(self.match(sign(key="key-two"), "bbb"), "R-2")

	def test_row_url_refuses_another_rows_key(self):
		self.assertIsNone(self.match(sign(key="key-one"), "bbb"))
		self.assertIsNone(self.match(sign(key="key-one"), "unknown"))

	def test_url_without_account_is_refused(self):
		self.assertIsNone(self.match(sign(key="key-one"), ""))
		self.assertIsNone(self.match(sign(key="key-one"), None))

	def test_disabled_row_is_refused(self):
		self.assertIsNone(self.match(sign(key="key-three"), "ccc"))

	def test_only_mail_from_a_mailgun_account_gets_the_variables_header(self):
		with patch.object(frappe, "get_cached_doc", return_value=self.settings()):
			self.assertTrue(config.sends_through_mailgun("Sales"))
			self.assertFalse(config.sends_through_mailgun("Old"))
			self.assertFalse(config.sends_through_mailgun("Other"))
			self.assertFalse(config.sends_through_mailgun(None))

	def test_without_rows_no_mail_is_tagged(self):
		settings = MagicMock()
		settings.get.return_value = []
		with patch.object(frappe, "get_cached_doc", return_value=settings):
			self.assertFalse(config.sends_through_mailgun("Anything"))

	def test_event_is_counted_on_the_account_row(self):
		with patch.object(frappe, "db", new_callable=MagicMock) as db, \
			patch.object(counters, "now_datetime", return_value=datetime(2026, 12, 14)):
			db.get_value.return_value = 4
			counters.note_event("failed", "R-2")
		db.get_value.assert_any_call(config.ACCOUNT, "R-2", "events_received", for_update=True)
		values = db.set_value.call_args.args[2]
		self.assertEqual(values["events_received"], 5)
		self.assertEqual(values["last_event_type"], "failed")


class TestMailgunSettingsRows(TestCase):
	def test_duplicated_row_gets_a_new_url_and_must_enter_its_key(self):
		from finbyzreach.finbyzreach.doctype.mailgun_settings import mailgun_settings as module

		saved = frappe._dict(webhook_key="aaa", webhook_signing_key="*****", enabled=1, email_account="Sales",
			events_received=9, idx=1, is_new=lambda: False)
		copy = frappe._dict(saved, idx=2, email_account="Support", is_new=lambda: True)
		doc = MagicMock(enabled=1, signature_max_age_minutes=480, accounts=[saved, copy])
		with patch.object(module, "get_url", return_value="https://x/api/method/finbyzreach.mailgun.webhook"):
			with self.assertRaises(frappe.ValidationError):
				module.MailgunSettings.validate_accounts(doc)
			self.assertNotEqual(copy.webhook_key, "aaa")
			self.assertEqual(copy.events_received, 0)
			copy.webhook_signing_key = "key-two"
			module.MailgunSettings.validate_accounts(doc)
		self.assertEqual(saved.webhook_key, "aaa")
		self.assertTrue(copy.webhook_url.endswith("?account=" + copy.webhook_key))

	def test_same_email_account_twice_is_refused(self):
		from finbyzreach.finbyzreach.doctype.mailgun_settings import mailgun_settings as module

		rows = [frappe._dict(webhook_key=k, webhook_signing_key="k", enabled=1, email_account="Sales", idx=i,
			is_new=lambda: False) for i, k in ((1, "a"), (2, "b"))]
		doc = MagicMock(enabled=1, accounts=rows)
		with patch.object(module, "get_url", return_value="https://x"), self.assertRaises(frappe.ValidationError):
			module.MailgunSettings.validate_accounts(doc)


class TestMailgunEventLabel(TestCase):
	def test_failures_show_their_severity(self):
		self.assertEqual(events.event_label({"event": "failed", "severity": "temporary"}), "failed (temporary)")
		self.assertEqual(events.event_label({"event": "failed", "severity": "Permanent"}), "failed (permanent)")

	def test_other_events_keep_their_name(self):
		self.assertEqual(events.event_label({"event": "delivered"}), "delivered")
		self.assertEqual(events.event_label({"event": "failed"}), "failed")
		self.assertEqual(events.event_label({}), "")


class TestMailgunFeedbackId(TestCase):
	def queue(self, email_account="Mailgun A", message="Content-Type: text/html\r\n\r\n<p>Hi</p>"):
		queue = MagicMock(message=message)
		queue.get.side_effect = lambda key: email_account if key == "email_account" else None
		return queue

	def setUp(self):
		super().setUp()
		patcher = patch.object(headers, "sender_id", return_value="megasol")
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_feedback_id_names_the_campaign_and_the_mail_type_never_one_mail(self):
		campaign = frappe._dict(name="Spring Sale 2026", custom_subscription_topic="Product News")
		self.assertEqual(headers.feedback_id(campaign), "Spring-Sale-2026:Product-News::megasol")

	def test_feedback_id_cannot_be_split_or_injected(self):
		campaign = frappe._dict(name="A:B\r\nBcc: x@example.com", custom_subscription_topic=None)
		value = headers.feedback_id(campaign)
		self.assertNotIn("\n", value)
		self.assertNotIn("\r", value)
		self.assertEqual(len(value.split(":")), 4)
		self.assertTrue(value.endswith(":megasol"))

	def test_header_is_added_for_a_mailgun_account(self):
		queue = self.queue()
		campaign = frappe._dict(name="C1", custom_subscription_topic="News")
		with patch.object(config, "enabled", return_value=True), \
			patch.object(config, "sends_through_mailgun", return_value=True):
			headers.add_feedback_id_header(queue, campaign)
		queue.db_set.assert_called_once_with(
			"message", "Feedback-ID: C1:News::megasol\r\nContent-Type: text/html\r\n\r\n<p>Hi</p>", update_modified=False
		)

	def test_header_is_left_out_for_other_accounts_or_when_mailgun_is_off(self):
		campaign = frappe._dict(name="C1", custom_subscription_topic="News")
		for on, through in ((True, False), (False, True)):
			queue = self.queue()
			with patch.object(config, "enabled", return_value=on), \
				patch.object(config, "sends_through_mailgun", return_value=through):
				headers.add_feedback_id_header(queue, campaign)
			queue.db_set.assert_not_called()

	def test_an_existing_feedback_id_is_not_doubled(self):
		queue = self.queue(message="Feedback-ID: x:y::z\r\nContent-Type: text/html\r\n\r\nbody")
		with patch.object(config, "enabled", return_value=True), \
			patch.object(config, "sends_through_mailgun", return_value=True):
			headers.add_feedback_id_header(queue, frappe._dict(name="C1"))
		queue.db_set.assert_not_called()

	def test_the_text_of_a_mail_body_does_not_count_as_an_existing_header(self):
		queue = self.queue(message="Content-Type: text/html\r\n\r\nFeedback-ID: in the body")
		with patch.object(config, "enabled", return_value=True), \
			patch.object(config, "sends_through_mailgun", return_value=True):
			headers.add_feedback_id_header(queue, frappe._dict(name="C1"))
		queue.db_set.assert_called_once()


class TestMailgunSenderId(TestCase):
	def test_the_setting_wins(self):
		with patch.object(headers.frappe.db, "get_single_value", return_value=" ClientOne "):
			self.assertEqual(ORIGINAL_SENDER_ID(), "ClientOne")

	def test_without_a_setting_the_site_name_is_used(self):
		with patch.object(headers.frappe.db, "get_single_value", return_value=None):
			for site, expected in (
				("megasol.finbyz.com", "megasol"),
				("erp.finbyz.tech", "erpreach"),
				("a-very-long-client-name.example.com", "averylongclient"),
			):
				with patch.object(headers.frappe.local, "site", site, create=True):
					self.assertEqual(ORIGINAL_SENDER_ID(), expected)
					self.assertTrue(5 <= len(ORIGINAL_SENDER_ID()) <= 15)


class TestMailgunWebhookEndpoint(TestCase):
	"""The public endpoint with `?account=`: the 401 paths and the result, through webhook() itself."""

	def setUp(self):
		from finbyzreach.mailgun import endpoint

		self.endpoint = endpoint
		self.row = MagicMock(webhook_key="keyA", email_account="Account A")
		self.row.name = "ROW-A"
		self.row.get_password.return_value = KEY
		self.previous_user = frappe.session.user
		self.addCleanup(frappe.set_user, self.previous_user)
		for target in (
			patch.object(config, "enabled", return_value=True),
			patch.object(config, "accounts", return_value=[self.row]),
			patch.object(endpoint.frappe, "get_cached_doc", return_value=frappe._dict(signature_max_age_minutes=480)),
			patch.object(endpoint.frappe.db, "get_value", return_value="Account A"),
			patch.object(endpoint.frappe.db, "commit"),
			patch.object(endpoint.counters, "note_event"),
			patch.object(endpoint.auth, "claim_signature", return_value=True),
		):
			target.start()
			self.addCleanup(target.stop)

	def call(self, account="keyA", payload=None, signature=None):
		payload = {"signature": signature or sign(), "event-data": {"event": "delivered"}} if payload is None else payload
		request = MagicMock(args={"account": account} if account is not None else {})
		request.get_json.return_value = payload
		with patch.object(self.endpoint.frappe, "request", request, create=True):
			return self.endpoint.webhook()

	def test_a_valid_event_for_its_own_url_is_applied_for_that_rows_account(self):
		with patch.object(self.endpoint.events, "apply_event", return_value="applied") as apply_event:
			self.assertEqual(self.call(), {"result": "applied"})
		apply_event.assert_called_once_with({"event": "delivered"}, "Account A")

	def test_an_event_of_another_account_is_reported_as_such(self):
		with patch.object(self.endpoint.events, "apply_event", return_value="other account"):
			self.assertEqual(self.call(), {"result": "other account"})

	def test_no_account_a_wrong_account_or_a_wrong_key_is_refused(self):
		for account, signature in ((None, None), ("", None), ("keyB", None), ("keyA", sign(key="someone else's key"))):
			with self.subTest(account=account), patch.object(self.endpoint.events, "apply_event") as apply_event:
				with self.assertRaises(frappe.AuthenticationError):
					self.call(account=account, signature=signature)
			apply_event.assert_not_called()

	def test_a_payload_that_is_not_an_object_is_refused(self):
		with self.assertRaises(frappe.AuthenticationError):
			self.call(payload=["not", "an", "object"])

	def test_a_replayed_event_is_not_applied_twice(self):
		with patch.object(self.endpoint.auth, "claim_signature", return_value=False), \
			patch.object(self.endpoint.events, "apply_event") as apply_event:
			self.assertEqual(self.call(), {"result": "already recorded"})
		apply_event.assert_not_called()

	def test_nothing_is_accepted_while_mailgun_events_are_off(self):
		with patch.object(config, "enabled", return_value=False), self.assertRaises(frappe.PermissionError):
			self.call()


class TestMailgunSingleKeyPatch(TestCase):
	def run_patch(self, enabled, rows, old_key, accounts=("Account A",), key="old-key", save_error=None):
		from finbyzreach.patches.v1_0 import warn_mailgun_single_key_removed as patch_module

		settings = MagicMock()
		settings.save.side_effect = save_error
		with patch.object(patch_module.frappe, "db", new_callable=MagicMock) as db, \
			patch.object(patch_module, "old_key_exists", return_value=old_key), \
			patch.object(patch_module, "get_decrypted_password", return_value=key), \
			patch.object(patch_module.frappe, "get_all", return_value=list(accounts)), \
			patch.object(patch_module.frappe, "get_doc", return_value=settings), \
			patch.object(patch_module.frappe, "log_error") as log_error:
			db.get_single_value.return_value = enabled
			db.count.return_value = rows
			patch_module.execute()
		self.settings, self.db = settings, db
		return log_error

	def test_a_single_outgoing_account_gets_the_old_key_as_its_row(self):
		log_error = self.run_patch(enabled=1, rows=0, old_key=True)
		self.settings.append.assert_called_once_with(
			"accounts", {"enabled": 1, "email_account": "Account A", "webhook_signing_key": "old-key"}
		)
		self.settings.save.assert_called_once()
		self.db.delete.assert_called_once()
		self.assertIn("replace the webhook URL", log_error.call_args.kwargs["title"])

	def test_several_or_no_outgoing_accounts_leave_a_note_instead_of_a_guess(self):
		for accounts in (("Account A", "Account B"), ()):
			log_error = self.run_patch(enabled=1, rows=0, old_key=True, accounts=accounts)
			self.settings.append.assert_not_called()
			self.assertIn("add an account row", log_error.call_args.kwargs["title"])

	def test_a_row_that_cannot_be_saved_leaves_the_note(self):
		log_error = self.run_patch(enabled=1, rows=0, old_key=True, save_error=frappe.ValidationError("no"))
		self.db.delete.assert_not_called()
		self.assertIn("add an account row", log_error.call_args.kwargs["title"])

	def test_stays_quiet_when_there_is_nothing_to_warn_about(self):
		for enabled, rows, old_key in ((0, 0, True), (1, 1, True), (1, 0, False)):
			self.run_patch(enabled, rows, old_key).assert_not_called()


class TestMailgunSettingsActivity(TestCase):
	"""Counters and signing keys of Mailgun Settings rows (review M1, M2, L4)."""

	def module(self):
		from finbyzreach.finbyzreach.doctype.mailgun_settings import mailgun_settings

		return mailgun_settings

	def test_a_save_keeps_the_counters_the_webhook_wrote(self):
		module = self.module()
		row = frappe._dict(name="R-1", events_received=1, last_event_at=None, last_event_type="")
		new_row = frappe._dict(name="new-row-1", events_received=0, last_event_at=None, last_event_type="")
		doc = frappe._dict(doctype=module.ACCOUNT, accounts=[row, new_row])
		doc.set = doc.__setitem__
		stored = [frappe._dict(name="R-1", events_received=7, last_event_at="2026-12-17 10:00:00",
			last_event_type="delivered")]
		singles = {"events_received": 30, "last_event_at": "2026-12-17 10:00:00", "last_event_type": "delivered"}
		with patch.object(module.frappe, "get_all", return_value=stored), \
			patch.object(module.frappe.db, "get_single_value", side_effect=lambda dt, f, cache=True: singles[f]):
			module.MailgunSettings.keep_stored_activity(doc)
		self.assertEqual((row.events_received, row.last_event_type), (7, "delivered"))
		self.assertEqual(new_row.events_received, 0)
		self.assertEqual(doc.events_received, 30)

	def test_removed_rows_lose_their_signing_key(self):
		module = self.module()
		doc = frappe._dict(accounts=[frappe._dict(name="R-1"), frappe._dict(name="R-2")])
		with patch.object(module.frappe.db, "delete") as delete:
			module.MailgunSettings.delete_removed_signing_keys(doc)
		delete.assert_called_once_with("__Auth", {"doctype": module.ACCOUNT, "name": ("not in", ["R-1", "R-2"])})

	def test_without_rows_every_row_signing_key_goes(self):
		module = self.module()
		with patch.object(module.frappe.db, "delete") as delete:
			module.MailgunSettings.delete_removed_signing_keys(frappe._dict(accounts=[]))
		delete.assert_called_once_with("__Auth", {"doctype": module.ACCOUNT})

	def test_only_a_public_host_counts_as_reachable(self):
		public_host = self.module().public_host
		for host in ("megasol.finbyz.com", "8.8.8.8"):
			self.assertTrue(public_host(host), host)
		for host in ("", "localhost", "site.localhost", "box.local", "127.0.0.1", "192.168.1.5", "10.0.0.2"):
			self.assertFalse(public_host(host), host)

	def test_a_local_url_is_warned_about(self):
		module = self.module()
		doc = frappe._dict(accounts=[frappe._dict(name="R-1")])
		with patch.object(module, "get_url", return_value="http://localhost:8041"), \
			patch.object(module.frappe, "msgprint") as msgprint:
			module.MailgunSettings.warn_if_url_unreachable(doc)
		msgprint.assert_called_once()
		with patch.object(module, "get_url", return_value="https://megasol.finbyz.com"), \
			patch.object(module.frappe, "msgprint") as msgprint:
			module.MailgunSettings.warn_if_url_unreachable(doc)
		msgprint.assert_not_called()


class TestMailgunUnusedKeyPatch(TestCase):
	def run_patch(self, kept):
		from finbyzreach.patches.v1_0 import delete_unused_mailgun_signing_keys as patch_module

		with patch.object(patch_module.frappe, "db", new_callable=MagicMock) as db, \
			patch.object(patch_module.frappe, "get_all", return_value=kept):
			patch_module.execute()
		return db.delete.call_args_list

	def test_drops_the_old_single_key_and_keys_of_removed_rows(self):
		calls = self.run_patch(["R-1"])
		self.assertEqual(calls[0].args, ("__Auth", {"doctype": "Mailgun Settings", "fieldname": "webhook_signing_key"}))
		self.assertEqual(calls[1].args, ("__Auth", {"doctype": "Mailgun Webhook Account", "name": ("not in", ["R-1"])}))

	def test_without_rows_every_row_key_goes(self):
		self.assertEqual(self.run_patch([])[1].args, ("__Auth", {"doctype": "Mailgun Webhook Account"}))


class TestMailgunPublicPaths(TestCase):
	def test_the_paths_mailgun_and_the_scheduler_call_still_resolve(self):
		# Every Mailgun domain has this URL, and hooks.py names the receipt clean-up by this path.
		webhook = frappe.get_attr("finbyzreach.mailgun.webhook")
		self.assertIs(webhook, mailgun.endpoint.webhook)
		self.assertIn(webhook, frappe.whitelisted)
		self.assertIn(webhook, frappe.guest_methods)
		self.assertIs(frappe.get_attr("finbyzreach.mailgun.expire_event_receipts"), auth.expire_event_receipts)
