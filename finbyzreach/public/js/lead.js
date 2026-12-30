frappe.ui.form.on("Lead", {
    setup() {
        // Research runs in a background job. One listener serves the Lead and Customer forms.
        frappe.realtime.off("company_research_done");
        frappe.realtime.on("company_research_done", finbyzreach_research_done);
    },
    refresh(frm) {
        if (frm.fields_dict.custom_subscriptions) frm.set_df_property("custom_subscriptions", "hidden", 1);
        if (frm.fields_dict.custom_unsubscribe_topics) frm.set_df_property("custom_unsubscribe_topics", "hidden", 1);
        window.finbyzreachPreferences?.render(frm);
        // The research is saved into the Lead, so it needs Write on this Lead.
        if (!frm.has_perm("write")) return;
        frm.add_custom_button("Research", function () {
            frappe.call({
                method: "finbyzreach.api.lead.research_lead",
                freeze: true,
                freeze_message: __("Gathering information..."),
                args: {
                    name: frm.doc.name
                },
                callback: function (r) {
                    if (!r.message) return;
                    // A site override may research at once and answer with the result.
                    if (!("queued" in r.message)) {
                        finbyzreach_research_done({ doctype: frm.doctype, name: frm.doc.name });
                        return;
                    }
                    frappe.show_alert({
                        message: r.message.queued
                            ? __("Research started. This form reloads when it is done, in about a minute.")
                            : __("Research is already running for this record."),
                        indicator: "blue"
                    }, 10);
                }
            });
        }, __("AI"));
    },
});

function finbyzreach_research_done(data) {
    const frm = cur_frm;
    if (data.error) {
        frappe.msgprint({
            title: __("Research failed for {0}", [data.name]),
            message: frappe.utils.escape_html(data.error),
            indicator: "red"
        });
        return;
    }
    const open_here = frm && frm.doctype === data.doctype && frm.doc.name === data.name;
    if (open_here && frm.is_dirty()) {
        frappe.msgprint(__("Research completed. This form has unsaved changes: reload it before you save."));
        return;
    }
    if (open_here) frm.reload_doc();
    frappe.show_alert({ message: __("Research completed for {0}", [data.name]), indicator: "green" }, 7);
}
