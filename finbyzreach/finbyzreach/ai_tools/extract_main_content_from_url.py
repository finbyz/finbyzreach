# LangChain tool: extract_main_content_from_url
# Module: Finbyzreach

from langchain_core.tools import tool


@tool("extract_main_content_from_url", return_direct=False)
def extract_main_content_from_url_tool(url: str) -> str:
	"""
	Extracts the readable text from the given website URL.

	Args:
		url (str): The URL of the website.

	Returns:
		str: The text of the page, or an error message if the page could not be fetched.
	"""
	from frappe.utils import validate_url

	from finbyzreach.utils.website_text import website_text

	if not url or not validate_url(url, valid_schemes=["http", "https"]):
		return "Error: a valid http or https URL is required."

	# website_text refuses internal addresses (also after a redirect) and limits size and time.
	return website_text(url) or "Error: the page could not be read."
