frappe.ui.form.on("Mailgun Settings", {
	refresh(frm) {
		frm.dashboard.clear_comment();
		frm.dashboard.add_comment(
			__("Without this, a campaign only shows Sent (the mail server accepted it). With it, Delivered, Bounced and Spam come from Mailgun. Add one row per Mailgun account or domain, then use each row's Copy button and paste its Webhook URL into that domain's webhooks in Mailgun."),
			"blue",
			true
		);
		// Events switched on with no account row: every event from Mailgun is refused.
		const active = (frm.doc.accounts || []).some((row) => row.enabled);
		if (frm.doc.enabled && !active) {
			frm.set_intro(
				__("Mailgun events are on but no account is listed, so every event from Mailgun is refused. Add a row with the Email Account and its Webhook Signing Key."),
				"red"
			);
		} else {
			frm.set_intro("");
		}
	},
});

frappe.ui.form.on("Mailgun Webhook Account", {
	accounts_add(frm, cdt, cdn) {
		// Duplicate in the grid also fires this event, with the copied row's key still in place. The key
		// and URL belong to the original row, so clear them; the server gives the new row its own on save.
		frappe.model.set_value(cdt, cdn, {
			webhook_key: "",
			webhook_url: __("Save to get this row's URL"),
		});
	},
	copy_webhook_url(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (row.__islocal || !row.webhook_key) {
			frappe.msgprint(__("Save Mailgun Settings first, then copy this row's Webhook URL."));
			return;
		}
		frappe.utils.copy_to_clipboard(row.webhook_url);
	},
});
