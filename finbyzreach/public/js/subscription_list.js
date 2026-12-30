// CS-07: subscription columns and "Filter by subscription" in the Lead and Contact lists.
// The fields are filled by finbyzreach/subscription_columns.py, as ";Marketing E-Mails;BIPV;".
(function () {
	const FIELDS = {Subscribed: "custom_subscribed_to", Unsubscribed: "custom_unsubscribed_from"};
	const pattern = (option) => `%;${option};%`;
	const formatter = (status) => (value) => {
		const escape = frappe.utils.escape_html;
		const names = String(value || "").split(";").filter(Boolean);
		const colour = status === "Subscribed" ? "green" : "gray";
		const pills = names.map((name) => {
			// Frappe splits data-filter on "," and "|", so such a name is shown without a click filter.
			const filter = /[,|]/.test(name) ? "" :
				` data-filter="${FIELDS[status]},like,${escape(pattern(name))}"`;
			return `<span class="indicator-pill no-indicator-dot ${colour}${filter ? " filterable" : ""}"${filter}>${escape(name)}</span>`;
		});
		return `<span class="ellipsis" title="${escape(names.join(", "))}">${pills.join(" ")}</span>`;
	};

	async function apply(list, doctype, option, status) {
		const filters = status === "Not subscribed"
			? [[doctype, FIELDS.Subscribed, "not like", pattern(option)]]
			: [[doctype, FIELDS[status], "like", pattern(option)]];
		for (const fieldname of Object.values(FIELDS)) await list.filter_area.remove(fieldname);
		await list.filter_area.add(filters);
	}

	function ask(list, doctype) {
		frappe.prompt([
			{fieldname: "option", fieldtype: "Link", options: "Subscription Topic", label: __("Mailing type or topic"), reqd: 1,
				get_query: () => ({filters: {disabled: 0, category: ["in", ["Mailing Type", "Topic"]]}})},
			{fieldname: "status", fieldtype: "Select", label: __("Status"), reqd: 1, default: "Subscribed",
				options: ["Subscribed", "Unsubscribed", "Not subscribed"],
				description: __("Uses the main email address. Not subscribed means everyone who is not subscribed, for whatever reason.")},
		], (values) => apply(list, doctype, values.option, values.status), __("Filter by subscription"), __("Apply"));
	}

	for (const doctype of ["Lead", "Contact"]) {
		const previous = frappe.listview_settings[doctype] || {};
		if (previous._subscriptionColumns) continue;
		frappe.listview_settings[doctype] = {
			...previous,
			_subscriptionColumns: true,
			formatters: {
				...previous.formatters,
				[FIELDS.Subscribed]: formatter("Subscribed"),
				[FIELDS.Unsubscribed]: formatter("Unsubscribed"),
			},
			onload(list) {
				previous.onload?.(list);
				if (!frappe.meta.has_field(doctype, FIELDS.Subscribed) || !frappe.model.can_read("Subscription Topic")) return;
				list.page.add_menu_item(__("Filter by subscription"), () => ask(list, doctype));
			},
		};
	}
})();
