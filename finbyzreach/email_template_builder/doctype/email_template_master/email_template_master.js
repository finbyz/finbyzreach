frappe.ui.form.on("Email Template Master", {
	refresh(frm) {
		if (frm.is_new()) return;

		// The builder saves into this master, so it needs Write on it.
		if (frm.has_perm("write")) {
			frm.add_custom_button(__("Open Visual Builder"), () => {
				frappe.email_template_library.open_builder(frm.doc.name, "Email Template Master");
			}, __("Builder"));
		}

		// Creates a new Email Template.
		if (frappe.model.can_create("Email Template")) {
			frm.add_custom_button(__("Create Email from Master"), () => {
				frappe.email_template_library?.create_from_master(frm.doc.name, frm.doc.subject);
			}, __("Builder"));
		}

		if (frappe.model.can_create("Email Template Folder")) {
			frm.add_custom_button(__("New Folder"), () => {
				frappe.email_template_library.choose_master({ initial_action: "folder" });
			}, __("Library"));
		}
	},
});
