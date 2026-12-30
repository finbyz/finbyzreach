"""Person Research: who the contact is, as a Flow Agent that searches the web.

Works like company_research and shares its rules. The callers go through utils/web_research.py.
"""

from finbyzai.hub.flow_tasks import FlowTask
from finbyzreach.flow_jobs.company_research import NULLABLE_TEXT, WAY_OF_WORKING

NOT_FOUND = "Not found: no public profile matches this person."

SCHEMA = {
	"type": "object",
	"properties": {
		"research_summary": {"type": "string"},
		"linkedin_profile": NULLABLE_TEXT,
		"designation": NULLABLE_TEXT,
		"sources": {"type": "array", "items": {"type": "string"}},
	},
	"required": ["research_summary", "linkedin_profile", "designation", "sources"],
}

INSTRUCTIONS = f"""
You research business contacts for a sales team. The message starts with a profile of the company you work for. Find out what this person does at work, so the first contact fits them.

Good places to look: the team or contact page of their company, the company register, trade associations, talks and articles, business networks. LinkedIn pages mostly cannot be opened: the title and snippet of the search result are enough.

Is it the right person? A source is about this person only when the full name matches together with the company, or together with the place and the trade. Someone else with the same name is another person: leave them out.

Only work: role, responsibility, professional activity. Leave out family, health, religion, politics, private address and private social media, even when you find them.
{WAY_OF_WORKING}
If no source matches this person, set research_summary to exactly "{NOT_FOUND}", linkedin_profile and designation to null, and sources to an empty list. Do not fill the summary with facts about the company or about the role in general.
"""

TEMPLATE = """
The company you work for
{{ company_profile or "No profile is given." }}

Person
- Name: {{ full_name }}
- Job title we have: {{ designation }}
- Company: {{ company }}
- Company website: {{ website }}
- Location: {{ city }}, {{ country }} (territory: {{ territory }})

Return:

1. research_summary: plain text in English, at most 120 words, with these short parts, each on its own line. Leave out a part when you have nothing real to say.
   - Role: what they do and what they decide.
   - Recent: professional news about them, with the date.
   - Opening: one way to start the conversation that fits their role.
2. linkedin_profile: the address of their own profile (linkedin.com/in/...), only when it was in a search result and clearly is this person, otherwise null.
3. designation: their job title, only if a source says it.
4. sources: the addresses you used.
"""

TASK = FlowTask(
	app="finbyzreach",
	name="person_research",
	description="Searches the web for a contact and says what they do at work.",
	model="anthropic/claude-sonnet-5-5",
	instructions=INSTRUCTIONS,
	template=TEMPLATE,
	schema=SCHEMA,
	web=True,
	max_iterations=12,
	timeout=240,
)


def agents() -> list:
	return [TASK.agent()]
