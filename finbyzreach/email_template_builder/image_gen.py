from __future__ import annotations

import base64
from typing import Any

import frappe

IMAGE_TIMEOUT = 30


def generate_email_image(prompt: str, template_name: str | None = None) -> str:
	"""Public file URL of an image of `prompt`, made by the hub AI Function `email_image`, so
	the call is logged and stays under the hub's budgets. Returns "" when no image could be
	made: the caller then leaves the block without an image."""
	prompt = (prompt or "").strip()
	if not prompt:
		return ""
	try:
		from finbyzai.hub.functions import run_function

		return _save_image(run_function("email_image", {"prompt": prompt})["output"])
	except Exception:
		frappe.log_error(title=f"Email image not generated for template {template_name or '(new)'}")
		return ""


def _save_image(output: Any) -> str:
	"""A public File from base64 data, or from a URL the provider returned."""
	if not output:
		raise ValueError("The image model returned no image.")
	if isinstance(output, str) and output.startswith(("http://", "https://")):
		import requests

		response = requests.get(output, timeout=IMAGE_TIMEOUT)
		response.raise_for_status()
		content = response.content
	else:
		content = base64.b64decode(output)
	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"ai_email_img_{frappe.generate_hash(length=8)}.png",
			"content": content,
			"is_private": 0,
		}
	).insert(ignore_permissions=True)
	return file.file_url
