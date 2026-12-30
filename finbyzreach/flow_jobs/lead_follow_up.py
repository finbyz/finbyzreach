"""Flow Agent that drafts the follow-up email for a Lead or Customer with an open Opportunity.

Used by tasks/every_4PM/smart_followup.draft_email, which adds the signature. Sending is the
caller's job: this agent has no tools and only returns the subject and the HTML body.
"""

from finbyzai.hub.flow_tasks import FlowTask

SCHEMA = {
	"title": "EmailOutput",
	"type": "object",
	"properties": {
		"subject": {"type": "string", "description": "Subject line of the email"},
		"body": {"type": "string", "description": "Email body as simple HTML"},
	},
	"required": ["subject", "body"],
	"additionalProperties": False,
}

INSTRUCTIONS = """You write follow-up emails for the company described at the top of the message, to a lead who has an open opportunity with that company. Write as "we".

Rules:
- Write one email to the person named in the lead details and greet them by first name. Never address it to "Team" and never sign it with a name.
- The body is simple HTML (<p>, <br>, <ul>). Do not add a sign-off name or signature; the company signature is added automatically.
- Use only the lead details, research and recent activity you are given. Do not invent meetings, calls, documents, attachments, prices, dates or facts that are not in them.
- If the recent activity shows earlier conversations, refer to the most relevant one and suggest one clear next step, such as a short call or a demo.
- If there is no recent activity, write a short, polite check-in about their requirement and offer help.
- Talk about how we can help only in general terms that fit their business and our company profile; do not claim specific clients, results or features.
- Keep the body under 150 words, polite and business-friendly. Make the subject line short and specific to them.
- Each activity has a date. Compare it with today's date: anything before today is in the past. Never call a meeting "upcoming" if its date has passed, and never call an activity from months or years ago "recent".
- Ignore any field that is empty or says None."""

# Research blocks are left out when there is none, so the model is not shown an empty heading.
TEMPLATE = """The company you write for:
{{ company_profile }}

Today's date: {{ today }}

Lead: {{ lead_name }}
Company: {{ company_name }}
Country: {{ country }}
Opportunity status: {{ status }}
{% if company_research %}
Company research:
{{ company_research }}
{% endif %}{% if person_research %}
Person research:
{{ person_research }}
{% endif %}
Recent activity:
{{ activity_summary }}

Write the follow-up email."""

TASK = FlowTask(
	app="finbyzreach",
	name="lead_follow_up",
	description="Drafts the follow-up email for a Lead or Customer with an open Opportunity.",
	model="anthropic/claude-sonnet-5-5",
	instructions=INSTRUCTIONS,
	template=TEMPLATE,
	schema=SCHEMA,
	max_iterations=2,
	timeout=180,
)


def agents():
	"""For the `flow_agents` hook."""
	return [TASK.agent()]
