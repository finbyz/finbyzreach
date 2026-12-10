"""EM-42: who may read, edit, send and delete e-mails.

Email Viewer    reads e-mails, campaigns and statistics, changes nothing
Email Designer  edits e-mails in the builder (role from the builder module)
Email Sender    schedules, pauses, resumes and cancels campaigns; needs read access to e-mails
Email Manager   deletes e-mails, campaigns and builder revisions, approves held outreach e-mails;
                give it together with Designer or Sender
"""
import frappe
from frappe.permissions import add_permission, update_permission_property

MATRIX = {
	"Email Viewer": {
		"Email Template": ("read",),
		"Campaign": ("read",),
		"Email Campaign": ("read",),
	},
	"Email Sender": {
		"Email Template": ("read",),
		"Campaign": ("read", "write", "create", "email"),
		"Email Campaign": ("read",),
	},
	"Email Manager": {
		"Email Template": ("read", "delete"),
		"Campaign": ("read", "delete"),
		# Builder revisions: Email Manager may clear them (email_builder_revision.on_trash).
		"Email Builder Revision": ("read", "delete"),
	},
}


def ensure_email_roles():
	"""Create the roles and their permissions; safe to run on every migrate."""
	for role, doctypes in MATRIX.items():
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(ignore_permissions=True)
		for doctype, rights in doctypes.items():
			if not frappe.db.exists("DocType", doctype):
				continue
			# A bad permission row on one DocType must not stop the whole migrate: undo this
			# DocType only, log it, go on.
			savepoint = "email_roles_" + frappe.scrub(doctype)
			frappe.db.savepoint(savepoint)
			try:
				for right in rights:
					add_permission(doctype, role, 0)
					update_permission_property(doctype, role, 0, right, 1)
			except frappe.ValidationError:
				frappe.db.rollback(save_point=savepoint)
				frappe.log_error(title=f"Email roles: could not set {role} on {doctype}")
				frappe.clear_messages()
