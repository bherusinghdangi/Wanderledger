import os
import sys
import time
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

# Add backend directory to sys.path
repo_root = Path(__file__).resolve().parent.parent
backend_dir = repo_root / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from dotenv import load_dotenv

# Load environment variables
load_dotenv(backend_dir / ".env", override=True)
load_dotenv(repo_root / ".env", override=True)

from app.agent.orchestrator import run_agent
from app.llm.client import governor
from app.schemas.trip_request import TripRequest


TRIP_CONFIGS = [
    {
        "name": "3-Day Trip (Bengaluru -> Paris)",
        "days": 3,
        "origin": "Bengaluru",
        "destination": "Paris",
        "budget": Decimal("2200.00"),
        "currency": "USD",
        "travelers": 1,
        "interests": ["museums", "architecture", "food"],
        "style": "budget",
        "trip_type": "round_trip",
    },
    {
        "name": "5-Day Trip (Mumbai -> London)",
        "days": 5,
        "origin": "Mumbai",
        "destination": "London",
        "budget": Decimal("2800.00"),
        "currency": "USD",
        "travelers": 1,
        "interests": ["culture", "history", "parks"],
        "style": "mid",
        "trip_type": "round_trip",
    },
    {
        "name": "7-Day Trip (Delhi -> Tokyo)",
        "days": 7,
        "origin": "Delhi",
        "destination": "Tokyo",
        "budget": Decimal("3500.00"),
        "currency": "USD",
        "travelers": 2,
        "interests": ["temples", "technology", "food"],
        "style": "mid",
        "trip_type": "round_trip",
    },
    {
        "name": "9-Day Trip (Bengaluru -> Rome)",
        "days": 9,
        "origin": "Bengaluru",
        "destination": "Rome",
        "budget": Decimal("3200.00"),
        "currency": "USD",
        "travelers": 1,
        "interests": ["ancient ruins", "art", "culinary"],
        "style": "budget",
        "trip_type": "round_trip",
    },
    {
        "name": "10-Day Trip (Mumbai -> New York)",
        "days": 10,
        "origin": "Mumbai",
        "destination": "New York",
        "budget": Decimal("4500.00"),
        "currency": "USD",
        "travelers": 2,
        "interests": ["broadway", "museums", "shopping"],
        "style": "mid",
        "trip_type": "round_trip",
    },
]


def run_single_trip(trip_info: dict, index: int) -> dict:
    today = date.today()
    start_date = today + timedelta(days=14)
    end_date = start_date + timedelta(days=trip_info["days"] - 1)

    req = TripRequest(
        origin=trip_info["origin"],
        destination=trip_info["destination"],
        start_date=start_date,
        end_date=end_date,
        budget=trip_info["budget"],
        currency=trip_info["currency"],
        travelers=trip_info["travelers"],
        interests=trip_info["interests"],
        style=trip_info["style"],
        trip_type=trip_info["trip_type"],
    )

    print("\n" + "=" * 65, flush=True)
    print(f"[{index}/5] RUNNING: {trip_info['name']}", flush=True)
    print(f"Destination: {req.origin} -> {req.destination} ({trip_info['days']} days)")
    print(f"Dates:       {req.start_date} to {req.end_date}")
    print(f"Budget:      {req.budget} {req.currency} for {req.travelers} traveler(s)")
    print("-" * 65, flush=True)

    start_time = time.time()
    final_data = None
    error_data = None

    for event in run_agent(req):
        ev_type = event.get("type")
        ev_data = event.get("data", {})

        if ev_type == "tool_start":
            t_name = ev_data.get("tool") or ev_data.get("name")
            stage = ev_data.get("stage", "")
            stage_str = f" [{stage}]" if stage else ""
            print(f"  -> {t_name}{stage_str}", flush=True)
        elif ev_type == "final":
            final_data = ev_data
            print("  ✓ Final itinerary synthesized and verified!", flush=True)
        elif ev_type == "error":
            error_data = ev_data
            print(f"  ✗ Agent error: {ev_data.get('message')}", flush=True)

    duration = time.time() - start_time

    if final_data:
        sb = final_data.get("served_by") or {}
        provider = sb.get("provider", "unknown")
        model = sb.get("model", "unknown")
        calls = sb.get("calls", [])
        failover = sb.get("failover", False)
        tot_tokens = sum(c.get("tokens", 0) for c in calls)
        summary = final_data.get("summary") or {}
        tot_cost = summary.get("total") if isinstance(summary, dict) else getattr(summary, "total", "N/A")
        over_budget = final_data.get("over_budget", False)

        result_summary = {
            "name": trip_info["name"],
            "days": trip_info["days"],
            "model_used": f"{provider}:{model}",
            "calls": len(calls),
            "tokens": tot_tokens,
            "seconds": round(duration, 2),
            "failovers": failover,
            "status": "SUCCESS" if not over_budget else "OVER_BUDGET",
            "total_cost": str(tot_cost),
        }
    elif error_data:
        result_summary = {
            "name": trip_info["name"],
            "days": trip_info["days"],
            "model_used": "failed",
            "calls": 0,
            "tokens": 0,
            "seconds": round(duration, 2),
            "failovers": True,
            "status": f"FAILED: {error_data.get('message', 'error')[:40]}",
            "total_cost": "N/A",
        }
    else:
        result_summary = {
            "name": trip_info["name"],
            "days": trip_info["days"],
            "model_used": "unknown",
            "calls": 0,
            "tokens": 0,
            "seconds": round(duration, 2),
            "failovers": False,
            "status": "NO_RESULT",
            "total_cost": "N/A",
        }

    print(f"Result: {result_summary['status']} | Model: {result_summary['model_used']} | Calls: {result_summary['calls']} | Tokens: {result_summary['tokens']} | Time: {result_summary['seconds']}s", flush=True)
    return result_summary


def main():
    print("=" * 65, flush=True)
    print("WANDERLEDGER 5 REAL TRIPS TEST RUNNER (GROQ FREE TIER + GEMINI)", flush=True)
    print("=" * 65, flush=True)
    print("LLM_CHAIN:", os.getenv("LLM_CHAIN", ""), flush=True)
    groq_k = os.getenv("GROQ_API_KEY", "")
    gemini_k = os.getenv("GEMINI_API_KEY", "")
    print("GROQ_KEY:  ", f"{groq_k[:8]}...{groq_k[-4:]}" if len(groq_k) > 12 else ("Set" if groq_k else "Not Set"), flush=True)
    print("GEMINI_KEY:", f"{gemini_k[:8]}...{gemini_k[-4:]}" if len(gemini_k) > 12 else ("Set" if gemini_k else "Not Set"), flush=True)

    results = []
    for idx, trip_cfg in enumerate(TRIP_CONFIGS, 1):
        if idx > 1:
            print("\nPausing 20s for Groq sliding window TPM token capacity...", flush=True)
            time.sleep(20)
        governor.reset()
        res = run_single_trip(trip_cfg, idx)
        results.append(res)

    print("\n" + "=" * 90, flush=True)
    print("FINAL 5-TRIP COMPREHENSIVE PERFORMANCE REPORT", flush=True)
    print("=" * 90, flush=True)
    print(f"{'Trip':<34} | {'Model':<22} | {'Calls':<5} | {'Tokens':<7} | {'Time (s)':<8} | {'Failover':<8} | {'Status'}", flush=True)
    print("-" * 90, flush=True)
    for r in results:
        print(f"{r['name']:<34} | {r['model_used']:<22} | {r['calls']:<5} | {r['tokens']:<7} | {r['seconds']:<8} | {str(r['failovers']):<8} | {r['status']}", flush=True)
    print("=" * 90, flush=True)


if __name__ == "__main__":
    main()
