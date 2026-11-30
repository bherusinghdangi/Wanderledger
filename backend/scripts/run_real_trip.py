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
from app.llm.client import generate_content
from app.schemas.trip_request import TripRequest


def main():
    print("=" * 60, flush=True)
    print("WANDERLEDGER REAL TRIP RUNNER (OFFICIAL GEMINI SDK)", flush=True)
    print("=" * 60, flush=True)

    api_key = os.getenv("GEMINI_API_KEY", "")
    primary_model = os.getenv("LLM_MODEL", "gemini-3-flash-preview")
    fallback_model = os.getenv("FALLBACK_MODEL", "gemini-2.5-flash-lite")

    print(f"Primary Model:  {primary_model}", flush=True)
    print(f"Fallback Model: {fallback_model}", flush=True)
    print(f"Gemini Key:     {api_key[:8]}...{api_key[-4:] if len(api_key) > 12 else ''}", flush=True)
    print("-" * 60, flush=True)

    # Construct realistic trip request
    today = date.today()
    req = TripRequest(
        origin="Bengaluru",
        destination="Paris",
        start_date=today + timedelta(days=14),
        end_date=today + timedelta(days=16),  # 3 days
        budget=Decimal("2000.00"),
        currency="USD",
        travelers=1,
        interests=["museums", "landmarks", "food"],
        style="budget",
    )

    print(f"Trip Request:   {req.origin} -> {req.destination}", flush=True)
    print(f"Dates:          {req.start_date} to {req.end_date} (3 days)", flush=True)
    print(f"Budget:         {req.budget} {req.currency} for {req.travelers} traveler(s)", flush=True)
    print("-" * 60, flush=True)

    total_prompt_tokens = 0
    total_output_tokens = 0
    llm_call_count = 0

    def tracking_generate(contents, model=None, tools=None, system_instruction=None, max_output_tokens=None, **kwargs):
        nonlocal total_prompt_tokens, total_output_tokens, llm_call_count
        llm_call_count += 1
        resp = generate_content(
            contents=contents,
            model=model,
            tools=tools,
            system_instruction=system_instruction,
            max_output_tokens=max_output_tokens,
            **kwargs,
        )
        if resp.usage_metadata:
            total_prompt_tokens += resp.usage_metadata.prompt_token_count or 0
            total_output_tokens += resp.usage_metadata.candidates_token_count or 0
        return resp

    start_time = time.time()
    final_data = None
    error_data = None

    print("\nStarting autonomous agent execution...", flush=True)
    for event in run_agent(req, llm_chat=tracking_generate):
        ev_type = event.get("type")
        ev_data = event.get("data", {})

        if ev_type == "tool_start":
            tool_name = ev_data.get("name") or ev_data.get("tool")
            args = ev_data.get("args") or ev_data.get("arguments")
            print(f"  [TOOL START] {tool_name} with args: {args}", flush=True)
        elif ev_type == "tool_end":
            tool_name = ev_data.get("name") or ev_data.get("tool")
            res = ev_data.get("result", {})
            if isinstance(res, dict) and "error" in res:
                print(f"  [TOOL ERROR] {tool_name}: {res['error'][:150]}", flush=True)
            else:
                summary = str(res)[:100] + "..." if len(str(res)) > 100 else str(res)
                print(f"  [TOOL END]   {tool_name}: {summary}", flush=True)
        elif ev_type == "replan":
            print(f"  [REPLAN]     Count: {ev_data.get('replan_count')}, Over by: {ev_data.get('over_by')}", flush=True)
        elif ev_type == "final":
            final_data = ev_data
            print("  [FINAL]      Itinerary successfully generated and verified!", flush=True)
        elif ev_type == "error":
            error_data = ev_data
            print(f"  [ERROR]      {ev_data.get('message')}", flush=True)

    total_latency = time.time() - start_time

    print("\n" + "=" * 60, flush=True)
    print("RUN RESULTS REPORT", flush=True)
    print("=" * 60, flush=True)
    print(f"Total Latency:       {total_latency:.2f} seconds", flush=True)
    print(f"LLM Calls:           {llm_call_count}", flush=True)
    print(f"Prompt Tokens:       {total_prompt_tokens}", flush=True)
    print(f"Output Tokens:       {total_output_tokens}", flush=True)
    print(f"Total Tokens:        {total_prompt_tokens + total_output_tokens}", flush=True)

    if final_data:
        model_used = final_data.get("model_used") or final_data.get("model", "unknown")
        itin = final_data.get("itinerary")
        summary = final_data.get("summary")
        verdict = final_data.get("verdict")
        over_budget = final_data.get("over_budget")

        print(f"Model Used:          {model_used}", flush=True)
        print(f"Destination:         {itin.destination if hasattr(itin, 'destination') else itin.get('destination')}", flush=True)
        print(f"Total Days:          {len(itin.days) if hasattr(itin, 'days') else len(itin.get('days', []))}", flush=True)
        print(f"Budget Status:       {'Within Budget' if not over_budget else 'Over Budget'}", flush=True)
        if summary:
            total_val = getattr(summary, 'total', summary.get('total') if isinstance(summary, dict) else None)
            v_val = getattr(summary, 'verified_total', summary.get('verified_total') if isinstance(summary, dict) else None)
            print(f"Total Calculated:    ${total_val}", flush=True)
            print(f"Verified Total:      ${v_val}", flush=True)
        print(f"Result Status:       SUCCESS", flush=True)
    elif error_data:
        print(f"Result Status:       FAILED: {error_data.get('message')}", flush=True)
    else:
        print("Result Status:       UNKNOWN (No final or error event)", flush=True)
    print("=" * 60, flush=True)


if __name__ == "__main__":
    main()
