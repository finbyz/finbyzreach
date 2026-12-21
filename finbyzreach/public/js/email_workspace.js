// Navigation between existing Desk routes; no replacement pages or data writes.
frappe.provide("frappe.email_workspace");
frappe.provide("frappe.reach_marketing");

// One place: a Desk URL that names the sidebar on screen, so Reach pages (Studio, report,
// lists) open inside the Reach sidebar, also after a reload. The sidebar lists them.
frappe.reach_marketing.url = function (path) {
    const sidebars = frappe.boot?.module_sidebars || {};
    const shell = ["Reach Sidebar", "Reach", frappe.app?.sidebar?.current_module].find(name => name && sidebars[name]);
    return shell && frappe.router?.shell_slug
        ? `/desk/${frappe.router.shell_slug(shell)}/${path}` : `/desk/${path}`;
};
// Languages marketing configured in Subscription Center Settings, the same list the consent pages use
// (the server puts it in the boot info). Falls back to English before it is configured.
frappe.reach_marketing.language_options = function (withBlank) {
    const configured = frappe.boot?.finbyzreach_languages;
    const rows = configured?.length ? configured
        : [["en", "English"]];
    const options = rows.map(([code, label]) => ({value: code, label: label && label !== code ? `${label} (${code})` : code}));
    return withBlank ? [{value: "", label: ""}, ...options] : options;
};
// The site's default e-mail language (System Settings language when configured, else English).
frappe.reach_marketing.default_language = function () {
    return frappe.boot?.finbyzreach_default_language || frappe.boot?.finbyzreach_languages?.[0]?.[0] || "en";
};
frappe.reach_marketing.go = function (url) {
    frappe.route_options = {};
    window.history.pushState(null, null, url);
    frappe.router.route();
};
// Desk lists the pages a user may open in boot.page_info; without it, keep the old behaviour.
frappe.reach_marketing.can_open_studio = function () {
    const pages = frappe.boot?.page_info;
    return !pages || Object.hasOwn(pages, "email-campaign-studio");
};
frappe.reach_marketing.studio_url = function (campaign, extra) {
    // A user who may read campaigns but not open the studio gets the read-only Campaign form,
    // not a link that ends on "You cannot open Email Campaign Studio".
    if (campaign && !frappe.reach_marketing.can_open_studio() && frappe.model.can_read("Campaign")) {
        return frappe.utils.get_form_link("Campaign", campaign);
    }
    const params = new URLSearchParams(extra || {});
    if (campaign) params.set("campaign", campaign);
    else params.set("new", Date.now().toString(36));
    return frappe.reach_marketing.url(`email-campaign-studio?${params.toString()}`);
};

// A small ⋯ menu attached to <body>, so scrolling list containers do not clip it.
// items: [{label, action, danger}]
frappe.reach_marketing.row_menu = function (button, items) {
    const $existing = $(".mm-row-menu");
    const same = $existing.data("owner") === button;
    $existing.remove();
    $(document).off("mousedown.mmmenu keydown.mmmenu");
    if (same || !items.length) return;
    const escape = frappe.utils.escape_html;
    const $menu = $(`<div class="dropdown-menu show mm-row-menu" role="menu">${items.map((item, index) =>
        `<a class="dropdown-item${item.danger ? " text-danger" : ""}" href="#" role="menuitem" data-index="${index}">${escape(item.label)}</a>`).join("")}</div>`)
        .data("owner", button).appendTo(document.body);
    const rect = button.getBoundingClientRect();
    const width = $menu.outerWidth();
    const height = $menu.outerHeight();
    const top = rect.bottom + 4 + height > window.innerHeight ? Math.max(8, rect.top - height - 4) : rect.bottom + 4;
    $menu.css({position: "fixed", top, left: Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8)), zIndex: 1060});
    const close = () => { $menu.remove(); $(document).off("mousedown.mmmenu keydown.mmmenu"); };
    $menu.on("click", "[data-index]", event => {
        event.preventDefault();
        close();
        items[Number($(event.currentTarget).attr("data-index"))].action();
    });
    $(document).on("mousedown.mmmenu", event => { if (!$(event.target).closest(".mm-row-menu").length && event.target !== button) close(); });
    $(document).on("keydown.mmmenu", event => { if (event.key === "Escape") close(); });
    $menu.find(".dropdown-item").first().trigger("focus");
};

frappe.reach_marketing.menu_button = function (label) {
    return `<button type="button" class="btn btn-xs btn-link mm-row-menu-btn" aria-haspopup="true" aria-label="${frappe.utils.escape_html(label)}">${frappe.utils.icon("dot-horizontal", "sm")}</button>`;
};

// EM-25: pause, resume or cancel a sending without leaving Reach.
frappe.reach_marketing.campaign_action = function (campaign, action, done) {
    const questions = {
        pause: __("Pause future batches? Emails already queued may still be delivered."),
        resume: __("Resume all remaining planned recipients from the next valid sending slot?"),
        cancel: __("Cancel every recipient that has not yet been queued? This preserves delivery history and cannot be undone."),
    };
    frappe.confirm(questions[action], () => frappe.call({
        method: "finbyzreach.marketing_actions.campaign_action", type: "POST", args: {campaign_name: campaign, action}, freeze: true,
    }).then(({message}) => {
        if (message?.message) frappe.show_alert({message: message.message, indicator: "green"});
        done?.(message);
    }));
};
frappe.reach_marketing.campaign_action_labels = () => ({pause: __("Pause"), resume: __("Resume"), cancel: __("Cancel sending")});

// EM-41: duplicate a sending with the Studio's duplicate, then open the copy in the Studio.
frappe.reach_marketing.duplicate_campaign = function (campaign, done) {
    return frappe.call({method: "finbyzreach.marketing_actions.duplicate_campaign", type: "POST", args: {campaign_name: campaign}, freeze: true})
        .then(({message}) => {
            const name = typeof message === "string" ? message : message?.campaign || message?.name;
            frappe.show_alert({message: __("Sending duplicated"), indicator: "green"});
            if (name) frappe.reach_marketing.go(frappe.reach_marketing.studio_url(name));
            else done?.();
        });
};

frappe.email_workspace.mount = function (page, active) {
    const $layout = page.main.closest(".layout-main");
    if (!$layout.length || $layout.prev(".email-workspace-tabs").length) return;
    const url = frappe.reach_marketing.url;
    const tabs = [
        {key: "emails", label: __("Emails"), url: url("email-template"), allowed: frappe.model.can_read("Email Template")},
        {key: "statistics", label: __("Statistics"), url: url("email-campaign-report"), allowed: frappe.model.can_read("Campaign") && frappe.model.can_read("Email Campaign")},
        {key: "templates", label: __("Templates"), url: url("email-template-master"), allowed: frappe.model.can_read("Email Template Master")},
    ].filter(tab => tab.allowed || tab.key === active);
    const escape = frappe.utils.escape_html;
    const $tabs = $(`<nav class="email-workspace-tabs" aria-label="${escape(__("Email navigation"))}">${tabs.map(tab =>
        `<a class="email-workspace-tab${tab.key === active ? " active" : ""}" href="${tab.url}" data-email-tab="${tab.key}" ${tab.key === active ? 'aria-current="page"' : ""}>${escape(tab.label)}</a>`).join("")}</nav>`).insertBefore($layout);
    $tabs.on("click", "[data-email-tab]", event => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        const tab = tabs.find(item => item.key === $(event.currentTarget).attr("data-email-tab"));
        // The URL names the sidebar on screen, so the Statistics tab stays in Reach.
        if (tab && tab.key !== active) frappe.reach_marketing.go(tab.url);
    });
};
