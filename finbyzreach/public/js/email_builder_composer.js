(function () {
	if (window.finbyzreach_email_builder_composer_loaded) return;
	window.finbyzreach_email_builder_composer_loaded = true;

	function as_bool(value) {
		return value === 1 || value === true || value === "1";
	}

	function set_check_disabled(field, disabled) {
		if (!field) return;
		field.df.read_only = disabled ? 1 : 0;
		if (field.$input) field.$input.prop("disabled", !!disabled);
		if (field.refresh) field.refresh();
	}

	function set_description(field, description) {
		if (!field) return;
		field.df.description = description || "";
		if (field.set_description) {
			field.set_description(description || "");
		}
	}

	function show_alert(message, indicator) {
		if (frappe.show_alert) {
			frappe.show_alert({ message, indicator: indicator || "blue" });
		}
	}

	function get_template_meta(email_template) {
		return frappe.db
			.get_value("Email Template", email_template, ["use_html", "custom_builder_mode"])
			.then((response) => response.message || {});
	}

	function extend_composer() {
		const Composer = frappe?.views?.CommunicationComposer;
		if (!Composer) {
			window.setTimeout(extend_composer, 250);
			return;
		}

		const proto = Composer.prototype;
		if (proto.__finbyzreach_email_builder_composer_applied) return;
		proto.__finbyzreach_email_builder_composer_applied = true;

		const original_hide_use_html_field = proto.hide_use_html_field;
		const original_on_use_html_toggle = proto.on_use_html_toggle;

		proto.hide_use_html_field = function () {
			this.finbyzreach_selected_template_is_visual = false;
			set_check_disabled(this.dialog?.fields_dict?.use_html, false);
			set_description(this.dialog?.fields_dict?.use_html, __("Use Raw HTML email editor."));
			return original_hide_use_html_field.call(this);
		};

		proto.check_email_template_html = async function (email_template) {
			if (!email_template) {
				return this.hide_use_html_field();
			}

			let template = {};
			try {
				template = await get_template_meta(email_template);
			} catch (error) {
				console.warn("[Email Builder] Unable to inspect Email Template mode", error);
				this.finbyzreach_selected_template_is_visual = false;
				return this.hide_use_html_field();
			}

			const use_html_field = this.dialog?.fields_dict?.use_html;
			const add_css_field = this.dialog?.fields_dict?.add_css;
			const is_html_template = as_bool(template.use_html);
			const is_visual_template = template.custom_builder_mode === "Visual";

			this.finbyzreach_selected_template_is_visual = is_visual_template;

			if (!use_html_field) return;

			if (!is_html_template) {
				this.hide_use_html_field();
				if (add_css_field) {
					add_css_field.toggle(true);
					this.dialog.set_value("add_css", 1);
				}
				return;
			}

			use_html_field.toggle(true);
			await this.dialog.set_value("use_html", 1);
			use_html_field.set_input(true);

			if (is_visual_template) {
				set_check_disabled(use_html_field, true);
				set_description(
					use_html_field,
					__("Visual Builder templates are complete email HTML and must be sent as raw HTML.")
				);

				if (add_css_field) {
					await this.dialog.set_value("add_css", 0);
					add_css_field.toggle(false);
				}
			} else {
				set_check_disabled(use_html_field, false);
				set_description(use_html_field, __("Use Raw HTML email editor."));
				if (add_css_field) add_css_field.toggle(true);
			}
		};

		proto.on_use_html_toggle = function (event) {
			if (this.finbyzreach_selected_template_is_visual && event?.target && !event.target.checked) {
				this.dialog.set_value("use_html", 1);
				show_alert(__("Visual Builder templates must be sent as raw HTML."), "orange");
				return;
			}

			return original_on_use_html_toggle.call(this, event);
		};
	}

	/* An email from the visual builder is a whole HTML page. The composer would show its code,
	   so the finished email is shown instead, and its text can be changed right there. */
	function is_full_page(value) {
		return /^\s*(<!doctype html|<html)/i.test(value || "");
	}

	/* Text the composer puts behind the page (a quoted reply) belongs inside it. A second page is
	   the previous template, which the new one replaces. */
	function one_page(value) {
		const end = value.search(/<\/html>/i);
		if (end < 0) return value;
		const page = value.slice(0, end + 7);
		const tail = value.slice(end + 7);
		if (!tail.trim() || /<html[\s>]/i.test(tail)) return page;
		return page.replace(/<\/body>/i, () => `${tail}</body>`);
	}

	function page_html(frame) {
		const doc = frame?.contentDocument;
		return doc?.body ? `<!doctype html>${doc.documentElement.outerHTML}` : null;
	}

	function show_page(composer, html) {
		const $code = composer.dialog.fields_dict.html_content.$wrapper;
		let $frame = composer.$builder_page;
		if (!$frame) {
			/* No scripts can run in this frame. */
			$frame = $(`<iframe class="etb-composer-page" sandbox="allow-same-origin"></iframe>`)
				.attr("title", __("Email"))
				.css({ width: "100%", flex: "1 1 auto", minHeight: "240px", border: 0, display: "block" });
			composer.$builder_page = $frame.insertAfter($code);
		}
		const frame = $frame.get(0);
		composer.builder_page_source = html;
		composer.builder_page_start = null;
		frame.onload = () => {
			frame.contentDocument.designMode = "on";
			composer.builder_page_start = page_html(frame);
		};
		frame.srcdoc = html;
		$frame.css("display", "block");
		/* Fill the space between the subject and the attachments, however tall the dialog is. */
		$frame.parent().css({ display: "flex", "flex-direction": "column", flex: "1 1 auto", "min-height": 0 });
		$code.css("display", "none");
		/* The empty text editor would still take its share of the height. */
		composer.dialog.fields_dict.content.$wrapper.parent().css("display", "none");
		composer.dialog.fields_dict.use_html.$wrapper.css("display", "none");
	}

	function hide_page(composer) {
		if (!composer.builder_page_source) return;
		composer.builder_page_source = null;
		composer.$builder_page.hide().parent().css({ display: "", "flex-direction": "", flex: "", "min-height": "" });
		composer.dialog.fields_dict.html_content.$wrapper.css("display", "");
		composer.dialog.fields_dict.content.$wrapper.parent().css("display", "");
		composer.dialog.fields_dict.use_html.$wrapper.css("display", "");
	}

	function extend_composer_page() {
		const proto = frappe?.views?.CommunicationComposer?.prototype;
		if (!proto) {
			window.setTimeout(extend_composer_page, 250);
			return;
		}
		if (proto.__finbyzreach_page_applied || !proto.set_email_content) return;
		proto.__finbyzreach_page_applied = true;

		const { set_email_content, get_email_content, get_signature } = proto;

		proto.set_email_content = async function (value) {
			if (!is_full_page(value)) {
				hide_page(this);
				return set_email_content.call(this, value);
			}
			const html = one_page(value);
			if (!this.dialog.get_value("use_html")) await this.dialog.set_value("use_html", 1);
			await set_email_content.call(this, html);
			show_page(this, html);
		};

		proto.get_email_content = function () {
			if (!this.builder_page_source) return get_email_content.call(this);
			const now = this.builder_page_start && page_html(this.$builder_page.get(0));
			/* Untouched: exactly what the template made, not the browser's copy of it. */
			return now && now !== this.builder_page_start ? now : this.builder_page_source;
		};

		/* The page has its own sign-off. */
		proto.get_signature = async function (...args) {
			const signature = await get_signature.apply(this, args);
			return is_full_page(this.message) ? "" : signature;
		};
	}

	$(document).on("app_ready", extend_composer);
	extend_composer();
	$(document).on("app_ready", extend_composer_page);
	extend_composer_page();
})();
