"""EM-40: fill an empty e-mail type or language on older e-mails where the source is known."""

from frappe.modules.utils import sync_customizations

from finbyzreach.marketing_actions import backfill_email_metadata


def execute():
	# Post-model-sync patches run before migrate syncs custom fields. On a site that has
	# not yet had this app's Email Template fields (custom_language, custom_version_group),
	# the backfill query would fail, so sync them first. Running it again changes nothing.
	sync_customizations("finbyzreach")
	backfill_email_metadata()
