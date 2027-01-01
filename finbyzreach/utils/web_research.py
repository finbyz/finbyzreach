"""Research on the web with the Flow Agents, and what to do when they cannot run.

One place for every caller, also in client apps: it adds the company profile and the model from
AI Settings, checks the answer against what the agent really read, and falls back to the caller's
one-step agent when web research is off, not set up, or failed.
"""

import re
from collections.abc import Callable

import frappe
from frappe import _

from finbyzreach.flow_jobs.company_research import TASK as COMPANY
from finbyzreach.flow_jobs.person_research import TASK as PERSON

SETTINGS = "AI Settings"
LINKEDIN_PROFILE = re.compile(r"^https?://([a-z]{2,3}\.)?linkedin\.com/in/", re.IGNORECASE)
MAX_SOURCES = 6
KNOWLEDGE_PASSAGES = 6
MAX_PASSAGE_CHARS = 600


def web_research_problem(settings=None) -> str | None:
	"""Why web research cannot run, in words for the person who sets it up. None when it can."""
	from finbyzai.hub import flow_bridge
	from finbyzai.hub.flow_tasks import run_as_user

	settings = settings or frappe.get_cached_doc(SETTINGS)
	if not frappe.utils.cint(settings.get("research_on_web")):
		return _("Research on the Web is off in AI Settings.")
	messages = len(frappe.local.message_log or [])
	try:
		flow_bridge.flow_version_ok()
		run_as_user()
	except Exception as exc:
		# shown as a status, not as an error message
		frappe.local.message_log = (frappe.local.message_log or [])[:messages]
		return str(exc)
	for task in (COMPANY, PERSON):
		agent = frappe.db.get_value("Flow Agent", task.agent_name, ["enabled", "model"], as_dict=True)
		if not agent:
			return _("Flow Agent {0} is missing. Run a migrate.").format(task.agent_name)
		if not agent.enabled:
			return _("Flow Agent {0} is disabled.").format(task.agent_name)
		model = settings.get("research_model") or agent.model
		if not frappe.db.exists("Flow Model", model):
			return _("Flow Model {0} does not exist.").format(model)
		config = flow_bridge.get_model(model)
		if not config["enabled"]:
			return _("Flow Model {0} is disabled.").format(model)
		if not (config["api_key"] or config["base_url"]):
			return _("Flow Model {0} has no API key. Add it on the Flow Provider {1}.").format(
				model, config["provider"]
			)
	return None


def chosen_knowledge_bases(settings=None) -> list[str]:
	"""The knowledge bases picked in AI Settings."""
	settings = settings or frappe.get_cached_doc(SETTINGS)
	return [row.knowledge_base for row in settings.get("knowledge_bases") or []]


def company_knowledge(info: dict, settings=None) -> str:
	"""What our knowledge bases say that fits this lead. Empty when none is chosen or the search fails:
	the research must not stop because of it."""
	kbs = chosen_knowledge_bases(settings)
	query = " ".join(filter(None, [info.get("company"), (info.get("website_text") or "")[:1200]])).strip()
	if not kbs or not query:
		return ""
	from finbyzai.hub.flow_bridge import knowledge_search

	try:
		hits = knowledge_search(kbs, query, limit=KNOWLEDGE_PASSAGES)
	except Exception:
		frappe.log_error(title="Knowledge base search failed, researched without it")
		return ""
	return "\n".join("- " + " ".join((hit["text"] or "").split())[:MAX_PASSAGE_CHARS] for hit in hits)


def research_company_on_web(info: dict, *, fallback: Callable | None = None, **reference):
	return _research(COMPANY, info, fallback, reference, knowledge=True)


def research_person_on_web(info: dict, *, fallback: Callable | None = None, **reference):
	return _research(PERSON, info, fallback, reference)


def _research(task, info, fallback, reference, knowledge=False):
	"""The checked answer. `fallback` is called without arguments when the web agent cannot answer.
	Waits for the model: call it in a background job."""
	settings = frappe.get_cached_doc(SETTINGS)
	problem = web_research_problem(settings)
	if problem:
		if not fallback:
			frappe.throw(problem, title=_("Research Not Ready"))
		return fallback()
	inputs = {**info, "company_profile": settings.get("company_profile")}
	if knowledge:
		inputs["company_knowledge"] = company_knowledge(info, settings)
	try:
		result = task.run(
			inputs,
			model=settings.get("research_model") or None,
			**reference,
		)
	except Exception:
		if not fallback:
			raise
		frappe.log_error(title=f"Web research failed, used the one-step agent: {reference.get('reference_name')}"[:140])
		return fallback()
	return check_sources(result, info.get("website"))


def check_sources(result, website=None):
	"""Drop every address the agent did not see in this run: a model can invent one that looks real."""
	from finbyzai.hub import flow_bridge

	seen = _addresses(flow_bridge.tool_text(result.flow_session))
	if website:
		seen.add(_plain(website))
	result.sources = list(dict.fromkeys(url for url in result.sources if _plain(url) in seen))[:MAX_SOURCES]
	profile = result.get("linkedin_profile")
	if profile and not (LINKEDIN_PROFILE.match(profile) and _plain(profile) in seen):
		result.linkedin_profile = None
	return result


def with_sources(text: str | None, result) -> str | None:
	"""The text for the record, with the addresses it is based on below it."""
	sources = result.get("sources") if isinstance(result, dict) else None
	if not text or not sources:
		return text
	return f"{text.strip()}\nSources:\n" + "\n".join(f"- {url}" for url in sources)


def _addresses(text: str) -> set[str]:
	return {_plain(url) for url in re.findall(r"https?://[^\s<>\"'\])]+", text)}


def _plain(url: str) -> str:
	"""An address without what may differ for the same page: http or https, www, the last slash."""
	url = re.sub(r"^https?://", "", url.strip(), flags=re.IGNORECASE).split("#")[0]
	return re.sub(r"^www\.", "", url, flags=re.IGNORECASE).rstrip("/.,;").lower()
