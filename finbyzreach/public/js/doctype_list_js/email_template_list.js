frappe.listview_settings["Email Template"] = frappe.listview_settings["Email Template"] || {};

(function () {
	frappe.listview_settings["Email Template"].get_form_link = function (doc) {
		if (frappe.user.has_role("Email Designer") || frappe.user.has_role("System Manager")) {
			return `/app/email-template-builder/${encodeURIComponent(doc.name)}/${encodeURIComponent("Email Template")}/${encodeURIComponent(frappe.app?.sidebar?.current_module || "")}`;
		}
		return `/app/email-template/${encodeURIComponent(doc.name)}`;
	};
	const existing_onload = frappe.listview_settings["Email Template"].onload;

	function can_design_email() {
		return frappe.user.has_role("Email Designer") || frappe.user.has_role("System Manager");
	}

	function open_builder(template_name) {
		frappe.email_template_library.open_builder(template_name);
	}

	function show_ai_create_dialog(template_doctype) {
		// Frappe passes the click event to a button handler, so a bare reference
		// would arrive here as an Event rather than a doctype name. Sending that
		// on to frappe.call makes jQuery.param throw "Illegal invocation", which
		// leaves the freeze overlay up for ever.
		if (typeof template_doctype !== "string" || !template_doctype) {
			template_doctype = "Email Template";
		}
		const is_master = template_doctype === "Email Template Master";
		const sample_prompts = [
			{ label: __("Product Launch"), text: "Product launch announcement with hero banner, headline, 3 feature columns, and a prominent 'Get Started' CTA button." },
			{ label: __("Welcome / Onboarding"), text: "Warm welcome email for new customers with an introduction, 3 quick-start steps, helpful resources, and support contact." },
			{ label: __("Monthly Newsletter"), text: "Company newsletter featuring top monthly highlights, a featured customer story, upcoming events, and social media links." },
			{ label: __("Special Offer / Promo"), text: "Limited-time promotional email with an eye-catching discount banner, urgency headline, product showcase, and 'Claim Discount' button." },
		];

		const dialog = new frappe.ui.Dialog({
			title: __(is_master ? "Build Master Template with AI ✨" : "Build Email Template with AI ✨"),
			fields: [
				{
					fieldname: "prompt_desc",
					fieldtype: "HTML",
					options: `<p style="margin:0 0 10px; color:var(--text-muted); font-size:12px;">
						${__("Describe the email you want to build. AI will design the full layout, write persuasive copy, generate visuals, and open the visual builder.")}
					</p>`,
				},
				{
					fieldname: "prompt",
					fieldtype: "Small Text",
					label: __("What kind of email do you want to build?"),
					reqd: 1,
					placeholder: __("e.g. Modern welcome email for MegaSol Solar Solutions introducing our services, with solar benefits in 3 columns and a CTA button to schedule a consultation."),
				},
				{
					fieldname: "sample_chips_html",
					fieldtype: "HTML",
				},
				{
					fieldname: "details_section",
					fieldtype: "Section Break",
					label: __("Template Details (Optional)"),
					collapsible: 1,
					collapsed: 1,
				},
				{
					fieldname: "template_name",
					fieldtype: "Data",
					label: template_doctype === "Email Template Master" ? __("Template name") : __("Email name"),
					description: __("Leave blank to auto-generate from your prompt."),
				},
				{
					fieldname: "subject",
					fieldtype: "Data",
					label: __("Subject line"),
					description: __("Leave blank to auto-generate from your prompt."),
				},
			],
			primary_action_label: __("Generate & Open Builder ✨"),
			primary_action() {
				const values = dialog.get_values();
				if (!values || !values.prompt) return;

				frappe.call({
					method: "finbyzreach.email_template_builder.ai.create_template_with_ai",
					args: {
						prompt: values.prompt,
						template_name: values.template_name || "",
						subject: values.subject || "",
						template_doctype,
					},
					freeze: true,
					freeze_message: __("Generating your design…"),
					callback(response) {
						const message = response.message || {};
						if (!message.name || !message.route) return;
						dialog.hide();
						frappe.show_alert({
							message: __("Created '{0}'! Opening builder...", [message.name]),
							indicator: "green",
						});
						window.location.href = message.route;
					},
				});
			},
		});

		dialog.show();

		// Render quick suggestion chips
		const $wrapper = dialog.fields_dict.sample_chips_html.$wrapper;
		$wrapper.empty();
		const $chips = $('<div style="display:flex; flex-wrap:wrap; gap:6px; margin: 4px 0 10px;"></div>');
		sample_prompts.forEach((chip) => {
			const $btn = $(`<button type="button" class="btn btn-xs btn-default" style="border-radius:12px; font-size:11px;">${chip.label}</button>`);
			$btn.on("click", () => {
				dialog.set_value("prompt", chip.text);
			});
			$chips.append($btn);
		});
		$wrapper.append($('<small class="text-muted" style="display:block; margin-bottom:4px; font-size:11px;">Quick prompt ideas:</small>')).append($chips);
	}

	frappe.provide("frappe.email_template_builder");
	frappe.email_template_builder.show_ai_create_dialog = show_ai_create_dialog;

	// EM-40: status and where used of the emails on screen. They describe the campaigns and
	// workflows that use an email, so they are fetched once per page and added to each row.
	const STATUS_COLOURS = {Draft: "gray", Scheduled: "blue", "Preparing Audience": "blue", Sending: "orange", Paused: "orange",
		Completed: "green", Failed: "red", Cancelled: "gray", "In workflow": "purple"};
	// The two columns that carry no information on this list (Builder Mode is always "Visual", Response
	// is empty) show the status and where the email is used. Rows and their layout are left untouched.
	const STATUS_COLUMN = "custom_builder_mode", USED_COLUMN = "response";
	function relabel_columns(listview) {
		[[STATUS_COLUMN, __("Status")], [USED_COLUMN, __("Used in")]].forEach(([fieldname, label]) => {
			const $label = listview.$result.find(`.list-row-head .list-row-col[data-fieldname="${fieldname}"]`).find("span, .ellipsis").first();
			if ($label.length) $label.text(label);
		});
	}
	function show_usage(listview) {
		relabel_columns(listview);
		const rows = listview.$result.find(".list-row-container").toArray()
			.map((el) => ({el: $(el), name: $(el).find(".list-row-checkbox").attr("data-name")})).filter((row) => row.name);
		if (!rows.length) return;
		frappe.call({
			method: "finbyzreach.email_template_builder.languages.email_usage", type: "POST", args: {template_names: JSON.stringify(rows.map((row) => row.name))},
		}).then(({message}) => {
			rows.forEach(({el, name}) => {
				const usage = (message || {})[name];
				if (!usage) return;
				const status = usage.status
					? `<span class="indicator-pill ${STATUS_COLOURS[usage.status] || "gray"}">${frappe.utils.escape_html(__(usage.status))}</span>`
					: `<span class="text-muted">${__("Not used yet")}</span>`;
				const titles = usage.used_in.map((u) => u.title);
				const used = titles.join(", ");
				el.find(`.list-row-col[data-fieldname="${STATUS_COLUMN}"]`).html(status);
				el.find(`.list-row-col[data-fieldname="${USED_COLUMN}"]`)
					.html(`<span class="text-muted">${frappe.utils.escape_html(used)}</span>`).attr("title", used);
			});
		});
	}
	function show_sendings(listview) {
		const marketing = frappe.megasol_marketing;
		if (!marketing?.menu_button || !listview.$result) return;
		const column = (type, value) => $("<div>").addClass("list-row-col " + type).append(value);
		listview.$result.find(".list-row-head .list-header-subject").each((_index, header) => {
			if ($(header).children(".mm-email-send-time").length) return;
			$(header).append(column("mm-email-send-time", $("<span>").text(__("Send time"))), column("mm-email-menu"));
		});
		const rows = listview.$result.find(".list-row-container").toArray().map(element => {
			const $element = $(element);
			return {name: $element.find(".list-row-checkbox").attr("data-name"), $row: $element.find(".list-row .level-left").first()};
		}).filter(({name, $row}) => name && $row.length);
		if (!rows.length) return;
		for (const {$row} of rows) {
			$row.children(".mm-email-send-time,.mm-email-menu").remove();
			$row.append(column("mm-email-send-time", $("<span>").text("—")), column("mm-email-menu"));
		}
		return frappe.call({method: "finbyzreach.marketing_actions.email_sendings", type: "POST", args: {
			template_names: JSON.stringify(rows.map(row => row.name)),
		}}).then(({message}) => {
			for (const {name, $row} of rows) {
				const sending = message?.[name];
				if (!$row[0].isConnected) continue;
				const time = sending?.send_time ? frappe.datetime.str_to_user(sending.send_time.slice(0, 16)) : "—";
				$row.children(".mm-email-send-time").text(time);
				const actions = [{label: __("Open email"), action: () => {
					window.location.href = frappe.listview_settings["Email Template"].get_form_link({name});
				}}];
				if (sending) actions.push({label: __("Open sending"), action: () => marketing.go(marketing.studio_url(sending.campaign))});
				if (sending?.can_duplicate) actions.push({label: __("Duplicate sending"), action: () => marketing.duplicate_campaign(sending.campaign)});
				const labels = marketing.campaign_action_labels();
				for (const action of sending?.actions || []) {
					actions.push({label: labels[action], danger: action === "cancel", action: () => marketing.campaign_action(sending.campaign, action, () => listview.refresh())});
				}
				const $button = $(marketing.menu_button(__("Sending actions")));
				$button.on("click", event => {
					event.preventDefault();
					event.stopPropagation();
					marketing.row_menu(event.currentTarget, actions);
				});
				$row.children(".mm-email-menu").empty().append($button);
			}
		});
	}
	frappe.listview_settings["Email Template"].refresh = function (listview) {
		show_usage(listview);
		show_sendings(listview);
	};

	function selected_emails(listview) {
		const names = listview.get_checked_items().map((row) => row.name);
		if (!names.length) frappe.msgprint(__("Select at least one email first."));
		return names;
	}

	frappe.listview_settings["Email Template"].primary_action = function () {
		const open = () => frappe.megasol_marketing.go(frappe.megasol_marketing.studio_url());
		if (frappe.megasol_marketing?.studio_url) return open();
		return frappe.require("/assets/finbyzreach/js/email_workspace.js", open);
	};

	function set_create_button(listview) {
		if (!listview.can_create || frappe.boot.read_only) return;
		// A site translation renames "Email Template" to "Emails", which made Frappe's label read "Add Emails".
		listview.page.set_primary_action(
			{label: __("New Email"), short_label: __("New")},
			() => frappe.listview_settings["Email Template"].primary_action(),
			"plus"
		);
	}

	frappe.listview_settings["Email Template"].onload = function (listview) {
		if (existing_onload) existing_onload(listview);
		if (!listview._create_button_relabelled && typeof listview.set_primary_action === "function") {
			listview._create_button_relabelled = true;
			const original = listview.set_primary_action.bind(listview);
			listview.set_primary_action = function () { original(); set_create_button(listview); };
			set_create_button(listview);
		}
		frappe.reach_folder_sidebar.setup(listview);
		frappe.require([
			"/assets/finbyzreach/css/email_workspace.css",
			"/assets/finbyzreach/js/email_workspace.js",
		], () => {
			frappe.email_workspace?.mount(listview.page, "emails");
			if (listview.$result) show_sendings(listview);
		});
		// EM-40: sending status (draft, scheduled, sending, sent) as a filter and a badge.
		if (!listview._sending_status_filter && typeof listview.page.add_inner_button === "function") {
			listview._sending_status_filter = true;
			let request_id = 0;
			const apply = async status => {
				const current_request = ++request_id;
				// Keep the current filter until the lookup succeeds. Ignore responses
				// from earlier selections, including when All e-mails was clicked.
				const names = status
					? (await frappe.call({method: "finbyzreach.email_status.emails_by_sending_status", args: {status}})).message || []
					: [];
				if (current_request !== request_id) return;
				listview.start = 0;
				await listview.filter_area.remove("name");
				if (current_request !== request_id) return;
				if (!status) return listview.refresh();
				return listview.filter_area.add([["Email Template", "name", "in", names.length ? names : ["__none__"]]]);
			};
			// Toolbar buttons, not a header field: Frappe would filter a header field on a real column.
			const group = __("Sending status");
			listview.page.add_inner_button(__("All e-mails"), () => apply(""), group);
			for (const status of ["Draft", "Scheduled", "Sending", "Paused", "Completed", "Cancelled", "Failed"]) {
				listview.page.add_inner_button(__(status), () => apply(status), group);
			}
		}
		if (!listview._email_row_actions_added && typeof listview.page.add_action_item === "function") {
			listview._email_row_actions_added = true;
			// EM-41: duplicate (one or several) and move to a folder, from the row selection.
			listview.page.add_action_item(__("Duplicate"), async () => {
				const names = selected_emails(listview);
				for (const name of names) {
					await frappe.call({method: "finbyzreach.email_template_builder.languages.duplicate_email", type: "POST", args: {template_name: name}, freeze: true});
				}
				if (names.length) { frappe.show_alert({message: __("{0} email(s) duplicated", [names.length]), indicator: "green"}); listview.refresh(); }
			});
			listview.page.add_action_item(__("Move to folder…"), () => {
				const names = selected_emails(listview);
				if (!names.length) return;
				frappe.prompt([{fieldname: "folder", fieldtype: "Link", options: "Email Folder", label: __("Folder"), description: __("Leave empty for “No folder”.")}], async (values) => {
					const {message} = await frappe.call({method: "finbyzreach.email_template_builder.languages.move_emails_to_folder", type: "POST",
						args: {template_names: JSON.stringify(names), folder: values.folder || ""}, freeze: true});
					frappe.show_alert({message: __("{0} email(s) moved", [message.moved]), indicator: "green"});
					listview.refresh();
				}, __("Move to folder"), __("Move"));
			});
		}
		if (!can_design_email() || listview._visual_builder_actions_added) return;

		listview.page.add_action_item(__("Open Visual Builder"), () => {
			const selected = listview.get_checked_items();
			if (!selected.length) {
				frappe.msgprint(__("Select an email first."));
				return;
			}
			open_builder(selected[0].name);
		});
		listview.page.add_action_item(__("Create Master from Email"), () => {
			const selected = listview.get_checked_items();
			if (!selected.length) {
				frappe.msgprint(__("Select an email first."));
				return;
			}
			frappe.email_template_library.create_master_from_email(selected[0].name);
		});
        listview.page.add_action_item(__("Add language version…"), () => {
            const selected = listview.get_checked_items();
            if (selected.length !== 1) return frappe.msgprint(__("Select one email first."));
            frappe.prompt([
                {fieldname:"language", fieldtype:"Select", options:frappe.megasol_marketing.language_options(), label:__("New language"), reqd:1},
                {fieldname:"new_name", fieldtype:"Data", label:__("Email name"), reqd:1},
                {fieldname:"master_name", fieldtype:"Link", options:"Email Template Master", label:__("Start from master (optional)"), description:__("Leave empty to copy the existing version's content.")}
            ], async values => {
                const {message} = await frappe.call({method:"finbyzreach.email_template_builder.languages.add_language_version", type:"POST", args:{template_name:selected[0].name, ...values}});
                open_builder(message.name);
            }, __("Add language version"));
        });
		listview._visual_builder_actions_added = true;
	};
})();

(() => {
    const doctype = "Email Template";
    if (frappe.builder_list_navigation) {
        frappe.builder_list_navigation.setup(doctype);
    } else {
        // An already-open Desk session may not have the new boot asset yet.
        const onload = frappe.listview_settings[doctype].onload;
        frappe.listview_settings[doctype].onload = function (listview) {
            frappe.require("/assets/finbyzreach/js/builder_list_navigation.js", () => {
                frappe.builder_list_navigation.setup(doctype);
                frappe.builder_list_navigation.mount(listview);
            });
            return onload?.call(this, listview);
        };
    }
})();
