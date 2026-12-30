// Saved filters remain the authority for Active membership.
// SEG-17: plain words for Frappe's "Like" / "Not Like" in segment filter rows, plus "starts with".
// "starts with" is stored as a normal "like" with the wildcard at the end ("Bern%"), so the server and
// existing segments need no change. Loading turns such a pattern back into "starts with".
const REACH_STARTS_WITH = "starts with";
function reachStartsWithPattern(value) {
    const text = String(value ?? "");
    return text.length > 1 && text.endsWith("%") && !text.slice(0, -1).includes("%") && !text.includes("_") ? text.slice(0, -1) : null;
}
function reachToStored(filter) {
    const [doctype, field, operator, value] = filter;
    if (operator !== REACH_STARTS_WITH) return filter;
    return [doctype, field, "like", `${String(value ?? "").replace(/%/g, "")}%`];
}
function reachFromStored(filter) {
    const [doctype, field, operator, value] = filter;
    const prefix = operator === "like" ? reachStartsWithPattern(value) : null;
    return prefix === null ? filter : [doctype, field, REACH_STARTS_WITH, prefix];
}
const reachStoredFilters = group => group.get_filters().map(reachToStored);
function reachFilterGroup(options) {
    const group = new frappe.ui.FilterGroup(options);
    const pushFilter = group._push_new_filter;
    group._push_new_filter = function (...args) {
        const result = pushFilter.apply(this, args);
        const filter = result || this.filters?.at(-1);
        if (filter?.conditions) {
            // special_labels is Frappe's own way to rename a condition, for the dropdown and the shown value.
            filter.special_labels = {...(filter.special_labels || {}), like: __("contains"), "not like": __("does not contain"), [REACH_STARTS_WITH]: __("starts with")};
            if (!filter.conditions.some(condition => condition[0] === REACH_STARTS_WITH)) {
                const like = filter.conditions.findIndex(condition => condition[0] === "like");
                filter.conditions.splice(like < 0 ? filter.conditions.length : like + 1, 0, [REACH_STARTS_WITH, __("starts with")]);
            }
            if (filter.condition) filter.$condition?.find(".es-button__label").text(filter.get_condition_label(filter.condition));
        }
        return result;
    };
    return group;
}
const REACH_LINK_LABELS = () => ({Customer:__("Linked company (Customer)"), Quotation:__("Linked quotations"), "Sales Order":__("Linked sales orders"),
    "Delivery Note":__("Linked delivery notes"), "Sales Invoice":__("Linked invoices"),
    Opportunity:__("Linked opportunities"), Address:__("Address (own or company)")});
// SEG-25 / SEG-50: a stored time is shown in the user's date format, without seconds fractions.
const reachTime = value => value ? frappe.datetime.str_to_user(String(value).split(".")[0]) : "";
class ReachSegmentBuilder {
    constructor(frm) {
        this.frm = frm;
        this.docName = frm.doc.name;
        this.groups = [];
        this.exclusions = [];
        this.specials = [];
        this.cursors = [null];
        this.page = 0;
        this.sequence = 0;
        this.ready = false;
        this.initialized = this.build();
    }
    get doctype() { return this.frm.doc.audience_doctype || "Lead"; }
    get canWrite() { return Boolean(this.frm.perm?.some(p => p.write)); }
    async build() {
        const escape = frappe.utils.escape_html;
        this.frm.toggle_display("static_leads_json", false);
        this.frm.toggle_display("exclude_filters_json", false);
        this.$root = this.frm.get_field("filter_groups_json").$wrapper.empty();
        this.$root.html(`<div class="rs-layout">
            <section class="rs-filters"><h4>${__("Include")}</h4>
                <div class="rs-match-control"><label for="rs-match">${__("Match groups")}</label><select id="rs-match" class="form-control rs-match"><option value="OR">${__("Any")}</option><option value="AND">${__("All")}</option></select></div>
                <div class="rs-include"></div><button type="button" class="btn btn-default btn-sm rs-add">${__("Add group")}</button>
                <div class="rs-special-actions"><button type="button" class="btn btn-primary btn-sm rs-add-pick">${__("Add condition")}</button><button type="button" class="btn btn-default btn-sm rs-add-segment">${__("Segment condition")}</button><button type="button" class="btn btn-default btn-sm rs-add-related">${__("Connected object")}</button><button type="button" class="btn btn-default btn-sm rs-add-activity">${__("Activity")}</button></div><div class="rs-specials"></div>
                <h4>${__("Exclude")}</h4><p class="text-muted">${__("Exclusions always take precedence, including over manual additions.")}</p>
                <div class="rs-exclude"></div><button type="button" class="btn btn-default btn-sm rs-add-exclude">${__("Add exclusion group")}</button>
                <div class="rs-excluded-segments"></div>
            </section>
            <section class="rs-records"><div class="rs-toolbar" role="tablist">
                <button type="button" class="btn btn-default btn-sm" role="tab" data-tab="members">${__("Members")}</button>
                <button type="button" class="btn btn-default btn-sm" role="tab" data-tab="excluded">${__("Excluded")}</button>
                <button type="button" class="btn btn-default btn-sm" role="tab" data-tab="used">${__("Used in")}</button>
                <button type="button" class="btn btn-default btn-sm" role="tab" data-tab="history">${__("History")}</button>
                <button type="button" class="btn btn-default btn-sm" role="tab" data-tab="changes">${__("Changes")}</button>
            </div><p class="rs-summary text-muted"></p><div class="rs-members-view"><div class="rs-toolbar">
                <strong class="rs-count"></strong><input type="search" class="form-control rs-search" aria-label="${escape(__("Search members"))}" placeholder="${escape(__("Search members"))}">
                <button type="button" class="btn btn-default btn-sm rs-refresh">${__("Refresh")}</button></div>
                <div class="rs-results"></div><div class="rs-pagination">
                <button type="button" class="btn btn-default btn-sm rs-prev">${__("Previous")}</button>
                <span class="rs-page"></span><button type="button" class="btn btn-default btn-sm rs-next">${__("Next")}</button></div>
            </div><div class="rs-excluded-view" hidden><div class="rs-toolbar">
                <strong class="rs-excluded-count"></strong><input type="search" class="form-control rs-excluded-search" aria-label="${escape(__("Search excluded records"))}" placeholder="${escape(__("Search excluded records"))}">
                ${this.canWrite && !this.frm.doc.archived ? `<button type="button" class="btn btn-default btn-sm rs-exclude-person">${__("Exclude a person")}</button>` : ""}
                <button type="button" class="btn btn-default btn-sm rs-excluded-columns">${__("Columns")}</button>
                <button type="button" class="btn btn-default btn-sm rs-excluded-export">${__("Export")}</button></div><div class="rs-excluded-results"></div><div class="rs-pagination">
                <button type="button" class="btn btn-default btn-sm rs-excluded-prev">${__("Previous")}</button><span class="rs-excluded-page"></span>
                <button type="button" class="btn btn-default btn-sm rs-excluded-next">${__("Next")}</button>
            </div></div><div class="rs-used-view" hidden><div class="rs-used-results"></div></div><div class="rs-changes-view" hidden><div class="rs-changes-results"></div>
                <button type="button" class="btn btn-default btn-sm rs-changes-more" hidden>${__("Older changes")}</button></div><div class="rs-history-view" hidden><div class="rs-chart"></div><div class="rs-history-results"></div>
                <button type="button" class="btn btn-default btn-sm rs-history-next">${__("Next changes")}</button>
            </div></section></div>`);
        this.$root.on("click","[data-tab]",e=>this.setTab($(e.currentTarget).attr("data-tab")));
        this.excludedPage = this.frm._segment_excluded_page || 0;
        this.$root.find(".rs-excluded-prev").on("click",()=>{ if(this.excludedPage){this.excludedPage--;this.loadExcluded();} });
        this.$root.find(".rs-excluded-next").on("click",()=>{this.excludedPage++;this.loadExcluded();});
        this.$root.find(".rs-excluded-results").on("click","[data-restore]",e=>this.mutate([$(e.currentTarget).attr("data-restore")],"restore"));
        // SEG-22: exclude someone who is not a member (yet): search by name or e-mail address.
        this.$root.find(".rs-exclude-person").on("click", () => {
            const dialog = new frappe.ui.Dialog({title: __("Exclude a person"), fields: [
                {fieldname: "records", fieldtype: "MultiSelectList", label: __("Search by name or e-mail address"),
                    get_data: txt => frappe.call({method: "finbyzreach.segments.search_segment_records", type: "GET", args: {segment_name: this.frm.doc.name, txt}}).then(r => r.message || [])},
                {fieldtype: "HTML", options: `<p class="text-muted">${__("They never become a member, also when they match the filters later. Restore them here to undo.")}</p>`}],
                primary_action_label: __("Exclude"),
                primary_action: values => {
                    if (!values.records?.length) return frappe.msgprint(__("Choose at least one person"));
                    dialog.hide();
                    this.mutate(values.records, "exclude");
                }});
            dialog.show();
        });
        this.$root.find(".rs-history-next").on("click",()=>this.loadHistory(this.historyCursor));
        this.$root.find(".rs-excluded-search").on("input",()=>{ clearTimeout(this.excludedTimer); this.excludedTimer=setTimeout(()=>{this.excludedPage=0;this.loadExcluded();},400); });
        this.$root.find(".rs-excluded-columns").on("click",()=>this.columnsDialog());
        this.$root.find(".rs-excluded-export").on("click",()=>this.exportDialog("xlsx","excluded"));
        this.$root.find(".rs-add").on("click", () => this.addGroup([], false));
        this.$root.find(".rs-add-exclude").on("click", () => this.addGroup([], true));
        this.$root.find(".rs-add-pick").on("click", () => this.pickerDialog());
        this.$root.find(".rs-add-segment").on("click", () => this.segmentDialog());
        this.$root.find(".rs-add-related").on("click", () => this.relatedDialog());
        this.$root.find(".rs-add-activity").on("click", () => this.activityDialog());
        this.$root.find(".rs-match").on("change", () => this.changed());
        this.$root.find(".rs-search").on("input", () => this.schedulePreview());
        this.$root.find(".rs-refresh").on("click", () => this.load(true));
        this.$root.find(".rs-prev").on("click", () => { if (this.page) { this.page--; this.load(false); } });
        this.$root.find(".rs-next").on("click", () => { this.page++; this.load(false); });
        this.$root.find(".rs-results").on("click", "[data-sort]", e => this.sort($(e.currentTarget).attr("data-sort")));
        this.$root.find(".rs-results").on("click", "[data-exclude]", e => this.mutate([$(e.currentTarget).attr("data-exclude")], "exclude"));
        this.$root.find(".rs-results").on("click", "[data-restore]", e => this.mutate([$(e.currentTarget).attr("data-restore")], "restore"));
        await frappe.model.with_doctype(this.doctype);
        if (this.disposed) return;
        const pending = [];
        const expression = frappe.utils.parse_json(this.frm.doc.filter_expression_json || "null");
        if (expression) {
            const nodes = expression.conditions && !expression.kind ? expression.conditions : [expression];
            await this.loadRelatedFilterMetadata(nodes);
            if (this.disposed) return;
            this.$root.find(".rs-match").val(expression.operator || "OR");
            nodes.forEach(node => pending.push(this.hydrateNode(node)));
        } else {
            this.normalize(this.frm.doc.filter_groups_json).forEach(g => pending.push(this.addGroup(g, false)));
        }
        if (!this.groups.length) pending.push(this.addGroup([], false));
        this.normalize(this.frm.doc.exclude_filters_json).forEach(g => pending.push(this.addGroup(g, true)));
        this.segmentExclusionControl = frappe.ui.form.make_control({
            parent: this.$root.find(".rs-excluded-segments"), render_input: true,
            df: {fieldname: "segments", fieldtype: "MultiSelectList", label: __("Exclude segments"),
                get_data: txt => frappe.db.get_link_options("Reach Segment", txt, {audience_doctype: this.doctype, name: ["!=", this.frm.doc.name]}),
                onchange: () => this.changed() }
        });
        pending.push(this.segmentExclusionControl.set_value(frappe.utils.parse_json(this.frm.doc.exclude_segments_json || "[]")));
        await Promise.all(pending);
        if (this.disposed) return;
        // Loading saved controls is not a user edit. Remember their canonical
        // values so delayed/repeated native callbacks cannot dirty the form.
        this.definitionSignature = JSON.stringify(this.definition());
        this.ready = true;
        if (!this.canWrite || this.frm.doc.snapshot_pending_generation || this.frm.doc.archived) this.$root.find(".rs-filters :input,.rs-add,.rs-add-exclude").prop("disabled", true);
        this.actions();
        this.setTab(this.frm._segment_tab || "members",false);
        this.load(true);
    }
    afterSave() {
        // The saved definition is this editor's own, so there is nothing to reload.
        this.definitionSignature = JSON.stringify(this.definition());
        this.frm.toggle_display("static_leads_json", false);
        this.frm.toggle_display("exclude_filters_json", false);
        this.actions();
        this.load(true);
    }
    dispose() {
        this.disposed = true;
        this.ready = false;
        ++this.sequence;
        clearTimeout(this.timer);
        clearTimeout(this.snapshotTimer);
    }
    normalize(value) {
        const groups = frappe.utils.parse_json(value || "[]");
        return groups.length && typeof groups[0][0] === "string" ? [groups] : groups;
    }
    loadRelatedFilterMetadata(nodes) {
        const doctypes = new Set();
        let appActivities = false;
        const collect = node => {
            if (node.kind === "app_activity") appActivities = true;
            if (node.kind === "related") {
                doctypes.add(node.doctype);
                for (const row of this.relatedFilterRows(node)) {
                    doctypes.add(row[0]);
                }
            }
            (node.conditions || []).forEach(collect);
        };
        nodes.forEach(collect);
        return Promise.allSettled([
            ...[...doctypes].filter(doctype => doctype && doctype !== this.doctype)
                .map(doctype => frappe.model.with_doctype(doctype)),
            ...(appActivities ? [this.loadAppActivities()] : []) // their labels
        ]);
    }
    hydrateNode(node, parent=null) {
        if (Array.isArray(node)) return this.addGroup([node], false, "AND", parent);
        if (node.kind) { this.addSpecial(node, parent); return Promise.resolve(); }
        return this.addGroup((node.conditions || []).filter(Array.isArray), false, node.operator, parent,
            (node.conditions || []).filter(child => !Array.isArray(child)));
    }
    addGroup(filters, excluded, match="AND", parent=null, nodes=[]) {
        const items = excluded ? this.exclusions : parent ? parent.children : this.groups;
        const $group = $(`<div class="rs-rule"><div class="rs-rule-head"><select class="form-control rs-rule-match" aria-label="${__("Match conditions")}"><option value="AND">${__("All conditions")}</option><option value="OR">${__("Any condition")}</option></select><button type="button" class="btn btn-default btn-sm rs-remove-group">${__("Remove")}</button></div><div class="rs-rule-body"></div><div class="rs-group-specials"></div><div class="rs-children"></div>${excluded ? "" : `<div class="rs-special-actions"><button type="button" class="btn btn-primary btn-xs rs-group-pick">${__("Add condition")}</button><button type="button" class="btn btn-default btn-xs rs-group-segment">${__("Segment condition")}</button><button type="button" class="btn btn-default btn-xs rs-group-related">${__("Connected object")}</button><button type="button" class="btn btn-default btn-xs rs-group-activity">${__("Activity")}</button><button type="button" class="btn btn-default btn-xs rs-subgroup">${__("Add subgroup")}</button></div>`}</div>`);
        (parent ? parent.$group.find(".rs-children") : this.$root.find(excluded ? ".rs-exclude" : ".rs-include")).append($group);
        const item = {match, $group, children:[], specials:[], excluded};
        item.filter = reachFilterGroup({parent: $group.find(".rs-rule-body"), doctype: this.doctype, on_change: () => this.changed()});
        item.filter.update_filter_button = () => {};
        // "+ Add a Filter" opens the searchable field picker instead of a blank "ID" row (segment feedback b).
        item.filter.wrapper.find(".add-filter").off("click").on("click", () => this.canWrite && this.pickerDialog(item));
        const initialized = filters.length ? item.filter.add_filters(filters.map(reachFromStored)).then(() => item.filter.toggle_empty_filters(false)) : Promise.resolve();
        $group.find(".rs-rule-match").val(match).prop("disabled", excluded || !this.canWrite).on("change", e => { item.match = e.target.value; this.changed(); });
        $group.find(".rs-remove-group").prop("disabled", !this.canWrite).on("click", () => { items.splice(items.indexOf(item), 1); $group.remove(); this.changed(); });
        $group.find(".rs-group-pick").prop("disabled",!this.canWrite).on("click",()=>this.pickerDialog(item));
        $group.find(".rs-group-segment").prop("disabled",!this.canWrite).on("click",()=>this.segmentDialog(item));
        $group.find(".rs-group-related").prop("disabled",!this.canWrite).on("click",()=>this.relatedDialog(item));
        $group.find(".rs-group-activity").prop("disabled",!this.canWrite).on("click",()=>this.activityDialog(item));
        $group.find(".rs-subgroup").prop("disabled",!this.canWrite).on("click",()=>this.addGroup([],false,"AND",item));
        items.push(item);
        const pending = nodes.map(node => this.hydrateNode(node,item));
        this.changed();
        return Promise.all([initialized,...pending]);
    }
    addSpecial(condition, group=null) {
        const items = group ? group.specials : this.specials;
        items.push(condition);
        const escape = frappe.utils.escape_html;
        const title = condition.kind === "subscription" ? `${condition.topic}: ${__(condition.status || "Subscribed")}` : condition.kind === "segment" ? `${condition.operator}: ${condition.segment}` : condition.kind === "related" ? this.relatedTitle(condition) : condition.kind === "relative_date" ? this.relativeDateTitle(condition) : condition.kind === "multiselect" ? this.multiselectTitle(condition) : condition.kind === "app_activity" ? this.appActivityTitle(condition) : condition.kind === "document" ? this.documentTitle(condition) : this.activityTitle(condition);
        const $row = $(`<div class="rs-rule rs-special-rule"><strong>${escape(title)}</strong><button type="button" class="btn btn-default btn-sm">${__("Remove")}</button></div>`);
        (group ? group.$group.find(".rs-group-specials") : this.$root.find(".rs-specials")).append($row);
        $row.find("button").prop("disabled", !this.canWrite).on("click", () => { items.splice(items.indexOf(condition),1); $row.remove(); this.changed(); });
        this.changed();
    }
    segmentDialog(group=null, operator="in") {
        frappe.prompt([
            {fieldname:"segment",fieldtype:"Link",options:"Reach Segment",label:__("Segment"),reqd:1,get_query:()=>({filters:{audience_doctype:this.doctype,archived:0,name:["!=",this.frm.doc.name]}})},
            {fieldname:"operator",fieldtype:"Select",options:"in\nnot in",label:__("Membership"),default:operator,reqd:1}
        ], values => this.addSpecial({kind:"segment",...values},group));
    }
    activityDialog(group=null, event="Opened") {
        // EM-36: "opened e-mail X in the last 30 days", for campaign and workflow e-mails.
        const emailEvents = ["Opened","Clicked","Replied","Sent","Unsubscribed","Bounced","Soft-Bounced"];
        const isEmail = values => emailEvents.includes(values.event);
        frappe.prompt([
            {fieldname:"event",fieldtype:"Select",options:"Opened\nClicked\nReplied\nSent\nUnsubscribed\nBounced\nSoft-Bounced\nWebsite visit\nWebinar attended\nStore purchase",label:__("Event"),reqd:1,default:event},
            {fieldname:"days",fieldtype:"Int",label:__("In the last days"),default:30,reqd:1},
            {fieldname:"email_template",fieldtype:"Link",options:"Email Template",label:__("E-mail (optional)"),depends_on:"eval:" + JSON.stringify(emailEvents) + ".includes(doc.event)",
                description:__("Only this e-mail, whether it was sent by a campaign or a workflow.")},
            {fieldname:"source",fieldtype:"Select",label:__("Sent by"),depends_on:"eval:" + JSON.stringify(emailEvents) + ".includes(doc.event)",
                options:[{value:"",label:__("Any e-mail")},{value:"campaign",label:__("Campaign e-mails")},{value:"workflow",label:__("Workflow e-mails")}]},
            {fieldname:"campaign",fieldtype:"Link",options:"Campaign",label:__("Campaign (optional)"),depends_on:"eval:doc.source !== 'workflow' && " + JSON.stringify(emailEvents) + ".includes(doc.event)"},
            {fieldname:"site",fieldtype:"Int",label:__("Tracking site ID (optional)"),depends_on:"eval:['Website visit','Store purchase'].includes(doc.event)"}
        ], values => {
            const condition = {kind:"activity", event:values.event, days:cint(values.days) || 30};
            if (isEmail(values)) {
                if (values.email_template) condition.email_template = values.email_template;
                if (values.source) condition.source = values.source;
                if (values.campaign && values.source !== "workflow") condition.campaign = values.campaign;
            } else if (values.site) condition.site = values.site;
            this.addSpecial(condition, group);
        }, __("Activity"));
    }
    activityTitle(c) {
        const parts = [__(c.event)];
        if (c.email_template) parts.push(__("e-mail {0}", [c.email_template]));
        if (c.campaign) parts.push(__("campaign {0}", [c.campaign]));
        if (c.source) parts.push(`(${c.source === "workflow" ? __("workflow e-mails") : __("campaign e-mails")})`);
        return __("{0} in the last {1} days", [parts.join(" "), c.days]);
    }
    loadAppActivities() {
        // Activities of other installed apps, such as the customer portal (hook reach_segment_activities).
        this.appActivitiesLoaded ||= frappe.xcall("finbyzreach.app_activity.available_activities", {audience_doctype:this.doctype}, "GET")
            .then(rows => { this.appActivities = rows || []; }).catch(() => { this.appActivities = []; });
        return this.appActivitiesLoaded;
    }
    appActivityDialog(group, activity) {
        const never = "doc.condition === 'last_before'";
        frappe.prompt([
            ...(activity.hint ? [{fieldtype:"HTML", options:`<p class="text-muted">${frappe.utils.escape_html(activity.hint)}</p>`}] : []),
            {fieldname:"condition",fieldtype:"Select",label:__("Condition"),reqd:1,default:activity.condition,
                options:[{value:"happened",label:__("Happened in the last …")},{value:"not_happened",label:__("Did not happen in the last …")},
                    {value:"last_before",label:__("Last time was more than … ago")},{value:"any_time",label:__("Happened at any time")}]},
            {fieldname:"amount",fieldtype:"Int",label:__("Number"),default:15,depends_on:"eval:doc.condition !== 'any_time'",mandatory_depends_on:"eval:doc.condition !== 'any_time'"},
            {fieldname:"unit",fieldtype:"Select",label:__("Unit"),default:"days",options:"days\nweeks\nmonths\nyears",depends_on:"eval:doc.condition !== 'any_time'"},
            {fieldname:"include_never",fieldtype:"Check",label:__("Also include people for whom it never happened"),default:0,depends_on:`eval:${never}`},
            {fieldname:"times",fieldtype:"Int",label:__("At least this many times"),default:1,depends_on:"eval:['happened','any_time'].includes(doc.condition)"},
            ...(activity.has_item ? [
                {fieldname:"item_code",fieldtype:"Link",options:"Item",label:__("Product (optional)"),description:__("A product with variants includes all its variants.")},
                {fieldname:"item_group",fieldtype:"Link",options:"Item Group",label:__("Product group (optional)"),description:__("Includes its subgroups.")}] : []),
            ...(activity.has_amount ? [{fieldname:"min_amount",fieldtype:"Float",label:__("Value at least (optional)")}] : [])
        ], values => {
            const anyTime = values.condition === "any_time";
            const condition = {kind:"app_activity", activity:activity.key, condition:anyTime ? "happened" : values.condition};
            if (!anyTime) { condition.amount = cint(values.amount); condition.unit = values.unit; }
            if (condition.condition === "last_before" && values.include_never) condition.include_never = 1;
            if (condition.condition === "happened" && cint(values.times) > 1) condition.times = cint(values.times);
            for (const key of ["item_code","item_group","min_amount"]) if (values[key]) condition[key] = values[key];
            this.addSpecial(condition, group);
        }, activity.label);
    }
    appActivityTitle(c) {
        const unit = __(c.unit || "days");
        const label = (this.appActivities || []).find(a => a.key === c.activity)?.label || c.activity;
        let rule = c.condition === "last_before" ? __("last time more than {0} {1} ago", [c.amount, unit])
            : c.condition === "not_happened" ? __("did not happen in the last {0} {1}", [c.amount, unit])
            : c.amount ? __("happened in the last {0} {1}", [c.amount, unit]) : __("happened at any time");
        if (c.include_never) rule = __("{0}, or never", [rule]);
        const parts = [`${label}: ${rule}`];
        if (c.times > 1) parts.push(__("at least {0} times", [c.times]));
        if (c.item_code) parts.push(__("product {0}", [c.item_code]));
        if (c.item_group) parts.push(__("product group {0}", [c.item_group]));
        if (c.min_amount) parts.push(__("value at least {0}", [c.min_amount]));
        return parts.join(", ");
    }
    conditionText(doctype, row) {
        const [dt, field, operator, value] = row;
        const label = __(frappe.meta.get_docfield(dt || doctype, field)?.label || field);
        if (operator === "is") return `${label} ${value === "set" ? __("contains data") : __("does not contain data")}`;
        const words = {"=":__("is"), "!=":__("is not"), "like":__("contains"), "not like":__("does not contain"), "starts with":__("starts with"), "in":__("is one of"), "not in":__("is not one of"),
            ">":__("is greater than"), "<":__("is less than"), ">=":__("is at least"), "<=":__("is at most")};
        const shown = Array.isArray(value) ? value.join(", ") : String(value ?? "").replace(/^%|%$/g, "");
        return `${label} ${words[operator] || operator} ${shown}`;
    }
    relatedFilterRows(condition) {
        return (condition.filters || []).flat().filter(Array.isArray);
    }
    relatedTitle(c) {
        const rows = this.relatedFilterRows(c);
        const prefix = REACH_LINK_LABELS()[c.doctype] || __(c.doctype);
        const quantifier = c.quantifier === "all" ? ` (${__("all linked records")})` : "";
        return `${prefix}${quantifier}: ${rows.map(row => this.conditionText(c.doctype, row)).join(` ${__("and")} `) || __("any")}`;
    }
    fieldLabel(fieldname) {
        if (fieldname === "__last_activity") return __("Last activity");
        const df = frappe.meta.get_docfield(this.doctype, fieldname);
        return df ? __(df.label || fieldname) : fieldname;
    }
    relativeDateTitle(c) {
        const unit = __(c.unit || "days");
        const rule = c.comparison === "older_than" ? __("more than {0} {1} ago", [c.amount, unit])
            : c.comparison === "within_next" ? __("in the next {0} {1}", [c.amount, unit]) : __("in the last {0} {1}", [c.amount, unit]);
        return `${this.fieldLabel(c.field)}: ${rule}`;
    }
    multiselectTitle(c) {
        const mode = {any: __("has any of"), all: __("has all of"), none: __("has none of")}[c.mode] || c.mode;
        return `${this.fieldLabel(c.field)} ${mode}: ${(c.values || []).join(", ")}`;
    }
    relativeDateDialog(group=null, field="__last_activity") {
        // SEG-18: "in the last 30 days", "more than 6 months ago", "in the next 2 weeks" on any date field.
        const lastActivity = field === "__last_activity";
        frappe.prompt([
            {fieldtype:"HTML", options:`<p class="text-muted">${__("Date field")}: <strong>${frappe.utils.escape_html(this.fieldLabel(field))}</strong></p>`},
            {fieldname:"comparison",fieldtype:"Select",label:__("Rule"),reqd:1,default:"older_than",
                options: lastActivity ? [{value:"older_than",label:__("More than … ago (or never)")},{value:"within_last",label:__("In the last …")}]
                    : [{value:"within_last",label:__("In the last …")},{value:"older_than",label:__("More than … ago")},{value:"within_next",label:__("In the next …")}]},
            {fieldname:"amount",fieldtype:"Int",label:__("Number"),reqd:1,default:6},
            {fieldname:"unit",fieldtype:"Select",label:__("Unit"),reqd:1,default:"months",options:"days\nweeks\nmonths\nyears"}
        ], values => this.addSpecial({kind:"relative_date", field, comparison:values.comparison, amount:cint(values.amount), unit:values.unit}, group),
        lastActivity ? __("Last activity") : __("Date rule"));
    }
    documentRules() {
        // The dates finbyzreach.segment_documents accepts, for each audience.
        const rules = [["Quotation","transaction_date",__("Received a quotation")], ["Sales Order","transaction_date",__("Placed an order")],
            ["Sales Order","delivery_date",__("Order with planned delivery")], ["Delivery Note","posting_date",__("Received a delivery")],
            ["Sales Invoice","posting_date",__("Was invoiced")]];
        return ["Contact","Customer"].includes(this.doctype) ? rules : this.doctype === "Lead" ? rules.slice(0, 1) : [];
    }
    async documentDialog(group, [doctype, field, label]) {
        // Date, product and status are matched on the same document.
        await frappe.model.with_doctype(doctype);
        const statuses = (frappe.meta.get_docfield(doctype, "status")?.options || "").split("\n").filter(Boolean);
        const rules = [{value:"within_last",label:__("In the last …")},{value:"older_than",label:__("More than … ago")}];
        if (field === "delivery_date") rules.push({value:"within_next",label:__("In the next …")});
        frappe.prompt([
            {fieldname:"comparison",fieldtype:"Select",label:__("Rule"),reqd:1,default:"within_last",options:rules},
            {fieldname:"amount",fieldtype:"Int",label:__("Number"),reqd:1,default:6},
            {fieldname:"unit",fieldtype:"Select",label:__("Unit"),reqd:1,default:"months",options:"days\nweeks\nmonths\nyears"},
            {fieldname:"item_code",fieldtype:"Link",options:"Item",label:__("Product (with its variants)")},
            {fieldname:"item_group",fieldtype:"Link",options:"Item Group",label:__("Product group (with its subgroups)")},
            {fieldname:"status",fieldtype:"Select",label:__("Document status"),options:[{value:"",label:__("Any, but not cancelled")}, ...statuses.map(s => ({value:s,label:__(s)}))]},
            ...(this.doctype === "Contact" ? [{fieldname:"use_primary_contact",fieldtype:"Check",default:0,
                label:__("Use the customer's primary contact if the document has no contact person")}] : [])
        ], values => {
            const condition = {kind:"document", doctype, field, comparison:values.comparison, amount:cint(values.amount), unit:values.unit};
            for (const key of ["item_code","item_group","status"]) if (values[key]) condition[key] = values[key];
            if (values.use_primary_contact) condition.use_primary_contact = 1;
            this.addSpecial(condition, group);
        }, label);
    }
    documentTitle(c) {
        const label = this.documentRules().find(([doctype, field]) => doctype === c.doctype && field === c.field)?.[2] || __(c.doctype);
        const unit = __(c.unit || "days");
        const rule = c.comparison === "older_than" ? __("more than {0} {1} ago", [c.amount, unit])
            : c.comparison === "within_next" ? __("in the next {0} {1}", [c.amount, unit]) : __("in the last {0} {1}", [c.amount, unit]);
        return [`${label}: ${rule}`, c.item_code && __("product {0}", [c.item_code]), c.item_group && __("product group {0}", [c.item_group]),
            c.status ? __("status {0}", [__(c.status)]) : __("not cancelled"), c.use_primary_contact && __("or the customer's primary contact")].filter(Boolean).join(", ");
    }
    async multiselectDialog(group, df) {
        // SEG-13: fields that hold several values, such as interests or topics.
        await frappe.model.with_doctype(df.options);
        const link = frappe.meta.get_docfields(df.options).find(f => f.fieldtype === "Link");
        if (!link) return frappe.msgprint(__("This field has no selectable values."));
        frappe.prompt([
            {fieldname:"mode",fieldtype:"Select",label:__("Condition"),reqd:1,default:"any",
                options:[{value:"any",label:__("Has any of")},{value:"all",label:__("Has all of")},{value:"none",label:__("Has none of")}]},
            {fieldname:"values",fieldtype:"MultiSelectList",label:__(link.label || df.label),reqd:1,
                get_data: txt => frappe.db.get_link_options(link.options, txt)}
        ], values => this.addSpecial({kind:"multiselect", field:df.fieldname, mode:values.mode,
            values:(values.values || []).map(v => v.value || v)}, group), __(df.label || df.fieldname));
    }
    relatedTargets() {
        return ["Opportunity","Sales Order"].includes(this.doctype) ? ["Customer"] : this.doctype === "Lead" ? ["Address","Customer","Quotation","Opportunity"]
            : this.doctype === "Contact" ? ["Address","Customer","Quotation","Opportunity","Sales Order","Delivery Note","Sales Invoice"] : ["Address","Quotation","Opportunity","Sales Order","Delivery Note","Sales Invoice"];
    }
    relatedDialog(group=null, preset=null) {
        const open = ({doctype}) => {
            frappe.model.with_doctype(doctype, () => {
                const dialog = new frappe.ui.Dialog({title:REACH_LINK_LABELS()[doctype] || __(doctype),fields:[
                    {fieldname:"quantifier",fieldtype:"Select",default:"any",label:__("Which linked records must match"),
                        options:[{value:"any",label:__("At least one")},{value:"all",label:__("All of them")}]},
                    {fieldname:"rules",fieldtype:"HTML"}
                ],primary_action_label:__("Add condition"),primary_action:values=>{
                    const filters = reachStoredFilters(filter);
                    if (!filters.length) return frappe.msgprint(__("Add at least one condition"));
                    this.addSpecial({kind:"related",doctype,quantifier:values.quantifier,filters:[filters]},group); dialog.hide();
                }});
                const filter = reachFilterGroup({parent:dialog.fields_dict.rules.$wrapper,doctype});
                filter.update_filter_button=()=>{};
                dialog.show();
                if (preset?.field) filter.add_filter(doctype, preset.field);
            });
        };
        if (preset?.doctype) return open({doctype: preset.doctype});
        frappe.prompt({fieldname:"doctype",fieldtype:"Select",options:this.relatedTargets().map(dt => ({value:dt,label:REACH_LINK_LABELS()[dt] || __(dt)})),label:__("Connected object"),reqd:1}, open);
    }
    async subscriptionDialog(group, topic) {
        frappe.prompt({fieldname:"status",fieldtype:"Select",label:__("Status for {0}", [topic]),reqd:1,default:"Subscribed",
            options:"Subscribed\nNot subscribed\nUnsubscribed\nPending"}, ({status}) => this.addSpecial({kind:"subscription",topic,status},group));
    }
    async pickerDialog(group=null) {
        // Briefing 4.6 / SEG-13: one searchable field picker, grouped like the prototype.
        const target = group || this.groups[0];
        const fieldsOf = doctype => frappe.meta.get_docfields(doctype).filter(f => f.label && !frappe.model.no_value_type.includes(f.fieldtype) && !f.hidden);
        const linkLabel = REACH_LINK_LABELS();
        const targets = this.relatedTargets();
        // SEG-13: plain child-table fields (e-mail addresses, phone numbers, notes ...), not technical link tables.
        const tables = frappe.meta.get_docfields(this.doctype).filter(d => d.fieldtype === "Table" && d.options && d.label && !d.hidden && d.options !== "Dynamic Link");
        await Promise.all([this.loadAppActivities(), ...[...targets, ...tables.map(t => t.options)].map(dt => frappe.model.with_doctype(dt).catch(() => null))]);
        let topics = [];
        if (["Lead","Contact","Customer"].includes(this.doctype)) {
            try { topics = await frappe.db.get_list("Subscription Topic", {filters:{disabled:0, category:["!=","System"]}, fields:["name","category"], limit:100}); } catch (e) { topics = []; }
        }
        const items = [];
        for (const f of fieldsOf(this.doctype)) items.push({group:__("{0} fields", [__(this.doctype)]), label:__(f.label), run:() => this.addField(target, f.fieldname)});
        for (const t of tables) for (const f of (frappe.meta.docfield_list[t.options] ? fieldsOf(t.options) : [])) {
            items.push({group:__("{0} (list)", [__(t.label)]), label:__(f.label), run:() => this.addField(target, f.fieldname, null, null, t.options)});
        }
        const fieldsOnly = Boolean(group?.excluded); // exclusion rules hold plain field filters only
        if (!fieldsOnly) {
            for (const f of frappe.meta.get_docfields(this.doctype).filter(d => ["Date","Datetime"].includes(d.fieldtype) && d.label && !d.hidden)) items.push({group:__("Date rules"), label:`${__(f.label)}: ${__("in the last / more than … ago / in the next")}`, run:() => this.relativeDateDialog(group, f.fieldname)});
            for (const f of ["creation","modified"]) items.push({group:__("Date rules"), label:`${f === "creation" ? __("Created on") : __("Last modified")}: ${__("in the last / more than … ago")}`, run:() => this.relativeDateDialog(group, f)});
            if (["Lead","Contact","Customer"].includes(this.doctype)) items.push({group:__("Date rules"), label:__("Last activity: more than … ago / in the last …"), run:() => this.relativeDateDialog(group, "__last_activity")});
            for (const rule of this.documentRules()) items.push({group:__("Sales documents"), label:`${rule[2]}: ${__("in the last / more than … ago")}`, run:() => this.documentDialog(group, rule)});
            for (const f of frappe.meta.get_docfields(this.doctype).filter(d => d.fieldtype === "Table MultiSelect" && d.label && !d.hidden)) items.push({group:__("Multi-value fields"), label:__("{0}: has any / all / none of", [__(f.label)]), run:() => this.multiselectDialog(group, f)});
        }
        // SEG-17: "contains data" / "does not contain data" for every plain field.
        for (const f of fieldsOf(this.doctype).filter(d => !["Table","Table MultiSelect"].includes(d.fieldtype))) {
            items.push({group:__("Contains data"), label:__("{0}: contains data", [__(f.label)]), run:() => this.addField(target, f.fieldname, "is", "set")});
            items.push({group:__("Contains data"), label:__("{0}: does not contain data", [__(f.label)]), run:() => this.addField(target, f.fieldname, "is", "not set")});
        }
        if (!fieldsOnly) {
            for (const t of topics) items.push({group:__("Subscriptions"), label:`${t.name}${t.category === "Topic" ? " · " + __("Topic") : ""}`, run:() => this.subscriptionDialog(group, t.name)});
            // SEG-13: a linked field is entered right here in the picker (operator and value), no second dialog.
            for (const dt of targets) for (const f of (frappe.meta.docfield_list[dt] ? fieldsOf(dt) : [])) items.push({group:linkLabel[dt], label:__(f.label), inline:true, run:() => this.inlineRelated(dialog, group, dt, f)});
            for (const e of ["Opened","Clicked","Replied","Sent","Unsubscribed","Bounced","Soft-Bounced"]) items.push({group:__("Email activity"), label:__("Email {0}", [__(e).toLowerCase()]), run:() => this.activityDialog(group, e)});
            for (const e of ["Website visit","Store purchase","Webinar attended"]) items.push({group:__("Website & forms"), label:__(e), run:() => this.activityDialog(group, e)});
            for (const a of this.appActivities.filter(a => a.can_read)) items.push({group:a.group, label:a.label, run:() => this.appActivityDialog(group, a)});
            items.push({group:__("Segment membership"), label:__("Is member of segment"), run:() => this.segmentDialog(group, "in")});
            items.push({group:__("Segment membership"), label:__("Is not member of segment"), run:() => this.segmentDialog(group, "not in")});
        }
        const escape = frappe.utils.escape_html;
        const dialog = new frappe.ui.Dialog({title:__("Add condition"), fields:[{fieldname:"search",fieldtype:"Data",label:__("Search fields")},{fieldname:"list",fieldtype:"HTML"}]});
        const $list = dialog.fields_dict.list.$wrapper.addClass("rs-picker");
        const render = () => {
            const q = (dialog.get_value("search") || "").toLowerCase();
            const shown = items.map((item, index) => ({...item, index})).filter(item => !q || item.label.toLowerCase().includes(q) || item.group.toLowerCase().includes(q));
            // Without a search every group is shown, capped per group, so later groups (email activity,
            // segment membership) are not cut off by the long field lists.
            const perGroup = q ? 300 : 40, counts = {};
            let html = "", last = null;
            for (const item of shown) {
                counts[item.group] = (counts[item.group] || 0) + 1;
                if (counts[item.group] > perGroup) continue;
                if (item.group !== last) { html += `<div class="rs-picker-group">${escape(item.group)}</div>`; last = item.group; }
                html += `<button type="button" class="btn btn-default btn-xs rs-picker-item" data-pick="${item.index}">${escape(item.label)}</button>`;
            }
            if (Object.values(counts).some(count => count > perGroup)) html += `<p class="text-muted small">${__("Type in the search box to see more fields.")}</p>`;
            $list.html(html || `<p class="text-muted">${__("No field found")}</p>`);
        };
        $list.on("click", "[data-pick]", e => { const item = items[+$(e.currentTarget).attr("data-pick")]; if (!item.inline) dialog.hide(); item.run(); });
        dialog.fields_dict.search.$input.on("input", () => { dialog.$wrapper.find(".rs-inline-related").remove(); $list.show(); render(); });
        render();
        dialog.show();
        setTimeout(() => dialog.fields_dict.search.$input.trigger("focus"), 100);
    }
    inlineRelated(dialog, group, doctype, df) {
        // SEG-13: operator and value for a linked field, entered inside the picker.
        const escape = frappe.utils.escape_html;
        const $list = dialog.fields_dict.list.$wrapper;
        dialog.$wrapper.find(".rs-inline-related").remove();
        $list.hide();
        const text = ["Data","Small Text","Text","Long Text","Text Editor","Read Only","Phone"].includes(df.fieldtype);
        const ordered = ["Int","Float","Currency","Percent","Date","Datetime"].includes(df.fieldtype);
        const operators = [{value:"=",label:__("is")},{value:"!=",label:__("is not")}];
        if (text || ["Link","Select","Dynamic Link"].includes(df.fieldtype)) operators.push({value:"like",label:__("contains")},{value:"not like",label:__("does not contain")});
        if (ordered) operators.push({value:">",label:__("is greater than")},{value:"<",label:__("is less than")},{value:">=",label:__("is at least")},{value:"<=",label:__("is at most")});
        operators.push({value:"set",label:__("contains data")},{value:"not set",label:__("does not contain data")});
        const $box = $(`<div class="rs-inline-related"><p><strong>${escape(REACH_LINK_LABELS()[doctype] || __(doctype))}: ${escape(__(df.label))}</strong></p>
            <div class="rs-inline-operator"></div><div class="rs-inline-value"></div><div class="rs-inline-quantifier"></div>
            <div class="rs-inline-actions"><button type="button" class="btn btn-primary btn-sm rs-inline-add">${__("Add condition")}</button>
            <button type="button" class="btn btn-default btn-sm rs-inline-back">${__("Back")}</button></div></div>`).insertAfter($list);
        const operator = frappe.ui.form.make_control({parent:$box.find(".rs-inline-operator"), render_input:true,
            df:{fieldname:"operator",fieldtype:"Select",label:__("Condition"),options:operators,default:"="}});
        operator.set_value("=");
        const valueType = ["Check","Select","Link","Date","Datetime","Int","Float","Currency","Percent"].includes(df.fieldtype) ? df.fieldtype : "Data";
        const value = frappe.ui.form.make_control({parent:$box.find(".rs-inline-value"), render_input:true,
            df:{fieldname:"value",fieldtype:valueType,label:__("Value"),options:["Link","Select"].includes(valueType) ? df.options : undefined}});
        const quantifier = frappe.ui.form.make_control({parent:$box.find(".rs-inline-quantifier"), render_input:true,
            df:{fieldname:"quantifier",fieldtype:"Select",label:__("Which linked records must match"),
                options:[{value:"any",label:__("At least one")},{value:"all",label:__("All of them")}],default:"any"}});
        quantifier.set_value("any");
        operator.$input.on("change", () => value.$wrapper.toggle(!["set","not set"].includes(operator.get_value())));
        $box.find(".rs-inline-back").on("click", () => { $box.remove(); $list.show(); });
        $box.find(".rs-inline-add").on("click", () => {
            const op = operator.get_value();
            let entered = value.get_value();
            let row;
            if (op === "set" || op === "not set") row = [doctype, df.fieldname, "is", op];
            else {
                if (entered === undefined || entered === null || entered === "") return frappe.msgprint(__("Enter a value"));
                if (["like","not like"].includes(op) && !String(entered).includes("%")) entered = `%${entered}%`;
                row = [doctype, df.fieldname, op, entered];
            }
            this.addSpecial({kind:"related", doctype, quantifier:quantifier.get_value() || "any", filters:[[row]]}, group);
            dialog.hide();
        });
        setTimeout(() => value.$input?.trigger("focus"), 50);
    }
    async addField(group, fieldname, condition=null, value=null, doctype=null) {
        const item = group || this.groups[0] || null;
        const dt = doctype || this.doctype;
        if (!item) { await this.addGroup([[dt, fieldname, condition || "=", value ?? ""]], false); return; }
        await item.filter.add_filter(dt, fieldname, condition || undefined, value ?? undefined);
        this.changed();
    }
    groupDefinition(item) {
        const conditions = [...reachStoredFilters(item.filter), ...item.specials,
            ...item.children.map(child => this.groupDefinition(child)).filter(Boolean)];
        return conditions.length ? {operator:item.match, conditions} : null;
    }
    definition() {
        const groups = this.groups.map(item => this.groupDefinition(item)).filter(Boolean);
        const legacy = this.groups.map(item => reachStoredFilters(item.filter)).filter(group => group.length);
        const nested = this.groups.some(item => item.children.length || item.specials.length);
        groups.push(...this.specials);
        const custom = nested || this.specials.length || this.$root.find(".rs-match").val() === "AND" || groups.some(g => g.operator === "OR");
        return {
            filter_groups_json: JSON.stringify(legacy),
            filter_expression_json: custom && groups.length ? JSON.stringify({operator: this.$root.find(".rs-match").val(), conditions: groups}) : "",
            exclude_filters_json: JSON.stringify(this.exclusions.map(i => reachStoredFilters(i.filter)).filter(g => g.length)),
            exclude_segments_json: JSON.stringify(this.segmentExclusionControl.get_value() || []),
        };
    }
    serialize() {
        if (this.ready && !this.disposed) {
            const definition = this.definition();
            const signature = JSON.stringify(definition);
            // Preserve untouched saved JSON, including equivalent child order.
            // A description-only save must not start a Static recalculation.
            if (signature !== this.definitionSignature) {
                Object.assign(this.frm.doc,definition);
                this.definitionSignature = signature;
            }
        }
    }
    changed() {
        if (!this.ready || this.disposed || !this.canWrite) return;
        const definition = this.definition();
        const signature = JSON.stringify(definition);
        if (signature === this.definitionSignature) return;
        this.definitionSignature = signature;
        Object.assign(this.frm.doc, definition);
        this.frm.dirty();
        this.schedulePreview();
    }
    schedulePreview() {
        clearTimeout(this.timer);
        this.timer = setTimeout(() => this.load(true), 400);
    }
    async load(reset) {
        if (!this.ready || this.disposed) return;
        if (this.tab === "excluded") return this.loadExcluded();
        if (this.tab === "history") return this.loadHistory();
        if (this.tab === "changes") return this.loadChanges(0);
        if (this.tab === "used") return this.loadUsage();
        const sequence = ++this.sequence;
        if (reset) { this.page = 0; this.cursors = [null]; }
        const args = {segment_name: this.frm.is_new() ? null : this.frm.doc.name, after: this.cursors[this.page], page_length: 50, search: this.$root.find(".rs-search").val(), include_count: reset ? 1 : 0};
        if (this.sortBy) { args.sort_by = this.sortBy; args.sort_order = this.sortOrder || "asc"; }
        if (this.frm.is_dirty() || this.frm.is_new()) {
            this.serialize();
            args.definition = JSON.stringify({audience_doctype: this.doctype, filter_groups_json: this.frm.doc.filter_groups_json,
                filter_expression_json: this.frm.doc.filter_expression_json, exclude_filters_json: this.frm.doc.exclude_filters_json,
                exclude_segments_json: this.frm.doc.exclude_segments_json, exclude_email_groups_json: this.frm.doc.exclude_email_groups_json});
        }
        this.$root.find(".rs-results").text(__("Loading…"));
        this.$root.find(".rs-next,.rs-prev").prop("disabled", true);
        try {
            const {message: data} = await frappe.call({method: "finbyzreach.segments.preview_segment_page", args});
            if (sequence !== this.sequence) return;
            clearTimeout(this.snapshotTimer);
            if (!this.frm.is_dirty() && data.snapshot_status !== (this.frm.doc.snapshot_status || "Ready")) {
                this.frm.reload_doc();return;
            }
            if (["Queued","Building"].includes(data.snapshot_status)) this.snapshotTimer = setTimeout(()=>this.load(true),2000);
            const escape = frappe.utils.escape_html;
            this.columns = data.columns;
            // SEG-36: segment type and size sit at the top right of the records panel.
            this.summaryBase = `${__(data.segment_type || this.frm.doc.segment_type)} · ${__(data.snapshot_status || "Ready")}${this.stamps()}`;
            if (data.count !== null) this.summaryCount = __("{0} members", [data.count]);
            this.$root.find(".rs-summary").text(this.summaryCount ? `${this.summaryBase} · ${this.summaryCount}` : this.summaryBase);
            if (data.count !== null) this.$root.find(".rs-count").text(__("{0} members · {1} excluded", [data.count, data.excluded_count ?? 0]));
            const showActions = this.canWrite && !this.frm.is_new();
            const columns = data.columns.map(c => `<col class="${c === "name" ? "rs-name-column" : "rs-data-column"}">`).join("");
            const minWidth = data.columns.reduce((width, c) => width + (c === "name" ? 280 : 180), showActions ? 100 : 0);
            const head = data.columns.map(c => {
                const label = this.columnLabel(c);
                const arrow = this.sortBy === c ? (this.sortOrder === "desc" ? " ▼" : " ▲") : "";
                if (c.startsWith("_address_")) return `<th title="${escape(label)}">${escape(label)}</th>`;
                return `<th title="${escape(label)}" class="rs-sortable" data-sort="${escape(c)}" style="cursor:pointer" aria-sort="${this.sortBy === c ? (this.sortOrder === "desc" ? "descending" : "ascending") : "none"}">${escape(label)}${arrow}</th>`;
            }).join("");
            const rows = data.rows.map(row => {
                const cells = data.columns.map(c => {
                    const value = escape(String(row[c] ?? ""));
                    const content = c === "name" ? `<a href="/app/${frappe.router.slug(this.doctype)}/${encodeURIComponent(row.name)}">${value}</a>` : value;
                    return `<td title="${value}">${content}</td>`;
                }).join("");
                const action = showActions ? `<td><button type="button" class="btn btn-default btn-sm" data-exclude="${escape(row.name)}">${__("Exclude")}</button></td>` : "";
                return `<tr>${cells}${action}</tr>`;
            }).join("");
            this.$root.find(".rs-results").html(rows ? `<table class="table table-bordered" style="min-width:${minWidth}px"><colgroup>${columns}${showActions ? '<col class="rs-action-column">' : ""}</colgroup><thead><tr>${head}${showActions ? `<th><span class="sr-only">${__("Actions")}</span></th>` : ""}</tr></thead><tbody>${rows}</tbody></table>` : `<p>${__("No matching records")}</p>`);
            this.cursors[this.page+1] = data.next_cursor;
            this.$root.find(".rs-page").text(__("Page {0}", [this.page+1]));
            this.$root.find(".rs-prev").prop("disabled", !this.page);
            this.$root.find(".rs-next").prop("disabled", !data.has_more);
        } catch (error) {
            if (sequence === this.sequence) this.$root.find(".rs-results").text(__("Preview unavailable. Check the filters and try again."));
        }
    }
    // EM-37: the exact time the segment was created and last changed, and by whom.
    stamps() {
        const doc = this.frm.doc;
        if (this.frm.is_new() || !doc.creation) return "";
        const when = value => frappe.datetime.str_to_user(String(value).split(".")[0]);
        return " · " + __("Created {0} by {1}", [when(doc.creation), doc.owner]) + " · " + __("Modified {0} by {1}", [when(doc.modified), doc.modified_by]);
    }
    // EM-37: click a header to sort, click again to reverse, a third time to clear.
    sort(column) {
        if (this.sortBy !== column) { this.sortBy = column; this.sortOrder = "asc"; }
        else if (this.sortOrder === "asc") this.sortOrder = "desc";
        else { this.sortBy = null; this.sortOrder = "asc"; }
        return this.load(true);
    }
    async mutate(records, action) {
        if (this.frm.is_dirty()) return frappe.msgprint(__("Save the segment before changing members."));
        const {message} = await frappe.call({method: "finbyzreach.segments.change_segment_members", args: {segment_name: this.frm.doc.name, records: JSON.stringify(records), action}});
        if (action === "add" && message?.still_excluded) frappe.reach_segment_membership?.report("add", message.still_excluded, this.frm.doc.name);
        this.frm.reload_doc();
    }
    setTab(tab, load=true) {
        this.tab = tab;
        this.frm._segment_tab = tab;
        for (const name of ["members","excluded","used","changes","history"]) this.$root.find(`.rs-${name}-view`).prop("hidden",name !== tab);
        if (load) this.load(true);
    }
    async loadChanges(start=0) {
        // SEG-51: who changed which filter or exclusion, in plain words.
        if (this.frm.is_new()) return;
        const sequence = ++this.sequence;
        const {message:data} = await frappe.call({method:"finbyzreach.segment_changelog.definition_changes",type:"GET",
            args:{segment_name:this.frm.doc.name,start,page_length:20}});
        if (this.disposed || sequence !== this.sequence) return;
        const escape = frappe.utils.escape_html;
        const icon = {added:"+", removed:"−", changed:"~"};
        const html = data.entries.map(entry => `<div class="rs-change"><div class="text-muted">${escape(frappe.datetime.str_to_user(entry.when))} · ${escape(entry.by)}</div>
            <ul class="list-unstyled">${entry.changes.map(c => `<li class="rs-change-${c.type}"><strong>${icon[c.type] || ""}</strong> ${escape(c.text)}</li>`).join("") || `<li class="text-muted">${__("Settings saved")}</li>`}</ul></div>`).join("");
        const $results = this.$root.find(".rs-changes-results");
        $results.html(start ? $results.html() + html : html || `<p class="text-muted">${__("No filter or exclusion has been changed yet.")}</p>`);
        this.changesNext = start + 20;
        this.$root.find(".rs-changes-more").prop("hidden", !data.has_more).off("click").on("click", () => this.loadChanges(this.changesNext));
    }
    async loadExcluded() {
        if (this.frm.is_new()) return;
        const sequence = ++this.sequence;
        this.frm._segment_excluded_page = this.excludedPage;
        const {message:data} = await frappe.call({method:"finbyzreach.segments.excluded_segment_records",type:"GET",
            args:{segment_name:this.frm.doc.name,start:this.excludedPage*50,with_paging:1,search:this.$root.find(".rs-excluded-search").val() || ""}});
        if (this.disposed || sequence !== this.sequence) return;
        const escape = frappe.utils.escape_html;
        const columns = data.columns || ["name"];
        const label = c => this.columnLabel(c);
        const cell = (row, c) => {
            const value = escape(String((c === "name" ? row.record_name : row.values?.[c]) ?? ""));
            return c === "name" ? `<a href="/app/${frappe.router.slug(this.doctype)}/${encodeURIComponent(row.record_name)}">${value}</a>` : value;
        };
        const canExport = frappe.model.can_export?.("Reach Segment", this.frm);
        this.$root.find(".rs-excluded-export").prop("hidden", !canExport);
        this.$root.find(".rs-excluded-columns").prop("hidden", !this.canWrite);
        this.$root.find(".rs-excluded-count").text(__("{0} excluded", [data.total ?? (this.frm.doc.excluded_count || 0)]));
        this.$root.find(".rs-excluded-results").html(data.rows.length ? `<table class="table table-bordered"><thead><tr>${columns.map(c=>`<th>${escape(label(c))}</th>`).join("")}<th>${__("Reason")}</th><th>${__("By")}</th><th>${__("When")}</th><th></th></tr></thead><tbody>${data.rows.map(row=>`<tr>${columns.map(c=>`<td>${cell(row,c)}</td>`).join("")}<td>${escape(row.reason || "")}</td><td>${escape(row.owner || "")}</td><td>${escape(reachTime(row.creation))}</td><td>${row.manual && this.canWrite ? `<button type="button" class="btn btn-default btn-xs" data-restore="${escape(row.record_name)}">${__("Restore")}</button>`:""}</td></tr>`).join("")}</tbody></table>` : `<p>${__("No excluded records")}</p>`);
        this.$root.find(".rs-excluded-prev").prop("disabled",!this.excludedPage);
        this.$root.find(".rs-excluded-next").prop("disabled",!data.has_more);
        this.$root.find(".rs-excluded-page").text(__("Page {0}",[this.excludedPage+1]));
    }
    async loadHistory(after=null) {
        if (this.frm.is_new()) return;
        const sequence = ++this.sequence;
        const {message:data} = await frappe.call({method:"finbyzreach.segments.segment_history",type:"GET",args:{segment_name:this.frm.doc.name,after}});
        if (this.disposed || sequence !== this.sequence) return;
        const escape = frappe.utils.escape_html;
        this.historyCursor = data.next_cursor;
        this.$root.find(".rs-history-next").prop("disabled",!data.next_cursor);
        this.$root.find(".rs-history-results").html(`<table class="table table-bordered"><thead><tr><th>${__("Record")}</th><th>${__("Change")}</th><th>${__("By")}</th><th>${__("When")}</th></tr></thead><tbody>${data.events.map(row=>`<tr><td>${escape(row.record_name || "")}</td><td>${escape(__(row.event))}</td><td>${escape(row.actor || "")}</td><td>${escape(reachTime(row.event_time))}</td></tr>`).join("")}</tbody></table>`);
        if (!after && data.samples.length && frappe.Chart) {
            this.$root.find(".rs-chart").empty();
            // SEG-49: short labels (day.month.) fit under the chart; the tooltip shows the full date.
            const short = value => { const [year, month, day] = String(value).split(" ")[0].split("-"); return day && month ? `${day}.${month}.` : String(value); };
            new frappe.Chart(this.$root.find(".rs-chart")[0],{type:"line",height:200,axisOptions:{xIsSeries:1},
                tooltipOptions:{formatTooltipX:label=>label},
                data:{labels:data.samples.map(row=>short(row.sample_date)),datasets:[{name:__("Members"),values:data.samples.map(row=>row.member_count)}]}});
            this.$root.find(".rs-chart").attr("title",__("Members per day"));
        }
    }
    async fetchUsage() {
        if (this.frm.is_new()) return null;
        if (!this.usagePromise) this.usagePromise = Promise.resolve().then(() => frappe.call({method:"finbyzreach.segments.segment_usage",type:"GET",
            args:{segment_name:this.frm.doc.name}})).then(r => r?.message || null).catch(() => { this.usagePromise = null; return null; });
        return this.usagePromise;
    }
    async showUsageWarning() {
        // SEG-41 / SEG-43: warn before editing, naming what depends on this segment.
        const usage = await this.fetchUsage();
        if (!usage || this.disposed) return;
        if (!this.frm.dashboard?.set_headline_alert) return;
        const names = [...usage.workflows.map(w => w.title), ...usage.campaigns.filter(c => c.live || c.status === "Draft").map(c => c.title)];
        if (!names.length) return;
        const escape = frappe.utils.escape_html;
        const message = usage.live
            ? __("Used in live automations or scheduled emails: {0}. Changes apply to them immediately; it cannot be deleted or archived.", [escape(names.join(", "))])
            : __("Used in: {0}. Changes affect these drafts.", [escape(names.join(", "))]);
        this.frm.dashboard.set_headline_alert(message, usage.live ? "red" : "orange");
    }
    async loadUsage() {
        if (this.frm.is_new()) return;
        const sequence = ++this.sequence;
        this.usagePromise = null;
        const usage = await this.fetchUsage();
        if (!usage || this.disposed || sequence !== this.sequence) return;
        const escape = frappe.utils.escape_html;
        const rows = [];
        // Keep the sidebar the segment was opened in (Megasol Marketing) when the designer opens.
        const sidebar = encodeURIComponent(frappe.app?.sidebar?.current_module || "");
        for (const w of usage.workflows) rows.push([__("Workflow"), `/app/automation-workflow-designer/${encodeURIComponent(w.name)}${sidebar ? `/${sidebar}` : ""}`, w.title, __(w.status || ""), w.live]);
        for (const c of usage.campaigns) {
            const draft = c.status === "Draft";
            const url = draft ? `/app/email-campaign-studio?studio_campaign=${encodeURIComponent(c.name)}` : `/app/email-campaign-report?campaign=${encodeURIComponent(c.name)}`;
            rows.push([c.role === "exclude" ? __("Email (excluded)") : __("Email"), url, c.title, __(c.status), c.live]);
        }
        for (const name of usage.segments) rows.push([__("Segment"), `/app/reach-segment/${encodeURIComponent(name)}`, name, __("References this segment"), false]);
        const hidden = usage.hidden_campaigns + usage.hidden_segments;
        this.$root.find(".rs-used-results").html(rows.length || hidden ? `<table class="table table-bordered"><thead><tr><th>${__("Type")}</th><th>${__("Name")}</th><th>${__("Status")}</th><th>${__("Effect")}</th></tr></thead><tbody>${rows.map(r => `<tr><td>${escape(r[0])}</td><td><a href="${r[1]}">${escape(r[2])}</a></td><td>${escape(r[3])}</td><td>${r[4] ? __("Cannot be deleted or archived while live") : __("Editing possible")}</td></tr>`).join("")}</tbody></table>${hidden ? `<p class="text-muted">${__("{0} more items you do not have access to.", [hidden])}</p>` : ""}` : `<p>${__("Not used yet")}</p>`);
    }
    async exportDialog(format, scope="members") {
        const {message:data} = await frappe.call({method:"finbyzreach.segments.segment_columns",type:"GET",args:{segment_name:this.frm.doc.name}});
        const dialog = new frappe.ui.Dialog({title:scope === "excluded" ? __("Export excluded records") : __("Export columns"),fields:[{fieldname:"columns",fieldtype:"MultiSelectList",label:__("Columns"),reqd:1,
            // SEG-37: labels ("Mobile No"), not field names, in the options and the selection.
            get_data:txt=>data.fields.map(field=>({value:field.value,label:__(field.label || field.description || field.value),description:""}))
                .filter(field=>field.label.toLowerCase().includes((txt || "").toLowerCase()))},
            {fieldname:"header_language",fieldtype:"Select",label:__("Column headers"),options:[{value:"",label:__("Field names")},{value:"DE",label:"DE"},{value:"FR",label:"FR"},{value:"IT",label:"IT"},{value:"EN",label:"EN"}],default:"EN"}],
            primary_action_label:__("Export"),primary_action:async values=>{
                await frappe.call({method:"finbyzreach.segments.request_segment_export",args:{segment_name:this.frm.doc.name,file_format:format,columns:JSON.stringify(values.columns),header_language:values.header_language || "",scope}});
                dialog.hide();frappe.show_alert(__("Preparing export in the background"));
            }});
        dialog.show();
        await dialog.fields_dict.columns.set_options();
        dialog.set_value("columns",data.columns);
    }
    // SEG-48: Street, Postal Code, City and Country come from the primary address, not from a field.
    columnLabel(c) {
        const address = {_address_line1: __("Street"), _address_pincode: __("Postal Code"), _address_city: __("City"), _address_country: __("Country")};
        return c === "name" ? __("ID") : address[c] || __(frappe.meta.get_docfield(this.doctype, c)?.label || c);
    }
    async columnsDialog() {
        if (!this.canWrite) return;
        // The server lists what this user may show, including the address columns of a Contact or
        // Customer (SEG-48), which are not fields of the DocType.
        const {message:data} = await frappe.call({method:"finbyzreach.segments.segment_columns",type:"GET",args:{segment_name:this.frm.doc.name}});
        const current = frappe.utils.parse_json(this.frm.doc.columns_json || "[]");
        // Searchable list: doctypes have many fields (SEG-37).
        // SEG-37: labels ("Mobile No"), not field names, in the options and the selection.
        const options = data.fields.map(f => ({value: f.value, label: __(f.label || f.value), description: ""}));
        const dialog = new frappe.ui.Dialog({title: __("Visible and exported columns"), fields: [{fieldname: "columns", fieldtype: "MultiSelectList", label: __("Columns"), get_data: txt => options.filter(f => f.label.toLowerCase().includes((txt || "").toLowerCase()))}], primary_action_label: __("Save"), primary_action: async values => { await this.frm.set_value("columns_json", JSON.stringify(values.columns)); dialog.hide(); await this.frm.save(); }});
        dialog.show(); dialog.fields_dict.columns.set_options(); dialog.set_value("columns", current);
    }
    actions() {
        if (this.frm.is_new()) return;
        if (frappe.model.can_export("Reach Segment", this.frm)) {
            for (const format of ["csv", "xlsx"]) this.frm.add_custom_button(__("Export {0}", [format.toUpperCase()]),()=>this.exportDialog(format), __("Export"));
        }
        this.frm.add_custom_button(__("Excluded"),()=>this.setTab("excluded"));
        this.showUsageWarning();
        const doc = this.frm.doc;
        const usable = !doc.archived && !doc.snapshot_pending_generation && doc.snapshot_status !== "Failed";
        if (usable && ["Lead","Contact","Customer"].includes(this.doctype) && frappe.model.can_create?.("Campaign")) {
            this.frm.add_custom_button(__("Send email"), () => {
                frappe.route_options = {reach_segment: doc.name, reach_audience: this.doctype};
                frappe.set_route("email-campaign-studio");
            });
        }
        if (usable && frappe.model.can_create?.("Automation Workflow")) {
            this.frm.add_custom_button(__("Use in workflow"), async () => {
                const {message} = await frappe.call({method:"finbyzreach.segments.create_workflow_for_segment",args:{segment_name:doc.name},
                    freeze:true,freeze_message:__("Creating workflow…")});
                frappe.set_route("automation-workflow-designer", message, frappe.app?.sidebar?.current_module || "");
            });
            // WF-04: start an existing manual workflow for everyone in this segment, right now.
            if (frappe.manual_workflow_start) this.frm.add_custom_button(__("Start workflow…"), () => frappe.manual_workflow_start.ask({
                doctype: this.doctype,
                subject: __("Every member of “{0}” ({1}) will be started.", [doc.name, doc.member_count || 0]),
                run: async (workflow, key) => (await frappe.call({method: "finbyzai.workflow_builder.api.enroll_manual_segment", type: "POST", freeze: true,
                    args: {workflow_id: workflow, segment_name: doc.name, idempotency_key: key}})).message,
            }));
        }
        if (!this.canWrite) return;
        if (this.frm.doc.snapshot_status === "Failed") this.frm.add_custom_button(__("Retry membership preparation"),async()=>{
            await frappe.call({method:"finbyzreach.segments.retry_segment_snapshot",args:{segment_name:this.frm.doc.name}});
            this.frm.reload_doc();
        });
        if (this.frm.doc.segment_type === "Static") {
            this.frm.add_custom_button(__("Add members"), () => {
                const dialog = new frappe.ui.Dialog({title: __("Add members"), fields: [{fieldname: "records", fieldtype: "MultiSelectList", label: __("Records"), get_data: txt => frappe.db.get_link_options(this.doctype, txt)}], primary_action_label: __("Add"), primary_action: values => { if (!values.records?.length) return frappe.msgprint(__("Choose at least one record")); dialog.hide(); this.mutate(values.records, "add"); }});
                dialog.show();
            });
        }
        // SEG-32: archive or restore from the ⋯ menu. A segment used by a live workflow or a scheduled email is refused with the reason.
        const archived = Boolean(this.frm.doc.archived);
        this.frm.page.add_menu_item(archived ? __("Restore") : __("Archive"), async () => {
            const {message} = await frappe.call({method: "finbyzreach.segments.set_segments_archived", type: "POST", args: {names: [this.frm.doc.name], archived: archived ? 0 : 1}});
            const failed = message?.failed?.[0];
            if (failed) return frappe.msgprint({title: archived ? __("The segment was not restored") : __("The segment was not archived"), indicator: "orange", message: frappe.utils.escape_html(failed.reason)});
            frappe.show_alert({message: archived ? __("Segment restored") : __("Segment archived"), indicator: "green"});
            this.frm.reload_doc();
        });
        this.frm.add_custom_button(__("Columns"), () => this.columnsDialog());
        // SEG-34: the dialog is called "Duplicate segment" (Frappe's default title is "Enter Value").
        this.frm.add_custom_button(__("Duplicate"), () => frappe.prompt([{fieldname: "new_name", fieldtype: "Data", label: __("New name"), reqd: 1}, {fieldname: "copy_members", fieldtype: "Check", label: __("Copy current static members")}], async values => {
            const {message} = await frappe.call({method: "finbyzreach.segments.duplicate_segment", args: {segment_name: this.frm.doc.name, ...values}});
            frappe.set_route("Form", "Reach Segment", message);
        }, __("Duplicate segment"), __("Duplicate")));
    }
}
// The filter editor draws into the read-only filter_groups_json field, and Frappe hides a
// read-only field without a value. A new segment has none, so the editor stayed hidden and an
// Active segment could not be saved ("needs at least one filter group"). Start with an empty list.
function ensureFilterField(frm) {
    if (frm.doc.filter_groups_json) return false;
    frm.doc.filter_groups_json = "[]";
    return true;
}
frappe.ui.form.on("Reach Segment", {
    onload(frm) { ensureFilterField(frm); },
    refresh(frm) {
        if (ensureFilterField(frm)) frm.refresh_field("filter_groups_json");
        const current = frm.builder;
        // Frappe refreshes the form after every save, including autosave. When this editor just saved
        // its own filters, keep the rows on screen so a condition being typed is not wiped.
        if (current?.ready && !current.disposed && current.docName === frm.doc.name && Date.now() - (frm._rs_saved_at || 0) < 20000) {
            frm._rs_saved_at = 0;
            current.afterSave();
            return;
        }
        current?.dispose();
        frm.builder = new ReachSegmentBuilder(frm);
    },
    audience_doctype(frm) { if (frm.is_new()) { frm.doc.filter_groups_json = "[]"; frm.doc.filter_expression_json = ""; frm.trigger("refresh"); } },
    async validate(frm) {
        await frm.builder?.initialized;
        frm.builder?.serialize();
        frm._rs_saved_at = Date.now();
    }
});
