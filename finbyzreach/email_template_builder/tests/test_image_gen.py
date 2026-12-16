from __future__ import annotations

import base64
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from ..image_gen import generate_email_image

RUN_FUNCTION = "finbyzai.hub.functions.run_function"
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nnot-a-real-image").decode()


class TestImageGen(IntegrationTestCase):
	def test_hub_image_becomes_a_public_file(self):
		with patch(RUN_FUNCTION, return_value={"output": PNG, "ai_call": None}) as run:
			url = generate_email_image("A navy office desk", template_name="Welcome")
		run.assert_called_once_with("email_image", {"prompt": "A navy office desk"})
		self.assertTrue(url.startswith("/files/ai_email_img_"))
		self.assertEqual(frappe.db.get_value("File", {"file_url": url}, "is_private"), 0)

	def test_failure_or_empty_prompt_gives_no_image(self):
		with patch(RUN_FUNCTION, side_effect=RuntimeError("model down")):
			self.assertEqual(generate_email_image("A desk"), "")
		with patch(RUN_FUNCTION, return_value={"output": None, "ai_call": None}):
			self.assertEqual(generate_email_image("A desk"), "")
		with patch(RUN_FUNCTION) as run:
			self.assertEqual(generate_email_image("   "), "")
		run.assert_not_called()
