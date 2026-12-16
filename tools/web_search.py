"""Tool 2: web search.

Providers (set SEARCH_PROVIDER):
  - duckduckgo (default, no API key; via the `ddgs` package)
  - tavily     (needs TAVILY_API_KEY)
Wikipedia's public API is used as an automatic fallback when the main provider fails.

Anti-hallucination rule: URLs only ever come from real search results. The LLM
later *selects and justifies* results by index; it never writes URLs itself.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, asdict
from urllib.parse import urlparse

import requests

from config import settings

log = logging.getLogger(__name__)
USER_AGENT = "AUA-NLP-TeachingBot/1.0 (educational project)"


class WebSearchError(Exception):
    pass


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str
    source: str  # provider name

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def domain(self) -> str:
        return urlparse(self.url).netloc.replace("www.", "")


def _ddg(query: str, n: int) -> list[SearchResult]:
    from ddgs import DDGS

    with DDGS() as d:
        rows = d.text(query, max_results=n) or []
    return [SearchResult(r.get("title", ""), r.get("href") or r.get("url", ""), r.get("body", ""), "duckduckgo")
            for r in rows]


def _tavily(query: str, n: int) -> list[SearchResult]:
    if not settings.tavily_api_key:
        raise WebSearchError("TAVILY_API_KEY is not set")
    r = requests.post("https://api.tavily.com/search",
                      json={"api_key": settings.tavily_api_key, "query": query, "max_results": n},
                      timeout=20)
    r.raise_for_status()
    return [SearchResult(x.get("title", ""), x.get("url", ""), x.get("content", "")[:400], "tavily")
            for x in r.json().get("results", [])]


def _wikipedia(query: str, n: int) -> list[SearchResult]:
    r = requests.get("https://en.wikipedia.org/w/api.php",
                     params={"action": "query", "list": "search", "srsearch": query, "srlimit": n,
                             "format": "json"},
                     headers={"User-Agent": USER_AGENT}, timeout=15)
    r.raise_for_status()
    out = []
    for x in r.json().get("query", {}).get("search", []):
        title = x["title"]
        snippet = (x.get("snippet", "").replace('<span class="searchmatch">', "").replace("</span>", ""))
        out.append(SearchResult(title, "https://en.wikipedia.org/wiki/" + title.replace(" ", "_"), snippet,
                                "wikipedia"))
    return out


PROVIDERS = {"duckduckgo": _ddg, "tavily": _tavily, "wikipedia": _wikipedia}


def web_search(query: str, n: int | None = None, provider: str | None = None) -> list[SearchResult]:
    """Search with the configured provider; fall back to Wikipedia; raise WebSearchError if all fail."""
    n = n or settings.search_results_per_query
    order = [provider or settings.search_provider]
    if "wikipedia" not in order:
        order.append("wikipedia")
    errors = []
    for name in order:
        fn = PROVIDERS.get(name)
        if fn is None:
            errors.append(f"{name}: unknown provider")
            continue
        try:
            results = [r for r in fn(query, n) if r.url.startswith("http")]
            if results:
                return results
            errors.append(f"{name}: no results")
        except Exception as e:  # network down, rate-limited, API change...
            log.warning("Search provider %s failed: %s", name, e)
            errors.append(f"{name}: {type(e).__name__}: {e}")
    raise WebSearchError("; ".join(errors))


def multi_search(queries: list[str], n: int | None = None) -> tuple[list[SearchResult], list[str]]:
    """Run several queries, de-duplicate by URL. Returns (results, error_messages). Never raises."""
    seen, results, errors = set(), [], []
    for q in queries:
        try:
            for r in web_search(q, n=n):
                key = r.url.rstrip("/").lower()
                if key not in seen:
                    seen.add(key)
                    results.append(r)
        except WebSearchError as e:
            errors.append(f"'{q}': {e}")
    return results, errors
