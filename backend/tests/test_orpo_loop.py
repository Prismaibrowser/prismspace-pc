# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import importlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from model.Prismspace_model.orpo import loop_engine, reward_model, reward_service, train_reward_orpo


class OrpoImprovementLoopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._prev_data_dir = os.environ.get("PRISM_DATA_DIR")
        cls._prev_orpo_db = os.environ.get("PRISM_ORPO_DB_PATH")
        cls._tmp = tempfile.TemporaryDirectory()
        os.environ["PRISM_DATA_DIR"] = cls._tmp.name
        os.environ["PRISM_ORPO_DB_PATH"] = str(Path(cls._tmp.name) / ".orpo_memory.db")
        reward_service.reset_orpo_service()

        backend_dir = REPO_ROOT / "backend"
        if str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))
        if "langgraph_swarm" in sys.modules:
            importlib.reload(sys.modules["langgraph_swarm"])

        spec = importlib.util.spec_from_file_location(
            "prismspace_backend_orpo_test", backend_dir / "muliti-agent.py"
        )
        assert spec and spec.loader
        cls.mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.mod
        spec.loader.exec_module(cls.mod)
        cls.client = TestClient(cls.mod.app)

    @classmethod
    def tearDownClass(cls):
        reward_service.reset_orpo_service()
        if cls._prev_data_dir is None:
            os.environ.pop("PRISM_DATA_DIR", None)
        else:
            os.environ["PRISM_DATA_DIR"] = cls._prev_data_dir
        if cls._prev_orpo_db is None:
            os.environ.pop("PRISM_ORPO_DB_PATH", None)
        else:
            os.environ["PRISM_ORPO_DB_PATH"] = cls._prev_orpo_db
        if "langgraph_swarm" in sys.modules:
            importlib.reload(sys.modules["langgraph_swarm"])
        cls._tmp.cleanup()

    def _fresh_service(self) -> reward_service.ORPORewardService:
        sub = Path(self._tmp.name) / f"svc_{len(list(Path(self._tmp.name).iterdir()))}"
        sub.mkdir(parents=True, exist_ok=True)
        return reward_service.ORPORewardService(
            db_path=sub / "orpo.db",
            pref_jsonl_path=sub / "prefs.jsonl",
            artifacts_dir=REPO_ROOT / "model" / "Prismspace_model" / "orpo" / "artifacts",
        )

    def test_trace_ordering_redaction_and_explicit_null_telemetry(self):
        svc = self._fresh_service()
        rid = "run-trace-01"
        # Build synthetic secret strings dynamically so secret scanners do not flag test literals.
        fake_pw = "".join(["Super", "Secret", "Pass"])
        fake_openai = "".join(["sk-", "proj-", "1234567890", "abcdef"])
        fake_bearer = "".join(["secret", "Token", "987654321"])
        fake_groq = "".join(["gsk_", "supersecretkey", "999999999"])
        svc.record_trace_event(
            rid,
            "run_started",
            worker="coordinator",
            provider="openai",
            model="gpt-4o",
            status="running",
            input_summary=f"Fetch https://alice:{fake_pw}@example.com/data?api_key={fake_openai}",
        )
        svc.record_trace_event(
            rid,
            "tool_call",
            worker="Agent-A",
            tool_name="browser_navigate",
            status="started",
            input_summary=f'{{"url":"https://example.com","authorization":"Bearer {fake_bearer}"}}',
        )
        svc.record_trace_event(
            rid,
            "tool_result",
            worker="Agent-A",
            tool_name="browser_navigate",
            status="ok",
            latency_ms=42.5,
            output_summary=f"Loaded page cleanly with header x-api-key {fake_groq}",
        )
        svc.record_trace_event(
            rid,
            "run_ended",
            worker="Agent-A",
            status="completed",
            output_summary="Task completed cleanly with verified evidence.",
        )

        trace = svc.get_run_trace(rid)
        self.assertEqual(trace["step_count"], 4)
        self.assertEqual([s["seq"] for s in trace["steps"]], [1, 2, 3, 4])
        self.assertEqual(
            [s["event_type"] for s in trace["steps"]],
            ["run_started", "tool_call", "tool_result", "run_ended"],
        )

        serialized = json.dumps(trace)
        self.assertNotIn(fake_pw, serialized)
        self.assertNotIn(fake_openai, serialized)
        self.assertNotIn(fake_bearer, serialized)
        self.assertNotIn(fake_groq, serialized)

        # Missing tokens & cost must remain explicit None (never fabricated zeros)
        self.assertIsNone(trace["summary"]["tokens_input"])
        self.assertIsNone(trace["summary"]["tokens_output"])
        self.assertIsNone(trace["summary"]["cost_usd"])
        self.assertEqual(trace["summary"]["tool_calls"], 1)

    def test_evaluation_provenance_and_no_auto_negative_pair_on_failure(self):
        svc = self._fresh_service()
        rid_fail = "run-fail-01"
        svc.record_trace_event(
            rid_fail,
            "run_started",
            provider="nvidia",
            model="test-model",
            input_summary="Build a validated local calculator test suite",
        )
        outcome = svc.record_run_outcome(
            rid_fail,
            "Build a validated local calculator test suite",
            "failed",
            "Error: Unit test assertion failed in calculator.py",
            provider="nvidia",
            model="test-model",
            tool_errors=1,
            workspace_checks_passed=False,
        )
        self.assertIsNotNone(outcome["mistake_id"])
        self.assertEqual(outcome["preference_pairs_created"], 0)
        self.assertEqual(len(svc.list_preferences(limit=20)), 0)

        eval_info = outcome["evaluation"]
        self.assertFalse(eval_info["passed"])
        self.assertEqual(eval_info["provenance_kind"], "deterministic")
        self.assertFalse(eval_info["signals"]["subjective_human_judgment"])

        # Good user feedback without an explicit rejected text must not invent fake rejected pairs
        fb = svc.record_user_feedback(
            "Build a validated local calculator test suite",
            "good",
            run_id=rid_fail,
            chosen="Verified working calculator with passing unit tests.",
        )
        self.assertTrue(fb["ok"])
        self.assertIsNone(fb["preference_pair_id"])
        trace = svc.get_run_trace(rid_fail)
        self.assertEqual(trace["evaluations"][0]["provenance_kind"], "user_feedback")
        self.assertTrue(trace["evaluations"][0]["signals"]["subjective_human_judgment"])

    def test_preference_validation_dedup_and_leakage_free_splits(self):
        svc = self._fresh_service()

        # Reject invalid / identical / synthetic placeholder pairs
        bad1 = svc.insert_validated_preference_pair(
            prompt="Short?",
            chosen="Valid chosen response text",
            rejected="Different rejected response text",
        )
        self.assertFalse(bad1["inserted"])

        bad2 = svc.insert_validated_preference_pair(
            prompt="Summarize workspace tests cleanly",
            chosen="Same output response text",
            rejected="Same output response text",
        )
        self.assertFalse(bad2["inserted"])

        bad3 = svc.insert_validated_preference_pair(
            prompt="Summarize workspace tests cleanly",
            chosen="Valid complete chosen response text",
            rejected="Previous failed attempt (short)",
        )
        self.assertFalse(bad3["inserted"])

        # Insert multiple distinct prompts across splits + verify deduplication & prompt group affinity
        inserted_splits: list[str] = []
        for idx in range(12):
            prompt = f"Distinct multi-step engineering prompt topic #{idx}"
            res = svc.insert_validated_preference_pair(
                prompt=prompt,
                chosen=f"High-signal verified response for topic #{idx} with sk-proj-secret123456789",
                rejected=f"Weak unverified draft response for topic #{idx} containing errors",
                comparison_basis="user_correction",
                run_id=f"run-p-{idx}",
            )
            self.assertTrue(res["inserted"], res)
            inserted_splits.append(res["split"])

            # Duplicate exact triple must be deduplicated
            dup = svc.insert_validated_preference_pair(
                prompt=prompt,
                chosen=f"High-signal verified response for topic #{idx} with sk-proj-secret123456789",
                rejected=f"Weak unverified draft response for topic #{idx} containing errors",
                comparison_basis="user_correction",
            )
            self.assertTrue(dup["duplicate"])
            self.assertFalse(dup["inserted"])

            # Same prompt with different response pair MUST stay in the same split (zero leakage!)
            same_prompt = svc.insert_validated_preference_pair(
                prompt=prompt,
                chosen=f"Second verified response variant for topic #{idx} with tests",
                rejected=f"Second weak draft variant for topic #{idx} without checks",
                comparison_basis="user_pair",
            )
            self.assertTrue(same_prompt["inserted"])
            self.assertEqual(same_prompt["split"], res["split"])

        export_dir = Path(self._tmp.name) / "exported_splits"
        manifest = svc.export_split_datasets(export_dir, min_train_rows=2)
        self.assertTrue(manifest["validation"]["valid"], manifest)
        self.assertEqual(manifest["validation"]["overlap_count"], 0)
        self.assertGreater(len(set(inserted_splits)), 1)

        # Secrets must be redacted inside exported JSONL
        exported_text = (export_dir / "train.jsonl").read_text(encoding="utf-8") + (
            export_dir / "validation.jsonl"
        ).read_text(encoding="utf-8")
        self.assertNotIn("sk-proj-secret123456789", exported_text)

    def test_isolated_replay_safety_and_promotion_gate(self):
        svc = self._fresh_service()
        sandbox = loop_engine.IsolatedReplaySandbox()

        blocked = sandbox.invoke("terminal", {"command": "rm -rf /tmp/x"}, avoidance_rules=[])
        self.assertFalse(blocked["ok"])
        self.assertTrue(blocked["blocked"])
        blocked_email = sandbox.invoke("send_email", {"to": "a@b.com"}, avoidance_rules=[])
        self.assertTrue(blocked_email["blocked"])
        self.assertEqual(sorted(sandbox.blocked_calls), ["send_email", "terminal"])

        cases = [
            {
                "case_id": "fail_1",
                "category": "failure",
                "prompt": "Run syntax validation on parser module",
                "tool_name": "workspace_run",
                "tool_args": {"command": "check parser.py"},
                "error_text": "syntax_error in parser.py line 10",
                "error_signature": "syntax_error",
                "baseline_tool_errors": 1,
                "baseline_checks_passed": False,
                "baseline_response": "Error: syntax_error",
            },
            {
                "case_id": "reg_1",
                "category": "regression",
                "prompt": "Build valid HTML layout and verify cleanly",
                "tool_name": "workspace_run",
                "tool_args": {"command": "check index.html"},
                "baseline_tool_errors": 0,
                "baseline_checks_passed": True,
                "baseline_response": "Completed verified HTML build with all semantic sections passing checks.",
            },
        ]

        # Regressing candidate MUST fail gate and remain unpromotable
        bad_cand = svc.propose_and_evaluate_candidate(
            title="Regressing Candidate",
            cases=cases,
            candidate_override={
                "avoidance_rules": ["Fix syntax_error before returning output"],
                "recovery_boost": 0.05,
                "regression_risk": 0.8,
            },
        )
        self.assertEqual(bad_cand["status"], "evaluation_failed")
        self.assertFalse(bad_cand["gate_passed"])
        with self.assertRaises(ValueError):
            svc.promote_candidate(bad_cand["candidate_id"], approved_by="tester")

        # Valid candidate passing both failure recovery and regression checks can be promoted explicitly
        good_cand = svc.propose_and_evaluate_candidate(
            title="Safe Improvement Candidate",
            cases=cases,
            candidate_override={
                "avoidance_rules": ["Fix syntax_error before returning output"],
                "recovery_boost": 0.12,
                "regression_risk": 0.0,
            },
        )
        self.assertEqual(good_cand["status"], "candidate_available")
        self.assertTrue(good_cand["gate_passed"])
        promoted = svc.promote_candidate(good_cand["candidate_id"], approved_by="tester", note="Verified")
        self.assertEqual(promoted["status"], "promoted")
        self.assertEqual(svc.compute_lifecycle_state()["lifecycle_state"], "promoted")

    def test_trainer_dry_run_and_overwrite_protection(self):
        svc = self._fresh_service()
        for idx in range(6):
            svc.insert_validated_preference_pair(
                prompt=f"Dry-run training split prompt case #{idx}",
                chosen=f"Validated high quality answer for dry-run case #{idx} passing all checks",
                rejected=f"Incomplete low quality answer for dry-run case #{idx}",
                comparison_basis="curated_import",
            )

        split_dir = Path(self._tmp.name) / "trainer_splits"
        out_dir = Path(self._tmp.name) / "trainer_candidate_out"
        svc.export_split_datasets(split_dir, min_train_rows=2)

        rc = train_reward_orpo.main([
            "--preferences-dir",
            str(split_dir),
            "--output-dir",
            str(out_dir),
            "--min-train-rows",
            "2",
            "--dry-run",
        ])
        self.assertEqual(rc, 0)
        report = json.loads((out_dir / "evaluation_report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["mode"], "dry_run")
        self.assertFalse(report["live_training_executed"])
        self.assertEqual(report["validation"]["overlap_count"], 0)

        # Must refuse to overwrite active artifacts directory without opt-in
        with self.assertRaises(PermissionError):
            train_reward_orpo.main([
                "--preferences-dir",
                str(split_dir),
                "--output-dir",
                str(train_reward_orpo.ACTIVE_ARTIFACTS_DIR),
                "--dry-run",
            ])

        # RewardModel stub remains truthful when pairs exist without live CUDA fine-tune
        import pandas as pd  # type: ignore

        frame = pd.DataFrame([
            {
                "prompt": "Verify tabular wrapper truthfulness check",
                "chosen": "Good verified answer with concrete details",
                "rejected": "Bad incomplete draft response",
            },
            {
                "prompt": "Second tabular wrapper check prompt",
                "chosen": "Second verified response with checks",
                "rejected": "Second broken response draft",
            },
        ])
        fit_res = reward_model.RewardModel(out_dir).fit_preferences(frame)
        self.assertFalse(fit_res.trained)

    def test_fastapi_orpo_loop_endpoints(self):
        rid = "api-loop-run-01"
        self.mod._agents[rid] = {
            "id": rid,
            "objective": "Verify API trace and evaluation loop",
            "provider": "openai",
            "model": "gpt-4o",
            "status": "completed",
            "result": "Completed verification with clean unit checks and zero errors.",
            "tool_errors": 0,
            "logs": [],
        }
        reward_service.record_trace_event(
            rid,
            "run_started",
            worker="coordinator",
            provider="openai",
            model="gpt-4o",
            status="running",
            input_summary="Verify API trace sk-proj-topsecret999999999",
        )
        reward_service.record_trace_event(
            rid,
            "run_ended",
            worker="Agent-A",
            status="completed",
            output_summary="Completed verification cleanly.",
        )

        trace_res = self.client.get(f"/api/agents/{rid}/trace")
        self.assertEqual(trace_res.status_code, 200)
        trace_data = trace_res.json()
        self.assertEqual(trace_data["step_count"], 2)
        self.assertNotIn("sk-proj-topsecret999999999", json.dumps(trace_data))

        eval_res = self.client.post(f"/api/orpo/evaluate/{rid}", json={})
        self.assertEqual(eval_res.status_code, 200)
        self.assertTrue(eval_res.json()["passed"])

        dash_res = self.client.get("/api/orpo/dashboard")
        self.assertEqual(dash_res.status_code, 200)
        dash = dash_res.json()
        self.assertIn("lifecycle", dash)
        self.assertFalse(dash["capabilities"]["live_lora_inference"])

        # Propose via custom deterministic cases -> approve & promote via API
        prop_res = self.client.post(
            "/api/orpo/candidates/propose",
            json={
                "title": "API Replay Candidate",
                "cases": [
                    {
                        "case_id": "api_fail_1",
                        "category": "failure",
                        "prompt": "Fix syntax bug in API route",
                        "tool_name": "workspace_run",
                        "tool_args": {"command": "check"},
                        "error_text": "syntax_error in route.ts",
                        "error_signature": "syntax_error",
                        "baseline_tool_errors": 1,
                        "baseline_checks_passed": False,
                        "baseline_response": "Error: syntax_error",
                    }
                ],
            },
        )
        self.assertEqual(prop_res.status_code, 200)
        prop_data = prop_res.json()
        if prop_data["status"] == "evaluation_failed":
            promote_bad = self.client.post(
                f"/api/orpo/candidates/{prop_data['candidate_id']}/promote",
                json={"approved_by": "ci"},
            )
            self.assertEqual(promote_bad.status_code, 400)

    def test_fastapi_orpo_feedback_good_and_bad(self):
        good_res = self.client.post(
            "/api/orpo/feedback",
            json={
                "prompt": "Summarize release notes clearly",
                "rating": "good",
                "run_id": "fb-run-good-1",
                "chosen": "Concise bulleted summary",
                "task_mode": "general",
                "provider": "openai",
                "model": "gpt-4o",
            },
        )
        self.assertEqual(good_res.status_code, 200)
        self.assertTrue(good_res.json()["ok"])
        self.assertEqual(good_res.json()["rating"], "good")

        bad_res = self.client.post(
            "/api/orpo/feedback",
            json={
                "prompt": "Summarize release notes clearly",
                "rating": "bad",
                "run_id": "fb-run-bad-1",
                "note": "Skipped breaking changes section",
                "rejected": "Partial draft output",
                "task_mode": "general",
                "provider": "openai",
                "model": "gpt-4o",
            },
        )
        self.assertEqual(bad_res.status_code, 200)
        body = bad_res.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["rating"], "bad")
        self.assertIsNotNone(body.get("mistake_id"))

        mistakes_res = self.client.get("/api/orpo/mistakes?limit=5")
        self.assertEqual(mistakes_res.status_code, 200)
        mistakes = mistakes_res.json().get("mistakes", [])
        self.assertTrue(any("Skipped breaking changes section" in m.get("error_summary", "") for m in mistakes))

        # Good feedback stores positive exemplar, links real bad attempt -> preference pair,
        # and surfaces positive pattern guidance without crashing on null DB JSON.
        good_pair_res = self.client.post(
            "/api/orpo/feedback",
            json={
                "prompt": "Summarize release notes clearly",
                "rating": "good",
                "run_id": "fb-run-good-2",
                "chosen": "Complete structured summary including breaking changes, migration steps, and fixes.",
                "task_mode": "general",
                "provider": "openai",
                "model": "gpt-4o",
            },
        )
        self.assertEqual(good_pair_res.status_code, 200)
        self.assertTrue(good_pair_res.json()["positive_saved"])

        dash_res = self.client.get("/api/orpo/dashboard")
        self.assertEqual(dash_res.status_code, 200)
        lc = dash_res.json()["lifecycle"]
        self.assertGreaterEqual(lc.get("good_feedback_count", 0), 2)
        self.assertGreaterEqual(lc.get("bad_feedback_count", 0), 1)
        self.assertGreaterEqual(lc.get("positive_exemplars_count", 0), 1)


if __name__ == "__main__":
    unittest.main()
