frappe.listview_settings["Automation Workflow"] = frappe.listview_settings["Automation Workflow"] || {};

(() => {
    const settings = frappe.listview_settings["Automation Workflow"];
    const previous = settings.onload;
    settings.onload = function (listview) {
        previous?.(listview);
        // WF-02: the button says "New workflow", not the technical "Add Automation Workflow". The
        // list sets its button again on every refresh, so the label is set after each of those. Frappe's
        // list view has no setting for this label (list_view.js builds it from "Add {0}"), so the method
        // is wrapped, and only when it exists: if a Frappe release renames it, the default label stays.
        if (!listview._new_workflow_label && typeof listview.set_primary_action === "function") {
            listview._new_workflow_label = true;
            const setPrimary = listview.set_primary_action.bind(listview);
            listview.set_primary_action = function () {
                setPrimary();
                if (!this.can_create || frappe.boot.read_only || !this.page.btn_primary?.length) return;
                this.page.set_primary_action(
                    {label: __("New workflow"), short_label: __("New"), options: this.get_create_options?.()},
                    () => settings.primary_action(), "plus");
            };
            listview.set_primary_action();
        }
        frappe.require([
            "/assets/finbyzreach/css/folder_sidebar.css",
            "/assets/finbyzreach/js/folder_sidebar.js",
        ], () => frappe.reach_folder_sidebar?.setup(listview));
        // WF-09: Share, Clone, Pause, Resume, Disable, Move to folder and Archive in the Actions menu.
        frappe.require("/assets/finbyzreach/js/workflow_list_actions.js", () => frappe.megasol_marketing.workflow_list_actions(listview));
    };
    settings.add_fields = [...new Set([...(settings.add_fields || []), "status", "title", "folder"])];
    // WF-02: + New opens the same dialog as Start > Create a workflow, not the Desk form.
    settings.primary_action = () => frappe.require("/assets/finbyzreach/js/new_workflow_dialog.js", () => frappe.megasol_marketing.new_workflow());
    settings.get_form_link = doc => {
        const sidebar = frappe.app?.sidebar?.current_module || "";
        return `/app/automation-workflow-designer/${encodeURIComponent(doc.name)}/${encodeURIComponent(sidebar)}`;
    };
})();

(() => {
    const doctype = "Automation Workflow";
    if (frappe.builder_list_navigation) {
        frappe.builder_list_navigation.setup(doctype);
    } else {
        // An already-open Desk session may not have the new boot asset yet.
        const onload = frappe.listview_settings[doctype].onload;
        frappe.listview_settings[doctype].onload = function (listview) {
            frappe.require("/assets/finbyzreach/js/builder_list_navigation.js", () => {
                frappe.builder_list_navigation.setup(doctype);
                frappe.builder_list_navigation.mount(listview);
            });
            return onload?.call(this, listview);
        };
    }
})();
