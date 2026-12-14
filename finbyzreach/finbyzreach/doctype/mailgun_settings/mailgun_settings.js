frappe.ui.form.on("Mailgun Settings", {
	refresh(frm) {
		frm.dashboard.clear_comment();
		frm.dashboard.add_comment(
			__("Without this, a campaign only shows Sent (the mail server accepted it). With it, Delivered, Bounced and Spam come from Mailgun. Add one row per Mailgun account or domain, then copy each row's Webhook URL into that domain's webhooks in Mailgun."),
			"blue",
			true
		);
		if (frm.is_dirty() || !(frm.doc.accounts || []).length) return;
		frm.add_custom_button(__("Copy Webhook URLs"), () => {
			const lines = (frm.doc.accounts || [])
				.filter((row) => row.enabled && row.webhook_url)
				.map((row) => `${row.email_account}${row.mailgun_domain ? " (" + row.mailgun_domain + ")" : ""}: ${row.webhook_url}`);
			frappe.utils.copy_to_clipboard(lines.join("\n"));
		});
	},
});

frappe.ui.form.on("Mailgun Webhook Account", {
	accounts_add(frm, cdt, cdn) {
		frappe.model.set_value(cdt, cdn, "webhook_url", __("Save to get this row's URL"));
	},
});
