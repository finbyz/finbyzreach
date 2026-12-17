// WF-09: workflow actions inside the Megasol Marketing Workflows list (Actions menu on the selected
// rows), so users do not have to open the technical Workflow Builder list for them.
frappe.provide("frappe.megasol_marketing");

frappe.megasol_marketing.workflow_list_actions = function (listview) {
    if (!listview || listview._workflow_actions_added || typeof listview.page?.add_action_item !== "function") return;
    listview._workflow_actions_added = true;
    const API = "finbyzai.workflow_builder.api.";
    const selected = () => listview.get_checked_items();
    const one = () => {
        const rows = selected();
        if (rows.length !== 1) { frappe.msgprint(__("Select exactly one workflow.")); return null; }
        return rows[0];
    };
    const envelope = (workflow_id, payload) => ({envelope: JSON.stringify({workflow_id, idempotency_key: frappe.utils.get_random(20), payload})});
    const done = message => { frappe.show_alert({message, indicator: "green"}); listview.refresh(); };
    const each = async (rows, label, fn) => {
        const failed = [];
        for (const row of rows) {
            try { await fn(row); } catch (error) { failed.push(row.title || row.name); }
        }
        if (failed.length) frappe.msgprint(__("{0} failed for: {1}", [label, failed.map(frappe.utils.escape_html).join(", ")]));
        else done(__("{0}: {1} workflow(s)", [label, rows.length]));
    };
    const setState = (status, label) => {
        const rows = selected();
        if (!rows.length) return frappe.msgprint(__("Select at least one workflow."));
        each(rows, label, row => frappe.call({method: API + "set_state", type: "POST", args: envelope(row.name, {status})}));
    };
    const moveTo = (rows, folder, label) => each(rows, label, row =>
        frappe.call({method: API + "set_workflow_folder", type: "POST", args: envelope(row.name, {folder})}));

    listview.page.add_action_item(__("Share…"), () => {
        const row = one();
        if (!row) return;
        frappe.prompt([
            {fieldname: "user", fieldtype: "Link", options: "User", label: __("User"), reqd: 1, filters: {enabled: 1, user_type: "System User"}},
            {fieldname: "access", fieldtype: "Select", label: __("Access"), options: [
                {value: "read", label: __("Can view")}, {value: "edit", label: __("Can edit")}, {value: "delete", label: __("Can edit and delete")}, {value: "none", label: __("Remove access")}], default: "read", reqd: 1},
        ], async values => {
            await frappe.call({method: API + "set_workflow_access", type: "POST", args: {workflow_id: row.name, user: values.user, access: values.access}});
            done(__("Access updated for {0}", [values.user]));
        }, __("Share {0}", [row.title || row.name]), __("Save"));
    });
    listview.page.add_action_item(__("Clone"), () => {
        const row = one();
        if (!row) return;
        frappe.prompt([{fieldname: "title", fieldtype: "Data", label: __("Name of the copy"), reqd: 1, default: __("Copy of {0}", [row.title || row.name])}], async values => {
            const {message} = await frappe.call({method: API + "clone_workflow", type: "POST", freeze: true, args: envelope(row.name, {title: values.title})});
            done(__("Copy created"));
            const name = message?.workflow || message?.workflow_id;
            if (name) frappe.set_route("automation-workflow-designer", name, frappe.app?.sidebar?.current_module || "");
        }, __("Clone workflow"), __("Create copy"));
    });
    // WF-09: a workflow can be found and renamed by its name; the AWF id never changes.
    listview.page.add_action_item(__("Rename…"), () => {
        const row = one();
        if (!row) return;
        frappe.prompt([{fieldname: "title", fieldtype: "Data", label: __("Name"), reqd: 1, default: row.title || row.name}], async values => {
            await frappe.call({method: API + "rename_workflow", type: "POST", args: envelope(row.name, {title: values.title})});
            done(__("Renamed to {0}", [frappe.utils.escape_html(values.title)]));
        }, __("Rename workflow"), __("Rename"));
    });
    listview.page.add_action_item(__("Pause"), () => setState("PAUSED", __("Paused")));
    listview.page.add_action_item(__("Resume"), () => setState("ACTIVE", __("Resumed")));
    listview.page.add_action_item(__("Disable"), () => {
        const rows = selected();
        if (!rows.length) return frappe.msgprint(__("Select at least one workflow."));
        frappe.confirm(__("Disable {0} workflow(s)? Records inside them stop and timers are cancelled. The history is kept.", [rows.length]),
            () => setState("DISABLED", __("Disabled")));
    });
    listview.page.add_action_item(__("Move to folder…"), () => {
        const rows = selected();
        if (!rows.length) return frappe.msgprint(__("Select at least one workflow."));
        frappe.prompt([{fieldname: "folder", fieldtype: "Link", options: "Automation Workflow Folder", label: __("Folder"), description: __("Leave empty for no folder.")}],
            values => moveTo(rows, values.folder || "", __("Moved")), __("Move to folder"), __("Move"));
    });
    // Archive = disable and move to the "Archive" folder. Moving it out of that folder restores it
    // (it stays disabled until it is resumed or published again).
    listview.page.add_action_item(__("Archive"), () => {
        const rows = selected();
        if (!rows.length) return frappe.msgprint(__("Select at least one workflow."));
        frappe.confirm(__("Archive {0} workflow(s)? They are disabled and moved to the folder Archive. The history is kept.", [rows.length]), () =>
            each(rows, __("Archived"), async row => {
                if (row.status !== "DISABLED" && row.status !== "DRAFT") {
                    await frappe.call({method: API + "set_state", type: "POST", args: envelope(row.name, {status: "DISABLED"})});
                }
                await frappe.call({method: API + "set_workflow_folder", type: "POST", args: envelope(row.name, {folder: "Archive"})});
            }));
    });
};
