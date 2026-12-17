"""Which mail app opened a campaign mail.

An open is the tracking image loading. The request carries a User-Agent, which tells the mail app (Gmail,
Apple Mail, Outlook ...) and roughly the device. Only that coarse answer is stored on the campaign recipient,
never the raw User-Agent or the IP address. Mail apps that load images through a privacy proxy (Gmail, Yahoo,
Apple Mail Privacy Protection) hide the real device, so "Unknown" is a normal answer.
"""
import re

import frappe
from frappe.database.utils import commit_after_response

PIXEL_PATH = "/api/method/frappe.core.doctype.communication.email.mark_email_as_seen"


def classify(user_agent):
	"""Return (mail app, device) for a User-Agent string. Never raises."""
	agent = str(user_agent or "").lower()
	if not agent:
		return "Unknown", "Unknown"
	if "googleimageproxy" in agent:
		return "Gmail", "Unknown"
	if "yahoomailproxy" in agent:
		return "Yahoo Mail", "Unknown"
	device = "Unknown"
	if re.search(r"iphone|ipad|android|mobile", agent):
		device = "Mobile"
	elif re.search(r"windows|macintosh|x11|linux|cros", agent):
		device = "Desktop"
	if re.search(r"outlook|microsoft office|ms-office", agent):
		return "Outlook", device
	if "thunderbird" in agent:
		return "Thunderbird", "Desktop"
	if re.search(r"iphone|ipad", agent):
		return "Apple Mail", "Mobile"
	if "macintosh" in agent and "applewebkit" in agent and not re.search(r"chrome|chromium|firefox|edg/", agent):
		return "Apple Mail", "Desktop"
	if "android" in agent:
		return "Android mail app", "Mobile"
	return "Other", device


def note_client(communication, user_agent):
	"""Record the mail app on the campaign recipient of this mail, once (the first open wins)."""
	if not communication or not isinstance(communication, str):
		return False
	rows = frappe.get_all(
		"Email Campaign",
		filters={"custom_communication": communication, "custom_open_client": ["is", "not set"]},
		pluck="name",
		limit_page_length=5,
	)
	if not rows:
		return False
	client, device = classify(user_agent)

	def write():
		for name in rows:
			frappe.db.set_value("Email Campaign", name, {"custom_open_client": client, "custom_open_device": device}, update_modified=False)

	# Written and committed after the image is sent, like Frappe's own mark_email_as_seen: the open
	# is a request nobody is logged in for, so it must not wait for or break on the write.
	commit_after_response(write)
	return True


def before_request():
	"""Runs for every request, so it looks at the path first. A failure must never break the tracking image."""
	request = getattr(frappe.local, "request", None)
	if not request or request.path != PIXEL_PATH or getattr(frappe.flags, "read_only", False):
		return
	try:
		note_client(frappe.form_dict.get("name"), request.headers.get("User-Agent"))
	except Exception:
		frappe.log_error(title="Open tracking: mail app not recorded")
