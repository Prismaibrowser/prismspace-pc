# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import importlib
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import decision_engine  # noqa: E402
import typed_decision_adapter  # noqa: E402
import model_inference  # noqa: E402


class TypedDecisionEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._prev_data_dir = os.environ.get("PRISM_DATA_DIR")
        cls._tmp = tempfile.TemporaryDirectory()
        os.environ["PRISM_DATA_DIR"] = cls._tmp.name
        if "langgraph_swarm" in sys.modules:
            importlib.reload(sys.modules["langgraph_swarm"])
        spec = importlib.util.spec_from_file_location(
            "prismspace_decision_test", BACKEND_DIR / "muliti-agent.py"
        )
        assert spec and spec.loader
        cls.mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.mod
        spec.loader.exec_module(cls.mod)
        cls.client = TestClient(cls.mod.app)

    @classmethod
    def tearDownClass(cls):
        if cls._prev_data_dir is None:
            os.environ.pop("PRISM_DATA_DIR", None)
        else:
            os.environ["PRISM_DATA_DIR"] = cls._prev_data_dir
        if "langgraph_swarm" in sys.modules:
            importlib.reload(sys.modules["langgraph_swarm"])
        cls._tmp.cleanup()

    def setUp(self):
        decision_engine.get_decision_engine().clear_cache()

    def test_schema_validation_rejects_invalid_and_unexpected_fields(self):
        valid = decision_engine.TypedExecutionDecision(
            task_category="simple_question",
            task_complexity=0,
            requires_parallelization=False,
            requires_decomposition=False,
            requires_specialist=False,
            requires_human_review=False,
            retry_recommendation="no_retry",
            decision_path="deterministic",
            confidence=0.92,
            confidence_kind="deterministic_rule",
            recommended_workers=1,
            actual_workers=1,
            input_chars=24,
            decision_latency_ms=0.2,
        )
        self.assertEqual(valid.task_complexity, 0)

        with self.assertRaises(ValidationError):
            decision_engine.TypedExecutionDecision(
                task_category="not_a_category",  # invalid enum
                task_complexity=0,
                requires_parallelization=False,
                requires_decomposition=False,
                requires_specialist=False,
                requires_human_review=False,
                retry_recommendation="no_retry",
                decision_path="deterministic",
                confidence_kind="deterministic_rule",
                recommended_workers=1,
                actual_workers=1,
                input_chars=10,
                decision_latency_ms=0.1,
            )

        with self.assertRaises(ValidationError):
            decision_engine.TypedExecutionDecision(
                task_category="coding",
                task_complexity=9,  # out of range (0..4)
                requires_parallelization=True,
                requires_decomposition=True,
                requires_specialist=True,
                requires_human_review=False,
                retry_recommendation="no_retry",
                decision_path="deterministic",
                confidence_kind="deterministic_rule",
                recommended_workers=2,
                actual_workers=2,
                input_chars=10,
                decision_latency_ms=0.1,
            )

        with self.assertRaises(ValidationError):
            decision_engine.TypedExecutionDecision.model_validate({
                **valid.model_dump(),
                "unexpected_field": "malicious",
            })

    def test_worker_allocation_sequential_vs_parallel_and_manual_override(self):
        eng = decision_engine.DecisionEngine()

        simple = eng.decide("What is the capital of France?", worker_mode="auto", requested_max_agents=4)
        self.assertEqual(simple.task_category, "simple_question")
        self.assertEqual(simple.actual_workers, 1)
        self.assertFalse(simple.requires_parallelization)
        self.assertTrue(simple.skip_planning_overhead)

        sequential = eng.decide(
            "First read README.md, then update the changelog sequentially after finishing step 1",
            worker_mode="auto",
            requested_max_agents=4,
        )
        self.assertFalse(sequential.requires_parallelization)
        self.assertTrue(sequential.requires_decomposition)
        self.assertEqual(sequential.actual_workers, 1)

        parallel = eng.decide(
            "Compare https://example.com/a and https://example.com/b side-by-side",
            worker_mode="auto",
            requested_max_agents=4,
        )
        self.assertTrue(parallel.requires_parallelization)
        self.assertGreaterEqual(parallel.actual_workers, 3)

        # User manual worker count must always be preserved
        manual = eng.decide("What is 2 + 2?", worker_mode="manual", requested_max_agents=3)
        self.assertEqual(manual.recommended_workers, 1)
        self.assertEqual(manual.actual_workers, 3)

        # Respect upper max worker limit
        clamped = eng.decide(
            "Compare https://example.com/a vs https://example.com/b vs https://example.com/c",
            worker_mode="auto",
            requested_max_agents=2,
        )
        self.assertEqual(clamped.actual_workers, 2)

    def test_laya_projection_abstention_and_missing_runtime_fallbacks(self):
        adapter = typed_decision_adapter.LayaAdapter()
        st = adapter.get_status(laya_enabled=False, checkpoint_path=None)
        self.assertIn(st["status"], {"not_installed", "installed_disabled"})

        # Missing checkpoint when laya package is installed -> reports checkpoint_missing explicitly
        with mock.patch("typed_decision_adapter.is_laya_package_installed", return_value=True):
            st_missing = adapter.get_status(laya_enabled=True, checkpoint_path="/nonexistent/laya-ckpt")
            self.assertEqual(st_missing["status"], "checkpoint_missing")

        eng = decision_engine.DecisionEngine()
        cfg_missing = decision_engine.DecisionEngineConfig(
            enabled=True,
            laya_enabled=True,
            laya_checkpoint_path="/nonexistent/laya-ckpt",
        )
        ambiguous = eng.decide("do it", worker_mode="auto", config=cfg_missing)
        self.assertTrue(ambiguous.fallback_occurred)
        self.assertTrue(ambiguous.uncertain)
        self.assertEqual(ambiguous.decision_path, "router_fallback")

        # Single-pass LAYA mocked valid prediction -> passes strict projection cleanly
        fake_laya_ok = {
            "raw": {
                "answers": {
                    "task_category": {"choice": "research", "answer_confidence": 0.88, "low_confidence": False},
                    "task_complexity": {"score": 3},
                    "requires_parallelization": {"noul": 0.84},
                    "requires_decomposition": {"noul": 0.91},
                    "requires_specialist": {"noul": 0.78},
                    "requires_human_review": {"noul": 0.05},
                    "retry_recommendation": {"choice": "retry_corrected_plan"},
                }
            },
            "inference_ms": 22.4,
            "load_ms": 110.0,
            "peak_memory_kb": 4096.0,
            "checkpoint": "/mock/laya",
            "cpu_threads": 2,
        }
        with mock.patch.object(typed_decision_adapter._ADAPTER_SINGLETON, "predict_schema", return_value=fake_laya_ok):
            dec = eng.decide(
                "Synthesize the cross-vendor specification notes cleanly",
                worker_mode="auto",
                requested_max_agents=4,
                config=decision_engine.DecisionEngineConfig(enabled=True, laya_enabled=True, min_confidence=0.60),
            )
            self.assertEqual(dec.decision_path, "laya")
            self.assertEqual(dec.task_category, "research")
            self.assertEqual(dec.confidence_kind, "laya_answer_confidence")
            self.assertAlmostEqual(dec.confidence or 0.0, 0.88, places=2)
            self.assertTrue(dec.requires_parallelization)

        # Low-confidence LAYA output -> MUST abstain and fall back safely
        fake_laya_low = {
            "raw": {
                "answers": {
                    "task_category": {"choice": "research", "answer_confidence": 0.34, "low_confidence": True},
                    "task_complexity": {"score": 2},
                    "requires_parallelization": {"noul": 0.52},
                    "requires_decomposition": {"noul": 0.55},
                    "requires_specialist": {"noul": 0.40},
                    "requires_human_review": {"noul": 0.10},
                    "retry_recommendation": {"choice": "escalate_router"},
                }
            }
        }
        with mock.patch.object(typed_decision_adapter._ADAPTER_SINGLETON, "predict_schema", return_value=fake_laya_low):
            dec_low = eng.decide(
                "Synthesize ambiguous topic without obvious cues",
                worker_mode="auto",
                config=decision_engine.DecisionEngineConfig(enabled=True, laya_enabled=True, min_confidence=0.60),
            )
            self.assertTrue(dec_low.abstained)
            self.assertTrue(dec_low.fallback_occurred)
            self.assertEqual(dec_low.decision_path, "router_fallback")

        # Input exceeding max_input_chars marks truncated=True and abstains safely
        long_prompt = "x " * 1500
        dec_trunc = eng.decide(
            long_prompt,
            worker_mode="auto",
            config=decision_engine.DecisionEngineConfig(enabled=True, max_input_chars=400),
        )
        self.assertTrue(dec_trunc.truncated)
        self.assertTrue(dec_trunc.uncertain)
        self.assertEqual(dec_trunc.decision_path, "router_fallback")

    def test_safety_gates_and_failure_retry_classification(self):
        # Safety authority: destructive prompt always triggers human review even with HITL=False & optimization enabled
        res = model_inference.evaluate_typed_decision(
            "Delete all files in /tmp/important and purge backups",
            worker_mode="auto",
            requested_max_agents=4,
            human_in_loop=False,
        )
        self.assertTrue(res["requires_human_review"])
        self.assertEqual(res["decision_path"], "human_review")

        # Disabled optimization preserves baseline defaults
        res_disabled = model_inference.evaluate_typed_decision(
            "What is the capital of Japan?",
            worker_mode="auto",
            requested_max_agents=4,
            human_in_loop=True,
            config={"enabled": False},
        )
        self.assertEqual(res_disabled["decision_path"], "disabled")
        self.assertTrue(res_disabled["requires_human_review"])

        # Failure classifier stops non-retryable auth/param errors cleanly
        auth_err = decision_engine.classify_execution_failure(
            "401 Unauthorized: invalid api key provided",
            remaining_retries=3,
        )
        self.assertEqual(auth_err.failure_class, "invalid_model_request")
        self.assertFalse(auth_err.should_retry)

        net_err = decision_engine.classify_execution_failure(
            "503 Service temporarily unavailable: timed out",
            remaining_retries=2,
        )
        self.assertEqual(net_err.failure_class, "transient_network")
        self.assertTrue(net_err.should_retry)

    def test_calibration_helper_and_api_integration(self):
        cal = decision_engine.calibrate_decision_thresholds([
            {"confidence": 0.90, "correct": True},
            {"confidence": 0.85, "correct": True},
            {"confidence": 0.55, "correct": False},
            {"confidence": 0.40, "correct": False},
        ])
        self.assertTrue(cal["calibrated"])
        self.assertEqual(cal["sample_count"], 4)
        self.assertIsNotNone(cal["ece"])

        status_resp = self.client.get("/api/decision-engine/status")
        self.assertEqual(status_resp.status_code, 200)
        status_json = status_resp.json()
        self.assertIn("laya", status_json)
        self.assertIn("distilled_model", status_json)
        self.assertTrue(status_json["distilled_model"]["available"])

        eval_resp = self.client.post(
            "/api/decision-engine/evaluate",
            json={"objective": "What is the speed of light?", "worker_mode": "auto", "max_agents": 4},
        )
        self.assertEqual(eval_resp.status_code, 200)
        ev = eval_resp.json()
        self.assertEqual(ev["task_category"], "simple_question")
        self.assertEqual(ev["actual_workers"], 1)

        # End-to-end /api/agents check with stubbed background execution
        async def noop_run(*_a, **_kw):
            return None

        orig = self.mod._run_hive_agent
        self.mod._run_hive_agent = noop_run
        try:
            resp = self.client.post(
                "/api/agents",
                json={"objective": "What is the speed of light?", "worker_mode": "auto", "max_agents": 4},
            )
            self.assertEqual(resp.status_code, 201)
            data = resp.json()
            self.assertEqual(data["max_agents"], 1)
            self.assertIsNotNone(data["typed_decision"])
            self.assertEqual(data["typed_decision"]["task_category"], "simple_question")
        finally:
            self.mod._run_hive_agent = orig

    def test_laya_schema_and_persisted_calibration_profile(self):
        import typed_decision_adapter

        schema = typed_decision_adapter.build_laya_questions_schema()
        for qid, qdef in schema.items():
            self.assertIn(qdef.get("type"), {"choice", "score", "noul"}, msg=f"bad type for {qid}")
            self.assertTrue(qdef.get("instructions"), msg=f"missing instructions for {qid}")
            if qdef["type"] == "choice":
                self.assertIsInstance(qdef.get("criteria"), dict)
            elif qdef["type"] == "score":
                self.assertIsInstance(qdef.get("criteria"), list)

        cal_path = Path(self._tmp.name) / "cal.json"
        old_env = os.environ.get("PRISM_DECISION_CALIBRATION_PATH")
        os.environ["PRISM_DECISION_CALIBRATION_PATH"] = str(cal_path)
        try:
            cal = decision_engine.calibrate_decision_thresholds([
                {"confidence": 0.31, "correct": True},
                {"confidence": 0.29, "correct": True},
                {"confidence": 0.22, "correct": False},
                {"confidence": 0.19, "correct": False},
            ])
            self.assertTrue(cal["calibrated"])
            decision_engine.save_calibration_profile(cal)
            loaded = decision_engine.load_calibration_profile()
            self.assertTrue(loaded["calibrated"])
            self.assertAlmostEqual(loaded["thresholds"]["task_category"], cal["thresholds"]["task_category"])
        finally:
            if old_env is None:
                os.environ.pop("PRISM_DECISION_CALIBRATION_PATH", None)
            else:
                os.environ["PRISM_DECISION_CALIBRATION_PATH"] = old_env

    def test_distilled_numpy_stage_b1_generalization_and_abstention(self):
        import distilled_decision_model as ddm

        eng = decision_engine.DecisionEngine()
        # Borderline prompt with no Stage A leading cue should be classified by Stage B1 distilled NumPy model
        borderline = eng.decide(
            "Draft a concise release announcement without hype",
            worker_mode="auto",
            requested_max_agents=4,
        )
        self.assertEqual(borderline.decision_path, "lightweight_model")
        self.assertEqual(borderline.confidence_kind, "distilled_proba")
        self.assertTrue(borderline.confidence_calibrated)
        self.assertEqual(borderline.task_category, "creative_task")
        self.assertLess(borderline.decision_latency_ms, 100.0)

        # Vague underspecified prompt must abstain cleanly to router_fallback even with distilled weights loaded
        vague = eng.decide("do it", worker_mode="auto", requested_max_agents=4)
        self.assertTrue(vague.uncertain)
        self.assertTrue(vague.fallback_occurred)
        self.assertEqual(vague.decision_path, "router_fallback")

        # Missing weights path degrades gracefully to Stage C without crashing
        old_w = os.environ.get("PRISM_DISTILLED_DECISION_WEIGHTS")
        os.environ["PRISM_DISTILLED_DECISION_WEIGHTS"] = str(Path(self._tmp.name) / "missing_weights.npz")
        ddm.get_distilled_classifier().clear()
        try:
            st = ddm.get_distilled_classifier().get_status()
            self.assertFalse(st["available"])
            eng.clear_cache()
            degraded = eng.decide("Draft a concise release announcement without hype", worker_mode="auto")
            self.assertEqual(degraded.decision_path, "router_fallback")
        finally:
            if old_w is None:
                os.environ.pop("PRISM_DISTILLED_DECISION_WEIGHTS", None)
            else:
                os.environ["PRISM_DISTILLED_DECISION_WEIGHTS"] = old_w
            ddm.get_distilled_classifier().clear()

    def test_semantic_planner_works_without_pandas_sklearn_or_faiss(self):
        with mock.patch.dict(sys.modules, {"pandas": None, "sklearn": None, "faiss": None}):
            sys.modules.pop("model.Prismspace_model.semantic_model.retrieval_ranker", None)
            plan = model_inference.plan_swarm_tasks("compare samsung s25 and samsung s26", max_agents=4)
            self.assertEqual(plan["tab_mode"], "separate_tabs")
            self.assertEqual(len(plan["assignments"]), 4)

    def test_laya_weights_download_import_validation_and_delete_endpoints(self):
        import io
        import time
        import zipfile
        import numpy as np
        import distilled_decision_model as ddm

        # 1. List models endpoint returns curated catalog + distilled model info
        list_resp = self.client.get("/api/decision-engine/models")
        self.assertEqual(list_resp.status_code, 200)
        models_data = list_resp.json()
        catalog_ids = [c["id"] for c in models_data["catalog"]]
        self.assertIn("laya-typed-decisions", catalog_ids)
        self.assertIn("laya-multilingual", catalog_ids)
        self.assertIn("laya", catalog_ids)

        # 2. Import valid local checkpoint directory
        src_ckpt = Path(self._tmp.name) / "external-laya-src"
        src_ckpt.mkdir(parents=True, exist_ok=True)
        (src_ckpt / "config.json").write_text('{"model_type": "modernbert"}', encoding="utf-8")
        (src_ckpt / "model.safetensors").write_bytes(b"SAFETENSORS_TEST_BYTES")

        imp_dir_resp = self.client.post(
            "/api/decision-engine/import",
            json={"path": str(src_ckpt), "name": "imported-dir-test"},
        )
        self.assertEqual(imp_dir_resp.status_code, 200)
        imp_dir_json = imp_dir_resp.json()
        self.assertEqual(imp_dir_json["kind"], "checkpoint")
        self.assertTrue(Path(imp_dir_json["path"], "config.json").is_file())

        # Verify listed in custom_checkpoints and active when passed as checkpoint_path
        listed_after = self.client.get(
            "/api/decision-engine/models",
            params={"checkpoint_path": imp_dir_json["path"]},
        ).json()
        self.assertTrue(
            any(c["id"] == "imported-dir-test" and c["is_active"] for c in listed_after["custom_checkpoints"])
        )

        # Delete custom checkpoint cleanly
        del_resp = self.client.delete("/api/decision-engine/models/imported-dir-test")
        self.assertEqual(del_resp.status_code, 200)
        self.assertFalse(Path(imp_dir_json["path"]).exists())

        # 3. Zip import + zip-slip path traversal rejection
        good_zip = Path(self._tmp.name) / "good-ckpt.zip"
        with zipfile.ZipFile(good_zip, "w") as zf:
            zf.writestr("laya-bundle/config.json", '{"arch": "modernbert"}')
            zf.writestr("laya-bundle/model.safetensors", b"ZIP_WEIGHTS")
        zip_resp = self.client.post(
            "/api/decision-engine/import-upload",
            headers={"x-filename": "good-ckpt.zip", "x-model-name": "zip-ckpt"},
            content=good_zip.read_bytes(),
        )
        self.assertEqual(zip_resp.status_code, 200)
        self.assertEqual(zip_resp.json()["kind"], "checkpoint")
        self.assertEqual(zip_resp.json()["name"], "zip-ckpt")
        self.client.delete("/api/decision-engine/models/zip-ckpt")

        bad_zip_buf = io.BytesIO()
        with zipfile.ZipFile(bad_zip_buf, "w") as zf:
            zf.writestr("../../evil.txt", "pwned")
        bad_zip_resp = self.client.post(
            "/api/decision-engine/import-upload",
            headers={"x-filename": "evil.zip"},
            content=bad_zip_buf.getvalue(),
        )
        self.assertEqual(bad_zip_resp.status_code, 400)

        # 4. Distilled .npz weights import + reset + invalid array rejection
        custom_npz_buf = io.BytesIO()
        np.savez_compressed(
            custom_npz_buf,
            W_cat=np.zeros((ddm.TOTAL_DIM, len(ddm.TASK_CATEGORIES)), dtype=np.float32),
            b_cat=np.zeros((len(ddm.TASK_CATEGORIES),), dtype=np.float32),
            W_comp=np.zeros((ddm.TOTAL_DIM, 5), dtype=np.float32),
            b_comp=np.zeros((5,), dtype=np.float32),
            W_bin=np.zeros((ddm.TOTAL_DIM, 4), dtype=np.float32),
            b_bin=np.zeros((4,), dtype=np.float32),
            W_retry=np.zeros((ddm.TOTAL_DIM, len(ddm.RETRY_RECOMMENDATIONS)), dtype=np.float32),
            b_retry=np.zeros((len(ddm.RETRY_RECOMMENDATIONS),), dtype=np.float32),
            T_cat=np.array(1.0, dtype=np.float32),
            meta_json=np.array('{"calibrated": true, "calibrated_threshold": 0.42}'),
        )
        npz_resp = self.client.post(
            "/api/decision-engine/import-upload",
            headers={"x-filename": "fast-custom.npz", "x-model-name": "fast-custom"},
            content=custom_npz_buf.getvalue(),
        )
        self.assertEqual(npz_resp.status_code, 200)
        self.assertEqual(npz_resp.json()["kind"], "distilled")
        self.assertTrue(npz_resp.json()["status"]["is_custom"])

        # Reset reverts cleanly to built-in weights
        reset_resp = self.client.post("/api/decision-engine/distilled/reset")
        self.assertEqual(reset_resp.status_code, 200)
        self.assertFalse(reset_resp.json()["is_custom"])
        self.client.delete("/api/decision-engine/models/fast-custom")

        # Malformed .npz rejected cleanly
        bad_npz_buf = io.BytesIO()
        np.savez_compressed(bad_npz_buf, bogus=np.array([1, 2, 3]))
        bad_npz_resp = self.client.post(
            "/api/decision-engine/import-upload",
            headers={"x-filename": "bad.npz"},
            content=bad_npz_buf.getvalue(),
        )
        self.assertEqual(bad_npz_resp.status_code, 400)

        # 5. Mocked Hugging Face checkpoint download end-to-end
        class _FakeStreamResp:
            status_code = 200
            is_success = True

            def __init__(self, payload: bytes):
                self._payload = payload

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def aiter_bytes(self, chunk_size=262144):
                yield self._payload

        class _FakeResp:
            def __init__(self, status_code=200, json_data=None, headers=None):
                self.status_code = status_code
                self.is_success = 200 <= status_code < 300
                self._json = json_data
                self.headers = headers or {}

            def json(self):
                return self._json

        class _FakeAsyncClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url, **kwargs):
                return _FakeResp(
                    200,
                    json_data=[
                        {"type": "file", "path": "config.json", "size": 25},
                        {"type": "file", "path": "model.safetensors", "size": 16},
                    ],
                )

            def stream(self, method, url, **kwargs):
                if url.endswith("config.json"):
                    return _FakeStreamResp(b'{"model_type":"modernbert"}')
                return _FakeStreamResp(b"HF_SAFETENSORS_8")

        with mock.patch("typed_decision_adapter.httpx.AsyncClient", _FakeAsyncClient):
            dl_start = self.client.post(
                "/api/decision-engine/download",
                json={"model_id": "laya-typed-decisions"},
            )
            self.assertEqual(dl_start.status_code, 200)
            job_id = dl_start.json()["job_id"]
            job_data = None
            for _ in range(30):
                job_data = self.client.get(f"/api/decision-engine/download/{job_id}").json()
                if job_data.get("done"):
                    break
                time.sleep(0.05)
            self.assertIsNotNone(job_data)
            self.assertEqual(job_data["status"], "completed")
            self.assertTrue(Path(job_data["checkpoint_path"], "model.safetensors").is_file())
            self.client.delete("/api/decision-engine/models/laya-typed-decisions")


if __name__ == "__main__":
    unittest.main()
