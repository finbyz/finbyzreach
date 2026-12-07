import frappe


def extend_bootinfo(bootinfo):
	"""Give the Desk the languages marketing configured, so e-mail language lists match the consent pages."""
	from finbyzreach.subscription_preferences import language_options

	try:
		bootinfo.finbyzreach_languages = [list(row) for row in language_options()]
	except Exception:
		frappe.log_error(title="finbyzreach languages for boot")
		bootinfo.finbyzreach_languages = []
