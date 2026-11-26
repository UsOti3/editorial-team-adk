"""JSONL run logger and weekly North-Star statistics calculator."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any


def log_run_result(
    log_path: Path,
    topic: str,
    rounds: int,
    a_score: float,
    b_score: float,
    approved: bool,
    weakest_agent: str = "",
    rework_agents: list[str] | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Append a single editorial run record as a JSONL line."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {
        "timestamp": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "topic": topic,
        "rounds": int(rounds),
        "a_score": float(a_score),
        "b_score": float(b_score),
        "approved": bool(approved),
        "weakest_agent": weakest_agent,
        "rework_agents": rework_agents or [],
        "notes": notes,
    }
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def compute_weekly_stats(log_path: Path) -> dict[str, Any]:
    """Compute North-Star editorial metrics from a JSONL run log."""
    if not log_path.is_file():
        return {
            "total_runs": 0,
            "approved_runs": 0,
            "approval_rate": 0.0,
            "first_pass_rate": 0.0,
            "avg_a_score": 0.0,
            "avg_b_score": 0.0,
            "weakest_agent_counts": {},
        }

    records: list[dict[str, Any]] = []
    for raw in log_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line:
            records.append(json.loads(line))

    total = len(records)
    if total == 0:
        return {
            "total_runs": 0,
            "approved_runs": 0,
            "approval_rate": 0.0,
            "first_pass_rate": 0.0,
            "avg_a_score": 0.0,
            "avg_b_score": 0.0,
            "weakest_agent_counts": {},
        }

    approved = sum(1 for r in records if r.get("approved"))
    first_pass = sum(1 for r in records if r.get("approved") and int(r.get("rounds", 1)) <= 1)
    avg_a = round(sum(float(r.get("a_score", 0.0)) for r in records) / total, 2)
    avg_b = round(sum(float(r.get("b_score", 0.0)) for r in records) / total, 2)

    weak_counts: dict[str, int] = {}
    for r in records:
        w = (r.get("weakest_agent") or "").strip()
        if w:
            weak_counts[w] = weak_counts.get(w, 0) + 1

    return {
        "total_runs": total,
        "approved_runs": approved,
        "approval_rate": round(approved / total, 4),
        "first_pass_rate": round(first_pass / total, 4),
        "avg_a_score": avg_a,
        "avg_b_score": avg_b,
        "weakest_agent_counts": weak_counts,
    }
