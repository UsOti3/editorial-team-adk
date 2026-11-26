"""Unit tests for the standalone Google ADK 2.x 5-agent editorial team."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import google.adk
from google.adk.workflow import Workflow

APP_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_ROOT))

from writing_team import (  # noqa: E402
    MAX_REVIEW_ROUNDS,
    MODEL_ID,
    analyze_draft,
    build_editorial_workflow,
    compute_weekly_stats,
    describe_workflow,
    load_team_memory,
    log_run_result,
    require_api_key,
    route_after_checker,
    route_after_falsifier,
)


class EditorialWorkflowTests(unittest.TestCase):
    def test_adk_2x_installed_and_workflow_graph_valid(self) -> None:
        major_version = int(google.adk.__version__.split(".", 1)[0])
        self.assertGreaterEqual(major_version, 2)

        workflow = build_editorial_workflow()
        self.assertIsInstance(workflow, Workflow)

        summary = describe_workflow(workflow)
        self.assertEqual(summary["model_id"], "gemini-4-neon")
        self.assertEqual(summary["max_review_rounds"], 2)
        self.assertFalse(summary["deprecated_v1_classes_used"])

        agent_models = {a["name"]: a["model"] for a in summary["agents"]}
        self.assertEqual(
            set(agent_models.keys()),
            {"lead_angle", "scout", "falsifier", "writer", "checker"},
        )
        for name, model in agent_models.items():
            self.assertEqual(model, MODEL_ID, f"Agent {name} used unexpected model {model}")

    def test_zero_deprecated_v1_classes_secrets_or_private_paths(self) -> None:
        forbidden_tokens = (
            "SequentialAgent",
            "ParallelAgent",
            "LoopAgent",
            "AIza",
            "PARAOS",
            "pkmOS",
        )
        files_to_scan = list((APP_ROOT / "writing_team").glob("*.py")) + [
            APP_ROOT / "run.py",
            APP_ROOT / "README.md",
            APP_ROOT / "team-memory.md",
        ]
        for path in files_to_scan:
            text = path.read_text(encoding="utf-8")
            for token in forbidden_tokens:
                self.assertNotIn(token, text, f"Forbidden token {token!r} found in {path.name}")

    def test_require_api_key_reads_env_only(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                require_api_key()

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "env-test-placeholder"}, clear=True):
            self.assertEqual(require_api_key(), "env-test-placeholder")

    def test_route_after_falsifier(self) -> None:
        self.assertEqual(route_after_falsifier({"falsifier_red_card": True}), "angle_gate")
        self.assertEqual(route_after_falsifier({"falsifier_red_card": False}), "join_research")
        self.assertEqual(route_after_falsifier({}), "join_research")

    def test_route_after_checker_enforces_dual_axis_and_max_rounds(self) -> None:
        # Both axes >= 8.0 and clean tone -> pass to HITL final gate
        self.assertEqual(
            route_after_checker(
                {"a_score": 8.5, "b_score": 8.0, "review_round": 1, "tone_flags": []}
            ),
            "final_gate",
        )
        # Blocking disclaimer bloat forces targeted rework on round 1 even if high score
        self.assertEqual(
            route_after_checker(
                {
                    "a_score": 8.5,
                    "b_score": 8.5,
                    "review_round": 1,
                    "tone_flags": ["disclaimer_overload"],
                    "rework_target": "writer",
                }
            ),
            "writer",
        )
        # Targeted routing to scout / falsifier when B-axis fails on round 1
        self.assertEqual(
            route_after_checker(
                {
                    "a_score": 8.5,
                    "b_score": 6.5,
                    "review_round": 1,
                    "rework_target": "scout",
                }
            ),
            "scout",
        )
        # Hard loop cap at MAX_REVIEW_ROUNDS == 2 stops infinite rework
        self.assertEqual(
            route_after_checker(
                {
                    "a_score": 6.0,
                    "b_score": 6.0,
                    "review_round": MAX_REVIEW_ROUNDS,
                    "rework_target": "writer",
                }
            ),
            "final_gate",
        )

    def test_tone_checker_flags_ai_bloat_and_passes_clean_prose(self) -> None:
        dirty = (
            "---\nstage: draft\n---\n\n"
            "近年来，在当今时代企业需要全面提升闭环赋能抓手。"
            "不是技术不行，而是思路不对。不是成本太高，而是认知太浅。不是市场没了，而是方法没变。\n\n"
            "核心是：全面推进。关键在于：狠抓落实。\n\n"
            "本文仅供参考，不构成投资建议，且不构成法律意见。\n"
        )
        dirty_res = analyze_draft(dirty)
        self.assertIn("control_metadata_leak", dirty_res["flags"])
        self.assertIn("disclaimer_overload", dirty_res["flags"])
        self.assertIn("conclusion_colon_overuse", dirty_res["flags"])
        self.assertIn("excessive_contrast_pivot", dirty_res["flags"])
        self.assertEqual(dirty_res["tone_risk_level"], "HIGH")

        clean = (
            "# 一张假仓单引发的银行追偿战\n\n"
            "> 钱进了监管仓，货也在账上，银行最后为什么一分钱追不回来？\n\n"
            "2023 年春天，一家贸易商拿着 14 份金属仓单走进银行授信部。\n\n"
            "账面流水清清楚楚，法院却在两年后把银行的追偿请求驳回了。\n"
        )
        clean_res = analyze_draft(clean)
        self.assertEqual(clean_res["flags"], [])
        self.assertEqual(clean_res["severity_score"], 0)
        self.assertEqual(clean_res["tone_risk_level"], "LOW")

    def test_run_logger_and_weekly_stats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "run-log.jsonl"
            log_run_result(log_path, "Topic A", rounds=1, a_score=9.0, b_score=9.0, approved=True)
            log_run_result(
                log_path,
                "Topic B",
                rounds=2,
                a_score=8.5,
                b_score=8.0,
                approved=True,
                weakest_agent="Writer",
            )
            stats = compute_weekly_stats(log_path)
            self.assertEqual(stats["total_runs"], 2)
            self.assertEqual(stats["approval_rate"], 1.0)
            self.assertEqual(stats["first_pass_rate"], 0.5)
            self.assertEqual(stats["avg_a_score"], 8.75)
            self.assertEqual(stats["weakest_agent_counts"], {"Writer": 1})

    def test_team_memory_under_limit_and_cli_inspect_graph_without_api_key(self) -> None:
        mem_lines = load_team_memory().splitlines()
        self.assertGreater(len(mem_lines), 0)
        self.assertLessEqual(len(mem_lines), 30)

        env = dict(os.environ)
        env.pop("GEMINI_API_KEY", None)
        proc = subprocess.run(
            [sys.executable, str(APP_ROOT / "run.py"), "--inspect-graph"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["model_id"], "gemini-4-neon")
        self.assertFalse(payload["deprecated_v1_classes_used"])


if __name__ == "__main__":
    unittest.main()
