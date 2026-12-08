// Frappe reads a route that starts with "form" as its standard ["Form", doctype, name]
// spelling. Forms Pro names its DocType "Form", so the Forms list path is ["form"], and
// convert_from_standard_route called slug(undefined): every in-app click on "Forms" threw
// inside set_route and nothing opened (a full page load worked, since it skips set_route).
// A lowercase "form" whose next segment is not a DocType is already a Form DocType path.
(() => {
    const frappe = window.frappe;
    const router = frappe?.router;
    if (!router || router.__form_doctype_guard) return;
    const original = router.convert_from_standard_route;
    router.convert_from_standard_route = function (route) {
        if (Array.isArray(route) && route[0] === "form" && this.routes?.form) {
            const next = route[1];
            const namesDoctype = typeof next === "string" && Boolean(this.routes[this.slug(next)]);
            if (!namesDoctype) return route;
        }
        return original.call(this, route);
    };
    router.__form_doctype_guard = true;

    const sidebar = frappe.ui?.Sidebar?.prototype;
    if (!sidebar) return;

    // Designer links carry the launch sidebar after the document name. Resolve it before
    // Desk rewrites the URL or picks a sidebar from the page's owning app.
    // Megasol Marketing pages. They belong to a technical module (Finbyzreach, Forms Pro, Workflow
    // Builder), so a link without a sidebar segment, an old bookmark or a button elsewhere in Desk
    // would open them in that module's sidebar and drop the Megasol dock. The Marketing sidebar
    // lists each page, so it can show them. The rows must stay in frappe.boot.module_sidebars
    // (a "hidden" row is dropped there and from entity_module), so they are left out of the drawn
    // sidebar below instead.
    const MARKETING_SHELL = "Megasol Marketing Sidebar";
    const MARKETING_PAGES = new Set([
        "forms-pro-designer",
        "automation-workflow-designer",
        "email-campaign-studio",
        "email-campaign-report",
    ]);

    // Opt-in tools. Marketing opens them from buttons and pages, not from the menu.
    const MENU_HIDDEN_LINKS = new Set([
        "Email Template Master",
        "forms-pro-designer",
        "automation-workflow-designer",
        "email-template-builder",
        "import-opt-ins",
        "email-campaign-studio",
        "email-campaign-report",
    ]);
    const createSidebar = sidebar.create_sidebar;
    sidebar.create_sidebar = function (items) {
        if (this.current_module === MARKETING_SHELL && Array.isArray(items)) {
            items = items.filter((item) => !(item?.type === "Link" && MENU_HIDDEN_LINKS.has(item.link_to)));
        }
        return createSidebar.call(this, items);
    };

    const shellForRoute = sidebar.shell_for_route;
    sidebar.shell_for_route = function (route) {
        const [page, name, launchSidebar] = route;
        const designer = page === "forms-pro-designer" || page === "automation-workflow-designer";
        if (designer && name && launchSidebar && Object.hasOwn(frappe.boot?.module_sidebars ?? {}, launchSidebar)) {
            return launchSidebar;
        }
        const shell = shellForRoute.call(this, route);
        // A sidebar the user is already in stays. Only a jump to the page's own technical module
        // is turned back to Marketing.
        if (!MARKETING_PAGES.has(page) || !shell || shell === MARKETING_SHELL || shell === this.current_module) {
            return shell;
        }
        return this.shell_can_show(MARKETING_SHELL, route, { listed_only: true }) ? MARKETING_SHELL : shell;
    };
})();
