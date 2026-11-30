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
                                "description": "Activities planned for this day (at most 3 per day)",
                                "maxItems": 3,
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
                                            "maxLength": 100,
                                            "description": "Activity name matching place found (under 50 chars)",
                                        },
                                        "xid": {
                                            "type": ["string", "null"],
                                            "description": "OpenTripMap xid returned by search_places",
                                        },
                                        "lat": {
                                            "type": ["number", "null"],
                                            "description": "Latitude coordinate from search_places",
                                        },
                                        "lon": {
                                            "type": ["number", "null"],
                                            "description": "Longitude coordinate from search_places",
                                        },
                                    },
                                    "required": ["slot", "name"],
                                },
                            },
                            "items": {
                                "type": "array",
                                "description": "Itemized costs for this day (at most 4 per day)",
                                "maxItems": 4,
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "name": {
                                            "type": "string",
                                            "maxLength": 100,
                                            "description": "Item or service name (under 50 chars)",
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
                                        "source_id": {
                                            "type": ["string", "null"],
                                            "description": "ID of cited price result from fact pack (e.g. 'r1', 'r2')",
                                        },
                                        "price_basis": {
                                            "type": ["string", "null"],
                                            "enum": [
                                                "specific_dates",
                                                "lowest_any_date",
                                                "typical",
                                                "unknown",
                                                None,
                                            ],
                                            "description": "Basis of the quote: 'specific_dates' (only if quote mentions a date in trip date range and no indicative words like 'from' or 'typical'), 'lowest_any_date', 'typical', or 'unknown'",
                                        },
                                        "trip_type": {
                                            "type": ["string", "null"],
                                            "enum": ["round_trip", "one_way", "unknown", None],
                                            "description": "Flight trip type ('round_trip', 'one_way', 'unknown'), flights only",
                                        },
                                        "evidence": {
                                            "type": ["object", "null"],
                                            "description": "Citation evidence (required if source='web')",
                                            "properties": {
                                                "source_id": {
                                                    "type": ["string", "null"],
                                                    "description": "ID of cited price result from fact pack (e.g. 'r1', 'r2')",
                                                },
                                                "url": {
                                                    "type": ["string", "null"],
                                                    "description": "Exact URL from search_prices result",
                                                },
                                                "quote": {
                                                    "type": ["string", "null"],
                                                    "maxLength": 150,
                                                    "description": "Exact text quote containing price digits (under 120 chars)",
                                                },
                                            },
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


def _clean_schema_for_gemini(schema: Any) -> Any:
    """Recursively converts OpenAPI/JSON-schema types into valid google.genai Schema types (e.g. ['number', 'null'] -> type='NUMBER', nullable=True)."""
    if isinstance(schema, dict):
        new_s: Dict[str, Any] = {}
        for k, v in schema.items():
            if k == "type" and isinstance(v, list):
                types_list = [t.lower() for t in v]
                nullable = "null" in types_list
                main_types = [t for t in types_list if t != "null"]
                main_t = main_types[0] if main_types else "string"
                new_s["type"] = main_t.upper()
                if nullable:
                    new_s["nullable"] = True
            elif k == "type" and isinstance(v, str):
                new_s["type"] = v.upper()
            elif k == "enum" and isinstance(v, list):
                new_s["enum"] = [str(x) for x in v if x is not None]
            else:
                new_s[k] = _clean_schema_for_gemini(v)
        return new_s
    elif isinstance(schema, list):
        return [_clean_schema_for_gemini(item) for item in schema]
    return schema


def get_gemini_tools() -> List[types.Tool]:
    """Converts TOOL_SCHEMAS into a list of google.genai types.Tool for Gemini function calling."""
    declarations = []
    for s in TOOL_SCHEMAS:
        fn = s["function"]
        declarations.append(
            types.FunctionDeclaration(
                name=fn["name"],
                description=fn.get("description", ""),
                parameters=_clean_schema_for_gemini(fn.get("parameters")),
            )
        )
    return [types.Tool(function_declarations=declarations)]


def get_groq_submit_tool() -> List[Dict[str, Any]]:
    """Returns the submit_itinerary tool schema formatted for Groq / OpenAI."""
    return [SUBMIT_ITINERARY_SCHEMA]


def get_gemini_submit_tool() -> List[types.Tool]:
    """Returns the submit_itinerary tool schema formatted as a google.genai Tool."""
    fn = SUBMIT_ITINERARY_SCHEMA["function"]
    decl = types.FunctionDeclaration(
        name=fn["name"],
        description=fn.get("description", ""),
        parameters=_clean_schema_for_gemini(fn.get("parameters")),
    )
    return [types.Tool(function_declarations=[decl])]
