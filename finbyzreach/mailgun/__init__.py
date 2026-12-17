"""EM-33 Delivered, EM-38: delivery events from Mailgun.

Frappe hands a campaign mail to Mailgun over SMTP and only learns that it was accepted. Mailgun then
tells this site what happened through a webhook. A bounce or spam complaint is written to the
Communication, where the existing code already turns it into the recipient's status, the suppression
list and the soft-bounce count.
"Delivered" has no Communication status, so it is kept on the recipient row (custom_delivered).

Modules: config (settings and accounts), headers (tags on outgoing mail), auth (signature and replay),
events (what an event changes), counters (activity counts), endpoint (the webhook).

Every Mailgun domain calls finbyzreach.mailgun.webhook and hooks.py names
finbyzreach.mailgun.expire_event_receipts, so both must stay importable from here.
"""

from finbyzreach.mailgun.auth import expire_event_receipts
from finbyzreach.mailgun.config import accounts, enabled, sends_through_mailgun
from finbyzreach.mailgun.endpoint import webhook
from finbyzreach.mailgun.headers import add_feedback_id_header, add_variables_header

__all__ = [
	"accounts",
	"add_feedback_id_header",
	"add_variables_header",
	"enabled",
	"expire_event_receipts",
	"sends_through_mailgun",
	"webhook",
]
