"""Single-command CLI for inspecting, checking, running, and auditing the ADK 2.x editorial team."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from google.adk.runners import InMemoryRunner
from google.genai import types

from writing_team.graph import build_editorial_workflow, describe_workflow, require_api_key
from writing_team.run_logger import compute_weekly_stats, log_run_result
from writing_team.tone_check import analyze_draft, format_markdown_report

DEFAULT_LOG_PATH = Path(__file__).resolve().parent / "runs" / "run-log.jsonl"


async def _run_topic_async(topic: str, log_path: Path) -> int:
    """Execute the ADK 2.x Workflow via InMemoryRunner with interactive HITL prompt handling."""
    require_api_key()
    workflow = build_editorial_workflow()
    runner = InMemoryRunner(node=workflow, app_name="editorial_team")
    session = await runner.session_service.create_session(
        app_name="editorial_team",
        user_id="cli_user",
    )

    pending_message = types.Content(role="user", parts=[types.Part(text=topic)])
    final_state: dict[str, Any] = {}

    async with runner:
        while True:
            interrupt_call = None
            async for event in runner.run_async(
                user_id="cli_user",
                session_id=session.id,
                new_message=pending_message,
            ):
                if event.content and event.content.parts:
                    for part in event.content.parts:
                        if part.text:
                            print(part.text)
                        if part.function_call and part.function_call.name == "adk_request_input":
                            interrupt_call = part.function_call
                if event.actions and event.actions.state_delta:
                    final_state.update(event.actions.state_delta)

            if interrupt_call is None:
                break

            prompt_msg = (interrupt_call.args or {}).get("message", "Input required:")
            print(f"\n[HITL] {prompt_msg}")
            user_reply = input("> ").strip() or "approve"
            pending_message = types.Content(
                role="user",
                parts=[
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=interrupt_call.id,
                            name=interrupt_call.name,
                            response={"result": user_reply},
                        )
                    )
                ],
            )

    record = log_run_result(
        log_path=log_path,
        topic=topic,
        rounds=int(final_state.get("review_round", 1)),
        a_score=float(final_state.get("a_score", 0.0)),
        b_score=float(final_state.get("b_score", 0.0)),
        approved=bool(final_state.get("a_score", 0.0) >= 8.0 and final_state.get("b_score", 0.0) >= 8.0),
        notes="adk 2.x cli run",
    )
    print("\nLogged run:", json.dumps(record, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="5-agent anti-AI-tone editorial team powered by Google ADK 2.x."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--inspect-graph",
        action="store_true",
        help="Build and print the ADK 2.x Workflow graph without requiring GEMINI_API_KEY.",
    )
    mode.add_argument(
        "--check-draft",
        metavar="PATH",
        help="Run deterministic AI-tone and disclaimer-bloat checks on a Markdown file.",
    )
    mode.add_argument(
        "--weekly-stats",
        action="store_true",
        help="Print aggregate North-Star approval and score metrics from runs/run-log.jsonl.",
    )
    mode.add_argument(
        "--topic",
        help="Run the full 5-agent workflow live on a topic (requires GEMINI_API_KEY env var).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Format --check-draft or --weekly-stats output as JSON.",
    )
    parser.add_argument(
        "--log-path",
        type=Path,
        default=DEFAULT_LOG_PATH,
        help="Path to the JSONL run log.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    args = build_parser().parse_args(argv)

    if args.inspect_graph:
        summary = describe_workflow(build_editorial_workflow())
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if args.check_draft:
        target = Path(args.check_draft)
        if not target.is_file():
            print(f"Error: file not found: {target}", file=sys.stderr)
            return 2
        report = analyze_draft(target.read_text(encoding="utf-8"), path_label=str(target))
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(format_markdown_report(report))
        return 0

    if args.weekly_stats:
        stats = compute_weekly_stats(args.log_path)
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return 0

    return asyncio.run(_run_topic_async(args.topic, args.log_path))


if __name__ == "__main__":
    raise SystemExit(main())
