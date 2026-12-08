from datetime import datetime
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import UnitTestCase

from finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio import (
	_campaign_values,
	_audience_context,
	_campaign_for_studio,
	_frozen_preview_response,
	_frozen_recipient_preview_rows,
	_customer_preview_rows,
	_lead_names,
	_preview_response,
	_parse_payload,
	_resolved_studio_audience,
	_like_prefix,
	autosave_campaign,
	create_campaign,
	search_people,
	get_bootstrap,
	preview_email,
	send_test,
)


class TestEmailCampaignStudio(UnitTestCase):
	def test_saved_segment_email_groups_survive_missing_client_payload(self):
		segment = frappe._dict(segment_type="Static", audience_doctype="Customer",
			static_leads_json='["CUST-1"]', exclude_email_groups_json='["Excluded Group"]')
		segment.check_permission = lambda permission: None
		with patch("finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_doc",
			return_value=segment), \
			patch("finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.email_marketing.validate_lead_filter_groups",
			return_value="[]"), \
			patch("finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.email_marketing.validate_excluded_email_groups",
			side_effect=lambda value: frappe.parse_json(value)):
			context = _audience_context("[]", segment_name="Saved", audience_doctype="Customer")
		self.assertEqual(context.email_groups, ["Excluded Group"])

	def test_customer_preview_batches_labels(self):
		rows = [frappe._dict(lead=f"CUST-{i}", contact=f"CONT-{i}", email=f"p{i}@example.com")
			for i in range(1000)]
		def labels(doctype, filters, **kwargs):
			return [frappe._dict(name=name, **({"customer_name": name} if doctype == "Customer"
				else {"full_name": name})) for name in filters["name"][1]]
		with patch("finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_list",
			side_effect=labels) as get_list:
			result = _customer_preview_rows(rows, 1000)
		self.assertEqual(len(result), 1000)
		self.assertEqual(get_list.call_count, 2)

	def test_invalid_json_is_reported_as_campaign_validation(self):
		with self.assertRaises(frappe.ValidationError):
			_parse_payload("{invalid")

		with self.assertRaises(frappe.ValidationError):
			_audience_context("[invalid")

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_list",
		return_value=[frappe._dict(name="LEAD-1", lead_name="Ada", company_name="Example")],
	)
	def test_frozen_recipient_rows_query_lead_with_valid_call_shape(self, get_list):
		rows = _frozen_recipient_preview_rows(
			[frappe._dict(recipient="LEAD-1", custom_recipient_email="ada@example.com")],
			10,
		)

		self.assertEqual(rows[0].email_id, "ada@example.com")
		get_list.assert_called_once_with(
			"Lead",
			filters={"name": ["in", ["LEAD-1"]]},
			fields=["name", "lead_name", "company_name"],
			limit=10,
		)

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.now_datetime",
		return_value=datetime(2026, 7, 22, 10, 0, 0),
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._system_to_studio_datetime",
		return_value=datetime(2026, 7, 22, 10, 5, 0),
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._campaign_for_studio",
		return_value=None,
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_list",
		side_effect=[[], []],
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._check_permission"
	)
	def test_bootstrap_has_no_application_delivery_limits(
		self, _permission, _get_list, _campaign, _std, _now
	):
		result = get_bootstrap()

		self.assertNotIn("delivery_limits", result)

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.email_marketing.decorate_campaign_links",
		return_value='<p><a href="https://example.com/?utm_source=newsletter">Hello Ada</a></p>',
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.render_campaign_snapshot",
		return_value=frappe._dict(subject="Hello Ada", html="<p>Hello Ada</p>"),
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.get_campaign_snapshot",
		return_value=frappe._dict(
			mode="Visual",
			subject="Hello {{ doc.lead_name }}",
			preheader="",
			html="<p>Hello {{ doc.lead_name }}</p>",
		),
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_doc"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._check_permission"
	)
	def test_email_preview_renders_without_queuing_mail(
		self, _permission, get_doc, _snapshot, render, decorate
	):
		lead = frappe._dict(name="LEAD-1", lead_name="Ada")
		lead.check_permission = MagicMock()
		get_doc.return_value = lead

		result = preview_email(
			payload=frappe.as_json(
				{
					"campaign_title": "Preview Campaign",
					"email_template": "Visual Welcome",
					"utm_source": "newsletter",
					"utm_medium": "email",
				}
			),
			sample_lead=lead.name,
		)

		self.assertEqual(result["subject"], "Hello Ada")
		self.assertIn("utm_source=newsletter", result["html"])
		self.assertEqual(result["frozen"], 0)
		lead.check_permission.assert_called_once_with("read")
		render.assert_called_once()
		decorate.assert_called_once()

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_doc"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._check_permission"
	)
	def test_frozen_email_preview_never_falls_back_to_browser_content(
		self, _permission, get_doc
	):
		lead = frappe._dict(name="LEAD-1", lead_name="Ada")
		lead.check_permission = MagicMock()
		campaign = frappe._dict(
			name="Damaged Frozen Campaign",
			custom_broadcast_status="Scheduled",
			custom_snapshot_subject="",
			custom_snapshot_html="",
		)
		campaign.check_permission = MagicMock()
		get_doc.side_effect = [lead, campaign]

		with self.assertRaises(frappe.ValidationError):
			preview_email(
				payload=frappe.as_json(
					{
						"source_campaign": campaign.name,
						"email_template": "Manipulated Browser Template",
					}
				),
				sample_lead=lead.name,
			)

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._frozen_recipient_preview_rows"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._query_count"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._frozen_audience_query"
	)
	def test_frozen_preview_reads_scheduled_recipients_not_live_filters(
		self, frozen_audience_query, query_count, preview_rows
	):
		campaign = frappe._dict(
			name="Frozen Campaign",
			custom_broadcast_status="Completed",
			custom_candidate_count=12,
			custom_eligible_count=10,
			custom_excluded_count=2,
			custom_subscription_topic="Product Updates",
		)

		recipient = MagicMock()
		recipient.custom_batch_number = 1
		base_query = MagicMock()
		eligible_query = MagicMock()
		excluded_query = MagicMock()
		reason_query = MagicMock()
		topic_query = MagicMock()

		frozen_audience_query.return_value = (base_query, recipient, "")
		# base_query.where() is called for eligible (batch > 0), excluded (batch == 0),
		# then topic opt-outs (custom_excluded_reason == topic reason).
		base_query.where.side_effect = [eligible_query, excluded_query, topic_query]
		excluded_query.where.return_value = reason_query
		query_count.side_effect = [10, 2, 1]

		for query in (eligible_query, excluded_query, reason_query, topic_query):
			query.select.return_value = query
			query.orderby.return_value = query
			query.offset.return_value = query
			query.limit.return_value = query
			query.groupby.return_value = query

		eligible_query.run.return_value = [
			frappe._dict(recipient="LEAD-3", custom_contact=None, custom_recipient_email="three@example.com"),
			frappe._dict(recipient="LEAD-4", custom_contact=None, custom_recipient_email="four@example.com"),
		]
		excluded_query.run.return_value = []
		reason_query.run.return_value = [frappe._dict(custom_excluded_reason="Lead unsubscribed", count=2)]
		topic_query.run.return_value = []

		preview_rows.side_effect = lambda rows, _limit, _audience=None: [row.recipient for row in rows]

		result = _frozen_preview_response(campaign, eligible_page=2, eligible_page_length=2)

		self.assertEqual(result["eligible_samples"], ["LEAD-3", "LEAD-4"])
		self.assertEqual(result["eligible_count"], 10)
		self.assertEqual(result["excluded_reasons"], {"Lead unsubscribed": 2})
		self.assertEqual(result["frozen"], 1)
		self.assertEqual(len(base_query.where.call_args_list), 3)
		self.assertEqual(query_count.call_args_list[0].args[0], eligible_query)
		self.assertEqual(query_count.call_args_list[1].args[0], excluded_query)

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.email_marketing.test_recipient_exclusion",
		return_value="Unsubscribed from topic Frozen Topic",
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_doc"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._check_permission"
	)
	def test_frozen_test_uses_saved_topic_not_browser_payload(
		self, _permission, get_doc, recipient_exclusion
	):
		campaign = frappe._dict(
			name="Frozen Campaign",
			custom_broadcast_status="Scheduled",
			custom_subscription_topic="Frozen Topic",
		)
		campaign.check_permission = MagicMock()
		get_doc.return_value = campaign

		with self.assertRaises(frappe.ValidationError):
			send_test(
				payload=frappe.as_json(
					{
						"source_campaign": campaign.name,
						"subscription_topic": "Manipulated Topic",
					}
				),
				recipient="optout@example.com",
				sample_lead="LEAD-1",
			)

		recipient_exclusion.assert_called_once_with(
			"optout@example.com", "Frozen Topic", "Lead"
		)

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.email_marketing.test_recipient_exclusion",
		return_value="Contact unsubscribed",
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_doc"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._check_permission"
	)
	def test_frozen_customer_test_uses_saved_audience_before_suppression(
		self, permission, get_doc, recipient_exclusion
	):
		campaign = frappe._dict(
			name="Frozen Customer Campaign",
			custom_broadcast_status="Scheduled",
			custom_audience_doctype="Customer",
			custom_subscription_topic="Updates",
		)
		campaign.check_permission = MagicMock()
		get_doc.return_value = campaign

		with self.assertRaises(frappe.ValidationError):
			send_test(
				payload=frappe.as_json({
					"source_campaign": campaign.name,
					"audience_doctype": "Lead",
					"subscription_topic": "Manipulated Topic",
				}),
				recipient="optout@example.com",
				sample_lead="CUST-1",
			)

		permission.assert_called_once_with("email", "Customer")
		recipient_exclusion.assert_called_once_with(
			"optout@example.com", "Updates", "Customer"
		)

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.email_marketing.test_recipient_exclusion",
		return_value="Unsubscribed from topic Product Updates",
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._check_permission"
	)
	def test_send_test_cannot_bypass_recipient_suppression(
		self, _check_permission, _recipient_exclusion
	):
		with self.assertRaises(frappe.ValidationError):
			send_test(
				payload=frappe.as_json({"subscription_topic": "Product Updates"}),
				recipient="optout@example.com",
				sample_lead="LEAD-1",
			)

	@patch(
		"finbyzreach.email_marketing.frappe.get_meta"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_list"
	)
	def test_audience_query_is_distinct_for_child_table_joins(self, get_list, get_meta):
		get_list.return_value = ["LEAD-1"]
		meta = MagicMock()
		meta.istable = False
		meta.fields = [MagicMock(fieldname="email_id", fieldtype="Data")]
		get_meta.return_value = meta

		self.assertEqual(
			_lead_names('[ ["Lead", "email_id", "is", "set"] ]'),
			["LEAD-1"],
		)
		self.assertTrue(get_list.call_args.kwargs["distinct"])

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.email_marketing.resolve_campaign_audience",
		return_value=[],
	)
	def test_empty_resolved_filter_remains_a_valid_zero_recipient_preview(self, resolve_audience):
		context = frappe._dict(
			include_filters_json='[["Lead","email_id","=","missing@example.com"]]',
			exclude_filters_json="[]",
			email_groups=[],
			include_leads=[],
			exclude_leads=[],
		)

		result = _resolved_studio_audience(context, "Product Updates")

		self.assertEqual(result, [])
		campaign = resolve_audience.call_args.args[0]
		self.assertEqual(campaign.custom_lead_filters_json, context.include_filters_json)
		self.assertEqual(campaign.custom_exclude_filters_json, context.exclude_filters_json)

	def test_preview_response_reports_eligibility_reasons(self):
		response = _preview_response(
			[
				frappe._dict(lead="LEAD-1", eligible=True, reason=None),
				frappe._dict(lead="LEAD-2", eligible=False, reason="Lead unsubscribed"),
				frappe._dict(lead="LEAD-3", eligible=False, reason="Missing or invalid email"),
			]
		)
		self.assertEqual(response["candidate_count"], 3)
		self.assertEqual(response["eligible_count"], 1)
		self.assertEqual(response["excluded_count"], 2)
		self.assertEqual(response["excluded_reasons"]["Lead unsubscribed"], 1)
		self.assertEqual(response["eligible_page"], 1)
		self.assertEqual(response["eligible_total_pages"], 1)

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._lead_preview_rows"
	)
	def test_preview_response_paginates_eligible_leads(self, preview_rows):
		resolved = [
			frappe._dict(lead=f"LEAD-{index:03}", eligible=True, reason=None)
			for index in range(1, 26)
		]
		preview_rows.side_effect = lambda names, _limit: names

		response = _preview_response(
			resolved, eligible_page=2, eligible_page_length=10
		)

		self.assertEqual(response["eligible_page"], 2)
		self.assertEqual(response["eligible_page_length"], 10)
		self.assertEqual(response["eligible_total_pages"], 3)
		self.assertEqual(response["eligible_samples"], [f"LEAD-{index:03}" for index in range(11, 21)])

		capped = _preview_response(resolved, eligible_page_length=5000)
		self.assertEqual(capped["eligible_page_length"], 1000)

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_list"
	)
	def test_preview_response_identifies_topic_unsubscribed_leads(self, get_list):
		get_list.return_value = [
			frappe._dict(
				name="LEAD-2",
				lead_name="Topic Opt-out",
				company_name="Example AG",
				email_id="optout@example.com",
			)
		]
		response = _preview_response(
			[
				frappe._dict(
					lead="LEAD-2",
					eligible=False,
					reason="Globally unsubscribed",
					topic_unsubscribed=True,
				)
			],
			"Product Updates",
		)

		self.assertEqual(response["topic_unsubscribed_count"], 1)
		self.assertEqual(response["topic_unsubscribed_samples"][0].name, "LEAD-2")
		self.assertEqual(response["topic_unsubscribed_more"], 0)
		self.assertEqual(
			get_list.call_args.kwargs["filters"], {"name": ["in", ["LEAD-2"]]}
		)

	def test_campaign_values_apply_safe_delivery_defaults(self):
		context = frappe._dict(
			include_filters_json='[["Lead","status","=","Lead"]]',
			exclude_filters_json="[]",
			email_groups=[],
		)
		values = _campaign_values(
			frappe._dict(
				campaign_title="Studio Launch",
				email_template="Welcome",
				subscription_topic="Product Updates",
				email_account="Marketing",
				start_date="2026-07-21",
				start_time="10:00:00",
				send_monday=1,
			),
			context,
		)
		self.assertEqual(values["doctype"], "Campaign")
		self.assertEqual(values["custom_batch_size"], 100)
		self.assertEqual(values["custom_repeat_every"], 1)
		self.assertEqual(values["custom_repeat_unit"], "Hours")
		self.assertEqual(values["custom_subscription_topic"], "Product Updates")
		self.assertEqual(values["custom_utm_source"], "newsletter")
		self.assertEqual(values["custom_utm_medium"], "email")
		self.assertNotIn("time_zone", values)

	def test_campaign_values_store_preview_counts_for_delivery_validation(self):
		context = frappe._dict(
			include_filters_json='[["Lead","status","=","Lead"]]',
			exclude_filters_json="[]",
			email_groups=[],
		)
		values = _campaign_values(
			frappe._dict(
				campaign_title="Studio Launch",
				start_date="2026-07-21",
				start_time="10:00:00",
				batch_size=100,
			),
			context,
			require_ready=False,
			preview={"candidate_count": 1, "eligible_count": 1, "excluded_count": 0},
		)

		self.assertEqual(values["custom_candidate_count"], 1)
		self.assertEqual(values["custom_eligible_count"], 1)
		self.assertEqual(values["custom_excluded_count"], 0)
		self.assertEqual(values["custom_batch_count"], 1)

	def test_campaign_values_preserve_invalid_delivery_inputs_for_validation(self):
		context = frappe._dict(
			include_filters_json='[["Lead","email_id","is","set"]]',
			exclude_filters_json="[]",
			email_groups=[],
		)

		values = _campaign_values(
			frappe._dict(
				campaign_title="Studio Launch",
				start_date="2026-07-21",
				start_time="10:00:00",
				batch_size=0,
				repeat_every=0,
				repeat_unit="Weeks",
			),
			context,
			require_ready=False,
		)

		self.assertEqual(values["custom_batch_size"], 0)
		self.assertEqual(values["custom_repeat_every"], 0)
		self.assertEqual(values["custom_repeat_unit"], "Weeks")

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_doc"
	)
	def test_campaign_for_studio_returns_existing_campaign_values(self, get_doc):
		campaign = frappe._dict(
			name="Existing Studio Campaign",
			campaign_name="Existing Studio Campaign",
			custom_broadcast_status="Draft",
			custom_email_template="Welcome",
			custom_studio_email_setup='{"email_language":"fr","email_folder":"New folder","template_source":"Other template…","master_template":"French master","send_now":1}',
			custom_subject_override="Subject",
			custom_subscription_topic="Product Updates",
			custom_content_topic="News",
			custom_email_account="Marketing",
			custom_sender_name="Megasol",
			custom_reply_to="reply@example.com",
			custom_lead_filters_json='[["Lead","email_id","is","set"]]',
			custom_exclude_filters_json='[["Lead","unsubscribed","=",1]]',
			custom_exclude_email_groups_json='["Suppression"]',
			custom_start_on="2026-07-21 10:30:00",
			custom_batch_size=50,
			custom_repeat_every=2,
			custom_repeat_unit="Hours",
			custom_restrict_sending_window=1,
			custom_window_start="09:00:00",
			custom_window_end="17:00:00",
			custom_enable_open_tracking=1,
			custom_enable_click_tracking=0,
			custom_utm_source="campaign",
			custom_utm_medium="email",
			custom_send_monday=1,
			custom_send_tuesday=0,
			custom_send_wednesday=1,
			custom_send_thursday=0,
			custom_send_friday=1,
			custom_send_saturday=0,
			custom_send_sunday=0,
			check_permission=MagicMock(),
		)
		campaign.has_permission = MagicMock(return_value=True)
		get_doc.return_value = campaign

		with patch(
			"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._system_to_studio_datetime",
			return_value=datetime(2026, 7, 21, 10, 30),
		) as convert:
			result = _campaign_for_studio("Existing Studio Campaign")

		convert.assert_called_once_with("2026-07-21 10:30:00")
		self.assertEqual(result["name"], "Existing Studio Campaign")
		self.assertEqual(result["content_topic"], "News")
		self.assertEqual(result["email_language"], "fr")
		self.assertEqual(result["email_folder"], "New folder")
		self.assertEqual(result["master_template"], "French master")
		self.assertEqual(result["send_now"], 1)
		self.assertEqual(result["filters"], [["Lead", "email_id", "is", "set"]])
		self.assertEqual(result["exclude_email_groups"], ["Suppression"])
		self.assertEqual(result["start_date"], "2026-07-21")
		self.assertEqual(result["start_time"], "10:30:00")
		self.assertEqual(result["enable_click_tracking"], 0)
		campaign.check_permission.assert_called_once_with("read")
		self.assertTrue(result["editable"])
		campaign.has_permission.return_value = False
		campaign.custom_start_on = None
		self.assertFalse(_campaign_for_studio(campaign.name)["editable"])

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._ensure_utm_campaign"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.email_marketing.schedule_campaign"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_doc"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._campaign_values"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._preview_response"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._resolved_studio_audience"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._audience_context"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._check_permission"
	)
	def test_schedule_creates_one_core_campaign_without_hidden_segment(
		self,
		_check_permission,
		audience_context,
		resolved_audience,
		preview_response,
		campaign_values,
		get_doc,
		schedule_campaign,
		_ensure_utm_campaign,
	):
		audience_context.return_value = frappe._dict(
			include_filters_json='[["Lead","status","=","Lead"]]',
			exclude_filters_json="[]",
			email_groups=["Blacklist"],
			include_leads=["LEAD-1"],
			exclude_leads=[],
		)
		resolved_audience.return_value = [frappe._dict(lead="LEAD-1", eligible=True)]
		preview_response.return_value = {
			"candidate_count": 1,
			"eligible_count": 1,
			"excluded_count": 0,
			"excluded_reasons": {},
			"eligible_samples": [],
		}
		campaign_values.return_value = {"doctype": "Campaign", "campaign_name": "Studio Launch"}
		campaign = MagicMock()
		campaign.name = "Studio Launch"
		campaign.insert.return_value = campaign
		get_doc.return_value = campaign

		with patch(
			"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.email_marketing.validate_schedule_preflight"
		) as preflight:
			result = create_campaign(payload="{}", launch="schedule")

		preflight.assert_called_once_with(campaign)
		self.assertEqual(result["status"], "Queued for scheduling")
		self.assertTrue(result["created"])
		self.assertEqual(result["route"], ["Form", "Campaign", "Studio Launch"])
		self.assertEqual(get_doc.call_count, 1)
		schedule_campaign.assert_called_once_with(campaign_name=campaign.name)

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._ensure_utm_campaign"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.email_marketing.schedule_campaign"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_doc"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._campaign_values"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._preview_response"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._resolved_studio_audience"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._audience_context"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._check_permission"
	)
	def test_save_existing_campaign_updates_in_place(
		self,
		_check_permission,
		audience_context,
		resolved_audience,
		preview_response,
		campaign_values,
		get_doc,
		schedule_campaign,
		_ensure_utm_campaign,
	):
		audience_context.return_value = frappe._dict(
			include_filters_json='[["Lead","status","=","Lead"]]',
			exclude_filters_json="[]",
			email_groups=[],
		)
		resolved_audience.return_value = [frappe._dict(lead="LEAD-1", eligible=True)]
		preview_response.return_value = {"eligible_count": 1}
		campaign_values.return_value = {
			"doctype": "Campaign",
			"campaign_name": "Updated Studio Campaign",
			"custom_email_template": "Welcome",
		}
		campaign = frappe._dict(
			name="Existing Studio Campaign",
			custom_broadcast_status="Draft",
			set=MagicMock(),
			save=MagicMock(),
			check_permission=MagicMock(),
		)
		get_doc.return_value = campaign

		result = create_campaign(
			payload=frappe.as_json({"source_campaign": "Existing Studio Campaign"}),
			launch="draft",
		)

		self.assertEqual(result["campaign"], "Existing Studio Campaign")
		self.assertFalse(result["created"])
		self.assertEqual(result["status"], "Draft")
		get_doc.assert_called_once_with("Campaign", "Existing Studio Campaign", for_update=True)
		campaign.check_permission.assert_called_once_with("write")
		campaign.set.assert_any_call("campaign_name", "Updated Studio Campaign")
		campaign.save.assert_called_once()
		schedule_campaign.assert_not_called()

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._ensure_utm_campaign"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio.frappe.get_doc"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._preview_response",
		return_value={"eligible_count": 0},
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._resolved_studio_audience",
		return_value=[],
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._audience_context"
	)
	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._check_permission"
	)
	def test_draft_can_be_saved_before_audience_and_content_are_complete(
		self, _permission, audience_context, _resolved, _preview, get_doc, _ensure_utm_campaign
	):
		audience_context.return_value = frappe._dict(
			include_filters_json="[]",
			exclude_filters_json="[]",
			email_groups=[],
			include_leads=[],
			exclude_leads=[],
		)
		campaign = MagicMock()
		campaign.name = "Early Draft"
		campaign.insert.return_value = campaign
		get_doc.return_value = campaign

		result = create_campaign(
			payload=frappe.as_json({"campaign_title": "Early Draft"}),
			launch="draft",
		)

		self.assertEqual(result["status"], "Draft")
		self.assertIsNone(result["preview"])
		self.assertFalse(audience_context.call_args.kwargs["require_filters"])
		values = get_doc.call_args.args[0]
		self.assertIsNone(values["custom_email_template"])
		self.assertIsNone(values["custom_subscription_topic"])

	@patch(
		"finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._check_permission"
	)
	def test_create_campaign_rejects_unknown_launch_action(self, _check_permission):
		with self.assertRaises(frappe.ValidationError):
			create_campaign(payload="{}", launch="unexpected")

	def test_workflow_composer_needs_no_campaign_or_recipient_access(self):
		def permission(doctype, ptype="read", throw=False):
			allowed = doctype == "Email Template" and ptype == "write"
			if throw and not allowed:
				raise frappe.PermissionError
			return allowed

		module = "finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio"
		with patch(module + ".frappe.has_permission", side_effect=permission), \
			patch(module + ".frappe.get_list") as get_list, \
			patch(module + "._campaign_for_studio", return_value=None), \
			patch(module + "._system_to_studio_datetime", side_effect=lambda value: value):
			result = get_bootstrap()
		self.assertTrue(result["workflow_only"])
		self.assertEqual(result["email_accounts"], [])
		self.assertEqual(result["email_groups"], [])
		get_list.assert_not_called()

	def test_contact_only_campaign_creator_can_open_composer(self):
		def permission(doctype, ptype="read", throw=False):
			return (doctype, ptype) in {("Campaign", "create"), ("Contact", "read")}

		module = "finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio"
		with patch(module + ".frappe.has_permission", side_effect=permission), \
			patch(module + "._campaign_for_studio", return_value=None), \
			patch(module + "._system_to_studio_datetime", side_effect=lambda value: value):
			result = get_bootstrap()
		self.assertFalse(result["workflow_only"])

	def test_composer_denies_user_without_campaign_or_email_edit_access(self):
		def permission(doctype, ptype="read", throw=False):
			if throw:
				raise frappe.PermissionError
			return False

		module = "finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio"
		with patch(module + ".frappe.has_permission", side_effect=permission), \
			patch("finbyzreach.permission_messages.build_message", return_value="Not permitted"), \
			patch(module + ".frappe.get_list") as get_list:
			with self.assertRaises(frappe.PermissionError):
				get_bootstrap()
		get_list.assert_not_called()


class TestStudioRacesAndSearch(UnitTestCase):
	def test_search_pattern_is_a_prefix_and_wildcards_stay_literal(self):
		self.assertEqual(_like_prefix("anna"), "anna%")
		self.assertEqual(_like_prefix("100%_x"), "100\\%\\_x%")
		self.assertFalse(_like_prefix("a").startswith("%"))

	def test_people_search_never_uses_a_leading_wildcard(self):
		seen = []

		def get_list(doctype, **kwargs):
			seen.append(kwargs)
			return []

		for doctype in ("Lead", "Customer", "Contact"):
			with patch("finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio._check_permission"), \
				patch.object(frappe, "get_list", side_effect=get_list):
				search_people(doctype, "Mu")
		patterns = [cond[2] for kwargs in seen for cond in kwargs["or_filters"]]
		self.assertTrue(patterns)
		self.assertTrue(all(pattern == "Mu%" for pattern in patterns), patterns)
		self.assertEqual(search_people.__name__, "search_people")
		self.assertEqual(search_people("Lead", "M"), [])

	def test_two_quick_saves_of_a_new_draft_do_not_end_in_a_database_error(self):
		module = "finbyzreach.finbyzreach.page.email_campaign_studio.email_campaign_studio"
		doc = MagicMock()
		doc.insert.side_effect = frappe.DuplicateEntryError("Campaign", "Draft A", Exception("dup"))
		with patch(f"{module}._check_permission"), patch(f"{module}._audience_context", return_value={}), \
			patch(f"{module}._campaign_values", return_value={"doctype": "Campaign", "campaign_name": "Draft A"}), \
			patch(f"{module}._campaign_title_available", return_value=True), \
			patch(f"{module}._ensure_utm_campaign"), \
			patch.object(frappe, "get_doc", return_value=doc), \
			patch.object(frappe, "db", new_callable=MagicMock):
			result = autosave_campaign({"audience_doctype": "Lead"})
		self.assertFalse(result["saved"])
		self.assertIn("not unique", result["message"])
