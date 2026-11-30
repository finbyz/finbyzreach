"""EM-40: fill an empty e-mail type or language on older e-mails where the source is known."""

from finbyzreach.marketing_actions import backfill_email_metadata


def execute():
	backfill_email_metadata()
