frappe.ui.form.on("Customer", {
    refresh(frm) {
        // The research is saved into the Customer, so it needs Write on this Customer.
        if (!frm.has_perm("write")) return;
        frm.add_custom_button("Research", function () {
            frappe.call({
                method: "finbyzreach.api.customer.research_customer",
                freeze: true,
                freeze_message: __("Gethering Information..."),
                args: {
                    name: cur_frm.doc.name
                },
                callback: function (r) {
                    if (r.message) {
                        frm.refresh_fields()
                        frappe.msgprint("Research completed");
                        frm.reload_doc()
                    }
                }
            });
        })
    },
});