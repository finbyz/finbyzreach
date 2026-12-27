"""A win-back email held for a person to read, edit and approve before it is sent."""

import frappe
from finbyzreach.permission_messages import check_doc_permission, require_role
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, now_datetime

REVIEWER_ROLES = ("System Manager", "Sales Manager")
OPEN_STATUSES = ("Awaiting Approval", "Failed")
CLOSED_STATUSES = ("Sent", "Rejected", "Blocked")
# Set when the draft is made. read_only only hides them in the form, so validate() refuses a change too.
LOCKED_FIELDS = ("status", "customer", "email", "email_type", "sender")


class InactiveCustomerDraft(Document):
	def validate(self):
		before = self.get_doc_before_save()
		if before:
			for fieldname in LOCKED_FIELDS:
				if (before.get(fieldname) or "") != (self.get(fieldname) or ""):
					frappe.throw(_("{0} cannot be changed on this email.").format(_(self.meta.get_label(fieldname))))
		if before and before.status not in OPEN_STATUSES:
			if before.subject != self.subject or before.body != self.body:
				frappe.throw(_("This email is {0}. Its text can no longer be changed.").format(_(before.status)))

	@frappe.whitelist()
	def approve_and_send(self):
		"""Send the reviewed email. Consent and opt-outs are checked again, so a change since drafting counts."""
		self._check_reviewer()
		self._lock_open()

		from finbyzreach.consent import TRANSACTIONAL, consent_exclusion
		from finbyzreach.tasks.every_4PM.inactive_customer_followup import blocked_addresses, send_followup

		email = str(self.email or "").strip().lower()
		reason = None
		if self.email_type == TRANSACTIONAL:
			# Defense in depth: win-back emails must never be Transactional, which bypasses
			# consent_exclusion. LeadFollowupSetting.validate() rejects this on new settings.
			reason = _("Transactional email type is not allowed for win-back emails.")
		elif not email or email in blocked_addresses([email]):
			reason = _("The address has opted out or is suppressed.")
		else:
			reason = consent_exclusion(email, self.email_type)
		if reason:
			self._close("Blocked", message=str(reason))
			return {"ok": False, "status": "Blocked", "message": _("Not sent: {0}").format(reason)}

		try:
			frappe.db.savepoint("win_back_send")
			queue = send_followup(
				email,
				{"customer": self.customer},
				{"subject": self.subject, "body": self.body},
				self.sender,
				self.email_type,
			)
		except Exception:
			frappe.db.rollback(save_point="win_back_send")
			frappe.log_error(f"Win-back draft {self.name}", frappe.get_traceback())
			self._close("Failed", message=_("Sending failed. See the Error Log, then approve again."))
			return {"ok": False, "status": "Failed", "message": _("Sending failed. See the Error Log.")}

		if not queue:
			# send_followup's own recheck (consent/suppression immediately before sending) refused
			# the recipient: an opt-out happened between our check above and the actual send.
			self._close("Blocked", message=_("The address opted out or lost consent just before sending."))
			return {"ok": False, "status": "Blocked", "message": _("Not sent: the recipient opted out just before sending.")}

		self._close("Sent", sent=True)
		return {"ok": True, "status": "Sent", "message": _("Approved. The email is queued for sending.")}

	@frappe.whitelist()
	def reject(self):
		self._check_reviewer()
		self._lock_open()
		self._close("Rejected")
		return {"ok": True, "status": "Rejected"}

	def _lock_open(self):
		"""Take the row lock, so two reviewers cannot approve the same email, and require it to be open."""
		frappe.db.get_value(self.doctype, self.name, "status", for_update=True)
		self.reload()
		if self.status not in OPEN_STATUSES:
			frappe.throw(_("This email is already {0}.").format(_(self.status)))

	def _check_reviewer(self):
		require_role(*REVIEWER_ROLES, what=_("review inactive customer drafts"))
		check_doc_permission(self, "write")

	def _close(self, status, message=None, sent=False):
		values = {"status": status, "reviewed_by": frappe.session.user, "error_message": message}
		if sent:
			values["sent_on"] = now_datetime()
		self.db_set(values, update_modified=True)
