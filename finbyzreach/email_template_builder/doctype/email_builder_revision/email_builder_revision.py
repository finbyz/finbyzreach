import frappe
from finbyzreach.permission_messages import require_role
from frappe import _
from frappe.model.document import Document


class EmailBuilderRevision(Document):
	def validate(self):
		if not self.is_new():
			frappe.throw(_("Email Builder revisions are immutable"))

	def on_trash(self):
		if self.flags.get("email_builder_retention"):
			return
		require_role("System Manager", "Email Manager", what=_("delete email builder revisions"))
