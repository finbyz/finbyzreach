frappe.listview_settings["Reach Segment"] = {
    filters: [["archived", "=", 0]],
    add_fields: ["member_count", "segment_type", "audience_doctype", "folder", "last_definition_change", "last_definition_changed_by", "owner", "creation"],
    hide_name_column: true,
    // SEG-29: one search bar for the segment name; the ID filter would only duplicate it.
    hide_name_filter: true,
    // SEG-33: one dialog for name, type, folder and description before the filters.
    primary_action() {
        frappe.reach_segment_library.create_segment({ folder: cur_list?.get_filter_value?.("folder") || "" });
    },
    async onload(list) {
        frappe.reach_folder_sidebar.setup(list);
        await list.setup_columns([
            {fieldname:"name",label:__("Name"),width:240}, {fieldname:"member_count"}, {fieldname:"segment_type"},
            {fieldname:"audience_doctype"}, {fieldname:"last_definition_change"},
            {fieldname:"last_definition_changed_by"}, {fieldname:"owner",label:__("Created by")},
            {fieldname:"creation",label:__("Created on")}
        ]);
        // SEG-28: "creation" is not a DocField, so Frappe printed the raw value with microseconds.
        for (const column of list.columns || []) {
            if (column.df?.fieldname === "creation") column.df = {...column.df, fieldtype: "Datetime"};
        }
        list.refresh();
        // SEG-30 / SEG-32: bulk actions on the selected segments, and a way to reach archived ones.
        const run = async (method, args, done) => {
            const names = list.get_checked_items(true);
            if (!names.length) return frappe.msgprint(__("Select one or more segments first."));
            const {message} = await frappe.call({method: "finbyzreach.segments." + method, type: "POST", args: {names, ...args}});
            const failed = message?.failed || [];
            if (message?.done?.length) frappe.show_alert({message: done(message.done.length), indicator: "green"});
            if (failed.length) {
                frappe.msgprint({title: __("Some segments were not changed"), indicator: "orange",
                    message: failed.map(row => `<b>${frappe.utils.escape_html(row.name)}</b>: ${frappe.utils.escape_html(row.reason)}`).join("<br>")});
            }
            list.clear_checked_items?.();
            list.refresh();
        };
        if (frappe.model.can_write("Reach Segment")) {
            list.page.add_actions_menu_item(__("Move to folder"), () => {
                frappe.prompt({fieldname: "folder", fieldtype: "Link", options: "Reach Segment Folder", label: __("Folder"),
                    description: __("Clear this field to move the segments to Without Folder.")},
                values => run("move_segments_to_folder", {folder: values.folder || ""}, count => __("{0} segments moved", [count])),
                __("Move to folder"), __("Move"));
            }, true);
            list.page.add_actions_menu_item(__("Archive"), () => run("set_segments_archived", {archived: 1}, count => __("{0} segments archived", [count])), true);
            list.page.add_actions_menu_item(__("Restore"), () => run("set_segments_archived", {archived: 0}, count => __("{0} segments restored", [count])), true);
        }
        list.page.add_menu_item(__("Show archived segments"), () => {
            const showing = list.filter_area.filter_list.get_filter("archived");
            list.filter_area.remove("archived").then(() => list.filter_area.add([["Reach Segment", "archived", "=", showing?.value === 1 || showing?.value === "1" ? 0 : 1]]));
        });
    }
};
