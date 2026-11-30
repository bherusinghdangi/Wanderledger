import os
import time
from typing import Any, Dict, List, Union
import httpx
from ..services.cache import cached_tool

TAVILY_SEARCH_URL = "https://api.tavily.com/search"
TIMEOUT_SECONDS = 10.0


class SearchResults(list):
    """List of search results ({title, url, content}) that also supports .get() and ['results']
    so callers expecting either a list or a dict containing 'results' work seamlessly.
    """
    def __getitem__(self, item):
        if isinstance(item, str) and item == "results":
            return self
        return super().__getitem__(item)

    def get(self, key: str, default: Any = None) -> Any:
        if key == "results":
            return self
        return default


def _request_with_retry(method: str, url: str, max_retries: int = 3, **kwargs) -> httpx.Response:
    timeout = kwargs.pop("timeout", TIMEOUT_SECONDS)
    last_exc = None
    for attempt in range(max_retries):
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.request(method, url, **kwargs)
                if resp.status_code >= 500 and attempt < max_retries - 1:
                    time.sleep(0.1 * (2 ** attempt))
                    continue
                return resp
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            last_exc = exc
            if attempt < max_retries - 1:
                time.sleep(0.1 * (2 ** attempt))
            else:
                raise
    if last_exc:
        raise last_exc
    return resp


@cached_tool()
def search_prices(query: str) -> Union[SearchResults, Dict[str, str]]:
    """Searches live web pricing evidence using Tavily.
    Returns a list of {title, url, content} and nothing else.
    Does NOT parse prices in code.
    Returns {"error": "..."} if key is missing or request fails.
    """
    api_key = os.getenv("TAVILY_API_KEY", "").strip()
    if not api_key:
        return {"error": "Missing TAVILY_API_KEY"}

    if not query or not str(query).strip():
        return {"error": "Search query is required"}

    payload = {
        "api_key": api_key,
        "query": str(query).strip(),
        "search_depth": "basic",
        "max_results": 5,
    }

    try:
        resp = _request_with_retry("POST", TAVILY_SEARCH_URL, json=payload)
        if resp.status_code == 401:
            return {"error": "Invalid TAVILY_API_KEY"}
        elif resp.status_code != 200:
            return {"error": f"Tavily API error: HTTP {resp.status_code}"}

        data = resp.json()
        raw_results = data.get("results", [])

        # Returns at most 5 results with 800 characters each, truncated inside the tool
        cleaned_results = SearchResults()
        if isinstance(raw_results, list):
            for item in raw_results[:5]:
                if not isinstance(item, dict):
                    continue
                cleaned_results.append({
                    "title": str(item.get("title", "")),
                    "url": str(item.get("url", "")),
                    "content": str(item.get("content", ""))[:800],
                })

        return cleaned_results
    except httpx.TimeoutException:
        return {"error": "Price search request timed out after 10s"}
    except Exception as exc:
        return {"error": str(exc)}
