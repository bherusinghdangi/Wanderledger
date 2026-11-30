from typing import Any, Dict, List
from google.genai import types
from ..tools.weather import get_weather
from ..tools.places import search_places
from ..tools.currency import get_exchange_rates
from ..tools.prices import search_prices

SUBMIT_ITINERARY_SCHEMA: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "submit_itinerary",
        "description": "Submit the finalized travel itinerary with all planned days, verified costs, scheduled activities, and unpriced items.",
        "parameters": {
            "type": "object",
            "properties": {
                "destination": {
                    "type": "string",
                    "description": "Target destination city",
                },
                "currency": {
                    "type": "string",
                    "description": "3-letter base currency code requested by user (e.g. USD, EUR)",
                },
                "days": {
                    "type": "array",
                    "description": "List of planned days for the trip",
                    "items": {
                        "type": "object",
                        "properties": {
                            "day": {
                                "type": "integer",
                                "description": "Day index starting at 1",
                            },
                            "date": {
                                "type": "string",
                                "description": "Calendar date for this day (YYYY-MM-DD)",
                            },
                            "activities": {
                                "type": "array",
                                "description": "Activities planned for this day",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "slot": {
                                            "type": "string",
                                            "enum": ["morning", "afternoon", "evening"],
                                            "description": "Time of day slot",
                                        },
                                        "name": {
                                            "type": "string",
                                            "description": "Activity name matching place found",
                                        },
                                        "xid": {
                                            "type": "string",
                                            "description": "OpenTripMap xid returned by search_places",
                                        },
                                        "lat": {
                                            "type": "number",
                                            "description": "Latitude coordinate from search_places",
                                        },
                                        "lon": {
                                            "type": "number",
                                            "description": "Longitude coordinate from search_places",
                                        },
                                    },
                                    "required": ["slot", "name"],
                                },
                            },
                            "items": {
                                "type": "array",
                                "description": "Itemized costs for this day",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "name": {
                                            "type": "string",
                                            "description": "Item or service name",
                                        },
                                        "category": {
                                            "type": "string",
                                            "enum": [
                                                "flight",
                                                "lodging",
                                                "food",
                                                "activity",
                                                "transport",
                                                "other",
                                            ],
                                            "description": "Expenditure category",
                                        },
                                        "unit_price": {
                                            "type": "number",
                                            "description": "Unit price as a number (>= 0)",
                                        },
                                        "quantity": {
                                            "type": "number",
                                            "description": "Quantity or count as a number (> 0)",
                                        },
                                        "unit_label": {
                                            "type": "string",
                                            "description": "Unit label e.g. 'per night', 'tickets'",
                                        },
                                        "per_traveler": {
                                            "type": "boolean",
                                            "description": "Whether unit price is per traveler",
                                        },
                                        "currency": {
                                            "type": "string",
                                            "description": "3-letter currency code for this price",
                                        },
                                        "source": {
                                            "type": "string",
                                            "enum": ["web", "llm_estimate"],
                                            "description": "Price source: 'web' or 'llm_estimate'",
                                        },
                                        "price_basis": {
                                            "type": "string",
                                            "enum": [
                                                "specific_dates",
                                                "lowest_any_date",
                                                "typical",
                                                "unknown",
                                            ],
                                            "description": "Basis of the quote: 'specific_dates' (only if quote mentions a date in trip date range and no indicative words like 'from' or 'typical'), 'lowest_any_date', 'typical', or 'unknown'",
                                        },
                                        "trip_type": {
                                            "type": "string",
                                            "enum": ["round_trip", "one_way", "unknown"],
                                            "description": "Flight trip type ('round_trip', 'one_way', 'unknown'), flights only",
                                        },
                                        "evidence": {
                                            "type": "object",
                                            "description": "Citation evidence (required if source='web')",
                                            "properties": {
                                                "url": {
                                                    "type": "string",
                                                    "description": "Exact URL from search_prices result",
                                                },
                                                "quote": {
                                                    "type": "string",
                                                    "description": "Exact text quote containing price digits from search_prices content",
                                                },
                                            },
                                            "required": ["url", "quote"],
                                        },
                                    },
                                    "required": [
                                        "name",
                                        "category",
                                        "unit_price",
                                        "quantity",
                                        "unit_label",
                                        "per_traveler",
                                        "currency",
                                        "source",
                                    ],
                                },
                            },
                        },
                        "required": ["day", "activities", "items"],
                    },
                },
                "unpriced": {
                    "type": "array",
                    "description": "List of activities or items that could not be reliably priced",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {
                                "type": "string",
                                "description": "Unpriced item or activity name",
                            },
                            "category": {
                                "type": "string",
                                "enum": [
                                    "flight",
                                    "lodging",
                                    "food",
                                    "activity",
                                    "transport",
                                    "other",
                                ],
                                "description": "Category",
                            },
                            "reason": {
                                "type": "string",
                                "description": "Explanation why price is not available",
                            },
                        },
                        "required": ["name", "category", "reason"],
                    },
                },
            },
            "required": ["destination", "currency", "days", "unpriced"],
        },
    },
}

RESEARCH_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get daily weather forecast for a destination city within travel dates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "Name of the destination city (e.g. 'Paris', 'Tokyo')",
                    },
                    "start_date": {
                        "type": "string",
                        "description": "Start date in YYYY-MM-DD format",
                    },
                    "end_date": {
                        "type": "string",
                        "description": "End date in YYYY-MM-DD format",
                    },
                },
                "required": ["city", "start_date", "end_date"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_places",
            "description": "Search points of interest, tourist attractions, and activities in a city using OpenTripMap.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "Name of the destination city",
                    },
                    "interests": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of traveler interests (e.g. ['museums', 'architecture', 'historic'])",
                    },
                },
                "required": ["city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_exchange_rates",
            "description": "Get currency exchange rates from a base currency to target symbols using Frankfurter.",
            "parameters": {
                "type": "object",
                "properties": {
                    "base": {
                        "type": "string",
                        "description": "ISO 3-letter base currency code (e.g. 'USD')",
                    },
                    "symbols": {
                        "type": "string",
                        "description": "Comma-separated target currency codes (e.g. 'EUR,GBP,JPY')",
                    },
                },
                "required": ["base"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_prices",
            "description": "Search the live web for hotel rates, tickets, transit costs, or flight prices using Tavily.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Targeted pricing search query (e.g. 'average hotel price Paris April 2026')",
                    },
                },
                "required": ["query"],
            },
        },
    },
]

TOOL_SCHEMAS: List[Dict[str, Any]] = RESEARCH_TOOL_SCHEMAS + [SUBMIT_ITINERARY_SCHEMA]


def dispatch(name: str, args: Dict[str, Any]) -> Any:
    """Dispatches a tool call by name and arguments.
    Catches every exception and returns {"error": ...}.
    """
    if not isinstance(args, dict):
        return {"error": f"Tool arguments must be a dictionary, got {type(args).__name__}"}

    try:
        if name == "get_weather":
            return get_weather(**args)
        elif name == "search_places":
            return search_places(**args)
        elif name == "get_exchange_rates":
            return get_exchange_rates(**args)
        elif name == "search_prices":
            return search_prices(**args)
        elif name == "submit_itinerary":
            return {"error": "submit_itinerary must be handled within an orchestrator RunContext"}
        else:
            return {"error": f"Unknown tool: '{name}'"}
    except Exception as exc:
        return {"error": str(exc)}


def get_gemini_tools() -> List[types.Tool]:
    """Converts TOOL_SCHEMAS into a list of google.genai types.Tool for Gemini function calling."""
    declarations = []
    for s in TOOL_SCHEMAS:
        fn = s["function"]
        declarations.append(
            types.FunctionDeclaration(
                name=fn["name"],
                description=fn.get("description", ""),
                parameters=fn.get("parameters"),
            )
        )
    return [types.Tool(function_declarations=declarations)]
