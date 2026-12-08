from urllib.parse import urlencode

import frappe
from frappe import _

from finbyzreach.permission_messages import require_role

no_cache = 1


def get_context():
	if frappe.session.user == "Guest":
		_redirect(f"/login?{urlencode({'redirect-to': frappe.local.request.full_path or '/builder'})}")
	require_role("Email Designer", "System Manager", what=_("use the email builder"))

	csrf_token = frappe.sessions.get_csrf_token()
	# Manually commit the CSRF token here
	frappe.db.commit()  # nosemgrep
	favicon = (
			frappe.get_cached_value(
				"Website Settings",
				"Website Settings",
				"favicon",
			)
			or "/assets/frappe/images/frappe-favicon.svg"
		)
	desk_theme = (
		frappe.db.get_value("User", frappe.session.user, "desk_theme")
		if frappe.session.user and frappe.session.user != "Guest"
		else None
	) or "Light"
	context = frappe._dict()
	context.boot = frappe._dict(csrf_token=csrf_token, favicon=favicon, desk_theme=desk_theme)
	context.boot_json = frappe.as_json(
		{
			"csrf_token": csrf_token,
			"site_name": frappe.local.site,
			"user": frappe.session.user,
			"favicon": favicon,
			"desk_theme": desk_theme,
		}
	)
	return context


def _redirect(location):
	frappe.local.flags.redirect_location = location
	raise frappe.Redirect
