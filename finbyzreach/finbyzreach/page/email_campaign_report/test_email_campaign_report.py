from unittest import TestCase
from unittest.mock import MagicMock, patch
from datetime import date, timedelta

import frappe

from finbyzreach.finbyzreach.page.email_campaign_report import email_campaign_report as report


_original_delivery_events_on = report._delivery_events_on
_mailgun_patch = patch.object(report, "_delivery_events_on", return_value=False)


def setUpModule():
    # Some tests replace frappe.db, and nowdate() then loads System Settings through that fake database.
    # With a cold cache that writes the fake rows to Redis and every page of the site fails with a 500
    # until the cache is cleared. Load the cached definitions through the real database first.
    frappe.utils.nowdate()
    frappe.get_cached_doc("System Settings")
    # These tests run without a database; Mailgun delivery events are off unless a test turns them on.
    _mailgun_patch.start()


def tearDownModule():
    _mailgun_patch.stop()


class TestEmailCampaignReport(TestCase):
    def setUp(self):
        self.enterContext(patch.object(report, "_", side_effect=lambda value: value))
        self.enterContext(patch.object(report, "nowdate", return_value="2026-10-06"))

    @patch.object(report, "_cohort_rows", return_value=[{"eligible": 2, "sent": 1, "opened": 1}])
    @patch.object(report, "_campaign_names", return_value=["Campaign-1"])
    def test_studio_summary_uses_selected_send_cohort_and_permission_scope(self, campaign_names, cohort_rows):
        summary = report.get_campaign_summary("Campaign-1", 90)
        self.assertEqual(summary["sent"], 1)
        self.assertEqual(summary["opened"], 1)
        self.assertEqual(summary["completed"], 1)
        campaign_names.assert_called_once_with("campaign", "Campaign-1")
        cohort_rows.assert_called_once_with(["Campaign-1"], date(2026, 10, 6) - timedelta(days=89), date(2026, 10, 6))

    @patch.object(report.frappe, "throw", side_effect=ValueError)
    @patch.object(report, "_campaign_names", return_value=["Campaign-1"])
    def test_studio_summary_rejects_unsupported_period(self, campaign_names, throw):
        with self.assertRaises(ValueError):
            report.get_campaign_summary("Campaign-1", 45)

    @patch.object(report.frappe, "get_doc")
    @patch.object(report.frappe, "has_permission")
    def test_campaign_scope_checks_document_permission(self, has_permission, get_doc):
        campaign = MagicMock(custom_email_template="Template-1")
        campaign.name = "Campaign-1"
        get_doc.return_value = campaign

        self.assertEqual(report._campaign_names("campaign", "Campaign-1"), ["Campaign-1"])

        campaign.check_permission.assert_called_once_with("read")
        has_permission.assert_any_call("Email Campaign", "read", throw=True)

    @patch.object(report.frappe, "get_list", return_value=["Campaign-1", "Campaign-2"])
    @patch.object(report.frappe, "db", new_callable=MagicMock)
    @patch.object(report.frappe, "has_permission")
    def test_template_scope_uses_permitted_campaigns(self, has_permission, db, get_list):
        db.exists.return_value = True
        self.assertEqual(report._campaign_names("template", "Template-1"), ["Campaign-1", "Campaign-2"])
        has_permission.assert_any_call("Email Template", "read", throw=True)
        get_list.assert_called_once_with(
            "Campaign", filters={"custom_email_template": "Template-1"},
            pluck="name", limit_page_length=0,
        )

    @patch.object(report, "_campaign_names", return_value=[])
    @patch.object(report, "nowdate", return_value="2026-09-30")
    def test_empty_template_has_no_recorded_feedback(self, nowdate, campaign_names):
        data = report.get_report("template", "Unused Template")
        self.assertEqual(data["summary"]["sent"], 0)
        self.assertIsNone(data["summary"]["delivered"])
        for key in ("hard_bounce", "soft_bounce", "spam"):
            self.assertEqual(data["summary"][key], 0)
        self.assertEqual(data["trend"], [])
        self.assertEqual(data["campaign_count"], 0)


    def test_custom_timeline_dates_are_inclusive(self):
        first, last, label = report._timeline_range(30, "2026-09-05", "2026-09-07")
        self.assertEqual(first.isoformat(), "2026-09-05")
        self.assertEqual(last.isoformat(), "2026-09-07")
        self.assertEqual(label, "2026-09-05 to 2026-09-07")

    @patch.object(report.frappe, "throw", side_effect=ValueError)
    def test_custom_timeline_rejects_missing_reversed_and_oversized_dates(self, throw):
        for start, end in (("2026-09-01", None), ("2026-09-08", "2026-09-07"), ("2025-01-01", "2026-09-07")):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                report._timeline_range(30, start, end)

    @patch.object(report.frappe, "db", new_callable=MagicMock)
    def test_timeline_queries_stop_after_inclusive_end_date(self, db):
        from datetime import date

        db.sql.return_value = []
        db.table_exists.return_value = False
        rows = report._trend(["Campaign-1"], date(2026, 9, 5), date(2026, 9, 7))

        self.assertEqual([row["date"] for row in rows], ["2026-09-05", "2026-09-06", "2026-09-07"])
        for call in db.sql.call_args_list:
            self.assertEqual(call.args[1][-2:], [date(2026, 9, 5), date(2026, 9, 8)])

    @patch.object(report, "_campaign_names", return_value=["Campaign-1"])
    @patch.object(report.frappe, "db", new_callable=MagicMock)
    def test_detail_query_is_scoped_and_paged(self, db, campaign_names):
        db.sql.side_effect = [[(1,)], [report.frappe._dict(name="EC-1", lead=None, email="a@example.com")]]

        data = report.get_details("campaign", "Campaign-1", "opened", 2)

        self.assertEqual(data["total"], 1)
        self.assertEqual(data["rows"][0]["full_name"], "a@example.com")
        self.assertIn("ec.campaign_name in (%s)", db.sql.call_args_list[0].args[0])
        self.assertEqual(db.sql.call_args_list[1].args[1][-2:], [25, 25])

    @patch.object(report, "_campaign_names", return_value=["Campaign-1"])
    @patch.object(report.frappe, "db", new_callable=MagicMock)
    def test_hard_bounce_details_use_communication_feedback(self, db, campaign_names):
        db.sql.side_effect = [[(1,)], [report.frappe._dict(name="EC-1", lead=None, email="a@example.com")]]

        data = report.get_details("campaign", "Campaign-1", "hard_bounce")

        self.assertEqual(data["total"], 1)
        query = db.sql.call_args_list[0].args[0]
        self.assertIn("comm.delivery_status", query)
        self.assertIn("ec.custom_delivery_status", query)
        self.assertIn("Bounced", db.sql.call_args_list[0].args[1])

    @patch.object(report, "_campaign_names", return_value=["Campaign-1"])
    @patch.object(report.frappe, "db", new_callable=MagicMock)
    def test_replied_details_require_matching_inbound_sender(self, db, campaign_names):
        db.sql.side_effect = [[(0,)], []]

        data = report.get_details("campaign", "Campaign-1", "replied")

        self.assertEqual(data["total"], 0)
        query = db.sql.call_args_list[0].args[0]
        self.assertIn("reply.in_reply_to = ec.custom_communication", query)
        self.assertIn("lower(trim(reply.sender)) = lower(trim(ec.custom_recipient_email))", query)

    @patch.object(report, "nowdate", return_value="2026-01-06")
    def test_previous_month_crosses_year_boundary(self, nowdate):
        first, last, selected_range = report._period_range()
        self.assertEqual((first, last), (date(2025, 12, 1), date(2025, 12, 31)))
        self.assertEqual(selected_range["to_date"], "2025-12-31")

    def test_acceptance_and_engagement_denominators(self):
        rates = report._rates({"sent": 6, "hard_bounce": 1, "soft_bounce": 1, "spam": 1, "failed": 1, "opened": 3, "clicked": 2, "replied": 1})
        self.assertEqual(rates["accepted"], 9)
        self.assertEqual(rates["acceptance_rate"], 90.0)
        self.assertEqual(rates["open_rate"], 33.3)
        self.assertIsNone(report._rates(report._empty_aggregate())["acceptance_rate"])

    @patch.object(report.frappe, "db", new_callable=MagicMock)
    def test_cohort_query_filters_completed_outcomes_by_inclusive_send_period(self, db):
        db.sql.return_value = []
        report._cohort_rows(["Campaign-1"], date(2026, 9, 1), date(2026, 9, 30))
        query, args = db.sql.call_args.args[:2]
        self.assertIn("coalesce(q.modified, ec.modified) cohort_time", query)
        self.assertIn("effective_status in", query)
        self.assertEqual(args[-2:], [date(2026, 9, 1), date(2026, 10, 1)])

    @patch.object(report.frappe, "get_list")
    @patch.object(report.frappe, "has_permission")
    def test_overview_campaigns_are_permission_filtered(self, has_permission, get_list):
        get_list.return_value = [report.frappe._dict(name="Broadcast-1", custom_email_template="Welcome"), report.frappe._dict(name="Draft-2", custom_email_template="")]
        self.assertEqual(report._broadcast_names(), ["Broadcast-1"])
        get_list.assert_called_once_with("Campaign", filters={"custom_email_template": ["is", "set"]}, fields=["name", "custom_email_template"], limit_page_length=0)
        has_permission.assert_any_call("Email Campaign", "read", throw=True)

    @patch.object(report.frappe, "get_list")
    @patch.object(report.frappe, "has_permission")
    def test_comparison_options_allow_manual_lookup_of_permitted_items(self, has_permission, get_list):
        get_list.side_effect = [
            [report.frappe._dict(name="Campaign-2", custom_email_template="Welcome"), report.frappe._dict(name="Campaign-1", custom_email_template="Welcome")],
            [report.frappe._dict(name="Campaign-2", custom_email_template="Welcome"), report.frappe._dict(name="Campaign-1", custom_email_template="Welcome")],
            ["Welcome"],
        ]
        self.assertEqual(report.get_comparison_options("campaign"), ["Campaign-1", "Campaign-2"])
        self.assertEqual(report.get_comparison_options("template"), ["Welcome"])
        has_permission.assert_any_call("Email Template", "read", throw=True)
        self.assertEqual(get_list.call_args.args[0], "Email Template")

    @patch.object(report.frappe, "throw", side_effect=ValueError)
    def test_comparison_rejects_invalid_selection(self, throw):
        for values in (["one"], ["one"] * 2, ["one", "two", "three", "four", "five", "six"], ["one", 2]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                report.get_comparison(values=values)

    @patch.object(report, "_cohort_rows")
    @patch.object(report, "_campaign_names")
    def test_template_comparison_groups_permitted_campaigns(self, campaign_names, cohort_rows):
        campaign_names.side_effect = [["A", "B"], ["C"]]
        cohort_rows.return_value = [
            report.frappe._dict(campaign_name="A", eligible=2, sent=2, opened=1),
            report.frappe._dict(campaign_name="C", eligible=1, sent=1, clicked=1),
        ]
        data = report.get_comparison("template", ["Welcome", "Follow up"])
        self.assertEqual([item["campaign_count"] for item in data["items"]], [2, 1])
        self.assertEqual(data["items"][0]["summary"]["sent"], 2)
        self.assertEqual(data["items"][1]["summary"]["click_rate"], 100.0)
        cohort_rows.assert_called_once()

    @patch.object(report, "_cohort_rows", return_value=[])
    @patch.object(report, "_broadcast_names", return_value=[])
    @patch.object(report, "nowdate", return_value="2026-10-06")
    def test_empty_overview_has_no_attempts(self, nowdate, broadcast_names, cohort_rows):
        data = report.get_overview()
        self.assertEqual(data["campaign_count"], 0)
        self.assertEqual(data["summary"]["accepted"], 0)
        self.assertIsNone(data["summary"]["acceptance_rate"])
        self.assertEqual(len(data["trend"]), 30)


class SkippedAndLinkClicksTest(TestCase):
    def test_skipped_is_a_metric_but_not_an_attempt(self):
        self.assertIn("skipped", report.METRICS)
        self.assertIn("skipped", report.AGGREGATE_FIELDS)
        self.assertIn("Skipped", report.COHORT_STATUSES)
        self.assertNotIn("Skipped", report.COMPLETED_STATUSES)
        counts = {"sent": 8, "failed": 2, "skipped": 40}
        self.assertEqual(report._rates(counts)["completed"], 10)

    @patch.object(report.frappe.db, "table_exists", return_value=True)
    @patch.object(report.frappe.db, "sql")
    def test_link_clicks_are_counted_per_url_for_the_selected_campaigns(self, sql, table_exists):
        sql.return_value = [frappe._dict(url="https://example.com/offer", clicks=7, last_click="2026-11-17 10:00:00")]
        links = report._link_clicks(["Campaign-1"])
        self.assertEqual(links, [{"url": "https://example.com/offer", "clicks": 7, "last_click": "2026-11-17 10:00:00"}])
        self.assertIn("Clicked", sql.call_args.args[0])
        self.assertEqual(sql.call_args.args[1][:1], ["Campaign-1"])
        self.assertEqual(report._link_clicks([]), [])


class ExportAndSegmentTest(TestCase):
    def setUp(self):
        # These tests replace frappe.db, and nowdate() reads the time zone through it.
        self.enterContext(patch.object(report, "nowdate", return_value="2026-10-06"))

    @patch.object(report, "_campaign_names", return_value=["Campaign-1"])
    @patch.object(report.frappe, "has_permission", return_value=True)
    @patch.object(report.frappe.db, "sql")
    def test_export_neutralises_spreadsheet_formulas(self, sql, has_permission, names):
        self.enterContext(patch.object(frappe.local, "response", frappe._dict()))
        sql.return_value = [frappe._dict(email="=HYPERLINK(1)", audience="Lead", record="LEAD-1", campaign="Campaign-1", action_time=None, reason="")]
        report.export_metric("campaign", "Campaign-1", "sent")
        text = frappe.response["filecontent"].decode("utf-8-sig")
        self.assertIn("'=HYPERLINK(1)", text)
        self.assertEqual(frappe.response["type"], "download")

    @patch.object(report, "_campaign_names", return_value=["Campaign-1"])
    @patch.object(report.frappe.db, "sql")
    def test_segment_needs_one_record_type_and_someone_behind_the_number(self, sql, names):
        sql.return_value = []
        with self.assertRaises(frappe.ValidationError):
            report.save_metric_as_segment("campaign", "Campaign-1", "opened", "Openers")
        sql.return_value = [frappe._dict(audience="Lead", record="L-1"), frappe._dict(audience="Customer", record="C-1")]
        with self.assertRaises(frappe.ValidationError):
            report.save_metric_as_segment("campaign", "Campaign-1", "opened", "Openers")
        with self.assertRaises(frappe.ValidationError):
            report.save_metric_as_segment("campaign", "Campaign-1", "opened", "  ")


class WorkflowOverviewTest(TestCase):
    def setUp(self):
        # These tests replace frappe.db, and nowdate() reads the time zone through it.
        self.enterContext(patch.object(report, "nowdate", return_value="2026-10-06"))

    @patch.object(report, "_read_reporting_permissions")
    @patch.object(report.frappe, "db", new_callable=MagicMock)
    @patch.object(report.frappe, "get_all")
    @patch.object(report, "_sent_workflow_rows")
    def test_only_verified_handoffs_count_and_duplicates_do_not_inflate_rates(self, verify, get_all, db, permissions):
        db.table_exists.return_value = True
        ledger_rows = [frappe._dict(name="effect-1", result_json="{}"), frappe._dict(name="effect-2", result_json="{}")]
        verified = dict(email_queue="queue-1", communication="comm-1", recipient="person@example.com", email_template="Welcome")
        verify.return_value = [verified, dict(verified, recipient="PERSON@example.com")]
        get_all.side_effect = [ledger_rows, [frappe._dict(communication="comm-1", event_type="Opened")] * 2]
        data = report.get_workflow_overview("custom", "2026-09-01", "2026-09-30")
        self.assertEqual((data["summary"]["sent"], data["summary"]["opened"], data["summary"]["open_rate"]), (1, 1, 100.0))
        self.assertEqual(data["email_count"], 1)
        verify.assert_called_once_with(ledger_rows)
        filters = get_all.call_args_list[0].kwargs["filters"]
        self.assertIn(["completed_at", ">=", date(2026, 9, 1)], filters)
        self.assertIn(["completed_at", "<", date(2026, 10, 1)], filters)
        self.assertEqual(get_all.call_args_list[1].kwargs["filters"]["communication"], ["in", ["comm-1"]])

    @patch.object(report, "_read_reporting_permissions")
    @patch.object(report.frappe, "db", new_callable=MagicMock)
    @patch.object(report.frappe, "get_all")
    @patch.object(report, "_sent_workflow_rows", return_value=[])
    def test_completed_queue_creation_without_handoff_is_not_sent(self, verify, get_all, db, permissions):
        db.table_exists.return_value = True
        get_all.return_value = [frappe._dict(name="pending-effect", result_json="{}")]
        data = report.get_workflow_overview("30")
        self.assertEqual(data["summary"]["sent"], 0)
        self.assertIsNone(data["summary"]["open_rate"])
        self.assertEqual(data["email_count"], 0)
        self.assertEqual(get_all.call_count, 1)

    @patch.object(report, "_read_reporting_permissions")
    @patch.object(report.frappe, "db", new_callable=MagicMock)
    @patch.object(report.frappe, "get_all")
    @patch.object(report, "_sent_workflow_rows")
    def test_pagination_and_missing_tracking_table_preserve_confirmed_send(self, verify, get_all, db, permissions):
        db.table_exists.side_effect = lambda table: table == "Automation Effect Ledger"
        rows = [frappe._dict(name=f"effect-{i:04}", result_json="{}") for i in range(500)]
        get_all.side_effect = [rows, []]
        verify.side_effect = [[dict(email_queue="q", communication="c", recipient="p@example.com", email_template="T")], []]
        data = report.get_workflow_overview("30")
        self.assertEqual(data["summary"]["sent"], 1)
        self.assertEqual(data["summary"]["opened"], 0)
        self.assertIn(["name", ">", "effect-0499"], get_all.call_args_list[1].kwargs["filters"])


class HistoricalSendTimeTest(TestCase):
    def setUp(self):
        # These tests replace frappe.db, and nowdate() reads the time zone through it.
        self.enterContext(patch.object(report, "nowdate", return_value="2026-10-06"))

    def test_purged_queue_keeps_sent_timeline_detail_and_export_date(self):
        # Execute the actual report SQL against a small relational fixture.
        import sqlite3

        self.enterContext(patch.object(frappe.local, "response", frappe._dict()))
        connection = sqlite3.connect(":memory:")
        self.addCleanup(connection.close)
        connection.row_factory = sqlite3.Row
        connection.executescript('''
            create table `tabEmail Campaign` (
                name text, campaign_name text, modified text, custom_email_queue text,
                custom_communication text, custom_delivery_status text, custom_opened int,
                custom_opened_on text, custom_clicked int, custom_clicked_on text,
                custom_unsubscribed int, custom_unsubscribed_on text, custom_delivered int, custom_delivered_on text, custom_replied int,
                custom_replied_on text, custom_recipient_email text, recipient text,
                email_campaign_for text, custom_contact text, custom_error_message text,
                custom_excluded_reason text);
            create table `tabEmail Queue` (name text, modified text);
            create table `tabCommunication` (name text, delivery_status text, modified text,
                in_reply_to text, sent_or_received text, sender text);
            insert into `tabEmail Campaign` (name, campaign_name, modified, custom_email_queue,
                custom_delivery_status, custom_recipient_email)
                values ('old', 'Campaign-1', '2026-09-24 12:00:00', 'purged', 'Sent', 'p@example.com'),
                       ('current', 'Campaign-1', '2026-09-25 12:00:00', 'existing', 'Sent', 'q@example.com');
            insert into `tabEmail Queue` values ('existing', '2026-09-24 13:00:00');
        ''')

        def sql(query, args=None, as_dict=False):
            args = [str(value) if isinstance(value, date) else value for value in (args or [])]
            rows = connection.execute(query.replace("%s", "?"), args).fetchall()
            return [frappe._dict(dict(row)) for row in rows] if as_dict else [tuple(row) for row in rows]

        db = MagicMock()
        db.sql.side_effect = sql
        with (patch.object(report.frappe, "db", db),
              patch.object(report, "_campaign_names", return_value=["Campaign-1"]),
              patch.object(report.frappe, "has_permission", return_value=True)):
            trend = report._trend(["Campaign-1"], date(2026, 9, 24), date(2026, 9, 25))
            self.assertEqual([row.get("sent", 0) for row in trend], [2, 0])
            details = report.get_details("campaign", "Campaign-1", "sent")
            self.assertEqual(details["total"], 2)
            self.assertEqual({row["action_time"] for row in details["rows"]}, {"2026-09-24 12:00:00", "2026-09-24 13:00:00"})
            report.export_metric("campaign", "Campaign-1", "sent")
            csv = frappe.response["filecontent"].decode("utf-8-sig")
            self.assertIn("2026-09-24 12:00:00", csv)
            self.assertIn("2026-09-24 13:00:00", csv)


class DeliveredCountTest(TestCase):
    def test_delivered_is_unavailable_until_mailgun_events_are_on(self):
        self.assertIsNone(report._empty_aggregate()["delivered"])
        target = report._empty_aggregate()
        report._add_counts(target, {"sent": 3, "delivered": 2})
        self.assertIsNone(target["delivered"])

    def test_delivered_is_counted_when_mailgun_events_are_on(self):
        with patch.object(report, "_delivery_events_on", return_value=True):
            target = report._empty_aggregate()
            report._add_counts(target, {"sent": 3, "delivered": 2})
            report._add_counts(target, {"sent": 1, "delivered": 1})
        self.assertEqual(target["delivered"], 3)
        self.assertEqual(target["sent"], 4)

    def test_delivered_can_be_listed_and_exported_like_opened(self):
        self.assertEqual(report.FIELD_METRICS["delivered"], ("custom_delivered", "custom_delivered_on"))


class DeliveredTrackedPerCampaignTest(TestCase):
    """Delivered is unavailable, not zero, for campaigns sent from an Email Account that is not a Mailgun account."""

    def tracked(self, names, accounts, used_in_db, mailgun_on=True, sent_through=False):
        rows = [MagicMock(email_account=account) for account in accounts]
        # The module-level patch hides the real function; call the original.
        original = _original_delivery_events_on
        with patch("finbyzreach.mailgun.enabled", return_value=mailgun_on), \
            patch("finbyzreach.mailgun.accounts", return_value=rows), \
            patch.object(report.frappe.db, "exists", return_value=used_in_db) as exists, \
            patch.object(report, "_sent_through", return_value=sent_through):
            return original(names), exists

    def test_off_when_mailgun_is_off(self):
        result, exists = self.tracked(["C1"], ["A"], True, mailgun_on=False)
        self.assertFalse(result)
        exists.assert_not_called()

    def test_without_names_it_only_asks_whether_mailgun_is_on(self):
        self.assertTrue(self.tracked(None, [], False)[0])

    def test_off_when_no_account_or_no_campaign(self):
        self.assertFalse(self.tracked(["C1"], [], True)[0])
        self.assertFalse(self.tracked([], ["A"], True)[0])

    def test_on_only_when_a_campaign_sends_from_a_mailgun_account(self):
        result, exists = self.tracked(["C1", "C2"], ["B", "A"], True)
        self.assertTrue(result)
        exists.assert_called_once_with("Campaign", {"name": ["in", ["C1", "C2"]], "custom_email_account": ["in", ["A", "B"]]})
        self.assertFalse(self.tracked(["C1"], ["A"], None)[0])

    def test_on_when_mail_already_went_out_through_a_mailgun_account(self):
        # The campaign's account was changed after sending; the sent mail still has delivery events.
        self.assertTrue(self.tracked(["C1"], ["A"], None, sent_through=True)[0])

    def test_sent_through_runs_on_the_database(self):
        # A real query, so a wrong field or join fails here and not in the report.
        self.assertFalse(report._sent_through(["no-such-campaign"], ["no-such-account"]))

    def test_a_summary_of_untracked_campaigns_shows_delivered_as_unavailable(self):
        with patch.object(report, "_delivery_events_on", return_value=False) as on:
            self.assertIsNone(report._empty_aggregate(["C1"])["delivered"])
        on.assert_called_once_with(["C1"])
        with patch.object(report, "_delivery_events_on", return_value=True):
            self.assertEqual(report._empty_aggregate(["C1"])["delivered"], 0)

    def test_the_caller_can_pass_the_answer_so_a_loop_does_not_ask_again(self):
        with patch.object(report, "_delivery_events_on") as on:
            self.assertEqual(report._empty_aggregate(["C1"], True)["delivered"], 0)
            self.assertIsNone(report._empty_aggregate(["C1"], False)["delivered"])
        on.assert_not_called()


class SendTimeAndBenchmarkTest(TestCase):
    def test_marketing_time_buckets_the_hour_and_weekday_of_opens_and_sends(self):
        # 2026-12-14 is a Monday. Site time is Asia/Kolkata, marketing time Europe/Zurich (4.5 hours behind in winter).
        rows = [
            {"released": "2026-12-14 14:30:00", "opened": 1, "opened_on": "2026-12-14 15:30:00"},
            {"released": "2026-12-14 14:30:00", "opened": 0, "opened_on": None},
        ]
        with patch.object(report.frappe.utils, "get_system_timezone", return_value="Asia/Kolkata"), \
                patch.object(report, "marketing_timezone_name", return_value="Europe/Zurich"):
            data = report._bucket_send_time(rows)
        # 15:30 in Kolkata is 11:00 in Zurich.
        self.assertEqual(data["opens_by_hour"][11], 1)
        self.assertEqual(data["opens_by_weekday"][0], 1)
        self.assertEqual(data["send_weekdays"][0], {"weekday": 0, "sent": 2, "opened": 1, "open_rate": 50.0})
        self.assertIsNone(data["best_hour"])
        self.assertIsNone(data["best_weekday"])

    def test_a_best_hour_and_weekday_are_named_only_with_enough_data(self):
        rows = [{"released": "2026-12-14 14:30:00", "opened": 1, "opened_on": "2026-12-14 15:30:00"}] * 20
        rows += [{"released": "2026-12-15 14:30:00", "opened": 0, "opened_on": None}] * 20
        with patch.object(report.frappe.utils, "get_system_timezone", return_value="Asia/Kolkata"), \
                patch.object(report, "marketing_timezone_name", return_value="Europe/Zurich"):
            data = report._bucket_send_time(rows)
        self.assertEqual(data["best_hour"], 11)
        self.assertEqual(data["best_weekday"], 0)

    def test_a_row_that_stands_for_several_mails_counts_that_many_times(self):
        rows = [
            {"released": "2026-12-14 14:30:00", "opened": 1, "n": 3},
            {"released": "2026-12-14 14:30:00", "opened": 0, "n": 1},
            {"opened_on": "2026-12-14 15:30:00", "opened": 1, "n": 3},
        ]
        with patch.object(report.frappe.utils, "get_system_timezone", return_value="Asia/Kolkata"), \
                patch.object(report, "marketing_timezone_name", return_value="Europe/Zurich"):
            data = report._bucket_send_time(rows)
        self.assertEqual(data["send_weekdays"][0], {"weekday": 0, "sent": 4, "opened": 3, "open_rate": 75.0})
        self.assertEqual(data["opens_by_hour"][11], 3)
        self.assertEqual(data["total_opens"], 3)

    def test_the_benchmark_is_cached_per_user_and_a_missing_one_is_cached_too(self):
        store = {}
        cache = MagicMock()
        cache.get_value.side_effect = store.get
        cache.set_value.side_effect = lambda key, value, expires_in_sec=None: store.__setitem__(key, value)
        with patch.object(report.frappe, "cache", cache), patch.object(report, "_benchmark", return_value={"campaigns": 3}) as bench:
            self.assertEqual(report._cached_benchmark(["B", "A"]), {"campaigns": 3})
            self.assertEqual(report._cached_benchmark(["A", "B"]), {"campaigns": 3})
        bench.assert_called_once()
        store.clear()
        with patch.object(report.frappe, "cache", cache), patch.object(report, "_benchmark", return_value=None) as bench:
            self.assertIsNone(report._cached_benchmark(["A"]))
            self.assertIsNone(report._cached_benchmark(["A"]))
        bench.assert_called_once()

    def test_benchmark_is_your_average_over_the_other_campaigns_and_needs_enough_mail(self):
        rows = [
            frappe._dict(campaign_name="Old A", eligible=60, sent=60, failed=0, hard_bounce=0, soft_bounce=0, spam=0, opened=30, clicked=6, unsubscribed=0, replied=0, skipped=0),
            frappe._dict(campaign_name="Old B", eligible=40, sent=38, failed=0, hard_bounce=2, soft_bounce=0, spam=0, opened=10, clicked=2, unsubscribed=1, replied=0, skipped=0),
        ]
        with patch.object(report, "_broadcast_names", return_value=["Old A", "Old B", "Now"]), \
            patch.object(report, "_cohort_rows", return_value=rows) as cohort:
            data = report._benchmark(["Now"])
        self.assertEqual(cohort.call_args.args[0], ["Old A", "Old B"])
        self.assertEqual((data["accepted"], data["campaigns"]), (100, 2))
        self.assertEqual((data["open_rate"], data["click_rate"], data["bounce_rate"]), (40.0, 8.0, 2.0))
        with patch.object(report, "_broadcast_names", return_value=["Old A", "Now"]), \
            patch.object(report, "_cohort_rows", return_value=rows[:1]):
            self.assertIsNone(report._benchmark(["Now"]))
        with patch.object(report, "_broadcast_names", return_value=["Now"]):
            self.assertIsNone(report._benchmark(["Now"]))

    def test_benchmark_stays_quiet_for_a_user_who_cannot_read_every_campaign(self):
        with patch.object(report, "_broadcast_names", side_effect=frappe.PermissionError):
            self.assertIsNone(report._benchmark(["Now"]))

    def test_clients_group_the_opens_by_mail_app_and_device(self):
        rows = [
            frappe._dict(client="Gmail", device="Unknown", total=5),
            frappe._dict(client="Apple Mail", device="Mobile", total=3),
            frappe._dict(client="Apple Mail", device="Desktop", total=1),
            frappe._dict(client="Not recorded", device="Unknown", total=2),
        ]
        with patch.object(report.frappe.db, "sql", return_value=rows):
            data = report._clients(["C1"])
        self.assertEqual((data["opened"], data["recorded"]), (11, 9))
        self.assertEqual(data["clients"][0], {"name": "Gmail", "count": 5})
        # Apple Mail (3 + 1) comes next; equal counts would sort by name.
        self.assertEqual(data["clients"][1], {"name": "Apple Mail", "count": 4})
        self.assertEqual({row["name"]: row["count"] for row in data["devices"]}, {"Unknown": 5, "Mobile": 3, "Desktop": 1})
        self.assertEqual(report._clients([])["opened"], 0)

