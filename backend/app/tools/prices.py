import os
import time
from typing import Any, Dict, List, Optional, Union
import httpx
from ..services.cache import cached_tool
from ..services.trust import get_trusted_domains, is_host_in_domains, is_host_trusted

TAVILY_SEARCH_URL = "https://api.tavily.com/search"
TAVILY_MAX_INCLUDE_DOMAINS = 300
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
def search_prices(
    query: str,
    include_domains: Optional[List[str]] = None,
    trusted_category: Optional[str] = None,
) -> Union[SearchResults, Dict[str, str]]:
    """Searches live web pricing evidence using Tavily.
    For flight and lodging queries, passes include_domains (chunked up to 300 per request)
    and filters every returned result in code via the shared trust helper.
    Returns a list of {title, url, content} and nothing else.
    Does NOT parse prices in code.
    Returns {"error": "..."} if key is missing or request fails.
    """
    api_key = os.getenv("TAVILY_API_KEY", "").strip()
    if not api_key:
        return {"error": "Missing TAVILY_API_KEY"}

    if not query or not str(query).strip():
        return {"error": "Search query is required"}

    domains_list: List[str] = []
    if include_domains:
        domains_list = [str(d).strip() for d in include_domains if str(d).strip()]
    elif trusted_category in ("flight", "flights", "lodging", "hotel", "hotels"):
        domains_list = get_trusted_domains(trusted_category)

    # Chunk into batches of at most TAVILY_MAX_INCLUDE_DOMAINS (300) within search cap
    max_chunks = max(1, int(os.getenv("SEARCH_CAP_BASE", "5")))
    if domains_list:
        chunks = [
            domains_list[i:i + TAVILY_MAX_INCLUDE_DOMAINS]
            for i in range(0, len(domains_list), TAVILY_MAX_INCLUDE_DOMAINS)
        ][:max_chunks]
    else:
        chunks = [[]]

    cleaned_results = SearchResults()
    seen_urls = set()

    try:
        for chunk in chunks:
            payload: Dict[str, Any] = {
                "api_key": api_key,
                "query": str(query).strip(),
                "search_depth": "basic",
                "max_results": 5,
            }
            if chunk:
                payload["include_domains"] = chunk

            resp = _request_with_retry("POST", TAVILY_SEARCH_URL, json=payload)
            if resp.status_code == 401:
                return {"error": "Invalid TAVILY_API_KEY"}
            elif resp.status_code != 200:
                return {"error": f"Tavily API error: HTTP {resp.status_code}"}

            data = resp.json()
            raw_results = data.get("results", [])

            if isinstance(raw_results, list):
                for item in raw_results:
                    if not isinstance(item, dict):
                        continue
                    url = str(item.get("url", "")).strip()
                    if not url or url in seen_urls:
                        continue

                    # Code-level trust filtering (never rely on provider alone)
                    if trusted_category in ("flight", "flights", "lodging", "hotel", "hotels"):
                        if not is_host_trusted(url, trusted_category):
                            continue
                    elif domains_list:
                        if not is_host_in_domains(url, domains_list):
                            continue

                    seen_urls.add(url)
                    cleaned_results.append({
                        "title": str(item.get("title", "")),
                        "url": url,
                        "content": str(item.get("content", ""))[:800],
                    })
                    if len(cleaned_results) >= 5:
                        break
            if len(cleaned_results) >= 5:
                break

        return cleaned_results
    except httpx.TimeoutException:
        return {"error": "Price search request timed out after 10s"}
    except Exception as exc:
        return {"error": str(exc)}
