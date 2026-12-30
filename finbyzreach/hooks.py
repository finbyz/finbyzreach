app_name = "finbyzreach"

# Keep sms: and similar links as they are when Frappe builds an email (see utils/relative_urls.py).
from finbyzreach.utils import relative_urls  # noqa: F401,E402

app_title = "Finbyzreach"
app_publisher = "Finbyz Tech Pvt Ltd"
app_description = "AI-Powered Follow-ups and Smart Email Outreach"
app_email = "info@finbyz.tech"
app_license = "MIT"
required_apps = ["finbyzai"]
add_to_apps_screen = [
    {
        "name": app_name,
        "logo": "/assets/finbyzreach/images/logo.jpg",
        "title": app_title,
        "route": "/desk",
        "has_permission": "finbyzreach.app_permission.check_app_permission",
    }
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
app_include_css = [
    "/assets/finbyzreach/css/subscription_preferences.css?v=20261119.1",
    "/assets/finbyzreach/css/segments.css?v=20261207.1",
    "/assets/finbyzreach/css/folder_sidebar.css?v=20261126.3",
    "/assets/finbyzreach/css/email_workspace.css?v=20261130.2",
]
after_request = ["finbyzreach.subscription_embed.set_subscription_embed_policy"]
# Records which mail app opened a campaign mail (coarse; see open_tracking.py).
before_request = ["finbyzreach.open_tracking.before_request"]
app_include_js = [
    "/assets/finbyzreach/js/form_route_guard.js?v=20261208.1",
    "/assets/finbyzreach/js/manual_workflow_start.js?v=20261130.2",
    "/assets/finbyzreach/js/builder_list_navigation.js?v=20261210.1",
    "/assets/finbyzreach/js/subscription_preferences.js?v=20261208.1",
    "/assets/finbyzreach/js/email_builder_composer.js?v=20261229.1",
    "/assets/finbyzreach/js/email_template_library.js?v=20261216.1",
    "/assets/finbyzreach/js/email_template_quick_entry.js?v=20261207.1",
    "/assets/finbyzreach/js/segment_membership.js?v=20261201.2",
    "/assets/finbyzreach/js/segment_library.js?v=20261130.1",
    "/assets/finbyzreach/js/folder_sidebar.js?v=20261114.3",
    "/assets/finbyzreach/js/email_workspace.js?v=20261210.1",
]

# include js, css files in header of web template
# web_include_css = "/assets/finbyzreach/css/finbyzreach.css"
# web_include_js = "/assets/finbyzreach/js/finbyzreach.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "finbyzreach/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# SEG-32: pickers of Reach Segment never offer archived segments.
standard_queries = {
    "Reach Segment": "finbyzreach.segments.search_segments",
}

# include js in doctype views
doctype_js = {
    "Contact": "public/js/contact.js",
    "Customer": "public/js/customer.js",
    "Lead": "public/js/lead.js",
    "Email Template": "public/js/doctype_js/email_template.js",
    "Campaign": "public/js/doctype_js/campaign.js",
    "Email Campaign": "public/js/doctype_js/email_campaign.js",
}
doctype_list_js = {
    "Form": "public/js/doctype_list_js/form_list.js",
    "Automation Workflow": "public/js/doctype_list_js/automation_workflow_list.js",
    "Email Template": "public/js/doctype_list_js/email_template_list.js",
    "Email Template Master": "public/js/doctype_list_js/email_template_master_list.js",
    "Lead": ["public/js/segment_list.js", "public/js/opt_in_list.js", "public/js/workflow_start_list.js", "public/js/subscription_list.js"],
    "Contact": ["public/js/segment_list.js", "public/js/opt_in_list.js", "public/js/workflow_start_list.js", "public/js/subscription_list.js"],
    "Customer": ["public/js/segment_list.js", "public/js/opt_in_list.js", "public/js/workflow_start_list.js"],
    "Opportunity": "public/js/segment_list.js",
    "Sales Order": "public/js/segment_list.js",
    "Campaign": "public/js/doctype_list_js/campaign_list.js",
}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
jinja = {
	"methods": [
		"finbyzreach.email_template_builder.tokens.ebv",
		"finbyzreach.segments.is_segment_member",
	],
	"filters": [
		"finbyzreach.email_template_builder.tokens.email_builder_safe_url",
		"finbyzreach.email_template_builder.tokens.email_builder_text",
		"finbyzreach.email_template_builder.tokens.ebt",
	]
}

# Installation
# ------------

# before_install = "finbyzreach.install.before_install"
after_install = "finbyzreach.install.after_install"
extend_bootinfo = "finbyzreach.boot.extend_bootinfo"

after_migrate = [
    "finbyzreach.email_template_builder.languages.sync_language_options",
    "finbyzreach.install.setup_email_template_library",
    "finbyzreach.email_roles.ensure_email_roles",
    "finbyzreach.finbyzreach.doctype.reach_segment_folder.reach_segment_folder.setup_segment_folders",
]

# Uninstallation
# ------------

# before_uninstall = "finbyzreach.uninstall.before_uninstall"
# after_uninstall = "finbyzreach.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "finbyzreach.utils.before_app_install"
# after_app_install = "finbyzreach.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "finbyzreach.utils.before_app_uninstall"
# after_app_uninstall = "finbyzreach.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "finbyzreach.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# Segment and folder access uses Frappe's native DocType and role permissions.

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

extend_doctype_class = {
    "Email Queue": ["finbyzreach.consent.ConsentQueueMixin"],
	"Campaign": [
		"finbyzreach.email_marketing.CampaignEmailBroadcastMixin",
	],
	"Email Campaign": [
		"finbyzreach.email_marketing.EmailCampaignBroadcastMixin",
	],
}

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
    "Email Subscription Preference": {
        "on_update": ["finbyzreach.segment_automation.capture_change", "finbyzreach.subscription_columns.preference_changed"],
        "after_delete": "finbyzreach.subscription_columns.preference_changed",
    },
    "Subscription Topic": {"on_update": "finbyzreach.subscription_columns.option_changed"},
    "Email Template": {"validate": "finbyzreach.email_template_builder.languages.validate_metadata"},
    "Email Builder Component": {"on_update": "finbyzreach.email_template_builder.shared_sections.propagate_component_change"},
    "Communication": {
        "after_insert": [
            "finbyzreach.doc_events.communication.after_insert",
            "finbyzreach.email_marketing.communication_after_insert",
        ],
        # on_change also runs after insert, so it covers new rows on its own.
        "on_change": "finbyzreach.consent.capture_delivery_failure",
        "after_delete": "finbyzreach.consent.sync_soft_bounce_recipients",
    },
    "File": {
        "after_insert": "finbyzreach.email_template_builder.realtime.on_file_after_insert"
    },
    "Lead": {
        # CS-07: subscription columns of the list, for the primary email address.
        "before_save": "finbyzreach.subscription_columns.set_on_record",
        "on_update": ["finbyzreach.segment_automation.capture_change"],
        "after_delete": ["finbyzreach.segment_automation.capture_change"],
    },
    "Contact": {
        # CS-07: subscription columns of the list, for the primary email address.
        "before_save": "finbyzreach.subscription_columns.set_on_record",
        "on_update": ["finbyzreach.segment_automation.capture_change"],
        "after_delete": ["finbyzreach.segment_automation.capture_change"],
        "validate": ["finbyzreach.segment_automation.validate_main_customer"],
    },
    "Customer": {
        "on_update": ["finbyzreach.segment_automation.capture_change", "finbyzreach.segment_automation.capture_customer_change"],
        "after_delete": ["finbyzreach.segment_automation.capture_change", "finbyzreach.segment_automation.capture_customer_change"],
    },
    "Automation Workflow": {
        "on_update": ["finbyzreach.segment_automation.capture_publication"],
    },
    "Opportunity": {
        "on_update": ["finbyzreach.segment_automation.capture_change", "finbyzreach.segment_automation.capture_related_change"],
        "after_delete": ["finbyzreach.segment_automation.capture_change", "finbyzreach.segment_automation.capture_related_change"],
        "on_cancel": ["finbyzreach.segment_automation.capture_change", "finbyzreach.segment_automation.capture_related_change"],
    },
    "Sales Order": {
        "on_update": ["finbyzreach.segment_automation.capture_change", "finbyzreach.segment_automation.capture_related_change"],
        "after_delete": ["finbyzreach.segment_automation.capture_change", "finbyzreach.segment_automation.capture_related_change"],
        "on_cancel": ["finbyzreach.segment_automation.capture_change", "finbyzreach.segment_automation.capture_related_change"],
    },
    # Quotations are a connected object in segment filters (briefing: linked quotations).
    "Quotation": {
        "on_update": ["finbyzreach.segment_automation.capture_related_change"],
        "after_delete": ["finbyzreach.segment_automation.capture_related_change"],
        "on_cancel": ["finbyzreach.segment_automation.capture_related_change"],
    },
    # SEG-13: address fields (country ...) are segment filters for Lead, Contact and Customer.
    "Address": {
        "on_update": ["finbyzreach.segment_automation.capture_address_change"],
        "after_delete": ["finbyzreach.segment_automation.capture_address_change"],
    },
    "Email Tracking Event": {
        "after_insert": ["finbyzreach.segment_automation.capture_activity", "finbyzreach.record_timeline.log_email_event"],
    },
    "Contrast Engagement Event": {
        "after_insert": ["finbyzreach.segment_automation.capture_activity"],
    },
    "Tracker Pageview": {
        "after_insert": ["finbyzreach.segment_automation.capture_activity"],
    },
    "Tracker Conversion": {
        "after_insert": ["finbyzreach.segment_automation.capture_activity"],
    },
}


# Scheduled Tasks
# ---------------

scheduler_events = {
    "all": [
        "finbyzreach.email_marketing.dispatch_due_marketing_batches",
        "finbyzreach.email_marketing.sync_marketing_email_statuses",
        "finbyzreach.campaign_preparation.recover_preparations",
        "finbyzreach.segment_automation.enqueue_changes",
        "finbyzreach.segment_snapshots.recover",
        "finbyzreach.email_marketing.flush_dirty_campaign_metrics",
        "finbyzreach.campaign_metrics.reconcile_campaign_metrics",
        "finbyzreach.ab_test.decide_due_tests",
    ],
    "daily": [
        "finbyzreach.segment_automation.refresh_time_segments",
        "finbyzreach.segment_history.sample_all",
        "finbyzreach.subscription_preferences.expire_pending_confirmations",
        "finbyzreach.subscription_columns.rebuild",
        "finbyzreach.mailgun.expire_event_receipts",
    ],
    # "hourly": [
    # 	"finbyzreach.tasks.hourly"
    # ],
    # "weekly": [
    # 	"finbyzreach.tasks.weekly"
    # ],
    # "monthly": [
    # 	"finbyzreach.tasks.monthly"
    # ],
    "cron": {
        "*/10 * * * *": [
            "finbyzreach.tasks.every_10_min.enqueue_outbound_emails.enqueue_outbound_emails",
        ],
        "00 16 * * *": ["finbyzreach.tasks.every_4PM.smart_followup.run_followup_job"],
    }
}

# Testing
# -------

# before_tests = "finbyzreach.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "finbyzreach.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "finbyzreach.task.get_dashboard_data"
# }

override_doctype_dashboards = {
    "Campaign": "finbyzreach.campaign_dashboard.get_data",
}

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

ignore_links_on_delete = [
    "Reach Segment Member",
    "Reach Segment Exclusion",
    "Reach Segment Snapshot Row",
    "Reach Segment Membership Event",
    "Reach Segment Size Sample",
]

# Request Events
# ----------------
# before_request = ["finbyzreach.utils.before_request"]
# after_request = ["finbyzreach.utils.after_request"]

# Job Events
# ----------
# before_job = ["finbyzreach.utils.before_job"]
# after_job = ["finbyzreach.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"finbyzreach.auth.validate"
# ]

website_route_rules = [
    {"from_route": "/builder/<path:app_path>", "to_route": "builder"},
]


fixtures = [
    {
        "doctype": "Role",
        "filters": {"name": ["in", ["Social Media Manager"]]}
    },
    {
        "doctype": "Custom Field",
        # "Email Template Builder" is the visual builder's own module (app_name
        # finbyzreach, distinct from the "Finbyzreach" module) and previously
        # was not in this filter, so the builder's own core fields on Email
        # Template (custom_builder_mode, custom_builder_schema, ...) were never
        # exported - a fresh install of this app would create the doctype
        # without them.
        "filters": [
            ["module", "in", ["Finbyzreach", "Email Template Builder"]]
        ]
    },
    {
        # Only the agents actually read by ai.py's _generator_agent() /
        # _rewrite_agent(). "Email Builder Rewrite", "Email Builder Row
        # Rewrite" and "Email Builder Image Generator" exist in this database
        # but nothing in the codebase references them; fixturing them would
        # ship unused config as if it were load-bearing.
        #
        # These reference an LLM record (agent.llm) by name. Importing this
        # fixture on a site that lacks a matching LLM / LLM Provider record
        # will fail that link validation - it is not exported here, since
        # LLM Provider carries the provider API key.
        "doctype": "AI Agent",
        "filters": [
            ["name", "in", ["Email Builder Generator", "Email Builder Copilot", "Email Builder Row Copilot"]]
        ]
    }
]

# One-shot AI jobs that run as Flow Agents
flow_agents = [
	"finbyzreach.flow_jobs.company_research.agents",
	"finbyzreach.flow_jobs.lead_follow_up.agents",
	"finbyzreach.flow_jobs.person_research.agents",
]
