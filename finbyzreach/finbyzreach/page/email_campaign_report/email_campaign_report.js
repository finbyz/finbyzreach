frappe.pages["email-campaign-report"].on_page_load = function (wrapper) {
	// The page has no roles, so anyone can open it. Without Read on the campaigns every report
	// call is refused; say so once, in the page, instead of a popup over an empty report.
	const missing = ["Campaign", "Email Campaign", "Lead"].find((doctype) => !frappe.model.can_read(doctype));
	if (missing) {
		const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Emails"), single_column: true });
		finbyzreach_show_no_access(page, missing);
		return;
	}
	wrapper.campaign_report = new EmailCampaignReport(wrapper);
};

function finbyzreach_show_no_access(page, doctype) {
	const fallback = __("You cannot open {0}. Ask your administrator to grant you access.", [__(doctype)]);
	const show = (message) => $(page.main).html(`<div class="text-muted text-center" style="padding: 48px 16px;">${message || fallback}</div>`);
	frappe.xcall("finbyzreach.permission_messages.explain_no_permission", { doctype, ptype: "read" })
		.then(show)
		.catch(() => show(fallback));
}

frappe.pages["email-campaign-report"].on_page_show = function (wrapper) {
	wrapper.campaign_report?.page.set_title(__("Emails"));
	wrapper.campaign_report?.applyRoute();
};

/*
 * Line chart for the report. Frappe Charts hid the points, drew half steps on counts and only showed a
 * tooltip right at a point. This one shows every point, snaps the hover to the nearest date anywhere in the
 * plot, marks it with a guide line, names the full date and uses whole-number steps because it counts mails.
 */
function ecrNiceStep(maximum) {
	const target = Math.max(1, Number(maximum) || 0) / 4;
	const power = Math.pow(10, Math.floor(Math.log10(target)));
	const unit = target / power;
	// These are counts of mails, so a step is never a fraction.
	return Math.max(1, (unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 5 ? 5 : 10) * power);
}

function ecrDate(iso, options) {
	const date = new Date(`${iso}T00:00:00`);
	return Number.isNaN(date.getTime()) ? iso : date.toLocaleDateString(frappe.boot?.lang || undefined, options);
}

function ecrLineChart(container, config) {
	if (!container) return;
	if (container._ecrObserver) container._ecrObserver.disconnect();
	const draw = () => ecrDrawLineChart(container, config);
	draw();
	if (window.ResizeObserver) {
		let width = container.clientWidth;
		// Redraw on the next frame, not inside the observer callback: resizing the chart from there makes the
		// browser report "ResizeObserver loop completed with undelivered notifications".
		container._ecrObserver = new ResizeObserver(() => {
			if (container.clientWidth === width) return;
			width = container.clientWidth;
			cancelAnimationFrame(container._ecrFrame);
			container._ecrFrame = requestAnimationFrame(draw);
		});
		container._ecrObserver.observe(container);
	}
}

function ecrDrawLineChart(container, { dates, labels, titles, series, height = 250, unit = "", type = "line" }) {
	const esc = (value) => frappe.utils.escape_html(String(value ?? ""));
	const grouped = type === "grouped";
	const bars = type === "bar" || grouped;
	const width = Math.max(320, container.clientWidth || 640);
	const margin = { top: 16, right: 16, bottom: 30, left: 40 };
	const plotWidth = width - margin.left - margin.right;
	const plotHeight = height - margin.top - margin.bottom;
	const count = (dates || labels).length;
	// Columns are stacked, so their top is the sum of the series; lines are scaled by their highest point.
	const totals = Array.from({ length: count }, (_, index) => series.reduce((sum, line) => sum + line.values[index], 0));
	const peak = Math.max(0, ...(bars && !grouped ? totals : series.flatMap((line) => line.values)));
	const step = ecrNiceStep(peak);
	const top = Math.max(step, Math.ceil(peak / step) * step);
	const slot = plotWidth / Math.max(1, count);
	const x = (index) => bars ? margin.left + slot * (index + 0.5) : margin.left + (count > 1 ? (plotWidth * index) / (count - 1) : plotWidth / 2);
	const y = (value) => margin.top + plotHeight - (plotHeight * value) / top;
	const acrossYears = !!dates && dates[0]?.slice(0, 4) !== dates[count - 1]?.slice(0, 4);
	const labelEvery = Math.max(1, Math.ceil(count / Math.max(2, Math.floor(plotWidth / 64))));
	const shortDate = (iso) => ecrDate(iso, acrossYears ? { day: "numeric", month: "short", year: "2-digit" } : { day: "numeric", month: "short" });
	const longDate = (iso) => ecrDate(iso, { weekday: "short", day: "numeric", month: "long", year: "numeric" });
	const tickText = (index) => {
		if (!labels) return shortDate(dates[index]);
		const room = Math.max(6, Math.floor((slot - 8) / 6.4));
		return labels[index].length > room ? `${labels[index].slice(0, room - 1)}…` : labels[index];
	};
	const titleText = (index) => (titles ? titles[index] : longDate(dates[index]));
	const uid = `ecr${Math.random().toString(36).slice(2, 8)}`;

	const grid = [];
	for (let value = 0; value <= top; value += step) {
		grid.push(`<line class="ecr-lc-grid${value === 0 ? " is-base" : ""}" x1="${margin.left}" x2="${width - margin.right}" y1="${y(value)}" y2="${y(value)}"/><text class="ecr-lc-ytick" x="${margin.left - 10}" y="${y(value) + 4}" text-anchor="end">${value}${unit === "%" ? "%" : ""}</text>`);
	}
	// Every labelEvery-th date gets a label. The last date is always labelled; when it would sit too close
	// to the previous label, it takes that label's place instead of printing over it.
	const labelled = [];
	for (let index = 0; index < count; index += labels ? 1 : labelEvery) labelled.push(index);
	if (!labels && count > 1 && labelled[labelled.length - 1] !== count - 1) {
		if (labelled.length > 1 && x(count - 1) - x(labelled[labelled.length - 1]) < 64) labelled.pop();
		labelled.push(count - 1);
	}
	const xticks = labelled.map((index) => {
		const anchor = bars ? "middle" : index === 0 ? "start" : index === count - 1 ? "end" : "middle";
		const place = labels ? x(index) : bars && index === 0 ? margin.left : bars && index === count - 1 ? width - margin.right : x(index);
		return `<text class="ecr-lc-xtick" x="${place}" y="${height - 9}" text-anchor="${labels ? "middle" : bars ? (index === 0 ? "start" : index === count - 1 ? "end" : "middle") : anchor}">${esc(tickText(index))}</text>`;
	}).join("");

	let marksSvg = "";
	if (bars) {
		const barWidth = grouped ? Math.max(4, Math.min(26, (slot * 0.78) / series.length - 3)) : Math.max(2, Math.min(30, slot * 0.64));
		marksSvg = Array.from({ length: count }, (_, index) => {
			if (grouped) {
				const span = series.length * (barWidth + 3) - 3;
				return series.map((line, order) => {
					const value = line.values[index];
					if (!value) return "";
					const left = x(index) - span / 2 + order * (barWidth + 3);
					return `<rect class="ecr-lc-bar" x="${left}" y="${y(value)}" width="${barWidth}" height="${Math.max(1, y(0) - y(value))}" rx="${Math.min(3, barWidth / 2)}" fill="${line.color}"${line.faded?.[index] ? ' opacity=".35"' : ""}/>`;
				}).join("");
			}
			let base = 0;
			return series.map((line) => {
				const value = line.values[index];
				if (!value) return "";
				const rect = `<rect class="ecr-lc-bar" x="${x(index) - barWidth / 2}" y="${y(base + value)}" width="${barWidth}" height="${Math.max(1, y(base) - y(base + value))}" rx="${Math.min(3, barWidth / 2)}" fill="${line.color}"/>`;
				base += value;
				return rect;
			}).join("");
		}).join("");
	} else {
		// The first series is drawn last, so it stays on top where several lines meet.
		marksSvg = series.slice().reverse().map((line, order) => {
			const points = line.values.map((value, index) => `${x(index)},${y(value)}`);
			const area = `M${x(0)},${y(0)} L${points.join(" L")} L${x(count - 1)},${y(0)} Z`;
			const dots = line.values.map((value, index) => value > 0
				? `<circle class="ecr-lc-dot" cx="${x(index)}" cy="${y(value)}" r="3.5" fill="${line.color}"/>` : "").join("");
			return `<defs><linearGradient id="${uid}${order}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${line.color}" stop-opacity=".22"/><stop offset="1" stop-color="${line.color}" stop-opacity="0"/></linearGradient></defs>`
				+ `<path d="${area}" fill="url(#${uid}${order})"/><polyline class="ecr-lc-line" points="${points.join(" ")}" stroke="${line.color}"/>${dots}`;
		}).join("");
	}
	const summary = series.map((line) => `${line.name}: ${line.values.reduce((a, b) => a + b, 0)}`).join(", ");

	container.classList.add("ecr-linechart");
	container.innerHTML = `
		<svg viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="img" tabindex="0" aria-label="${esc(summary)}">
			${grid.join("")}
			<rect class="ecr-lc-band" x="0" y="${margin.top}" width="${bars ? slot : 0}" height="${plotHeight}" hidden/>
			${marksSvg}${xticks}
			<line class="ecr-lc-guide" x1="0" x2="0" y1="${margin.top}" y2="${margin.top + plotHeight}" hidden/>
			<g class="ecr-lc-marks"></g>
			<rect class="ecr-lc-hit" x="${margin.left}" y="${margin.top}" width="${plotWidth}" height="${plotHeight}" fill="transparent"/>
		</svg>
		<div class="ecr-lc-tip" role="status" hidden></div>
		<div class="ecr-lc-legend">${series.map((line) => `<span><i style="background:${line.color}"></i>${esc(line.name)}</span>`).join("")}</div>`;

	const svg = container.querySelector("svg");
	const guide = svg.querySelector(".ecr-lc-guide");
	const band = svg.querySelector(".ecr-lc-band");
	const marks = svg.querySelector(".ecr-lc-marks");
	const tip = container.querySelector(".ecr-lc-tip");
	const hide = () => { guide.setAttribute("hidden", ""); band.setAttribute("hidden", ""); marks.innerHTML = ""; tip.hidden = true; };
	const show = (index) => {
		index = Math.min(count - 1, Math.max(0, index));
		const left = x(index);
		if (bars) {
			band.removeAttribute("hidden");
			band.setAttribute("x", margin.left + slot * index);
		} else {
			guide.removeAttribute("hidden");
			guide.setAttribute("x1", left);
			guide.setAttribute("x2", left);
			marks.innerHTML = series.map((line) => `<circle class="ecr-lc-active" cx="${left}" cy="${y(line.values[index])}" r="5" fill="${line.color}"/>`).join("");
		}
		tip.innerHTML = `<strong>${esc(titleText(index))}</strong>${series.map((line) => `<div><i style="background:${line.color}"></i><span>${esc(line.name)}</span><b>${esc(line.values[index])}${esc(unit)}</b></div>`).join("")}`;
		tip.hidden = false;
		const scale = svg.getBoundingClientRect().width / width || 1;
		const tipWidth = tip.offsetWidth;
		const wanted = left * scale + (bars ? slot * scale / 2 : 0) + 14;
		tip.style.left = `${wanted + tipWidth > container.clientWidth ? Math.max(0, left * scale - (bars ? slot * scale / 2 : 0) - tipWidth - 14) : wanted}px`;
		tip.style.top = `${margin.top * scale + 4}px`;
	};
	const indexAt = (clientX) => {
		const box = svg.getBoundingClientRect();
		const position = (clientX - box.left) / (box.width / width) - margin.left;
		return bars ? Math.floor(position / slot) : (count > 1 ? Math.round((position / plotWidth) * (count - 1)) : 0);
	};
	let current = -1;
	const move = (event) => { current = Math.min(count - 1, Math.max(0, indexAt(event.clientX))); show(current); };
	svg.addEventListener("pointermove", move);
	svg.addEventListener("pointerdown", move);
	svg.addEventListener("pointerleave", () => { current = -1; hide(); });
	svg.addEventListener("blur", hide);
	svg.addEventListener("keydown", (event) => {
		if (!["ArrowLeft", "ArrowRight", "Home", "End", "Escape"].includes(event.key)) return;
		event.preventDefault();
		if (event.key === "Escape") { current = -1; hide(); return; }
		current = event.key === "Home" ? 0 : event.key === "End" ? count - 1 : Math.min(count - 1, Math.max(0, (current < 0 ? (event.key === "ArrowRight" ? -1 : count) : current) + (event.key === "ArrowRight" ? 1 : -1)));
		show(current);
	});
}

class EmailCampaignReport {
	constructor(wrapper) {
		this.page = frappe.ui.make_app_page({ parent: wrapper, title: __("Emails"), single_column: true });
		this.page.main.addClass("email-campaign-report-page");
		this.page.set_title(__("Emails"));
		frappe.require([
			"/assets/finbyzreach/css/email_workspace.css",
			"/assets/finbyzreach/js/email_workspace.js",
		], () => frappe.email_workspace?.mount(this.page, "statistics"));
		this.method = "finbyzreach.finbyzreach.page.email_campaign_report.email_campaign_report.";
		// Template views and workflow e-mail counts need Read on Email Template; hide them without it.
		this.canReadTemplates = frappe.model.can_read("Email Template");
		this.metric = "clicked";
		this.days = 30;
		this.pageNumber = 1;
		this.requestId = 0;
		this.view = "single";
		this.compareItems = [];
		this.comparisonOptions = [];
		this.optionsRequestId = 0;
		this.metrics = [
			["sent", __("Sent")], ["delivered", __("Delivered")], ["opened", __("Opened")],
			["clicked", __("Clicked")], ["unsubscribed", __("Unsubscribed")],
			["hard_bounce", __("Hard bounce")], ["soft_bounce", __("Soft bounce")],
			["spam", __("Marked as spam")], ["replied", __("Replied")], ["failed", __("Failed")],
			["skipped", __("Skipped")],
		];
		this.page.set_primary_action(__("Refresh"), () => { this.loadWorkflowUsage(); return this.view === "single" ? this.load() : this.loadCohort(); }, "refresh");
		this.render();
		this.makeControls();
		this.bind();
		this.applyRoute();
		this.loadWorkflowUsage();
	}

	render() {
		this.page.main.html(`
			<div class="ecr-shell">
				<div class="ecr-toolbar"><label class="ecr-view-picker"><span class="sr-only">${__("Report view")}</span><select class="form-control ecr-view-select"><option value="single">${__("Email statistics")}</option><option value="compare">${__("Compare emails")}</option><option value="overall">${__("Overall statistics")}</option></select></label></div>
				<div class="ecr-single">
				<section class="ecr-card ecr-filters">
					<div class="ecr-filter" data-field="scope"></div>
					<div class="ecr-filter" data-field="campaign"></div>
					<div class="ecr-filter" data-field="template"></div>
					<div class="ecr-filter" data-field="days"></div>
					<button class="btn btn-primary btn-sm ecr-apply" type="button">${__("Show report")}</button>
					<div class="ecr-custom-range">
						<div class="ecr-filter" data-field="from_date"></div>
						<div class="ecr-filter" data-field="to_date"></div>
						<small>${__("Choose up to 366 days.")}</small>
					</div>
				</section>
				<div class="ecr-state" role="status"></div>
				<div class="ecr-placeholder"><span>${frappe.utils.icon("bar-chart", "lg")}</span><h3>${__("Email statistics")}</h3><p>${__("Choose a campaign or email template, then show its report.")}</p></div>
				<div class="ecr-single-content" hidden>
				<p class="ecr-summary-note">${__("Totals and percentages cover all sends. The date range applies to the timeline only.")}</p>
				<section class="ecr-single-acceptance"></section>
				<section class="ecr-card ecr-health-card" hidden>
					<div class="ecr-section-head"><div><h3>${__("Performance at a glance")}</h3><p>${__("Every rate is a share of the mails the mail server accepted. Colours follow common sending guidelines.")}</p></div></div>
					<div class="ecr-health"></div>
					<p class="ecr-note ecr-health-note"></p>
				</section>
				<section class="ecr-metrics"></section>
				<div class="ecr-dashboard-row"><section class="ecr-card ecr-chart-card">
					<div class="ecr-section-head"><div><h3>${__("Opens and clicks")}</h3><p>${__("Daily first actions during the selected period")}</p></div><span class="ecr-chart-period"></span></div>
					<div id="ecr-trend"></div>
					<p class="ecr-note ecr-timeline-note"></p>
				</section>
				<section class="ecr-card ecr-highlights-card"><div class="ecr-section-head"><div><h3>${__("Engagement funnel")}</h3><p>${__("How many accepted mails led to each step")}</p></div></div><div class="ecr-peaks"></div></section></div>
				<section class="ecr-card ecr-links-card">
					<div class="ecr-section-head"><div><h3>${__("Clicks per link")}</h3><p>${__("People who clicked each link in the email")}</p></div></div>
					<div class="ecr-links"></div>
					<p class="ecr-note ecr-utm"></p>
				</section>
				<section class="ecr-card ecr-clients-card" hidden>
					<div class="ecr-section-head"><div><h3>${__("Who opens, and on what")}</h3><p>${__("Mail app and device of the first open of each recipient")}</p></div></div>
					<div class="ecr-clients"></div>
					<p class="ecr-note ecr-clients-note"></p>
				</section>
				<section class="ecr-card ecr-details">
					<div class="ecr-section-head"><div><h3 class="ecr-contacts-title">${__("Contacts: Clicked")}</h3><p>${__("People behind each recorded action")}</p></div><div class="ecr-detail-meta"><span class="ecr-detail-total"></span><span class="ecr-detail-actions"><button type="button" class="btn btn-default btn-xs ecr-save-segment">${__("Save as segment")}</button><button type="button" class="btn btn-default btn-xs ecr-export">${__("Export")}</button></span></div></div>

					<div class="ecr-table-wrap"><table class="ecr-table"><thead><tr><th>${__("Full Name")}</th><th>${__("Email")}</th><th>${__("Campaign")}</th><th>${__("Status")}</th><th>${__("Action Time")}</th></tr></thead><tbody></tbody></table></div>
					<div class="ecr-pagination"><span class="ecr-page-label"></span><div><button class="btn btn-default btn-sm ecr-prev">${__("Previous")}</button><button class="btn btn-default btn-sm ecr-next">${__("Next")}</button></div></div>
				</section>
				<section class="ecr-card ecr-email-overview"><div class="ecr-section-head"><div><h3>${__("All emails")}</h3><p class="ecr-overview-period"></p></div><button type="button" class="btn btn-default btn-xs ecr-open-overall">${__("View overall statistics")}</button></div><div class="ecr-table-wrap"><table class="ecr-table"><thead><tr><th>${__("Selection")}</th><th>${__("Sent")}</th><th>${__("Open rate")}</th><th>${__("Click rate")}</th><th>${__("Replied")}</th><th>${__("Bounces")}</th><th>${__("Unsubscribed")}</th><th>${__("Failed")}</th></tr></thead><tbody></tbody></table></div></section>
				</div>
				</div>
				<div class="ecr-cohort" hidden>
					<section class="ecr-card ecr-cohort-filters">
						<div class="ecr-compare-selection">
							<label class="ecr-filter"><span class="control-label">${__("Compare by")}</span><select class="form-control ecr-compare-scope"><option value="campaign">${__("Campaign")}</option>${this.canReadTemplates ? `<option value="template">${__("Email Template")}</option>` : ""}</select></label>
							<div class="ecr-filter"><label class="control-label ecr-compare-input-label" for="ecr-compare-input">${__("Campaign")}</label><div class="ecr-picker"><input id="ecr-compare-input" class="form-control ecr-compare-input" type="text" autocomplete="off" placeholder="${__("Search campaigns")}"><div class="ecr-suggestions" hidden></div></div></div>
							<div class="ecr-compare-chips"></div>
						</div>
					<div class="ecr-period-row"><label class="ecr-filter"><span class="control-label">${__("Send period")}</span><select class="form-control ecr-cohort-period"><option value="previous_month">${__("Previous calendar month")}</option><option value="7">${__("Last 7 days")}</option><option value="30">${__("Last 30 days")}</option><option value="90">${__("Last 90 days")}</option><option value="custom">${__("Custom")}</option></select></label><button class="btn btn-primary btn-sm ecr-cohort-apply" type="button">${__("Show report")}</button></div>
						<div class="ecr-cohort-custom-range">
							<label class="ecr-filter"><span class="control-label">${__("From Date")}</span><input class="form-control ecr-cohort-from" type="date"></label>
							<label class="ecr-filter"><span class="control-label">${__("To Date")}</span><input class="form-control ecr-cohort-to" type="date"></label>
							<small>${__("Choose up to 366 days.")}</small>
						</div>
					</section>
					<div class="ecr-cohort-state" role="status"></div>
					<p class="ecr-summary-note ecr-cohort-note"></p>
					<div class="ecr-overall-result" hidden>
						<section class="ecr-cohort-metrics"></section>
						<section class="ecr-card ecr-chart-card ecr-sendtime-card">
							<div class="ecr-section-head"><div><h3>${__("When people engage")}</h3><p>${__("Times in {0}. Use them to pick the day and hour for the next send.", [frappe.boot.time_zone?.system || ""])}</p></div><select class="form-control ecr-sendtime-days" aria-label="${this.esc(__("Period"))}"><option value="30">${__("Last 30 days")}</option><option value="90" selected>${__("Last 90 days")}</option><option value="180">${__("Last 180 days")}</option></select></div>
							<p class="ecr-insight"></p>
							<div class="ecr-sendtime-grid"><div><h4>${__("Opens by hour of the day")}</h4><div id="ecr-opens-hour"></div></div><div><h4>${__("Open rate by day the mail was sent")}</h4><div id="ecr-send-weekday"></div></div></div>
						</section>
						<section class="ecr-card ecr-chart-card"><div class="ecr-section-head"><div><h3>${__("Send activity")}</h3><p>${__("Completed attempts by send date")}</p></div><span class="ecr-cohort-range"></span></div><div id="ecr-overall-trend"></div></section>
					</div>
					<div class="ecr-compare-result" hidden>
						<section class="ecr-card ecr-chart-card ecr-compare-chart-card"><div class="ecr-section-head"><div><h3>${__("Performance comparison")}</h3><p>${__("Rates for emails sent in the selected period")}</p></div><span class="ecr-cohort-range"></span></div><div id="ecr-compare-chart"></div></section>
						<section class="ecr-card ecr-compare-table-wrap"><div class="ecr-section-head"><div><h3>${__("Comparison details")}</h3><p>${__("Recorded outcomes and engagement")}</p></div></div><div class="ecr-table-wrap"><table class="ecr-table ecr-compare-table"><thead></thead><tbody></tbody></table></div></section>
					</div>
				</div>
				<section class="ecr-card ecr-workflow-usage" aria-label="${this.esc(__("E-mails sent by workflows"))}"></section>
			</div>`);
		this.page.main.find(".ecr-tabs").html(this.metrics.map(([key, label]) =>
			`<button type="button" data-metric="${key}" class="ecr-tab">${this.esc(label)}</button>`).join(""));
	}

	makeControls() {
		const make = (field, df) => {
			const control = frappe.ui.form.make_control({ parent: this.page.main.find(`[data-field="${field}"]`), df, render_input: true });
			control.refresh();
			return control;
		};
		this.scope = make("scope", { fieldtype: "Select", fieldname: "scope", label: __("View by"), options: this.canReadTemplates ? [__("Campaign"), __("Email Template")] : [__("Campaign")], default: __("Campaign"), change: () => this.scope && this.toggleScope() });
		this.campaign = make("campaign", { fieldtype: "Link", fieldname: "campaign", label: __("Campaign"), options: "Campaign" });
		this.template = make("template", { fieldtype: "Link", fieldname: "template", label: __("Email Template"), options: "Email Template" });
		this.period = make("days", { fieldtype: "Select", fieldname: "days", label: __("Timeline in days"), options: ["7", "30", "90", __("Custom")], default: "30", change: () => this.period && this.togglePeriod() });
		this.fromDate = make("from_date", { fieldtype: "Date", fieldname: "from_date", label: __("From Date"), default: frappe.datetime.add_days(frappe.datetime.get_today(), -29) });
		this.toDate = make("to_date", { fieldtype: "Date", fieldname: "to_date", label: __("To Date"), default: frappe.datetime.get_today() });
		this.scope.set_value(__("Campaign"));
		this.period.set_value("30");
		this.toggleScope();
		this.togglePeriod();
		this.resetComparison();
		this.toggleCohortPeriod();
	}

	toggleScope() {
		const byTemplate = this.scope.get_value() === __("Email Template");
		this.page.main.find('[data-field="campaign"]').toggle(!byTemplate);
		this.page.main.find('[data-field="template"]').toggle(byTemplate);
	}

	togglePeriod() {
		this.page.main.find(".ecr-custom-range").toggleClass("is-visible", this.period.get_value() === __("Custom"));
	}

	resetComparison() {
		this.requestId += 1;
		this.compareItems = [];
		const byTemplate = this.page.main.find(".ecr-compare-scope").val() === "template";
		this.page.main.find(".ecr-compare-input-label").text(byTemplate ? __("Email Template") : __("Campaign"));
		this.page.main.find(".ecr-compare-input").val("").attr("placeholder", byTemplate ? __("Search email templates") : __("Search campaigns"));
		this.page.main.find(".ecr-suggestions").prop("hidden", true).empty();
		this.page.main.find(".ecr-compare-result").prop("hidden", true);
		this.renderCompareItems();
		if (this.view === "compare") {
			this.page.main.find(".ecr-cohort-state").text(__("Choose two to five campaigns or email templates."));
			this.loadComparisonOptions();
		}
	}

	toggleCohortPeriod() {
		this.page.main.find(".ecr-cohort-custom-range").toggleClass("is-visible", this.page.main.find(".ecr-cohort-period").val() === "custom");
	}

	async loadComparisonOptions() {
		const scope = this.page.main.find(".ecr-compare-scope").val();
		const requestId = ++this.optionsRequestId;
		this.comparisonOptions = [];
		try {
			const result = await frappe.call({ method: this.method + "get_comparison_options", args: { scope } });
			if (requestId !== this.optionsRequestId || scope !== this.page.main.find(".ecr-compare-scope").val()) return;
			this.comparisonOptions = result.message || [];
			if (this.page.main.find(".ecr-compare-input").is(":focus")) this.renderSuggestions();
		} catch (error) {
			if (requestId === this.optionsRequestId) this.page.main.find(".ecr-cohort-state").text(__("Campaign suggestions could not load. Try refreshing the page."));
		}
	}

	renderSuggestions() {
		const query = this.page.main.find(".ecr-compare-input").val().trim().toLocaleLowerCase();
		const matches = this.comparisonOptions.filter((name) =>
			!this.compareItems.includes(name) && name.toLocaleLowerCase().includes(query)).slice(0, 8);
		const menu = this.page.main.find(".ecr-suggestions");
		menu.html(matches.length ? matches.map((name) =>
			`<button type="button" class="ecr-suggestion" data-compare-choice="${this.esc(name)}">${this.esc(name)}</button>`).join("") : `<span class="ecr-suggestion-empty">${query ? __("No matching items") : __("No items available")}</span>`);
		menu.prop("hidden", false);
	}

	setView(view) {
		if (!["single", "compare", "overall"].includes(view)) return;
		this.view = view;
		this.page.main.find(".ecr-view-select").val(view);
		this.requestId += 1;
		this.page.main.find("[data-view]").removeClass("active").filter(`[data-view="${view}"]`).addClass("active");
		this.page.main.find(".ecr-single").prop("hidden", view !== "single");
		this.page.main.find(".ecr-cohort").prop("hidden", view === "single");
		this.page.main.find(".ecr-compare-selection").prop("hidden", view !== "compare");
		this.page.main.find(".ecr-overall-result, .ecr-compare-result").prop("hidden", true);
		this.page.main.find(".ecr-cohort-note").text("");
		this.renderCompareItems();
		if (view === "overall") this.loadCohort();
		if (view === "compare") {
			this.page.main.find(".ecr-cohort-state").text(__("Choose two to five campaigns or email templates."));
			this.loadComparisonOptions();
		}
	}

	renderCompareItems() {
		this.page.main.find(".ecr-compare-chips").html(this.compareItems.map((name, index) =>
			`<span class="ecr-compare-chip">${this.esc(name)} <button type="button" data-remove-compare="${index}" aria-label="${this.esc(__("Remove {0}", [name]))}">×</button></span>`).join(""));
		this.page.main.find(".ecr-compare-input").prop("disabled", this.compareItems.length >= 5);
		this.page.main.find(".ecr-cohort-apply").prop("disabled", this.view === "compare" && this.compareItems.length < 2);
	}

	addCompareItem(selectedName) {
		const input = this.page.main.find(".ecr-compare-input");
		const typed = String(selectedName || input.val()).trim();
		const name = this.comparisonOptions.find((option) => option.toLocaleLowerCase() === typed.toLocaleLowerCase());
		if (!name) {
			this.page.main.find(".ecr-cohort-state").text(__("Choose a campaign or template from the suggestions."));
			return;
		}
		if (this.compareItems.includes(name) || this.compareItems.length >= 5) {
			this.page.main.find(".ecr-cohort-state").text(__("Choose a new item; comparison allows up to five."));
			return;
		}
		this.compareItems.push(name);
		this.requestId += 1;
		input.val("");
		this.page.main.find(".ecr-suggestions").prop("hidden", true);
		this.page.main.find(".ecr-compare-result").prop("hidden", true);
		this.renderCompareItems();
		this.page.main.find(".ecr-cohort-state").text(this.compareItems.length < 2 ? __("Add one more item to compare.") : __("Ready to compare {0} items.", [this.compareItems.length]));
	}

	cohortSelection() {
		const period = this.page.main.find(".ecr-cohort-period").val();
		return period === "custom"
			? { period, from_date: this.page.main.find(".ecr-cohort-from").val(), to_date: this.page.main.find(".ecr-cohort-to").val() }
			: { period };
	}

	bind() {
		// EM-34: the people behind a number can be saved as a segment or exported.
		this.page.main.on("click", ".ecr-export", () => {
			const selection = this.selection();
			if (!selection.value) return;
			const params = new URLSearchParams({ ...selection, metric: this.metric });
			window.open(`/api/method/${this.method}export_metric?${params.toString()}`);
		});
		this.page.main.on("click", ".ecr-save-segment", () => {
			const selection = this.selection();
			if (!selection.value) return;
			const label = this.metrics.find((entry) => entry[0] === this.metric)[1];
			frappe.prompt({ fieldname: "segment_name", fieldtype: "Data", label: __("Segment name"), reqd: 1,
				default: `${label}: ${selection.value}`.slice(0, 140),
				description: __("A static segment with everyone behind “{0}”. You can use it for emails and workflows.", [label]) },
				async (values) => {
					const { message } = await frappe.call({ method: this.method + "save_metric_as_segment", type: "POST",
						args: { ...selection, metric: this.metric, segment_name: values.segment_name }, freeze: true });
					frappe.msgprint({ title: __("Segment created"), indicator: "green",
						message: __("{0} people saved in the static segment {1}.", [message.count, `<a href="/desk/reach-segment/${encodeURIComponent(message.name)}">${frappe.utils.escape_html(message.name)}</a>`]) });
				}, __("Save as segment"), __("Create segment"));
		});
		this.page.main.on("change", ".ecr-view-select", (event) => this.setView(event.currentTarget.value));
		this.page.main.on("change", ".ecr-compare-scope", () => this.resetComparison());
		this.page.main.on("focus input", ".ecr-compare-input", () => this.renderSuggestions());
		this.page.main.on("blur", ".ecr-compare-input", () => {
			setTimeout(() => this.page.main.find(".ecr-suggestions").prop("hidden", true), 150);
		});
		this.page.main.on("click", "[data-compare-choice]", (event) => this.addCompareItem(event.currentTarget.dataset.compareChoice));
		this.page.main.on("change", ".ecr-cohort-period", () => {
			this.toggleCohortPeriod();
			this.page.main.find(".ecr-overall-result, .ecr-compare-result").prop("hidden", true);
			this.page.main.find(".ecr-cohort-state").text(__("Show the report to apply the new period."));
		});
		this.page.main.on("keydown", ".ecr-compare-input", (event) => {
			if (event.key === "Enter") { event.preventDefault(); this.addCompareItem(); }
			if (event.key === "Escape") this.page.main.find(".ecr-suggestions").prop("hidden", true);
		});
		this.page.main.on("click", ".ecr-cohort-apply", () => this.loadCohort());
		this.page.main.on("change", ".ecr-sendtime-days", () => this.loadSendTime());
		this.page.main.on("click", "[data-remove-compare]", (event) => {
			this.requestId += 1;
			this.compareItems.splice(Number(event.currentTarget.dataset.removeCompare), 1);
			this.page.main.find(".ecr-compare-result").prop("hidden", true);
			this.renderCompareItems();
			this.page.main.find(".ecr-cohort-state").text(this.compareItems.length < 2 ? __("Choose at least two items to compare.") : __("Ready to compare {0} items.", [this.compareItems.length]));
		});
		this.page.main.on("click", ".ecr-open-overall", () => this.setView("overall"));
		this.page.main.on("click", ".ecr-apply", () => this.load());
		this.page.main.on("click", "[data-metric]", (event) => {
			this.metric = event.currentTarget.dataset.metric;
			this.pageNumber = 1;
			this.highlightMetric();
			this.loadDetails();
		});
		this.page.main.on("click", ".ecr-prev", () => { this.pageNumber -= 1; this.loadDetails(); });
		this.page.main.on("click", ".ecr-next", () => { this.pageNumber += 1; this.loadDetails(); });
	}

	async applyRoute() {
		const params = new URLSearchParams(window.location.search);
		const campaign = params.get("campaign") || frappe.route_options?.campaign;
		const template = params.get("template") || frappe.route_options?.template;
		if (frappe.route_options) {
			delete frappe.route_options.campaign;
			delete frappe.route_options.template;
		}
		if (campaign && campaign !== this.campaign.get_value()) {
			this.setView("single");
			await this.scope.set_value(__("Campaign"));
			await this.campaign.set_value(campaign);
			this.toggleScope();
			this.load();
		} else if (template && this.canReadTemplates && template !== this.template.get_value()) {
			this.setView("single");
			await this.scope.set_value(__("Email Template"));
			await this.template.set_value(template);
			this.toggleScope();
			this.load();
		} else if (!this.report && !this.initialSelectionRequested) {
			this.initialSelectionRequested = true;
			try {
				const result = await frappe.call({method: "frappe.client.get_list", args: {doctype: "Campaign", fields: ["name"], order_by: "modified desc", limit_page_length: 1}});
				if (!this.selection().value && result.message?.length && this.view === "single") {
					await this.campaign.set_value(result.message[0].name);
					await this.load();
				}
			} catch (error) {
				this.page.main.find(".ecr-state").text(__("Choose a campaign or email template to view statistics."));
			}
		}
	}

	async loadCohort() {
		if (this.view === "single") return;
		const range = this.cohortSelection();
		const state = this.page.main.find(".ecr-cohort-state");
		if (range.period === "custom" && (!range.from_date || !range.to_date || range.from_date > range.to_date || Date.parse(range.to_date) - Date.parse(range.from_date) > 365 * 86400000)) {
			state.text(__("Choose a valid date range of up to 366 days."));
			return;
		}
		if (this.view === "compare" && this.compareItems.length < 2) {
			state.text(__("Select at least two items to compare."));
			return;
		}
		const requestId = ++this.requestId;
		const view = this.view;
		this.page.main.find(".ecr-overall-result, .ecr-compare-result").prop("hidden", true);
		state.text(__("Loading report…"));
		try {
			const comparison = view === "compare";
			const method = comparison ? "get_comparison" : "get_overview";
			const args = comparison ? { ...range, scope: this.page.main.find(".ecr-compare-scope").val(), values: JSON.stringify(this.compareItems) } : range;
			const result = await frappe.call({ method: this.method + method, args });
			if (requestId !== this.requestId || view !== this.view) return;
			const data = result.message || {};
			this.page.main.find(".ecr-cohort-note").text(data.note || "");
			this.page.main.find(".ecr-cohort-range").text(data.range?.label || "");
			if (comparison) {
				this.renderComparison(data);
				this.page.main.find(".ecr-compare-result").prop("hidden", false);
				state.text(__("Comparing {0} items", [(data.items || []).length]));
			} else {
				this.renderOverall(data);
				this.page.main.find(".ecr-overall-result").prop("hidden", false);
				state.text(__("Showing {0} campaign(s)", [data.campaign_count || 0]));
			}
		} catch (error) {
			if (requestId === this.requestId) state.text(__("Could not load this report."));
		}
	}

	renderOverall(data) {
		const counts = data.summary || {};
		const cards = [
			[__("Mail-server acceptance rate"), this.rate(counts.acceptance_rate), `${this.number(counts.accepted)} / ${this.number(counts.completed)} ${__("completed attempts")}`],
			[__("Inbox delivery"), counts.delivered == null ? __("Unavailable") : this.number(counts.delivered), counts.delivered == null ? __("Inbox delivery receipts are not available.") : __("Reported by Mailgun")],
			[__("Sent"), this.number(counts.sent), __("Current sent status")],
			[__("Failed"), this.number(counts.failed), __("Completed attempts")],
			[__("Skipped"), this.number(counts.skipped), __("Opted out, bounced before or duplicate")],
			[__("Opened"), this.number(counts.opened), this.rate(counts.open_rate)],
			[__("Clicked"), this.number(counts.clicked), this.rate(counts.click_rate)],
			[__("Replied"), this.number(counts.replied), this.rate(counts.reply_rate)],
			[__("Hard bounce"), this.number(counts.hard_bounce), __("Recorded feedback")],
			[__("Soft bounce"), this.number(counts.soft_bounce), __("Recorded feedback")],
			[__("Marked as spam"), this.number(counts.spam), __("Recorded feedback")],
		];
		this.page.main.find(".ecr-cohort-metrics").html(cards.map(([label, value, note]) =>
			`<div class="ecr-card ecr-metric"><span>${this.esc(label)}</span><strong>${this.esc(value)}</strong><small>${this.esc(note)}</small></div>`).join(""));
		this.loadSendTime();
		const rows = data.trend || [];
		this.page.main.find("#ecr-overall-trend").empty();
		if (!rows.some((row) => Number(row.eligible || 0))) {
			this.page.main.find("#ecr-overall-trend").html(`<div class="ecr-chart-empty">${__("No completed send attempts in this period.")}</div>`);
			return;
		}
		const failed = rows.map((row) => Number(row.failed || 0));
		ecrLineChart(this.page.main.find("#ecr-overall-trend")[0], {
			type: "bar",
			dates: rows.map((row) => row.date),
			series: [
				{ name: __("Accepted"), color: "#1d7f67", values: rows.map((row) => Number(row.sent || 0) + Number(row.hard_bounce || 0) + Number(row.soft_bounce || 0) + Number(row.spam || 0)) },
				// A series with no failures would only be an empty legend entry and a line over the zero line.
				...(failed.some(Boolean) ? [{ name: __("Failed"), color: "#d14343", values: failed }] : []),
			],
		});
	}

	async loadSendTime() {
		const card = this.page.main.find(".ecr-sendtime-card");
		const days = Number(this.page.main.find(".ecr-sendtime-days").val() || 90);
		const token = (this.sendTimeToken = (this.sendTimeToken || 0) + 1);
		try {
			const { message } = await frappe.call({ method: "finbyzreach.finbyzreach.page.email_campaign_report.email_campaign_report.get_send_time_insights", args: { days }, type: "GET" });
			if (token === this.sendTimeToken) this.renderSendTime(message || {});
		} catch (error) {
			if (token === this.sendTimeToken) card.find(".ecr-insight").text(__("Could not load the send-time view."));
		}
	}

	renderSendTime(data) {
		const weekdays = [__("Mon"), __("Tue"), __("Wed"), __("Thu"), __("Fri"), __("Sat"), __("Sun")];
		const longDays = [__("Monday"), __("Tuesday"), __("Wednesday"), __("Thursday"), __("Friday"), __("Saturday"), __("Sunday")];
		const hour = (value) => String(value).padStart(2, "0");
		const lines = [];
		if (data.best_hour !== null && data.best_hour !== undefined) lines.push(__("Most opens happen between {0}:00 and {1}:00.", [hour(data.best_hour), hour((data.best_hour + 1) % 24)]));
		if (data.best_weekday !== null && data.best_weekday !== undefined) {
			const day = (data.send_weekdays || [])[data.best_weekday] || {};
			lines.push(__("Mails sent on {0} got the best open rate ({1}%, {2} mails).", [longDays[data.best_weekday], Number(day.open_rate || 0).toFixed(1), this.number(day.sent)]));
		}
		if (!lines.length) lines.push(__("Not enough data yet to name a best time. It needs at least {0} opens, and {1} mails sent on at least two different weekdays ({2} opens and {3} mails so far).", [data.min_opens || 10, data.min_sent || 20, this.number(data.total_opens), this.number(data.total_sent)]));
		if (data.truncated) lines.push(__("Only the most recent mails of the period are counted."));
		this.page.main.find(".ecr-insight").text(lines.join(" "));
		const hours = data.opens_by_hour || new Array(24).fill(0);
		ecrLineChart(this.page.main.find("#ecr-opens-hour")[0], {
			type: "grouped", height: 210, labels: hours.map((_, index) => hour(index)),
			titles: hours.map((_, index) => `${hour(index)}:00 – ${hour(index)}:59`),
			series: [{ name: __("Opens"), color: "#2563eb", values: hours.map(Number) }],
		});
		const days = data.send_weekdays || [];
		ecrLineChart(this.page.main.find("#ecr-send-weekday")[0], {
			type: "grouped", height: 210, unit: "%", labels: weekdays,
			// A day with only a few mails is drawn faded and says so, so nobody picks a send day from one mail.
			titles: days.map((row, index) => `${longDays[index]} · ${this.number(row.sent)} ${row.sent === 1 ? __("mail") : __("mails")}${row.sent && row.sent < (data.min_sent || 20) ? ` (${__("too few to compare")})` : ""}`),
			series: [{ name: __("Open rate"), color: "#1d7f67", values: days.map((row) => Number(row.open_rate || 0)), faded: days.map((row) => row.sent < (data.min_sent || 20)) }],
		});
	}

	renderComparison(data) {
		const items = data.items || [];
		const headers = [data.scope === "template" ? __("Email Template") : __("Campaign"), __("Attempts"), __("Accepted"), __("Opened"), __("Clicked"), __("Replied"), __("Unsubscribed"), __("Bounces"), __("Spam"), __("Failed")];
		const countRate = (count, rate) => `<strong>${this.number(count)}</strong><small>${this.esc(this.rate(rate))}</small>`;
		this.page.main.find(".ecr-compare-table thead").html(`<tr>${headers.map((label) => `<th>${this.esc(label)}</th>`).join("")}</tr>`);
		this.page.main.find(".ecr-compare-table tbody").html(items.map((item) => {
			const summary = item.summary || {};
			const bounces = Number(summary.hard_bounce || 0) + Number(summary.soft_bounce || 0);
			return `<tr><th>${this.esc(item.name)}${data.scope === "template" ? `<small>${this.number(item.campaign_count)} ${__("campaigns")}</small>` : ""}</th><td>${this.number(summary.completed)}</td><td>${countRate(summary.accepted, summary.acceptance_rate)}</td><td>${countRate(summary.opened, summary.open_rate)}</td><td>${countRate(summary.clicked, summary.click_rate)}</td><td>${countRate(summary.replied, summary.reply_rate)}</td><td>${this.number(summary.unsubscribed)}</td><td>${this.number(bounces)}</td><td>${this.number(summary.spam)}</td><td>${this.number(summary.failed)}</td></tr>`;
		}).join(""));
		this.page.main.find("#ecr-compare-chart").empty();
		const hasAttempts = items.some((item) => Number(item.summary?.completed));
		this.page.main.find(".ecr-compare-chart-card").toggleClass("is-empty", !hasAttempts);
		if (!hasAttempts) {
			this.page.main.find("#ecr-compare-chart").html(`<div class="ecr-chart-empty">${__("No sends in this period. Try Last 90 days or a custom range.")}</div>`);
			return;
		}
		ecrLineChart(this.page.main.find("#ecr-compare-chart")[0], {
			type: "grouped",
			unit: "%",
			height: 300,
			labels: items.map((item) => item.name),
			titles: items.map((item) => item.name),
			series: [
				// Acceptance is about 100% for every campaign and would dwarf the rates people compare; it stays in the table.
				["open_rate", __("Open"), "#1d7f67"], ["click_rate", __("Click"), "#2563eb"], ["reply_rate", __("Reply"), "#7c3aed"],
			].map(([key, name, color]) => ({ name, color, values: items.map((item) => Number(item.summary?.[key] || 0)) })),
		});
	}

	rate(value) { return value === null || value === undefined ? "-" : `${Number(value).toFixed(1)}%`; }

	selection() {
		const scope = this.scope.get_value() === __("Email Template") ? "template" : "campaign";
		return { scope, value: scope === "campaign" ? this.campaign.get_value() : this.template.get_value() };
	}

	async load() {
		const selection = this.selection();
		if (!selection.value) {
			this.page.main.find(".ecr-state").text(__("Select a campaign or email template to view results."));
			return;
		}
		const requestId = ++this.requestId;
		const custom = this.period.get_value() === __("Custom");
		const range = custom
			? { from_date: this.fromDate.get_value(), to_date: this.toDate.get_value() }
			: { days: Number(this.period.get_value()) || 30 };
		if (custom && (!range.from_date || !range.to_date || range.from_date > range.to_date)) {
			this.page.main.find(".ecr-state").text(__("Select a valid From Date and To Date."));
			return;
		}
		if (custom && Date.parse(range.to_date) - Date.parse(range.from_date) > 365 * 86400000) {
			this.page.main.find(".ecr-state").text(__("Select no more than 366 days for the timeline."));
			return;
		}
		this.pageNumber = 1;
		this.page.main.find(".ecr-state").text(__("Loading report…"));
		try {
			const result = await frappe.call({ method: this.method + "get_report", args: { ...selection, ...range } });
			if (requestId !== this.requestId) return;
			this.report = result.message || {};
			this.page.main.find(".ecr-placeholder").prop("hidden", true);
			this.page.main.find(".ecr-single-content").prop("hidden", false);
			this.days = this.report.days || 30;
			this.page.main.find(".ecr-state").text(__("Showing {0} campaign(s)", [this.report.campaign_count || 0]));
			this.renderMetrics();
			this.renderHealth();
			this.renderClients();
			this.renderTrend();
			this.renderLinks();
			this.highlightMetric();
			await this.loadDetails();
			if (requestId === this.requestId) this.loadDashboardOverview(range, requestId);
		} catch (error) {
			if (requestId === this.requestId) this.page.main.find(".ecr-state").text(__("Could not load this report."));
		}
	}

	async loadDashboardOverview(range, requestId) {
		const body = this.page.main.find(".ecr-email-overview tbody");
		body.html(`<tr><td colspan="8" class="ecr-empty">${__("Loading…")}</td></tr>`);
		try {
			const result = await frappe.call({method: this.method + "get_overview", args: range.days ? {period: String(range.days)} : {period: "custom", ...range}});
			if (requestId !== this.requestId) return;
			const data = result.message || {};
			const counts = data.summary || {};
			this.page.main.find(".ecr-overview-period").text(data.range?.label || "");
			body.html(`<tr><td><strong>${this.esc(__("All campaigns ({0})", [data.campaign_count || 0]))}</strong></td><td>${this.number(counts.sent)}</td><td>${this.rate(counts.open_rate)}</td><td>${this.rate(counts.click_rate)}</td><td>${this.number(counts.replied)}</td><td>${this.number(Number(counts.hard_bounce || 0) + Number(counts.soft_bounce || 0))}</td><td>${this.number(counts.unsubscribed)}</td><td>${this.number(counts.failed)}</td></tr>`);
			// EM-27: e-mails sent by workflows are counted on their own row, never inside the campaign numbers.
			try {
				const workflow = await frappe.call({method: this.method + "get_workflow_overview", args: range.days ? {period: String(range.days)} : {period: "custom", ...range}});
				if (requestId !== this.requestId) return;
				const w = workflow.message?.summary || {};
				body.append(`<tr><td><strong>${this.esc(__("Workflow emails ({0})", [workflow.message?.email_count || 0]))}</strong></td><td>${this.number(w.sent)}</td><td>${this.rate(w.open_rate)}</td><td>${this.rate(w.click_rate)}</td><td>-</td><td>${this.number(Number(w.hard_bounce || 0) + Number(w.soft_bounce || 0))}</td><td>${this.number(w.unsubscribed)}</td><td>-</td></tr>`);
			} catch (workflowError) { /* the campaign row stays; workflow numbers are optional */ }
		} catch (error) {
			if (requestId === this.requestId) body.html(`<tr><td colspan="8" class="ecr-empty">${__("Could not load overall statistics.")}</td></tr>`);
		}
	}

	renderLinks() {
		const links = this.report.links || [];
		const top = Math.max(1, ...links.map((row) => Number(row.clicks || 0)));
		const shorten = (url) => (url.length > 70 ? url.slice(0, 67) + "…" : url);
		this.page.main.find(".ecr-links").html(links.length
			? links.map((row) => `<div class="ecr-link-row"><div class="ecr-link-top"><a href="${this.esc(row.url)}" target="_blank" rel="noopener noreferrer" title="${this.esc(row.url)}">${this.esc(shorten(row.url))}</a><strong>${this.number(row.clicks)}</strong></div><div class="ecr-link-bar"><span style="width:${(100 * Number(row.clicks || 0) / top).toFixed(1)}%"></span></div></div>`).join("")
			: `<p class="ecr-note">${__("No link clicks recorded yet.")}</p>`);
		const utm = (this.report.utm || []).map((row) => [row.source, row.medium, row.campaign].filter(Boolean).join(" / ")).filter(Boolean);
		this.page.main.find(".ecr-utm").text(utm.length ? __("UTM added to every link (source / medium / campaign): {0}", [utm.join(" · ")]) : "");
	}

	renderMetrics() {
		const counts = this.report.summary || {};
		const eligible = Number(counts.eligible || 0);
		const sent = Number(counts.sent || 0);
		const accepted = sent + Number(counts.hard_bounce || 0) + Number(counts.soft_bounce || 0) + Number(counts.spam || 0);
		const completed = accepted + Number(counts.failed || 0);
		const notes = this.report.notes || {};
		this.page.main.find(".ecr-single-acceptance").html(`<div class="ecr-card ecr-metric"><span>${__("Mail-server acceptance rate")}</span><strong>${this.esc(this.rate(completed ? 100 * accepted / completed : null))}</strong><small>${this.number(accepted)} / ${this.number(completed)} ${__("completed attempts")}</small></div>`);
		this.page.main.find(".ecr-metrics").html(this.metrics.map(([key, label]) => {
			const count = counts[key];
			const available = count !== null && count !== undefined;
			const engagement = ["opened", "clicked", "unsubscribed", "replied"].includes(key);
			const outcome = ["hard_bounce", "soft_bounce", "spam", "failed"].includes(key);
			const denominator = engagement ? accepted : (outcome ? completed : (key === "skipped" ? eligible + Number(count || 0) : eligible));
			const percent = available && denominator ? `${(100 * Number(count) / denominator).toFixed(1)}%` : (available ? "0%" : "-");
			const note = notes[key] || (key === "skipped" ? __("Percent of all recipients; the reason is shown in the list") : engagement ? __("Percent of accepted sends") : (outcome ? __("Percent of completed delivery attempts") : __("Percent of eligible recipients")));
			return `<button type="button" class="ecr-card ecr-metric ${available ? "" : "ecr-unavailable"}" data-metric="${key}" title="${this.esc(note)}">
				<span>${this.esc(label)}</span><strong>${available ? this.number(count) : "-"}</strong><small>${available ? percent : __("Unavailable")}</small>
			</button>`;
		}).join(""));
	}

	// A marketing manager's first questions: is the list healthy (bounces, spam, unsubscribes) and is the
	// email working (opens, clicks, click-to-open)? Thresholds are the usual sending guidelines, and a rate
	// from a handful of mails is shown but not judged.
	renderHealth() {
		const counts = this.report.summary || {};
		const n = (key) => Number(counts[key] || 0);
		const accepted = n("sent") + n("hard_bounce") + n("soft_bounce") + n("spam");
		const completed = accepted + n("failed");
		const card = this.page.main.find(".ecr-health-card");
		if (!accepted) { card.attr("hidden", true); return; }
		const smallSample = accepted < 100;
		const pct = (value) => `${value < 1 && value > 0 ? value.toFixed(2) : value.toFixed(1)}%`;
		const judge = (value, watch, high) => (smallSample ? "small" : value >= high ? "high" : value >= watch ? "watch" : "good");
		const tiles = [
			{ key: "open_rate", better: "up", label: __("Open rate"), value: 100 * n("opened") / accepted, note: __("Opened ÷ accepted"), state: "info" },
			{ key: "click_rate", better: "up", label: __("Click rate"), value: 100 * n("clicked") / accepted, note: __("Clicked ÷ accepted"), state: "info" },
			{ key: "click_to_open", better: "up", label: __("Click-to-open"), value: n("opened") ? 100 * n("clicked") / n("opened") : null, note: __("Clicked ÷ opened: how good the content is"), state: "info" },
			{ key: "unsubscribe_rate", better: "down", label: __("Unsubscribe rate"), value: 100 * n("unsubscribed") / accepted, note: __("Healthy under 0.5%"), state: (v) => judge(v, 0.5, 1) },
			{ key: "bounce_rate", better: "down", label: __("Bounce rate"), value: completed ? 100 * (n("hard_bounce") + n("soft_bounce")) / completed : 0, note: __("Healthy under 2%"), state: (v) => judge(v, 2, 5) },
			{ key: "spam_rate", better: "down", label: __("Spam rate"), value: 100 * n("spam") / accepted, note: __("Healthy under 0.1%, act above 0.3%"), state: (v) => judge(v, 0.1, 0.3) },
		];
		// Your own average over the other campaigns, so a result is read against what is normal for you.
		const bench = this.report.benchmark;
		const versus = (tile) => {
			const average = bench ? bench[tile.key] : null;
			if (average === null || average === undefined || tile.value === null) return "";
			const delta = tile.value - average;
			const flat = Math.abs(delta) < 0.05;
			const good = tile.better === "up" ? delta > 0 : delta < 0;
			const tone = flat || smallSample ? "is-flat" : good ? "is-good" : "is-bad";
			const size = Math.abs(delta) < 1 ? Math.abs(delta).toFixed(2) : Math.abs(delta).toFixed(1);
			const change = flat ? __("in line") : `${delta > 0 ? "+" : "−"}${size} ${__("pts")}`;
			return `<small class="ecr-delta ${tone}">${this.esc(__("Your average {0}", [pct(average)]))} · ${this.esc(change)}</small>`;
		};
		const chip = { good: __("Healthy"), watch: __("Watch"), high: __("Too high"), small: __("Few mails"), info: "" };
		this.page.main.find(".ecr-health").html(tiles.map((tile) => {
			const available = tile.value !== null;
			const state = !available ? "info" : (typeof tile.state === "function" ? tile.state(tile.value) : tile.state);
			return `<div class="ecr-health-tile" data-state="${state}"><span>${this.esc(tile.label)}</span><strong>${available ? pct(tile.value) : "-"}</strong>${chip[state] ? `<em>${this.esc(chip[state])}</em>` : ""}<small>${this.esc(tile.note)}</small>${versus(tile)}</div>`;
		}).join(""));
		this.page.main.find(".ecr-health-note").text([
			smallSample ? __("Only {0} mails were accepted, too few to judge bounce, unsubscribe and spam rates reliably.", [accepted]) : "",
			bench ? __("Your average is taken from {0} accepted mails in {1} other campaigns of the last {2} days.", [this.number(bench.accepted), bench.campaigns, bench.days]) : __("No average to compare with yet: it needs at least 30 accepted mails in 2 other campaigns of the last 180 days."),
			__("Opens are counted when the tracking image loads. Image blocking and mail-app privacy features make them approximate, so clicks are the firmer signal. Gmail does not report spam complaints by person, so the spam rate can only be a minimum."),
		].filter(Boolean).join(" "));
		card.removeAttr("hidden");
	}

	renderClients() {
		const data = this.report.clients || {};
		const card = this.page.main.find(".ecr-clients-card");
		if (!Number(data.opened || 0)) { card.attr("hidden", true); return; }
		const recorded = Number(data.recorded || 0);
		const list = (title, rows) => `<div class="ecr-share-col"><h4>${this.esc(title)}</h4>${rows.length ? rows.map((row) => {
			const percent = recorded ? 100 * Number(row.count) / recorded : 0;
			return `<div class="ecr-share-row"><span>${this.esc(row.name)}</span><strong>${this.number(row.count)} <small>${percent.toFixed(0)}%</small></strong><span class="ecr-bar-track"><span style="width:${percent}%"></span></span></div>`;
		}).join("") : `<p class="ecr-note">${this.esc(__("Not recorded yet."))}</p>`}</div>`;
		const apps = (data.clients || []).filter((row) => row.name !== "Not recorded");
		this.page.main.find(".ecr-clients").html(list(__("Mail app"), apps) + list(__("Device"), data.devices || []));
		const missing = Number(data.opened) - recorded;
		this.page.main.find(".ecr-clients-note").text([
			missing > 0 ? __("{0} of {1} opens were made before the mail app was recorded, so they are not shown.", [missing, data.opened]) : "",
			__("Gmail, Yahoo and Apple Mail load images through a privacy proxy, so the real device is often hidden (shown as Unknown)."),
		].filter(Boolean).join(" "));
		card.removeAttr("hidden");
	}

	renderTrend() {
		const rows = this.report.trend || [];
		const keys = ["opened", "clicked"];
		const colors = ["#2490ef", "#ec864b"];
		const activeSeries = keys.map((key, index) => ({ key, color: colors[index] }))
			.filter(({ key }) => rows.some((row) => Number(row[key] || 0) > 0));
		this.page.main.find("#ecr-trend").empty();
		this.page.main.find(".ecr-chart-period").text(this.report.range?.label || __("Last {0} days", [this.days]));
		this.page.main.find(".ecr-timeline-note").text(this.report.notes?.timeline || "");
		const counts = this.report.summary || {};
		const actions = ["opened", "clicked", "replied", "unsubscribed"];
		// A funnel: each bar is a share of the accepted mails, so two campaigns can be compared at a glance.
		const accepted = ["sent", "hard_bounce", "soft_bounce", "spam"].reduce((sum, key) => sum + Number(counts[key] || 0), 0);
		const share = (count) => (accepted ? Math.min(100, 100 * count / accepted) : 0);
		const row = (label, count, key) => {
			const percent = share(count);
			const tag = key ? `button type="button" class="ecr-action-bar" data-metric="${key}"` : `div class="ecr-action-bar is-static"`;
			return `<${tag}><span><span>${this.esc(label)}</span><strong>${this.number(count)} <small>${percent.toFixed(percent && percent < 10 ? 1 : 0)}%</small></strong></span><span class="ecr-bar-track"><span style="width:${percent}%"></span></span></${key ? "button" : "div"}>`;
		};
		this.page.main.find(".ecr-peaks").html([row(__("Accepted by mail server"), accepted, null)].concat(actions.map((key) => {
			const label = this.metrics.find(entry => entry[0] === key)[1];
			return row(label, Number(counts[key] || 0), key);
		})).join(""));
		if (!activeSeries.length) {
			this.page.main.find("#ecr-trend").html(`<div class="ecr-chart-empty">${__("No recorded activity in this period.")}</div>`);
			return;
		}
		ecrLineChart(this.page.main.find("#ecr-trend")[0], {
			dates: rows.map((row) => row.date),
			series: activeSeries.map(({ key, color }) => ({
				name: this.metrics.find((entry) => entry[0] === key)[1],
				color,
				values: rows.map((row) => Number(row[key] || 0)),
			})),
		});
	}

	highlightMetric() {
		this.page.main.find(".ecr-contacts-title").text(__("Contacts: {0}", [this.metrics.find(entry => entry[0] === this.metric)[1]]));
		this.page.main.find("[data-metric]").removeClass("active");
		this.page.main.find(`[data-metric="${this.metric}"]`).addClass("active");
	}

	async loadDetails() {
		if (!this.report) return;
		const metric = this.metric;
		const page = this.pageNumber;
		const requestId = this.requestId;
		const selection = this.selection();
		const body = this.page.main.find(".ecr-details tbody");
		body.html(`<tr><td colspan="5">${__("Loading…")}</td></tr>`);
		try {
			const result = await frappe.call({ method: this.method + "get_details", args: { ...selection, metric, page } });
			if (requestId !== this.requestId || metric !== this.metric || page !== this.pageNumber) return;
			const data = result.message || { rows: [], total: 0, page_size: 25 };
			const rows = data.rows || [];
			const label = this.metrics.find((entry) => entry[0] === metric)[1];
			body.html(rows.length ? rows.map((row) => {
				const link = frappe.utils.get_form_link(row.audience_doctype || "Lead", row.lead);
				return `<tr><td><a href="${this.esc(link)}">${this.esc(row.full_name)}</a></td><td>${this.esc(row.email)}</td><td>${this.esc(row.campaign_name)}</td><td>${this.esc(label)}</td><td>${this.esc(row.action_time ? frappe.datetime.str_to_user(row.action_time) : "-")}</td></tr>`;
			}).join("") : `<tr><td colspan="5" class="ecr-empty">${this.esc(this.report.notes?.[metric] || __("No recorded recipients for this action."))}</td></tr>`);
			this.page.main.find(".ecr-detail-total").text(__("{0} results", [this.number(data.total)]));
			const first = data.total ? (page - 1) * data.page_size + 1 : 0;
			const last = Math.min(page * data.page_size, data.total);
			this.page.main.find(".ecr-page-label").text(__("Showing {0}-{1} of {2}", [first, last, data.total]));
			this.page.main.find(".ecr-prev").prop("disabled", page <= 1);
			this.page.main.find(".ecr-next").prop("disabled", last >= data.total);
		} catch (error) {
			body.html(`<tr><td colspan="5" class="ecr-empty">${__("Could not load recipients.")}</td></tr>`);
		}
	}

	async loadWorkflowUsage(attempt = 0, request = Symbol()) {
		// EM-27: e-mails sent by workflows are counted here, apart from the campaigns above.
		this.$workflowUsage = this.page.main.find(".ecr-workflow-usage");
		if (!this.canReadTemplates) {
			this.$workflowUsage.empty().prop("hidden", true);
			return;
		}
		if (!attempt) {
			this.workflowUsageRequest = request;
		}
		try {
			const {message: data} = await frappe.call({method: "finbyzreach.workflow_email_stats.workflow_email_usage", type: "GET", args: {days: this.days || 30}});
			if (this.workflowUsageRequest !== request) return;
			if (data.preparing) {
				this.$workflowUsage.prop("hidden", false).text(__("Preparing workflow email statistics. Refresh the report to check again."));
				if (attempt < 15) {
					setTimeout(() => {
						if (this.workflowUsageRequest === request) this.loadWorkflowUsage(attempt + 1, request);
					}, 3000);
				}
				return;
			}
			const rows = data.rows || [];
			const body = rows.map(r => `<tr><td>${this.esc(r.workflow_title)}</td><td>${this.esc(r.email_template || "—")}</td><td>${this.number(r.sent)}</td><td>${this.number(r.opened)}</td><td>${this.number(r.clicked)}</td><td>${this.number(r.bounced)}</td><td>${this.number(r.unsubscribed)}</td></tr>`).join("");
			const totals = data.totals || {};
			this.$workflowUsage.prop("hidden", false).html(`<div class="ecr-section-head"><div><h3>${this.esc(__("E-mails sent by workflows"))}</h3><p>${this.esc(data.truncated ? __("Counted separately from the campaigns above. The period is large, so these numbers are partial.") : __("Counted separately from the campaigns above."))}</p></div><span>${this.esc(__("Last {0} days", [data.days || 30]))}</span></div>
				<div class="ecr-table-wrap"><table class="ecr-table ecr-workflow-table"><thead><tr><th>${this.esc(__("Workflow"))}</th><th>${this.esc(__("E-mail"))}</th><th>${this.esc(__("Sent"))}</th><th>${this.esc(__("Opened"))}</th><th>${this.esc(__("Clicked"))}</th><th>${this.esc(__("Bounced"))}</th><th>${this.esc(__("Unsubscribed"))}</th></tr></thead>
				<tbody>${body || `<tr><td colspan="7" class="ecr-empty">${this.esc(__("No workflow e-mails were sent in this period."))}</td></tr>`}</tbody>
				${rows.length ? `<tfoot><tr><th colspan="2">${this.esc(__("Total"))}</th><th>${this.number(totals.sent)}</th><th>${this.number(totals.opened)}</th><th>${this.number(totals.clicked)}</th><th>${this.number(totals.bounced)}</th><th>${this.number(totals.unsubscribed)}</th></tr></tfoot>` : ""}</table></div>`);
		} catch (error) {
			if (this.workflowUsageRequest === request) this.$workflowUsage.empty().prop("hidden", true);
		}
	}
	number(value) { return new Intl.NumberFormat().format(Number(value || 0)); }
	esc(value) { return frappe.utils.escape_html(String(value ?? "")); }
}
