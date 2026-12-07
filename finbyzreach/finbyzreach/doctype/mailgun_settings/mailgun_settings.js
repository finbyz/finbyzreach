frappe.ui.form.on("Mailgun Settings", {
	refresh(frm) {
		frm.doc.webhook_url = `${window.location.origin}/api/method/finbyzreach.mailgun.webhook`;
		frm.refresh_field("webhook_url");
		frm.dashboard.clear_comment();
		frm.dashboard.add_comment(
			__("Without this, a campaign only shows Sent (the mail server accepted it). With it, Delivered, Bounced and Spam come from Mailgun."),
			"blue",
			true
		);
	},
});
