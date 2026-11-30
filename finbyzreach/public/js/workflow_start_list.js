// WF-04: "Start workflow…" in the Actions menu of the Lead, Contact and Customer lists.
// Runs after the DocType's own list settings (doctype_list_js), like segment_list.js.
for (const doctype of ["Lead", "Contact", "Customer"]) {
    frappe.manual_workflow_start?.setup_list?.(doctype);
}
