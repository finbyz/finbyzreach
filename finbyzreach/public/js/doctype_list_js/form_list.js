frappe.listview_settings["Form"] = frappe.listview_settings["Form"] || {};
frappe.provide("frappe.megasol_marketing");

// FB-01, FB-10: one "New form" dialog for Start > Build a form and Forms > Add new. The team is
// chosen on the server (the user's current Forms Pro team). Any characters work in the name; single
// or multi-page; the target defaults to Lead (else Contact, else nothing) so leaving it alone no
// longer creates a new DocType by accident -- clearing the field is a deliberate "list of its own".
frappe.megasol_marketing.new_form = async function (shell) {
    shell = shell || frappe.app?.sidebar?.current_module || "";
    let folders = [];
    try {
        folders = await frappe.db.get_list("FP Form Folder", {fields: ["name", "folder_name"], order_by: "folder_name asc", limit: 500});
    } catch (error) {
        folders = [];
    }
    // The DocType list can take a few seconds the first time, so the dialog opens first and fills it in.
    let doctypes = [], doctypesLoaded = false;
    const SINGLE = __("Single page"), MULTI = __("Multi-page");
    const dialog = new frappe.ui.Dialog({
        title: __("Build a form"),
        fields: [
            {fieldname: "form_name", fieldtype: "Data", label: __("Name"), reqd: 1,
                description: __("Any characters work. This is the title of the form.")},
            {fieldname: "pages", fieldtype: "Select", label: __("Pages"), options: [SINGLE, MULTI].join("\n"), default: SINGLE,
                description: __("Multi-page starts with two steps and a Next button.")},
            {fieldname: "target", fieldtype: "Autocomplete", label: __("Save the answers in"), options: [],
                default: "Lead",
                description: __("Each answer creates or updates a record there. Clear the field for a list just for this form.")},
            {fieldname: "folder", fieldtype: "Select", label: __("Folder"),
                options: [{label: __("No folder"), value: ""}, ...folders.map(row => ({label: row.folder_name || row.name, value: row.name}))],
                default: ""},
        ],
        primary_action_label: __("Create draft"),
        async primary_action(values) {
            const target = (values.target || "").trim();
            if (target && !doctypesLoaded) {
                frappe.msgprint(__("The DocType list is still loading. Try again in a moment."));
                return;
            }
            if (target && !doctypes.includes(target)) {
                frappe.msgprint(__("Pick a DocType from the list, or leave it empty."));
                return;
            }
            const args = {form_name: values.form_name, folder: values.folder || "", pages: values.pages === MULTI ? "multi" : "single"};
            if (target) args.doctype = target;
            const response = await frappe.call({
                method: target ? "forms_pro.utils.form_generator.create_form_with_doctype" : "forms_pro.utils.form_generator.create_form",
                type: "POST", args, freeze: true});
            const name = response.message?.form_document;
            if (!name) return;
            dialog.hide();
            frappe.set_route("forms-pro-designer", name, shell);
        },
    });
    dialog.show();
    frappe.call({method: "forms_pro.api.form.get_doctype_list"}).then(({message}) => {
        doctypes = message || [];
        doctypesLoaded = true;
        // Autocomplete keeps its own list; set_df_property would not refresh the dropdown.
        dialog.get_field("target").set_data(doctypes);
        // "Lead" was filled in before this user's own permissions were known. If
        // they may not create Lead records, fall back to Contact, else to a list
        // of its own, rather than block Create with an invalid default.
        const current = (dialog.get_value("target") || "").trim();
        if (current && !doctypes.includes(current)) {
            dialog.set_value("target", doctypes.includes("Contact") ? "Contact" : "");
        }
    }).catch(() => {
        doctypesLoaded = true;
        if ((dialog.get_value("target") || "").trim() === "Lead") dialog.set_value("target", "");
    });
};

(() => {
    const settings = frappe.listview_settings["Form"];
    const previous = settings.onload;
    const STATUS_COLOURS = {Draft: "gray", Published: "green", Archived: "orange"};
    const PERIODS = [["", __("All time")], ["7d", __("Last 7 days")], ["30d", __("Last 30 days")], ["90d", __("Last 90 days")], ["365d", __("Last 12 months")]];
    const form_status = doc => doc.status || (doc.is_published ? "Published" : "Draft");
    const designer_link = doc => {
        const sidebar = frappe.app?.sidebar?.current_module || "";
        return `/app/forms-pro-designer/${encodeURIComponent(doc.name)}/${encodeURIComponent(sidebar)}`;
    };

    settings.add_fields = [...new Set([...(settings.add_fields || []), "status", "is_published", "title", "folder"])];
    // FB-36: status column (Draft / Published / Archived); clicking it filters by status.
    settings.get_indicator = doc => {
        const status = form_status(doc);
        return [__(status), STATUS_COLOURS[status] || "gray", `status,=,${status}`];
    };
    // FB-36: the title opens the form designer (via get_form_link below). Frappe renders the subject
    // as textContent inside its own link, so the formatter must return plain text, not HTML.
    settings.formatters = Object.assign({}, settings.formatters, {
        title: (value, df, doc) => String(value || doc.name || ""),
    });
    settings.primary_action = () => frappe.megasol_marketing.new_form();

    function selected(listview) {
        const names = listview.get_checked_items(true);
        if (!names.length) frappe.msgprint(__("Select at least one form first."));
        return names;
    }

    function done(listview, message) {
        frappe.show_alert({message, indicator: "green"});
        listview.clear_checked_items?.();
        listview.refresh();
    }

    function duplicate(listview, names) {
        if (!names.length) return;
        frappe.call({method: "finbyzreach.marketing_actions.duplicate_forms", type: "POST", args: {form_names: JSON.stringify(names)}, freeze: true})
            .then(({message}) => done(listview, names.length === 1 && message?.[0]
                ? __("{0} created", [message[0].title]) : __("{0} form(s) duplicated", [names.length])));
    }

    function move(listview, names) {
        if (!names.length) return;
        frappe.prompt([{fieldname: "folder", fieldtype: "Link", options: "FP Form Folder", label: __("Folder"),
            description: __("Leave empty for No folder.")}], values => {
            frappe.call({method: "finbyzreach.marketing_actions.move_forms_to_folder", type: "POST",
                args: {form_names: JSON.stringify(names), folder: values.folder || ""}, freeze: true})
                .then(({message}) => done(listview, __("{0} form(s) moved", [message.moved])));
        }, __("Move to folder"), __("Move"));
    }

    function archive(listview, names) {
        if (!names.length) return;
        frappe.confirm(__("Archive {0} form(s)? Archived forms are offline and accept no submissions.", [names.length]), () => {
            frappe.call({method: "finbyzreach.marketing_actions.archive_forms", type: "POST", args: {form_names: JSON.stringify(names)}, freeze: true})
                .then(({message}) => done(listview, __("{0} form(s) archived", [message.archived])));
        });
    }

    // FB-08: an archived form comes back as a draft.
    function restore(listview, names) {
        if (!names.length) return;
        frappe.call({method: "finbyzreach.marketing_actions.restore_forms", type: "POST", args: {form_names: JSON.stringify(names)}, freeze: true})
            .then(({message}) => done(listview, __("{0} form(s) restored as draft", [message.restored])));
    }

    // FB-38: only forms without submissions can be deleted; the server refuses the rest.
    function remove(listview, names) {
        if (!names.length) return;
        frappe.confirm(__("Delete {0} form(s)? This cannot be undone. Forms with submissions cannot be deleted; archive them instead.", [names.length]), () => {
            frappe.call({method: "finbyzreach.marketing_actions.delete_forms", type: "POST", args: {form_names: JSON.stringify(names)}, freeze: true})
                .then(({message}) => done(listview, __("{0} form(s) deleted", [message.deleted])));
        });
    }

    // FB-36: submissions per form for the chosen period, and the ⋯ menu per row (item 6).
    function decorate(listview) {
        const $head = listview.$result.find(".list-row-head .level-left");
        if ($head.length && !$head.find(".mm-submissions-col").length) {
            $head.append(`<div class="list-row-col hidden-xs mm-submissions-col text-right"><span>${__("Submissions")}</span></div><div class="list-row-col mm-menu-col"></div>`);
        }
        const rows = listview.$result.find(".list-row-container").toArray().map(el => $(el))
            .map($el => ({$el, name: $el.find(".list-row-checkbox").attr("data-name")})).filter(row => row.name);
        rows.forEach(({$el, name}) => {
            const $left = $el.find(".list-row .level-left");
            if ($left.find(".mm-submissions-col").length) return;
            $left.append(`<div class="list-row-col hidden-xs mm-submissions-col text-right text-muted">…</div>
                <div class="list-row-col mm-menu-col">${frappe.megasol_marketing.menu_button(__("Actions"))}</div>`);
        });
        if (!rows.length) return;
        const sequence = listview._form_rows_sequence = (listview._form_rows_sequence || 0) + 1;
        frappe.call({method: "finbyzreach.marketing_actions.form_rows", type: "POST",
            args: {form_names: JSON.stringify(rows.map(row => row.name)), period: listview._submission_period || ""}})
            .then(({message}) => {
                if (sequence !== listview._form_rows_sequence) return;
                rows.forEach(({$el, name}) => $el.find(".mm-submissions-col").text(message?.[name] ? format_number(message[name].submissions, null, 0) : "–"));
            });
    }

    function row_menu(listview, button) {
        const name = $(button).closest(".list-row-container").find(".list-row-checkbox").attr("data-name");
        const doc = (listview.data || []).find(row => row.name === name) || {name};
        const items = [
            {label: __("Open"), action: () => frappe.set_route("forms-pro-designer", name, frappe.app?.sidebar?.current_module || "")},
        ];
        if (frappe.model.can_create("Form")) items.push({label: __("Duplicate"), action: () => duplicate(listview, [name])});
        if (frappe.model.can_write("Form")) {
            items.push({label: __("Move to folder"), action: () => move(listview, [name])});
            if (form_status(doc) !== "Archived") items.push({label: __("Archive"), danger: true, action: () => archive(listview, [name])});
            else items.push({label: __("Restore"), action: () => restore(listview, [name])});
        }
        if (frappe.model.can_delete("Form")) items.push({label: __("Delete"), danger: true, action: () => remove(listview, [name])});
        frappe.megasol_marketing.row_menu(button, items);
    }

    function bulk_bar(listview) {
        const $bar = $(`<div class="mm-bulk-bar" hidden><span class="mm-bulk-count"></span>
            <button type="button" class="btn btn-xs btn-default" data-bulk="duplicate">${__("Duplicate")}</button>
            <button type="button" class="btn btn-xs btn-default" data-bulk="move">${__("Move to folder")}</button>
            <button type="button" class="btn btn-xs btn-default" data-bulk="archive">${__("Archive")}</button>
            <button type="button" class="btn btn-xs btn-link" data-bulk="clear">${__("Clear selection")}</button></div>`);
        listview.$frappe_list.find(".frappe-list .result, .result").first().before($bar);
        $bar.on("click", "[data-bulk]", event => {
            const action = $(event.currentTarget).attr("data-bulk");
            if (action === "clear") return listview.clear_checked_items?.();
            const names = selected(listview);
            ({duplicate, move, archive})[action](listview, names);
        });
        const update = () => {
            const count = listview.get_checked_items(true).length;
            $bar.prop("hidden", !count).find(".mm-bulk-count").text(__("{0} selected", [count]));
            // Frappe replaces its header columns with "n items selected"; hide ours too, or they wrap.
            listview.$result.find(".list-row-head .mm-submissions-col, .list-row-head .mm-menu-col").toggle(!count);
        };
        const original = listview.on_row_checked.bind(listview);
        listview.on_row_checked = function (...args) {
            const result = original(...args);
            update();
            return result;
        };
        listview._mm_update_bulk = update;
    }

    settings.onload = function (listview) {
        previous?.(listview);
        frappe.require([
            "/assets/finbyzreach/css/folder_sidebar.css",
            "/assets/finbyzreach/js/folder_sidebar.js",
        ], () => frappe.reach_folder_sidebar?.setup(listview));
        if (listview._marketing_form_list) return;
        listview._marketing_form_list = true;
        // Frappe only shows its own create button text; the action is ours.
        listview.page.add_field({
            fieldname: "submission_period", fieldtype: "Select", label: __("Submissions"),
            options: PERIODS.map(([value, label]) => ({value, label: __("Submissions: {0}", [label])})), default: "",
            change() {
                listview._submission_period = this.get_value() || "";
                // Keep the cell (and the row menu next to it); removing it made decorate() add a
                // second menu column on every change. Show a placeholder until the count arrives.
                listview.$result.find(".list-row .mm-submissions-col").text("…");
                decorate(listview);
            },
        });
        listview.$result.on("click", ".mm-row-menu-btn", event => {
            event.preventDefault();
            event.stopPropagation();
            row_menu(listview, event.currentTarget);
        });
        if (typeof listview.page.add_action_item === "function") {
            listview.page.add_action_item(__("Duplicate"), () => duplicate(listview, selected(listview)));
            listview.page.add_action_item(__("Move to folder"), () => move(listview, selected(listview)));
            listview.page.add_action_item(__("Archive"), () => archive(listview, selected(listview)));
        }
        bulk_bar(listview);
    };
    const previous_refresh = settings.refresh;
    settings.refresh = listview => {
        previous_refresh?.(listview);
        decorate(listview);
        listview._mm_update_bulk?.();
    };
    settings.get_form_link = designer_link;
})();

(() => {
    const doctype = "Form";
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
