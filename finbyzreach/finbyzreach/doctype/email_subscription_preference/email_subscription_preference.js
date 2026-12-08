frappe.ui.form.on("Email Subscription Preference", {
	refresh(frm) {
		if (frm.is_new() || !["Pending", "Expired"].includes(frm.doc.status)) return;
		if (frm.doc.status === "Expired") {
			frm.dashboard.set_headline(__("The confirmation link expired on {0}. This address is not subscribed.", [frappe.datetime.str_to_user(frm.doc.confirmation_expires_on) || "?"]), "orange");
		}
		// The server needs the role and Write on this record.
		if (!frappe.user.has_role(["Marketing Manager", "System Manager"]) || !frm.has_perm("write")) return;
		frm.add_custom_button(__("Resend confirmation"), () => {
			frappe.call({method: "finbyzreach.subscription_preferences.language_choices", type: "GET"}).then(({message}) => {
				const options = (message || []).map(([value, label]) => ({value, label}));
				frappe.prompt([
					{fieldname: "language", fieldtype: "Select", label: __("Language of the email"), options, reqd: 1,
						default: frm.doc.language || (options[0] || {}).value},
				], async ({language}) => {
					const r = await frappe.call({method: "finbyzreach.subscription_preferences.resend_confirmation", type: "POST",
						args: {name: frm.doc.name, language}, freeze: true});
					frappe.show_alert({message: r.message === "Pending" ? __("Confirmation email sent") : __("Status: {0}", [__(r.message)]), indicator: "green"});
					frm.reload_doc();
				}, __("Resend confirmation"), __("Send"));
			});
		});
	},
});
