"""Tools the agent can call, plus the JSON schemas the model sees for them."""

import asyncio
import ipaddress
import socket
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from .config import settings

# Many company sites block unknown bots, so identify as a regular browser.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BROWSER_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
PAGE_CHAR_LIMIT = 6_000


# ---------------------------------------------------------------- web search

async def search_web(query: str, max_results: int = 5) -> list[dict] | dict:
    """Tavily when a key is set (better for research), DuckDuckGo otherwise (no key needed).
    Returns a list of results, or {"error": ...} so the model can adapt instead of crashing."""
    max_results = max(1, min(int(max_results or 5), 8))
    errors = []
    if settings.tavily_api_key:
        try:
            return await _tavily(query, max_results)
        except Exception as exc:
            errors.append(f"tavily: {exc}")
    for attempt in range(2):  # DuckDuckGo rate-limits bursts; one retry after a pause usually works
        try:
            results = await asyncio.to_thread(_duckduckgo, query, max_results)
            if results:
                return results
            errors.append("duckduckgo: no results")
            break
        except Exception as exc:
            errors.append(f"duckduckgo: {type(exc).__name__}")
            await asyncio.sleep(2 + attempt * 2)
    return {"error": "Search failed (" + "; ".join(errors) + "). Try a simpler query or rely on what you already found."}


async def _tavily(query: str, max_results: int) -> list[dict]:
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.post(
            "https://api.tavily.com/search",
            json={
                "api_key": settings.tavily_api_key,
                "query": query,
                "max_results": max_results,
                "search_depth": "basic",
            },
        )
        resp.raise_for_status()
        return [
            {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")[:500]}
            for r in resp.json().get("results", [])
        ]


def _duckduckgo(query: str, max_results: int) -> list[dict]:
    from ddgs import DDGS

    with DDGS() as ddgs:
        rows = ddgs.text(query, max_results=max_results) or []
    return [{"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")[:500]} for r in rows]


# ---------------------------------------------------------------- page reader

def _is_public_host(host: str) -> bool:
    """Block requests to localhost / private networks (SSRF protection)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


async def read_webpage(url: str) -> dict:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return {"error": "Only http(s) URLs can be read."}
    if not await asyncio.to_thread(_is_public_host, parsed.hostname):
        return {"error": "That address is not publicly reachable."}

    try:
        async with httpx.AsyncClient(
            timeout=15, follow_redirects=True, headers=BROWSER_HEADERS
        ) as client:
            resp = await client.get(url)
    except httpx.HTTPError as exc:
        return {"error": f"Could not load the page ({type(exc).__name__})."}

    if resp.status_code >= 400:
        return {"error": f"The page returned HTTP {resp.status_code}."}
    if "html" not in resp.headers.get("content-type", "") and "text" not in resp.headers.get("content-type", ""):
        return {"error": "The page is not HTML or text."}

    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "svg", "form"]):
        tag.decompose()
    title = soup.title.get_text(strip=True) if soup.title else ""
    text = " ".join(soup.get_text(" ").split())
    return {"url": str(resp.url), "title": title, "text": text[:PAGE_CHAR_LIMIT]}


# ---------------------------------------------------------------- schemas

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Search the web. Use it to research the hiring company: what it does, products, size, recent news, engineering culture.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "A short, specific search query."},
                    "max_results": {"type": "integer", "description": "1 to 8. Default 5."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_webpage",
            "description": "Read the main text of a web page, such as the company's About page or a news article found with search_web.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "Full http(s) URL."}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_cv",
            "description": "Return the candidate's full CV as plain text. Call this before judging the match.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_report",
            "description": "Submit the finished analysis. Call exactly once, at the end.",
            "parameters": {
                "type": "object",
                "properties": {
                    "company": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "summary": {"type": "string", "description": "2-4 sentences on what the company does."},
                            "facts": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "3-6 concrete facts useful for an applicant (products, size, funding, news, tech stack). No guesses.",
                            },
                            "sources": {"type": "array", "items": {"type": "string"}, "description": "URLs actually used."},
                        },
                        "required": ["name", "summary", "facts", "sources"],
                    },
                    "role": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "seniority": {"type": "string"},
                            "location": {"type": "string"},
                        },
                        "required": ["title"],
                    },
                    "matched_skills": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "skill": {"type": "string"},
                                "importance": {"type": "string", "enum": ["required", "preferred"]},
                                "evidence": {"type": "string", "description": "Where the CV shows it."},
                            },
                            "required": ["skill", "importance", "evidence"],
                        },
                    },
                    "missing_skills": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "skill": {"type": "string"},
                                "importance": {"type": "string", "enum": ["required", "preferred"]},
                                "how_to_close": {"type": "string", "description": "One practical step to close the gap."},
                            },
                            "required": ["skill", "importance", "how_to_close"],
                        },
                    },
                    "summary": {"type": "string", "description": "Two sentences: overall fit, honestly."},
                    "talking_points": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "3-5 things the candidate should bring up in an interview.",
                    },
                    "cover_letter": {
                        "type": "string",
                        "description": "Plain-text cover letter, 250-380 words, paragraphs separated by blank lines.",
                    },
                },
                "required": ["company", "role", "matched_skills", "missing_skills", "summary", "talking_points", "cover_letter"],
            },
        },
    },
]

SUBMIT_ONLY = [t for t in TOOL_SCHEMAS if t["function"]["name"] == "submit_report"]
