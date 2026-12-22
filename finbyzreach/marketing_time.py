"""The one timezone marketing times are shown and scheduled in."""
import frappe
from frappe.utils import get_system_timezone


def marketing_timezone_name():
	"""site_config `marketing_timezone` if set, else the site's System Settings timezone."""
	return frappe.conf.get("marketing_timezone") or get_system_timezone() or "UTC"
