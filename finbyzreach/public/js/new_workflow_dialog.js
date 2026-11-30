frappe.provide("frappe.megasol_marketing");

// WF-02: one "New workflow" dialog for Start > Create a workflow and Workflows > + New. The Desk form
// is not used, so every new workflow gets its draft and opens in the editor inside the same sidebar.
frappe.megasol_marketing.new_workflow = function (shell) {
    shell = shell || frappe.app?.sidebar?.current_module || "";
    frappe.prompt([
        {fieldname: "title", fieldtype: "Data", label: __("Name"), default: __("Untitled workflow")},
        {fieldname: "primary_doctype", fieldtype: "Select", label: __("Object type"), options: "Lead\nContact\nCustomer\nOpportunity\nSales Order", default: "Contact", reqd: 1},
        {fieldname: "folder", fieldtype: "Link", label: __("Folder"), options: "Automation Workflow Folder", description: __("Optional.")},
    ], async values => {
        const response = await frappe.call({method: "finbyzai.workflow_builder.api.create_workflow", type: "POST", args: {...values, title: values.title || __("Untitled workflow")}, freeze: true});
        if (response.message?.workflow) frappe.set_route("automation-workflow-designer", response.message.workflow, shell);
    }, __("New workflow"), __("Create draft"));
};
