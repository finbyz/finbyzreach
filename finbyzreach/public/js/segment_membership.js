frappe.reach_segment_membership = frappe.reach_segment_membership || {};
frappe.reach_segment_membership.report = function(action, excluded, segment) {
    if (action === "add" && excluded) {
        frappe.msgprint(__("{0} record(s) were not added because they are excluded from {1}. Undo the exclusion in the segment's Excluded tab first.",
            [excluded, frappe.utils.escape_html(segment)]));
        return;
    }
    frappe.show_alert({message:__(action === "add" ? "Members added" : "Members removed"), indicator:"green"});
};
frappe.reach_segment_membership.setup_list = function(doctype) {
    const previous = frappe.listview_settings[doctype] || {};
    if (previous._reachSegmentActions) return;
    frappe.listview_settings[doctype] = {...previous, _reachSegmentActions:true, onload(list) {
        previous.onload?.(list);
        if (frappe.model.can_read("Reach Segment")) {
            // SEG-46: filter this List / Report View (and reports saved from it) by segment.
            list.page.add_menu_item(__("Filter by segment"), () => {
                frappe.prompt({fieldname:"segment",fieldtype:"Link",options:"Reach Segment",label:__("Segment"),reqd:1,
                    get_query:()=>({filters:{audience_doctype:doctype,archived:0}})}, async values => {
                    const {message} = await frappe.call({method:"finbyzreach.segments.segment_filter_names",type:"GET",args:{segment_name:values.segment}});
                    await list.filter_area.remove("name");
                    await list.filter_area.add([[doctype, "name", "in", message.names]]);
                    frappe.show_alert({message:__("Showing {0} members of {1}", [message.count, frappe.utils.escape_html(values.segment)]), indicator:"blue"});
                }, __("Filter by segment"), __("Apply"));
            });
        }
        if (!frappe.model.can_write("Reach Segment")) return;
        list.page.add_action_item(__("Create segment from selection"), () => {
            const records = list.get_checked_items().map(row => row.name);
            if (!records.length) return frappe.msgprint(__("Select records first"));
            frappe.prompt({fieldname:"name",fieldtype:"Data",label:__("Segment name"),reqd:1}, async values => {
                const {message} = await frappe.call({method:"finbyzreach.segments.create_segment",args:{segment_name:values.name,segment_type:"Static",filter_groups:"[]",audience_doctype:doctype}});
                for (let start=0;start<records.length;start+=500) await frappe.call({method:"finbyzreach.segments.change_segment_members",args:{segment_name:message.name,records:JSON.stringify(records.slice(start,start+500)),action:"add"}});
                frappe.set_route("Form","Reach Segment",message.name);
            });
        });
        for (const [label,action] of [["Add to segment","add"],["Remove from segment","exclude"]]) {
            list.page.add_action_item(__(label), () => {
                const records = list.get_checked_items().map(row=>row.name);
                if (!records.length) return frappe.msgprint(__("Select records first"));
                frappe.prompt({fieldname:"segment",fieldtype:"Link",options:"Reach Segment",label:__("Static segment"),reqd:1,
                    get_query:()=>({filters:{audience_doctype:doctype,segment_type:"Static",archived:0}})},async values=>{
                    let excluded = 0;
                    for (let start=0;start<records.length;start+=500) {
                        const {message} = await frappe.call({method:"finbyzreach.segments.change_segment_members",
                            args:{segment_name:values.segment,records:JSON.stringify(records.slice(start,start+500)),action}});
                        excluded += message?.still_excluded || 0;
                    }
                    frappe.reach_segment_membership.report(action, excluded, values.segment);
                });
            });
        }
    }};
};

frappe.reach_segment_membership.render_section = function(frm, segments, load_more) {
    const escape = frappe.utils.escape_html;
    frm.dashboard.wrapper?.find(".reach-segments-section").remove();
    frm.dashboard.parent?.find(".reach-segments-section").remove();
    frm.layout?.wrapper?.find(".reach-segments-section").remove();
    const links = segments.map(name => `<a class="reach-segment-pill" href="/app/reach-segment/${encodeURIComponent(name)}">${escape(name)}</a>`).join("");
    const title = __("Segments ({0}{1})", [segments.length, load_more ? "+" : ""]);
    // Not a Frappe "form-section": the form layout hides form sections without fields ("empty-section").
    const $section = $(`<div class="card-section reach-segments-section" style="padding: var(--padding-md) var(--padding-lg); border-bottom: 1px solid var(--border-color);">
        <div class="section-head">${escape(title)}</div>
        <div class="section-body"><div class="reach-segment-list">${links || `<span class="text-muted">${__("Not in any segment")}</span>`}
        ${load_more ? `<button type="button" class="btn btn-default btn-xs reach-segment-more">${__("Show more")}</button>` : ""}</div></div></div>`);
    $section.find(".reach-segment-more").on("click", () => load_more());
    // SEG-39: shown at the top of the first tab, so it is visible without opening Connections.
    const $firstTab = frm.layout?.tabs?.[0]?.wrapper;
    const $target = $firstTab?.length ? $firstTab : frm.layout?.wrapper?.find(".form-page").first();
    if ($target?.length) $target.prepend($section);
    else $(frm.dashboard.add_section($section.find(".section-body").html(), title, "custom reach-segments-section"));
};

for (const doctype of ["Lead", "Contact", "Customer", "Opportunity", "Sales Order"]) {
    frappe.ui.form.on(doctype, {
        refresh(frm) {
            if (frm.is_new() || !frappe.model.can_read("Reach Segment")) return;
            const recordName = frm.doc.name;
            if (frappe.model.can_write("Reach Segment")) {
                frm.add_custom_button(__("Add to segment"), () => {
                    frappe.prompt({fieldname:"segment", fieldtype:"Link", options:"Reach Segment", label:__("Static segment"), reqd:1,
                        description:__("Add this record manually. Existing exclusions still take precedence."),
                        get_query:()=>({filters:{audience_doctype:doctype, segment_type:"Static", archived:0}})}, async values => {
                        const {message} = await frappe.call({method:"finbyzreach.segments.change_segment_members", type:"POST",
                            args:{segment_name:values.segment, records:JSON.stringify([recordName]), action:"add"}});
                        frappe.reach_segment_membership.report("add", message?.still_excluded || 0, values.segment);
                        if (frm.doc.name === recordName) await load();
                    }, __("Add to segment"), __("Add"));
                });
            }
            // SEG-39: a compact "Segments" section in the form, each segment a link.
            let found = [];
            const load = async after => {
                const {message} = await frappe.call({method:"finbyzreach.segments.record_segments",type:"GET",args:{doctype,name:recordName,after,paginated:1}});
                if (frm.doc.name !== recordName) return;
                found = after ? found.concat(message.segments || []) : (message.segments || []);
                frappe.reach_segment_membership.render_section(frm, found, message.next_cursor ? () => load(message.next_cursor) : null);
            };
            load();
        }
    });
    frappe.reach_segment_membership.setup_list(doctype);
}

frappe.realtime.on("reach_segment_export_ready", data => {
    const url = String(data.file_url || "");
    if (!url.startsWith("/private/files/")) return;
    frappe.msgprint({title:__("Segment export ready"),message:`<a href="${frappe.utils.escape_html(url)}" download>${__("Download export")}</a>`});
});
