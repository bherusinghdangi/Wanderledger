import json
import os
from pathlib import Path
from typing import Iterable, List
from urllib.parse import urlparse

_TRUSTED_SOURCES_PATH = Path(__file__).resolve().parent.parent / "config" / "trusted_sources.json"


def normalize_host(url_or_host: str) -> str:
    """Extracts and normalizes a hostname: lowercase, strip port and leading 'www.'."""
    raw = str(url_or_host or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        netloc = urlparse(raw).netloc
    else:
        netloc = raw.split("/")[0]
    if "@" in netloc:
        netloc = netloc.rsplit("@", 1)[-1]
    host = netloc.split(":")[0].strip().lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _normalize_domain_list(domains: Iterable[str]) -> List[str]:
    out: List[str] = []
    for d in domains:
        norm = normalize_host(d)
        if norm and norm not in out:
            out.append(norm)
    return out


def get_trusted_domains(category: str) -> List[str]:
    """Loads trusted registrable domains for 'flights' or 'lodging' from env overrides or trusted_sources.json."""
    cat = str(category or "").strip().lower()
    if cat in ("flight", "flights"):
        env_val = os.getenv("TRUSTED_FLIGHT_DOMAINS", "").strip()
        if env_val:
            return _normalize_domain_list(env_val.split(","))
        key = "flights"
    elif cat in ("lodging", "hotel", "hotels"):
        env_val = os.getenv("TRUSTED_LODGING_DOMAINS", "").strip()
        if env_val:
            return _normalize_domain_list(env_val.split(","))
        key = "lodging"
    else:
        return []

    try:
        with open(_TRUSTED_SOURCES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return _normalize_domain_list(data.get(key, []))
    except Exception:
        return []


def is_host_in_domains(url_or_host: str, domains: Iterable[str]) -> bool:
    """Returns True only if normalized host == domain or host.endswith('.' + domain)."""
    host = normalize_host(url_or_host)
    if not host:
        return False
    for domain in _normalize_domain_list(domains):
        if host == domain or host.endswith("." + domain):
            return True
    return False


def is_host_trusted(url_or_host: str, category: str) -> bool:
    """Checks whether url_or_host is on the trusted allowlist for the given category."""
    domains = get_trusted_domains(category)
    if not domains:
        return False
    return is_host_in_domains(url_or_host, domains)
