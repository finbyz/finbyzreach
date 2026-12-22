"""Read a company's own home page, so the research prompt works from facts."""

import time
from urllib.parse import urljoin, urlparse

import frappe

MAX_CHARS = 12000
MAX_BYTES = 3 * 1024 * 1024
MAX_REDIRECTS = 5
CONNECT_TIMEOUT = 8  # seconds for one network step
TOTAL_TIMEOUT = 20  # seconds for the whole site: a user may be waiting on the Research button
HEADERS = {
	"User-Agent": "Mozilla/5.0 (compatible; FinByzResearch/1.0)",
	"Accept": "text/html,text/plain;q=0.9,*/*;q=0.5",
}


def website_text(website: str | None, *, transport=None) -> str:
	"""Text of the home page, or "" when there is no site or it cannot be read.
	Research goes on without it, so this never raises."""
	deadline = time.monotonic() + TOTAL_TIMEOUT
	for url in _addresses(website):
		messages = len(frappe.local.message_log or [])
		try:
			return _read(url, deadline, transport)[:MAX_CHARS]
		except Exception as exc:
			# the URL guards use frappe.throw: do not show their message to the user
			frappe.local.message_log = (frappe.local.message_log or [])[:messages]
			frappe.logger("finbyzreach").info(f"Company website {url} not read: {str(exc)[:200]}")
	return ""


def _addresses(website: str | None) -> list[str]:
	website = (website or "").strip()
	if not website or " " in website or "@" in website:
		return []
	if "://" in website:
		return [website] if urlparse(website).scheme.lower() in ("http", "https") else []
	return [f"https://{website}", f"http://{website}"] if "." in website else []


def _read(url: str, deadline: float, transport) -> str:
	# finbyzai's guards refuse internal addresses, also after a redirect
	from finbyzai.hub.mcp_client import http_client, validate_public_url
	from finbyzai.hub.sitemap import page_content

	with http_client(transport=transport, timeout=CONNECT_TIMEOUT) as client:
		for _hop in range(MAX_REDIRECTS + 1):
			validate_public_url(url, allow_http=True)
			with client.stream("GET", url, headers=HEADERS) as response:
				if response.is_redirect:
					url = urljoin(url, response.headers.get("location") or "")
					continue
				response.raise_for_status()
				content_type = response.headers.get("content-type", "text/html").lower()
				if not content_type.startswith(("text/html", "text/plain", "application/xhtml")):
					raise ValueError(f"not a web page: {content_type}")
				body = b""
				for chunk in response.iter_bytes():
					body += chunk
					if len(body) > MAX_BYTES or time.monotonic() > deadline:
						raise ValueError("page too large or too slow")
				return page_content(body.decode(response.encoding or "utf-8", errors="replace"), url)
	raise ValueError("too many redirects")
