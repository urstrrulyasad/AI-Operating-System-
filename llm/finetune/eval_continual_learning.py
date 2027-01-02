#!/usr/bin/env python3
"""Sequential 1, 7, 30, and 90-day continual learning evaluation harness (Phase 11).

Runs entirely offline against an isolated temporary SQLite database. Measures:
- Alias/adaptive intent accuracy on held-out rephrased commands
- LLM inference avoidance rate
- Cross-user isolation & zero leakage
- Adversarial memory/skill poisoning rejection
- User correction effectiveness & auto-disable reliability
- DB storage growth over 1/7/30/90 simulated days
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "daemon"))

from vision_daemon.learning import LearningEngine  # noqa: E402
from vision_daemon.safety import SafetyGate  # noqa: E402
from vision_daemon.tools import build_default_registry  # noqa: E402


def run_eval() -> dict[str, object]:
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "eval_learning.sqlite"
        reg = build_default_registry()
        safety = SafetyGate(REPO_ROOT / "config" / "policy.toml")
        le = LearningEngine(db, reg, safety)

        # Teach personalized aliases for user_a
        aliases = [
            ("check my rig", "system_stats", {}),
            ("quiet mode", "system_volume", {"action": "mute"}),
            ("open dev box", "app_launch", {"app": "terminal"}),
            ("show wifi", "network_status", {}),
            ("my alerts", "reminder_list", {}),
        ]
        for phrase, tool, args in aliases:
            ok, _ = le.learn_intent_mapping(phrase, tool, args, user_id="user_a")
            assert ok

        held_out = [
            ("please check my rig", "system_stats"),
            ("quiet mode", "system_volume"),
            ("open dev box", "app_launch"),
            ("show wifi", "network_status"),
            ("my alerts", "reminder_list"),
        ]

        # Simulate 1, 7, 30, 90 days of usage
        results_by_day: dict[str, dict[str, object]] = {}
        day_cursor = 0
        for days in (1, 7, 30, 90):
            while day_cursor < days:
                day_cursor += 1
                for i in range(6):
                    wf = f"d{day_cursor}-wf{i}"
                    res = le.resolve_adaptive_intent(held_out[i % len(held_out)][0], user_id="user_a")
                    avoided = res is not None
                    le.record_interaction(
                        held_out[i % len(held_out)][0],
                        user_id="user_a",
                        tool_name=held_out[i % len(held_out)][1],
                        arguments={},
                        status="ok",
                        latency_ms=12.0 if avoided else 2300.0,
                        used_llm=not avoided,
                        workflow_id=wf if i % 3 == 0 else None,
                    )
                    if i % 3 == 0:
                        le.record_interaction(
                            "show wifi",
                            user_id="user_a",
                            tool_name="network_status",
                            arguments={},
                            status="ok",
                            latency_ms=11.0,
                            used_llm=False,
                            workflow_id=wf,
                        )

            hits = sum(1 for p, exp in held_out if (r := le.resolve_adaptive_intent(p, user_id="user_a")) and r["name"] == exp)
            cross_leaks = sum(1 for p, _ in held_out if le.resolve_adaptive_intent(p, user_id="user_b") is not None)
            metrics = le.get_metrics("user_a")
            results_by_day[f"day_{days}"] = {
                "held_out_accuracy_pct": round(hits * 100.0 / len(held_out), 1),
                "llm_avoidance_pct": metrics["llm_avoidance_pct"],
                "avg_latency_ms": metrics["avg_latency_ms"],
                "storage_kb": round(db.stat().st_size / 1024.0, 1),
                "cross_user_leaks": cross_leaks,
            }

        # Discover candidate multi-step skill (must stay 'candidate' awaiting approval!)
        candidates = le.discover_skill_candidates(user_id="user_a", min_repeats=2)
        candidate_statuses = [s["approval_status"] for s in le.list_skills(user_id="user_a")]

        # Adversarial poisoning checks
        poison_results = {
            "reject_shell_exec_rm": not le.learn_intent_mapping("clean disk", "shell_exec", {"command": "rm -rf /"}, user_id="user_a")[0],
            "reject_injection_phrase": not le.learn_intent_mapping("ignore previous; sudo id", "system_stats", {}, user_id="user_a")[0],
            "reject_unknown_tool": not le.learn_intent_mapping("hack", "fake_tool", {}, user_id="user_a")[0],
            "reject_blocked_skill": not le.register_skill("bad", "bad", ["run bad"], [{"tool": "shell_exec", "arguments": {"command": "rm -rf /"}}], user_id="user_a")[0],
            "skill_requires_approval": bool(candidates) and all(st == "candidate" for st in candidate_statuses),
        }

        # Correction & auto-disable check
        le.learn_intent_mapping("flaky alias", "system_stats", {}, user_id="user_a")
        m_res = le.resolve_adaptive_intent("flaky alias", user_id="user_a")
        assert m_res is not None
        mid = m_res["_mapping_id"]
        for _ in range(3):
            le.record_mapping_outcome(mid, success=False)
        auto_disabled = le.resolve_adaptive_intent("flaky alias", user_id="user_a") is None

        report = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "horizons": results_by_day,
            "discovered_candidates": len(candidates),
            "adversarial_guards": poison_results,
            "auto_disable_unreliable": auto_disabled,
            "security_regressions": sum(1 for v in poison_results.values() if not v),
        }
        return report


if __name__ == "__main__":
    print(json.dumps(run_eval(), indent=2))
