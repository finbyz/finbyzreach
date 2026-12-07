from frappe.tests import IntegrationTestCase

from finbyzreach.email_marketing import is_auto_reply


class TestAutoReply(IntegrationTestCase):
	def test_out_of_office_answers_are_not_replies(self):
		for subject in (
			"Out of Office: Our offer",
			"Re: Automatic reply: Our offer",
			"Automatische Antwort: Ihr Angebot",
			"AW: Abwesenheitsnotiz",
			"Réponse automatique : offre",
			"Risposta automatica: offerta",
		):
			self.assertTrue(is_auto_reply(subject), subject)

	def test_a_person_s_answer_is_a_reply(self):
		for subject in ("Re: Our offer", "Danke für das Angebot", "", None):
			self.assertFalse(is_auto_reply(subject), subject)
