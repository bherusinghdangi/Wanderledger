from decimal import Decimal, InvalidOperation
import time
from typing import Any, Dict, List, Union
import httpx
from ..schemas.itinerary import Itinerary
from ..services.cache import cached_tool

FRANKFURTER_URL = "https://api.frankfurter.dev/v1/latest"
TIMEOUT_SECONDS = 10.0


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
def get_exchange_rates(base: str, symbols: Union[str, List[str]] = "") -> Dict[str, Any]:
    """Fetches exchange rates from Frankfurter.
    base: base currency code (e.g. 'USD')
    symbols: target currency codes (e.g. 'EUR,GBP' or ['EUR', 'GBP'])
    """
    if not base or not str(base).strip():
        return {"error": "Base currency is required"}

    base_curr = str(base).strip().upper()
    sym_str = ""
    if isinstance(symbols, list):
        sym_str = ",".join(str(s).strip().upper() for s in symbols if str(s).strip())
    elif isinstance(symbols, str):
        sym_str = symbols.strip().upper()

    params = {"base": base_curr}
    if sym_str:
        params["symbols"] = sym_str

    try:
        resp = _request_with_retry("GET", FRANKFURTER_URL, params=params)
        if resp.status_code == 404:
            return {"error": f"Unsupported currency: {base_curr} or {sym_str}"}
        elif resp.status_code != 200:
            return {"error": f"Exchange rate API error: HTTP {resp.status_code}"}

        data = resp.json()
        rates = data.get("rates", {})
        return {
            "base": base_curr,
            "date": data.get("date", ""),
            "rates": rates,
        }
    except httpx.TimeoutException:
        return {"error": "Currency exchange request timed out after 10s"}
    except Exception as exc:
        return {"error": str(exc)}


def get_rates(itinerary: Itinerary) -> Dict[str, Any]:
    """Returns Decimal exchange rates for every non-base currency in the itinerary.
    rates[X] represents units of base currency per 1 X, compatible with budget engine.
    Unsupported currency returns {"error": "..."}.
    """
    base_currency = itinerary.currency.strip().upper()
    non_base_currencies = set()

    for day in itinerary.days:
        for item in day.items:
            curr = item.currency.strip().upper()
            if curr != base_currency:
                non_base_currencies.add(curr)

    if not non_base_currencies:
        return {}

    rates_result: Dict[str, Decimal] = {}
    for foreign_curr in sorted(non_base_currencies):
        # Query: 1 foreign_curr = ? base_currency
        res = get_exchange_rates(base=foreign_curr, symbols=base_currency)
        if isinstance(res, dict) and "error" in res:
            return {"error": f"Unsupported currency: {foreign_curr}"}

        rates_data = res.get("rates", {})
        if base_currency not in rates_data:
            return {"error": f"Unsupported currency conversion: {foreign_curr} to {base_currency}"}

        try:
            rates_result[foreign_curr] = Decimal(str(rates_data[base_currency]))
        except (InvalidOperation, ValueError, TypeError) as exc:
            return {"error": f"Invalid rate returned for {foreign_curr}: {exc}"}

    return rates_result
