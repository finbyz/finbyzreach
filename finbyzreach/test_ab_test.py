"""EM-30: A/B test split, winner rule and release of the rest."""
from datetime import datetime
from unittest import TestCase
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from frappe.utils import now_datetime

from finbyzreach import ab_test, email_marketing


def rows(count):
	return [frappe._dict(email=f"p{i}@example.com", normalized_email=f"p{i}@example.com") for i in range(count)]


def stats(a_sent, a_hit, b_sent, b_hit, key="opened"):
	return {"A": {"sent": a_sent, "opened": 0, "clicked": 0, **{key: a_hit}}, "B": {"sent": b_sent, "opened": 0, "clicked": 0, **{key: b_hit}}}


class AbSplitTest(TestCase):
	def test_test_group_is_the_share_split_equally_and_the_rest_waits(self):
		plan = ab_test.plan("CAMP", rows(100), 20)
		self.assertEqual([phase for _r, _v, phase in plan].count("Test"), 20)
		self.assertEqual([v for _r, v, _p in plan].count("A"), 10)
		self.assertEqual([v for _r, v, _p in plan].count("B"), 10)
		self.assertTrue(all(v == "" for _r, v, p in plan if p == "Rest"))
		self.assertTrue(all(p == "Test" for _r, _v, p in plan[:20]), "the test group goes first")

	def test_split_is_stable_for_the_same_campaign(self):
		first = [(r.email, v) for r, v, _p in ab_test.plan("CAMP", rows(40), 25)]
		second = [(r.email, v) for r, v, _p in ab_test.plan("CAMP", rows(40), 25)]
		self.assertEqual(first, second)

	def test_test_size_is_even_at_least_two_and_never_above_the_audience(self):
		self.assertEqual(ab_test.test_size(100, 15), 14)
		self.assertEqual(ab_test.test_size(10, 5), 2)
		self.assertEqual(ab_test.test_size(3, 50), 2)
		self.assertEqual(ab_test.test_size(1, 50), 1)


class AbWinnerTest(TestCase):
	def test_higher_open_rate_wins(self):
		self.assertEqual(ab_test.choose_winner(stats(10, 2, 10, 5), "Opens"), "B")
		self.assertEqual(ab_test.choose_winner(stats(10, 6, 10, 5), "Opens"), "A")

	def test_rates_not_counts_decide_when_groups_differ_in_size(self):
		self.assertEqual(ab_test.choose_winner(stats(20, 8, 10, 5), "Opens"), "B")

	def test_clicks_decide_when_chosen(self):
		self.assertEqual(ab_test.choose_winner(stats(10, 3, 10, 4, key="clicked"), "Clicks"), "B")

	def test_a_tie_and_no_data_go_to_a(self):
		self.assertEqual(ab_test.choose_winner(stats(10, 4, 10, 4), "Opens"), "A")
		self.assertEqual(ab_test.choose_winner(stats(0, 0, 0, 0), "Opens"), "A")


class AbValidateTest(TestCase):
	def _campaign(self, **values):
		base = dict(custom_ab_enabled=1, custom_ab_subject_b="Other subject", custom_ab_share=20, custom_ab_hours=24, custom_ab_metric="Opens")
		return frappe._dict({**base, **values})

	def test_a_valid_test_passes_and_a_disabled_test_is_ignored(self):
		ab_test.validate(self._campaign())
		ab_test.validate(frappe._dict(custom_ab_enabled=0))

	def test_variant_b_must_differ(self):
		with self.assertRaises(frappe.ValidationError):
			ab_test.validate(self._campaign(custom_ab_subject_b="", custom_ab_template_b=None))

	def test_share_and_duration_are_limited(self):
		for values in ({"custom_ab_share": 4}, {"custom_ab_share": 51}, {"custom_ab_hours": 0}, {"custom_ab_metric": "Revenue"}):
			with self.assertRaises(frappe.ValidationError):
				ab_test.validate(self._campaign(**values))


class AbDecisionTest(TestCase):
	def _decide(self, status="Testing", broadcast="Sending", winner_stats=None, rest=3):
		campaign = frappe._dict(custom_ab_status=status, custom_broadcast_status=broadcast, custom_ab_metric="Opens")
		batches = [frappe._dict(scheduled_at=datetime(2026, 11, 20, 9), size=rest, number=1)]
		with patch.object(frappe, "get_doc", return_value=campaign), \
				patch.object(ab_test, "results", return_value=winner_stats or stats(10, 2, 10, 6)), \
				patch.object(frappe.db, "count", side_effect=[0, rest]), \
				patch.object(frappe, "get_all", side_effect=[[f"R{i}" for i in range(rest)], []]) as get_all, \
				patch.object(email_marketing, "calculate_delivery_batches", return_value=batches), \
				patch.object(frappe.db, "set_value") as set_value:
			return ab_test.decide("CAMP"), get_all, set_value

	def test_winner_is_sent_to_the_rest_and_recorded(self):
		result, get_all, set_value = self._decide()
		self.assertEqual(result["winner"], "B")
		self.assertEqual(result["released"], 3)
		self.assertEqual(get_all.call_count, 2)  # the second call finds no more rows
		self.assertEqual(get_all.call_args_list[0].kwargs["limit_page_length"], 3)
		final = set_value.call_args_list[-1]
		self.assertEqual(final.args[:3], ("Campaign", "CAMP", {"custom_ab_status": "Decided", "custom_ab_winner": "B"}))
		self.assertEqual(set_value.call_args_list[0].args[2]["custom_ab_variant"], "B")

	def test_large_release_pages_with_the_same_batch_schedule(self):
		when = datetime(2026, 11, 20, 9)
		batches = [frappe._dict(scheduled_at=when, size=1002, number=1)]
		first = [f"R{i:04d}" for i in range(1000)]
		last = ["R1000", "R1001"]
		with (
			patch.object(frappe, "get_all", side_effect=[first, last, []]) as get_all,
			patch.object(frappe.db, "set_value") as set_value,
		):
			self.assertEqual(ab_test._release_rest({"campaign_name": "CAMP"}, batches, "A"), 1002)
		second = get_all.call_args_list[1].kwargs
		self.assertEqual((second["limit_page_length"], second["filters"]["name"]), (2, [">", "R0999"]))
		self.assertEqual(set_value.call_args.args[2], {
			"custom_ab_variant": "A", "custom_scheduled_at": when, "custom_batch_number": 1,
		})

	def test_release_counts_rows_really_processed_when_fewer_rows_than_counted(self):
		batches = [frappe._dict(scheduled_at=datetime(2026, 11, 20, 9), size=5, number=1),
			frappe._dict(scheduled_at=datetime(2026, 11, 20, 10), size=5, number=2)]
		with patch.object(frappe, "get_all", side_effect=[["R1", "R2", "R3"], []]), patch.object(frappe.db, "set_value"):
			self.assertEqual(ab_test._release_rest({"campaign_name": "CAMP"}, batches, "A"), 3)

	def test_release_takes_rows_added_after_the_count_into_the_last_batch(self):
		last = frappe._dict(scheduled_at=datetime(2026, 11, 20, 10), size=2, number=2)
		batches = [frappe._dict(scheduled_at=datetime(2026, 11, 20, 9), size=2, number=1), last]
		with (
			patch.object(frappe, "get_all", side_effect=[["R1", "R2"], ["R3", "R4"], ["R5"], []]),
			patch.object(frappe.db, "set_value") as set_value,
		):
			self.assertEqual(ab_test._release_rest({"campaign_name": "CAMP"}, batches, "A"), 5)
		self.assertEqual(set_value.call_args.args[2]["custom_batch_number"], 2)
		self.assertEqual(set_value.call_args.args[1]["campaign_name"], "CAMP")  # the update keeps the row filters

	def test_nothing_happens_for_a_paused_or_already_decided_campaign(self):
		for status, broadcast in (("Decided", "Sending"), ("Testing", "Paused")):
			result, get_all, _set = self._decide(status=status, broadcast=broadcast)
			self.assertIsNone(result)
			get_all.assert_not_called()


class AbDecideDueTestsTest(TestCase):
	def run_job(self, names, decide_side_effect=None, due=None, paused=()):
		due = due or (lambda name: True)
		with patch.object(frappe.db, "has_column", return_value=True), \
				patch.object(frappe, "get_all", return_value=names), \
				patch.object(ab_test, "_due_for_retry", side_effect=due), \
				patch.object(ab_test, "decide", side_effect=decide_side_effect) as decide, \
				patch.object(ab_test, "_record_failure", return_value=1) as record, \
				patch.object(frappe.db, "commit"), patch.object(frappe.db, "rollback"), \
				patch.object(frappe, "log_error"), patch.object(frappe.cache, "delete_value"), \
				patch.object(frappe.cache, "get_value", side_effect=lambda key: key.removeprefix(ab_test.DEFERRED_KEY) in paused), \
				patch.object(frappe.cache, "set_value") as set_value:
			ab_test.decide_due_tests()
		self.set_value = set_value
		return decide, record

	def test_failing_campaigns_in_backoff_do_not_starve_the_others(self):
		failing = [f"BAD-{i}" for i in range(50)]
		decide, _record = self.run_job(failing + ["GOOD"], due=lambda name: not name.startswith("BAD"))
		decide.assert_called_once_with("GOOD")

	def test_deferred_tests_do_not_use_up_the_cap_of_real_decisions(self):
		deferred = [f"WAIT-{i}" for i in range(60)]
		decide, _record = self.run_job(
			deferred + ["GOOD"], decide_side_effect=lambda name: {"deferred": 3} if name.startswith("WAIT") else {"winner": "A"}
		)
		self.assertEqual(decide.call_args_list[-1].args[0], "GOOD")
		self.assertEqual(self.set_value.call_count, 60)

	def test_a_run_scans_at_most_four_times_the_cap(self):
		decide, _record = self.run_job([f"WAIT-{i}" for i in range(400)] + ["LATE"], decide_side_effect=lambda name: {"deferred": 1})
		self.assertEqual(decide.call_count, ab_test.MAX_SCANNED_PER_RUN)

	def test_a_recently_deferred_test_is_skipped(self):
		decide, _record = self.run_job(["WAIT", "GOOD"], paused={"WAIT"}, decide_side_effect=lambda name: {"winner": "A"})
		decide.assert_called_once_with("GOOD")

	def test_real_decisions_stop_at_the_cap(self):
		decide, _record = self.run_job([f"C-{i}" for i in range(80)], decide_side_effect=lambda name: {"winner": "A"})
		self.assertEqual(decide.call_count, ab_test.MAX_DECISIONS_PER_RUN)

	def test_a_failure_is_recorded_and_does_not_stop_the_run(self):
		def fail_first(name):
			if name == "A":
				raise RuntimeError("boom")

		decide, record = self.run_job(["A", "B"], decide_side_effect=fail_first)
		self.assertEqual([call.args[0] for call in decide.call_args_list], ["A", "B"])
		record.assert_called_once_with("A")

	def test_backoff_grows_and_is_capped_and_gives_up_after_five_failures(self):
		self.assertEqual([ab_test._backoff_minutes(n) for n in (1, 2, 3, 4, 5, 6, 9)], [10, 20, 40, 80, 160, 320, 360])
		with patch.object(ab_test, "_failure_state", return_value={"count": ab_test.MAX_DECIDE_FAILURES, "retry_at": None}):
			self.assertFalse(ab_test._due_for_retry("X"))
		with patch.object(ab_test, "_failure_state", return_value={"count": 2, "retry_at": "2999-01-01 00:00:00"}):
			self.assertFalse(ab_test._due_for_retry("X"))
		with patch.object(ab_test, "_failure_state", return_value={"count": 2, "retry_at": "2000-01-01 00:00:00"}):
			self.assertTrue(ab_test._due_for_retry("X"))

	def test_a_test_waits_while_test_mails_are_still_in_the_queue(self):
		from frappe.utils import add_to_date

		def decide_with(ends_at, waiting):
			campaign = frappe._dict(custom_ab_status="Testing", custom_broadcast_status="Sending",
				custom_ab_metric="Opens", custom_ab_ends_at=ends_at)
			with patch.object(frappe, "get_doc", return_value=campaign), \
					patch.object(frappe.db, "count", side_effect=[waiting, 0]), \
					patch.object(ab_test, "results", return_value=stats(10, 2, 10, 6)), \
					patch.object(frappe, "get_all", return_value=[]), \
					patch.object(frappe.db, "set_value"):
				return ab_test.decide("CAMP")

		recent = add_to_date(now_datetime(), hours=-1)
		stale = add_to_date(now_datetime(), hours=-(ab_test.DECIDE_GRACE_HOURS + 1))
		self.assertEqual(decide_with(recent, 4), {"deferred": 4})
		self.assertEqual(decide_with(stale, 4)["winner"], "B")
		self.assertEqual(decide_with(recent, 0)["winner"], "B")


class AbVariantContentTest(TestCase):
	def test_variant_b_gets_its_own_frozen_copy_and_others_get_the_main_one(self):
		campaign = frappe._dict(custom_ab_enabled=1, custom_snapshot_subject="Subject A", custom_snapshot_html="<p>A</p>",
			custom_ab_snapshot_subject="Subject B", custom_ab_snapshot_html="<p>B</p>")
		self.assertEqual(ab_test.variant_content(campaign, frappe._dict(custom_ab_variant="B")), ("Subject B", "<p>B</p>"))
		self.assertEqual(ab_test.variant_content(campaign, frappe._dict(custom_ab_variant="A")), ("Subject A", "<p>A</p>"))
		self.assertEqual(ab_test.variant_content(campaign, frappe._dict()), ("Subject A", "<p>A</p>"))
		off = frappe._dict(campaign, custom_ab_enabled=0)
		self.assertEqual(ab_test.variant_content(off, frappe._dict(custom_ab_variant="B")), ("Subject A", "<p>A</p>"))


class AbManyVersionsTest(TestCase):
	"""EM-31: up to four versions."""

	def _campaign(self, **values):
		return frappe._dict(values)

	def test_versions_are_a_and_b_plus_every_extra_one_that_has_content(self):
		self.assertEqual(ab_test.variants(self._campaign()), ["A", "B"])
		self.assertEqual(ab_test.variants(self._campaign(custom_ab_subject_c="Third")), ["A", "B", "C"])
		self.assertEqual(ab_test.variants(self._campaign(custom_ab_template_c="T3", custom_ab_subject_d="Fourth")), ["A", "B", "C", "D"])

	def test_the_test_group_is_split_equally_between_all_versions(self):
		plan = ab_test.plan("CAMP", rows(100), 20, ("A", "B", "C", "D"))
		test = [v for _r, v, p in plan if p == "Test"]
		self.assertEqual(len(test), 20)
		self.assertEqual({v: test.count(v) for v in "ABCD"}, {"A": 5, "B": 5, "C": 5, "D": 5})
		three = [v for _r, v, p in ab_test.plan("CAMP", rows(100), 20, ("A", "B", "C")) if p == "Test"]
		self.assertEqual(len(three), 18)
		self.assertEqual({v: three.count(v) for v in "ABC"}, {"A": 6, "B": 6, "C": 6})

	def test_test_size_never_drops_below_one_person_per_version(self):
		self.assertEqual(ab_test.test_size(100, 9, 4), 8)
		self.assertEqual(ab_test.test_size(10, 5, 4), 4)
		self.assertEqual(ab_test.test_size(3, 50, 4), 3)

	def test_the_best_of_several_versions_wins_and_a_tie_goes_to_the_earlier_one(self):
		def many(*hits):
			return {v: {"sent": 10, "opened": h, "clicked": 0} for v, h in zip("ABCD", hits)}
		self.assertEqual(ab_test.choose_winner(many(2, 3, 6, 4), "Opens"), "C")
		self.assertEqual(ab_test.choose_winner(many(2, 5, 5, 1), "Opens"), "B")
		self.assertEqual(ab_test.choose_winner(many(4, 4, 4, 4), "Opens"), "A")

	def test_versions_c_and_d_send_their_own_frozen_email(self):
		campaign = frappe._dict(custom_ab_enabled=1, custom_snapshot_subject="S", custom_snapshot_html="H",
			custom_ab_snapshot_subject="SB", custom_ab_snapshot_html="HB",
			custom_ab_snapshot_subject_c="SC", custom_ab_snapshot_html_c="HC", custom_ab_snapshot_html_d="HD")
		pick = lambda v: ab_test.variant_content(campaign, {"custom_ab_variant": v})
		self.assertEqual([pick("A"), pick("B"), pick("C"), pick("D")], [("S", "H"), ("SB", "HB"), ("SC", "HC"), ("S", "HD")])


class AbResultsTest(IntegrationTestCase):
	def test_sent_counts_survive_a_purged_email_queue_and_skip_unsent_rows(self):
		campaign = "ZZTEST-AB-" + frappe.generate_hash(length=8)
		statuses = ("Sent", "Bounced", "Skipped", "Queued", "Failed")
		for index, status in enumerate(statuses):
			# Raw insertion: no Email Queue row exists, as after a Log Settings purge.
			frappe.get_doc({"doctype": "Email Campaign", "name": f"{campaign}-{index}",
				"campaign_name": campaign, "custom_ab_phase": "Test", "custom_ab_variant": "A",
				"custom_email_queue": f"{campaign}-Q{index}", "custom_delivery_status": status,
				"custom_opened": 1}).db_insert()
		self.assertEqual(ab_test.results(campaign)["A"], {"sent": 2, "opened": 2, "clicked": 0})
