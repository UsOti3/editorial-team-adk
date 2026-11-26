"""Google ADK 2.x Workflow graph for the 5-agent editorial team."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import google.adk
from google.adk import Agent, Event, Workflow
from google.adk.agents.context import Context
from google.adk.events.request_input import RequestInput
from google.adk.workflow import Edge, FunctionNode, JoinNode, START

from .prompts import (
    CHECKER_INSTRUCTION,
    FALSIFIER_INSTRUCTION,
    SCOUT_INSTRUCTION,
    WRITER_INSTRUCTION,
    build_lead_instruction,
    load_team_memory,
)
from .tone_check import check_draft_tone

MODEL_ID = "gemini-4-neon"
MAX_REVIEW_ROUNDS = 2
BLOCKING_TONE_FLAGS = frozenset({"control_metadata_leak", "disclaimer_overload"})
ALLOWED_REWORK_TARGETS = frozenset({"scout", "falsifier", "writer"})


def require_api_key() -> str:
    """Read GEMINI_API_KEY strictly from the environment without storing secrets."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "GEMINI_API_KEY environment variable is required to run live Gemini agents. "
            "Set it with: $env:GEMINI_API_KEY='<your-key>' (PowerShell) or "
            "export GEMINI_API_KEY='<your-key>' (bash/zsh)."
        )
    return key


def route_after_falsifier(state: dict[str, Any]) -> str:
    """Route back to angle selection if Falsifier raised a red card, else join branches."""
    if state.get("falsifier_red_card"):
        return "angle_gate"
    return "join_research"


def route_after_checker(state: dict[str, Any]) -> str:
    """Enforce dual-axis >= 8.0 quality gate and cap rework loops at MAX_REVIEW_ROUNDS."""
    a_score = float(state.get("a_score", 0.0))
    b_score = float(state.get("b_score", 0.0))
    review_round = int(state.get("review_round", 0))
    tone_flags = set(state.get("tone_flags") or [])

    has_blocking_flag = bool(tone_flags & BLOCKING_TONE_FLAGS)
    if a_score >= 8.0 and b_score >= 8.0 and not has_blocking_flag:
        return "final_gate"

    if review_round >= MAX_REVIEW_ROUNDS:
        return "final_gate"

    target = str(state.get("rework_target", "writer") or "writer").strip().lower()
    if target in ALLOWED_REWORK_TARGETS:
        return target
    return "writer"


def _parse_json_payload(raw_value: Any) -> dict[str, Any]:
    """Best-effort extraction of a JSON object from an agent text or dict output."""
    if isinstance(raw_value, dict):
        return dict(raw_value)
    if not raw_value:
        return {}
    text = str(raw_value).strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    candidate = fenced.group(1) if fenced else text
    try:
        parsed = json.loads(candidate)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def build_editorial_workflow(
    model: str = MODEL_ID,
    memory_path: Path | None = None,
) -> Workflow:
    """Build the ADK 2.x Workflow graph with parallel fan-out, join, loop, and HITL gates."""
    team_memory = load_team_memory(memory_path)

    lead_angle = Agent(
        name="lead_angle",
        model=model,
        mode="single_turn",
        instruction=build_lead_instruction(team_memory),
        output_key="lead_brief",
        description="Runs 10-to-3 conflict funnel and drafts research brief.",
    )

    scout = Agent(
        name="scout",
        model=model,
        mode="single_turn",
        instruction=SCOUT_INSTRUCTION,
        output_key="scout_pack",
        description="Parallel Branch A: primary source and value-chain researcher.",
    )

    falsifier = Agent(
        name="falsifier",
        model=model,
        mode="single_turn",
        instruction=FALSIFIER_INSTRUCTION,
        output_key="falsifier_list",
        description="Parallel Branch B: counter-examples and epistemic boundaries.",
    )

    writer = Agent(
        name="writer",
        model=model,
        mode="single_turn",
        instruction=WRITER_INSTRUCTION,
        output_key="current_draft",
        description="Full-context long-form author enforcing anti-AI-tone principles.",
    )

    checker = Agent(
        name="checker",
        model=model,
        mode="single_turn",
        instruction=CHECKER_INSTRUCTION,
        tools=[check_draft_tone],
        output_key="checker_verdict",
        description="Dual-axis quality reviewer backed by deterministic tone checks.",
    )

    def _angle_gate(ctx: Context, node_input: Any = None) -> RequestInput:
        """Human-in-the-loop gate to pick one of the top 3 angles (or pivot on red card)."""
        brief = ctx.state.get("lead_brief") or node_input or ""
        return RequestInput(
            interrupt_id="angle_gate_selection",
            message=(
                "Select one of Lead's top 3 angles (or enter a new angle if Falsifier "
                f"raised a red card).\n\n{brief}"
            ),
            response_schema={"type": "string"},
        )

    def _falsifier_gate(ctx: Context, node_input: Any = None) -> Event:
        """Inspect Falsifier output for a RED_CARD signal and emit the deterministic route."""
        raw = str(ctx.state.get("falsifier_list") or node_input or "")
        red_card = "RED_CARD:" in raw.upper()
        route = route_after_falsifier({"falsifier_red_card": red_card})
        return Event(
            output=raw,
            state={"falsifier_red_card": red_card},
            route=route,
        )

    def _checker_gate(ctx: Context, node_input: Any = None) -> Event:
        """Combine deterministic tone checks with Checker scores and route rework or HITL."""
        draft_text = str(ctx.state.get("current_draft") or "")
        tone_report = check_draft_tone(draft_text)
        verdict = _parse_json_payload(ctx.state.get("checker_verdict") or node_input)

        next_round = int(ctx.state.get("review_round", 0)) + 1
        combined_flags = sorted(
            set(verdict.get("tone_flags") or []) | set(tone_report.get("flags") or [])
        )
        routing_state = {
            "a_score": float(verdict.get("a_score", 0.0)),
            "b_score": float(verdict.get("b_score", 0.0)),
            "review_round": next_round,
            "tone_flags": combined_flags,
            "rework_target": verdict.get("rework_target", "writer"),
        }
        route = route_after_checker(routing_state)
        return Event(
            output=routing_state,
            state={
                "review_round": next_round,
                "a_score": routing_state["a_score"],
                "b_score": routing_state["b_score"],
                "tone_flags": combined_flags,
                "last_tone_report": tone_report,
            },
            route=route,
        )

    def _final_gate(ctx: Context, node_input: Any = None) -> RequestInput:
        """Human-in-the-loop sign-off gate before final publication export."""
        draft = ctx.state.get("current_draft") or ""
        a_score = ctx.state.get("a_score", 0.0)
        b_score = ctx.state.get("b_score", 0.0)
        rounds = ctx.state.get("review_round", 1)
        return RequestInput(
            interrupt_id="final_gate_approval",
            message=(
                f"Review completed in {rounds} round(s) "
                f"(Axis A={a_score}, Axis B={b_score}). Approve final draft for export?\n\n"
                f"{str(draft)[:400]}"
            ),
            response_schema={"type": "string"},
        )

    angle_gate = FunctionNode(func=_angle_gate, name="angle_gate")
    falsifier_gate = FunctionNode(func=_falsifier_gate, name="falsifier_gate")
    join_research = JoinNode(
        name="join_research",
        description="Waits for both Scout and Falsifier branches before drafting.",
    )
    checker_gate = FunctionNode(func=_checker_gate, name="checker_gate")
    final_gate = FunctionNode(func=_final_gate, name="final_gate")

    edges = [
        Edge(from_node=START, to_node=lead_angle),
        Edge(from_node=lead_angle, to_node=angle_gate),
        Edge(from_node=angle_gate, to_node=scout),
        Edge(from_node=angle_gate, to_node=falsifier),
        Edge(from_node=scout, to_node=join_research),
        Edge(from_node=falsifier, to_node=falsifier_gate),
        Edge(from_node=falsifier_gate, to_node=angle_gate, route="angle_gate"),
        Edge(from_node=falsifier_gate, to_node=join_research, route="join_research"),
        Edge(from_node=join_research, to_node=writer),
        Edge(from_node=writer, to_node=checker),
        Edge(from_node=checker, to_node=checker_gate),
        Edge(from_node=checker_gate, to_node=scout, route=["scout", "falsifier"]),
        Edge(from_node=checker_gate, to_node=falsifier, route=["scout", "falsifier"]),
        Edge(from_node=checker_gate, to_node=writer, route="writer"),
        Edge(from_node=checker_gate, to_node=final_gate, route="final_gate"),
    ]

    return Workflow(
        name="editorial_team_workflow",
        description="5-agent deep research and anti-AI-tone editorial workflow.",
        edges=edges,
    )


def describe_workflow(workflow: Workflow) -> dict[str, Any]:
    """Return a JSON-serializable summary of the compiled ADK 2.x workflow graph."""
    graph = workflow._require_graph()
    agents = []
    nodes = []
    for node in graph.nodes:
        nodes.append({"name": node.name, "type": type(node).__name__})
        if isinstance(node, Agent):
            agents.append({"name": node.name, "model": str(node.model), "mode": str(node.mode)})

    edges = [
        {
            "from": edge.from_node.name,
            "to": edge.to_node.name,
            "route": edge.route,
        }
        for edge in graph.edges
    ]

    return {
        "adk_version": google.adk.__version__,
        "workflow_name": workflow.name,
        "model_id": MODEL_ID,
        "max_review_rounds": MAX_REVIEW_ROUNDS,
        "deprecated_v1_classes_used": False,
        "agents": agents,
        "nodes": nodes,
        "edges": edges,
    }
