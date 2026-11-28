import argparse
from datetime import date, timedelta
from decimal import Decimal
import os
from pathlib import Path
import sys
from typing import Any, Dict, List

# Ensure backend root is on sys.path
backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.config import Config
from app.schemas.trip_request import TripRequest
from app.llm.client import chat
from app.agent.orchestrator import run_agent


def get_trip_requests() -> List[TripRequest]:
    """Generates 5 varied trip requests across different regions, budgets, currencies, and styles.
    All dates are strictly in the future.
    """
    today = date.today()
    return [
        TripRequest(
            origin="London",
            destination="Paris",
            start_date=today + timedelta(days=14),
            end_date=today + timedelta(days=17),  # 4 days
            budget=Decimal("1500.00"),
            currency="EUR",
            travelers=2,
            interests=["museums", "architecture", "food"],
            style="mid",
        ),
        TripRequest(
            origin="Seoul",
            destination="Tokyo",
            start_date=today + timedelta(days=21),
            end_date=today + timedelta(days=25),  # 5 days
            budget=Decimal("250000.00"),
            currency="JPY",
            travelers=2,
            interests=["technology", "gardens", "temples"],
            style="budget",
        ),
        TripRequest(
            origin="Chicago",
            destination="New York",
            start_date=today + timedelta(days=30),
            end_date=today + timedelta(days=33),  # 4 days
            budget=Decimal("4000.00"),
            currency="USD",
            travelers=1,
            interests=["theatre", "art", "fine dining"],
            style="luxury",
        ),
        TripRequest(
            origin="Mumbai",
            destination="Dubai",
            start_date=today + timedelta(days=45),
            end_date=today + timedelta(days=48),  # 4 days
            budget=Decimal("6000.00"),
            currency="AED",
            travelers=3,
            interests=["shopping", "architecture", "desert safari"],
            style="mid",
        ),
        TripRequest(
            origin="Sao Paulo",
            destination="Buenos Aires",
            start_date=today + timedelta(days=60),
            end_date=today + timedelta(days=63),  # 4 days
            budget=Decimal("1200.00"),
            currency="USD",
            travelers=2,
            interests=["tango", "historic sites", "parks"],
            style="budget",
        ),
    ]


def check_api_keys(providers: List[str]) -> None:
    """Verifies that all required API keys are present.
    If any key is missing, prints which one and exits immediately.
    """
    missing = []

    # Common research tool keys
    tavily_key = os.getenv("TAVILY_API_KEY") or getattr(Config, "TAVILY_API_KEY", "")
    if not tavily_key or not str(tavily_key).strip():
        missing.append("TAVILY_API_KEY")

    opentripmap_key = os.getenv("OPENTRIPMAP_API_KEY") or getattr(Config, "OPENTRIPMAP_API_KEY", "")
    if not opentripmap_key or not str(opentripmap_key).strip():
        missing.append("OPENTRIPMAP_API_KEY")

    # Provider-specific keys
    if "gemini" in providers:
        gemini_key = os.getenv("GEMINI_API_KEY") or getattr(Config, "GEMINI_API_KEY", "")
        if not gemini_key or not str(gemini_key).strip():
            missing.append("GEMINI_API_KEY")

    if "nvidia" in providers:
        nvidia_key = os.getenv("NVIDIA_API_KEY") or getattr(Config, "NVIDIA_API_KEY", "")
        if not nvidia_key or not str(nvidia_key).strip():
            missing.append("NVIDIA_API_KEY")

    if missing:
        print("\n" + "=" * 60)
        print("MISSING REQUIRED API KEYS:")
        for k in missing:
            print(f"  - {k}")
        print("=" * 60)
        print("Please configure them in your environment or backend/.env file before running.")
        sys.exit(1)


def run_smoke_for_provider(provider_name: str, requests: List[TripRequest]) -> Dict[str, Any]:
    """Runs run_agent for the given trip requests forcing the specified provider.
    Collects steps, outcomes, tokens, item counts, and grouped failure reasons.
    """
    token_usage = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }

    def forced_chat(messages, tools=None):
        resp = chat(messages, tools=tools, provider=provider_name)
        if hasattr(resp, "usage") and resp.usage:
            p_tok = getattr(resp.usage, "prompt_tokens", 0) or 0
            c_tok = getattr(resp.usage, "completion_tokens", 0) or 0
            t_tok = getattr(resp.usage, "total_tokens", 0) or (p_tok + c_tok)
            token_usage["prompt_tokens"] += p_tok
            token_usage["completion_tokens"] += c_tok
            token_usage["total_tokens"] += t_tok
        return resp

    runs_data = []
    failure_groups = {
        "schema_errors": 0,
        "evidence_failures": 0,
        "unknown_xid": 0,
        "max_steps": 0,
        "api_errors": 0,
    }

    print(f"\n>>> Running smoke tests on provider: [{provider_name.upper()}] ...")

    for i, req in enumerate(requests, 1):
        print(f"\n  [Run {i}/{len(requests)}] Planning {req.origin} -> {req.destination} ({req.budget} {req.currency}, {req.style})...")
        steps = 0
        final_event = None
        error_event = None

        try:
            for event in run_agent(req, llm_chat=forced_chat):
                event_type = event.get("type")
                event_data = event.get("data", {})

                if event_type == "tool_start":
                    steps += 1
                    t_name = event_data.get("tool") or event_data.get("name")
                    print(f"    - Step {steps}: tool call -> {t_name}")

                elif event_type == "tool_end":
                    t_name = event_data.get("tool") or event_data.get("name")
                    res = event_data.get("result", {})
                    if isinstance(res, dict) and "error" in res:
                        err_msg = str(res["error"]).lower()
                        print(f"      [Tool Error in {t_name}]: {res['error'][:120]}...")
                        if "validation failed" in err_msg or "schema" in err_msg:
                            failure_groups["schema_errors"] += 1
                        elif "quote was not found" in err_msg or "unit price" in err_msg or "url" in err_msg or "evidence" in err_msg:
                            failure_groups["evidence_failures"] += 1
                        elif "unknown xid" in err_msg:
                            failure_groups["unknown_xid"] += 1
                        elif "api error" in err_msg or "unsupported currency" in err_msg or "http" in err_msg:
                            failure_groups["api_errors"] += 1

                elif event_type == "replan":
                    replan_num = event_data.get("replan_count")
                    over_by = event_data.get("over_by")
                    print(f"    * Replan #{replan_num}: over budget by {over_by}")

                elif event_type == "final":
                    final_event = event
                    over_b = event_data.get("over_budget", False)
                    tot = event_data.get("summary", {}).get("total", "N/A")
                    print(f"    ✓ Valid final itinerary reached! Total: {tot} (over_budget={over_b})")

                elif event_type == "error":
                    error_event = event
                    msg = str(event_data.get("message", ""))
                    print(f"    ✗ Error: {msg}")
                    if "maximum steps" in msg.lower():
                        failure_groups["max_steps"] += 1
                    else:
                        failure_groups["api_errors"] += 1

        except Exception as exc:
            print(f"    ✗ Unhandled exception during run {i}: {exc}")
            failure_groups["api_errors"] += 1

        runs_data.append({
            "request": req,
            "steps": steps,
            "final_event": final_event,
            "error_event": error_event,
        })

    # Compute metrics for this provider
    total_runs = len(runs_data)
    valid_runs = [r for r in runs_data if r["final_event"] is not None]
    valid_count = len(valid_runs)

    avg_steps = sum(r["steps"] for r in runs_data) / total_runs if total_runs > 0 else 0.0

    if valid_count > 0:
        verified_counts = [r["final_event"]["data"]["summary"].get("priced_count", 0) for r in valid_runs]
        unpriced_counts = [r["final_event"]["data"]["summary"].get("unpriced_count", 0) for r in valid_runs]
        coverages = [float(r["final_event"]["data"]["summary"].get("coverage_pct", 0.0)) for r in valid_runs]
        avg_verified = sum(verified_counts) / valid_count
        avg_unpriced = sum(unpriced_counts) / valid_count
        avg_coverage = sum(coverages) / valid_count
    else:
        avg_verified = 0.0
        avg_unpriced = 0.0
        avg_coverage = 0.0

    return {
        "provider": provider_name,
        "total_runs": total_runs,
        "valid_count": valid_count,
        "valid_pct": (valid_count / total_runs * 100) if total_runs > 0 else 0.0,
        "avg_steps": avg_steps,
        "avg_verified": avg_verified,
        "avg_unpriced": avg_unpriced,
        "avg_coverage": avg_coverage,
        "failure_groups": failure_groups,
        "tokens": token_usage,
    }


def print_provider_report(metrics: Dict[str, Any]) -> None:
    """Formats and prints summary metrics for a provider."""
    p_name = metrics["provider"].upper()
    fg = metrics["failure_groups"]
    tok = metrics["tokens"]

    print("\n" + "=" * 70)
    print(f"  PROVIDER SMOKE TEST REPORT: {p_name}")
    print("=" * 70)
    print(f"  Total Runs:                     {metrics['total_runs']}")
    print(f"  Valid Final Itineraries:        {metrics['valid_count']} / {metrics['total_runs']} ({metrics['valid_pct']:.1f}%)")
    print(f"  Average Steps per Run:          {metrics['avg_steps']:.1f}")
    print(f"  Average Verified vs Unpriced:   {metrics['avg_verified']:.1f} verified vs {metrics['avg_unpriced']:.1f} unpriced")
    print(f"  Average Coverage Percentage:    {metrics['avg_coverage']:.1f}%")
    print("-" * 70)
    print("  Grouped Failure Reasons:")
    print(f"    - Schema Errors:              {fg['schema_errors']}")
    print(f"    - Evidence Failures:          {fg['evidence_failures']}")
    print(f"    - Unknown XID:                {fg['unknown_xid']}")
    print(f"    - Max Steps Exceeded:         {fg['max_steps']}")
    print(f"    - API / Provider Errors:      {fg['api_errors']}")
    print("-" * 70)
    print("  Token Usage:")
    print(f"    - Prompt Tokens:              {tok['prompt_tokens']}")
    print(f"    - Completion Tokens:          {tok['completion_tokens']}")
    print(f"    - Total Tokens:               {tok['total_tokens']}")
    print("=" * 70 + "\n")


def main():
    parser = argparse.ArgumentParser(description="Stage 6 Real-Provider Smoke Test")
    parser.add_argument(
        "--provider",
        choices=["gemini", "nvidia", "all"],
        default="all",
        help="LLM provider to test ('gemini', 'nvidia', or 'all' for each configured provider)",
    )
    args = parser.parse_args()

    providers_to_test = ["gemini", "nvidia"] if args.provider == "all" else [args.provider]

    # Verify keys
    check_api_keys(providers_to_test)

    # 5 varied trip requests
    trip_requests = get_trip_requests()

    reports = []
    for prov in providers_to_test:
        report = run_smoke_for_provider(prov, trip_requests)
        reports.append(report)

    # Print final summary reports
    print("\n" + "#" * 70)
    print("#                    FINAL SMOKE TEST SUMMARY")
    print("#" * 70)
    for report in reports:
        print_provider_report(report)


if __name__ == "__main__":
    main()
