import frappe


def check_app_permission():
	"""Show this app on the apps screen to desk users only.

	A Website User (a portal customer or partner) cannot open /desk. Listed
	on the apps screen, the app made Frappe send them to /desk after sign-in,
	where they were refused, instead of to their portal home page.
	"""
	if frappe.session.user == "Administrator":
		return True
	return frappe.get_cached_value("User", frappe.session.user, "user_type") != "Website User"
