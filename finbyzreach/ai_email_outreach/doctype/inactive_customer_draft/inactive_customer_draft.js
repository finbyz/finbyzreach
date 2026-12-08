frappe.ui.form.on("Inactive Customer Draft", {
	refresh(frm) {
		if (frm.is_new() || !["Awaiting Approval", "Failed"].includes(frm.doc.status)) return;

		frm.dashboard.set_headline_alert(
			__("Nothing is sent until you approve. You can edit the subject and body first."),
			"orange"
		);

		const run = (method, confirm_text, freeze_message) => {
			frappe.confirm(confirm_text, () => {
				const save = frm.is_dirty() ? frm.save() : Promise.resolve();
				save.then(() =>
					frm.call({ method, doc: frm.doc, freeze: true, freeze_message }).then((r) => {
						const message = (r.message || {}).message;
						if (message) {
							frappe.show_alert({
								message,
								indicator: (r.message || {}).ok === false ? "red" : "green",
							});
						}
						frm.reload_doc();
					})
				);
			});
		};

		frm.add_custom_button(__("Approve & Send"), () =>
			run(
				"approve_and_send",
				__("Send this email to {0}? It carries the unsubscribe link.", [frm.doc.email]),
				__("Sending…")
			)
		).addClass("btn-primary");

		frm.add_custom_button(__("Reject"), () =>
			run("reject", __("Reject this email? It will not be sent."), __("Rejecting…"))
		);
	},
});
