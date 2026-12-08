frappe.ui.form.on("Email Template", {
	refresh(frm) {
		const can_design = frappe.user.has_role("Email Designer") || frappe.user.has_role("System Manager");
		if (frm.fields_dict.custom_builder_mode) frm.set_df_property("custom_builder_mode", "read_only", 1);
		const visual = frm.doc.custom_builder_mode === "Visual";
		if (!frm.is_new()) {
			frm.add_custom_button(__("View Campaign Report"), () => {
				frappe.route_options = { template: frm.doc.name };
				frappe.set_route("email-campaign-report");
			});
		}
		frm.set_df_property("response_html", "read_only", visual ? 1 : 0);
		// The builder saves into this email, so it needs the designer role and Write on this email.
		const can_edit_design = can_design && frm.has_perm("write");
		if (!frm.is_new() && can_edit_design) {
			frm.add_custom_button(__(visual ? "Open Visual Builder" : "Start Visual Builder"), () => {
				frappe.email_template_library.open_builder(frm.doc.name);
			}, __("Builder"));
		}
		// A master is a new record, so it needs Create on Email Template Master.
		if (!frm.is_new() && can_design && frappe.model.can_create("Email Template Master")) {
			frm.add_custom_button(__("Create Master from Email"), () => {
				frappe.email_template_library.create_master_from_email(frm.doc.name);
			}, __("Builder"));
		}
		if (!frm.is_new() && can_edit_design) {
			if (visual) {
				frm.add_custom_button(__("Switch to Raw HTML"), () => {
					frappe.confirm(__("Raw HTML mode unlocks the generated HTML for manual editing. The visual schema is retained for later use."), async () => {
						await frappe.call({ method: "finbyzreach.email_template_builder.api.switch_to_raw_html", args: { template_name: frm.doc.name, expected_modified: frm.doc.modified }, freeze: true });
						await frm.reload_doc();
					});
				}, __("Builder"));
			}
		}
	},
});
