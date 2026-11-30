frappe.provide("frappe.megasol_marketing");

// WF-02: one "New workflow" dialog for Start > Create a workflow and Workflows > + New. The Desk form
// is not used, so every new workflow gets its draft and opens in the editor inside the same sidebar.
frappe.megasol_marketing.new_workflow = function (shell) {
    shell = shell || frappe.app?.sidebar?.current_module || "";
    frappe.prompt([
        {fieldname: "title", fieldtype: "Data", label: __("Name"), default: __("Untitled workflow")},
        {fieldname: "primary_doctype", fieldtype: "Select", label: __("Object type"), options: "Lead\nContact\nCustomer\nOpportunity\nSales Order", default: "Contact", reqd: 1},
        {fieldname: "folder", fieldtype: "Link", label: __("Folder"), options: "Automation Workflow Folder", description: __("Optional.")},
        // WF-02: start from a blank workflow or from a saved workflow template of the same object type.
        {fieldname: "template", fieldtype: "Link", label: __("Start from template"), options: "Automation Workflow Template",
            description: __("Optional. Leave empty to start from a blank workflow."),
            get_query: () => ({filters: {primary_doctype: cur_dialog?.get_value("primary_doctype") || "Contact"}})},
    ], async values => {
        const title = values.title || __("Untitled workflow");
        const response = values.template
            ? await frappe.call({method: "finbyzai.workflow_builder.api.create_workflow_from_template", type: "POST", freeze: true,
                args: {envelope: JSON.stringify({idempotency_key: frappe.utils.get_random(20), payload: {id: values.template, title, folder: values.folder || ""}})}})
            : await frappe.call({method: "finbyzai.workflow_builder.api.create_workflow", type: "POST", args: {title, primary_doctype: values.primary_doctype, folder: values.folder}, freeze: true});
        if (response.message?.workflow) frappe.set_route("automation-workflow-designer", response.message.workflow, shell);
    }, __("New workflow"), __("Create draft"));
};
