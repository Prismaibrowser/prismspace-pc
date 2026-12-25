import importlib
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import model_inference  # noqa: E402


class AutoSizingAndRiskApprovalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._prev_data_dir = os.environ.get("PRISM_DATA_DIR")
        os.environ["PRISM_DATA_DIR"] = cls._tmp.name
        if "langgraph_swarm" in sys.modules:
            importlib.reload(sys.modules["langgraph_swarm"])
        spec = importlib.util.spec_from_file_location(
            "prismspace_auto_approval_test", BACKEND_DIR / "muliti-agent.py"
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
        cls._tmp.cleanup()

    def test_auto_worker_sizing_adapts_1_to_4_by_prompt(self):
        simple = model_inference.analyze_request("What is the capital of France?")
        self.assertEqual(simple.recommended_workers, 1)
        self.assertEqual(len(simple.worker_assignments), 1)
        self.assertFalse(simple.approval_required)

        two_step = model_inference.analyze_request(
            "Open https://example.com and extract the main headings"
        )
        self.assertEqual(two_step.recommended_workers, 2)
        self.assertEqual(len(two_step.worker_assignments), 2)

        three_step = model_inference.analyze_request(
            "Search NVIDIA NIM pricing online and check my GitHub repo issues"
        )
        self.assertEqual(three_step.recommended_workers, 3)
        self.assertEqual(len(three_step.worker_assignments), 3)

        compare = model_inference.analyze_request(
            "Compare Samsung S25 Ultra vs iPhone 16 Pro Max specs and battery life"
        )
        self.assertEqual(compare.recommended_workers, 4)
        self.assertEqual(len(compare.worker_assignments), 4)
        self.assertEqual(compare.recommended_tab_mode, "separate_tabs")

    def test_risk_approval_ignores_safe_keywords_and_flags_real_risk(self):
        for safe_prompt in (
            "Research Python agent skills and best practices",
            "Build a responsive password generator web app",
            "Compare S25 and S26 cameras",
        ):
            with self.subTest(prompt=safe_prompt):
                res = model_inference.analyze_request(safe_prompt)
                self.assertFalse(res.approval_required)

        for risky_prompt in (
            "Delete all files in the project directory",
            "Send an email to team@example.com with the summary",
            "Run rm -rf /tmp/build-cache on the host",
        ):
            with self.subTest(prompt=risky_prompt):
                res = model_inference.analyze_request(risky_prompt)
                self.assertTrue(res.approval_required)
                self.assertTrue(bool(res.approval_reason))

    def test_create_agent_respects_auto_mode_and_risk_only_hitl(self):
        async def noop_run(*_args, **_kwargs):
            return None

        orig = self.mod._run_hive_agent
        self.mod._run_hive_agent = noop_run
        try:
            safe_resp = self.client.post(
                "/api/agents",
                json={
                    "objective": "What is the capital of Japan?",
                    "worker_mode": "auto",
                    "max_agents": 4,
                    "human_in_loop": False,
                },
            )
            self.assertEqual(safe_resp.status_code, 201)
            safe_data = safe_resp.json()
            self.assertEqual(safe_data["max_agents"], 1)
            self.assertFalse(safe_data["human_in_loop"])

            risky_resp = self.client.post(
                "/api/agents",
                json={
                    "objective": "Delete all files in /tmp/testdir",
                    "worker_mode": "auto",
                    "max_agents": 4,
                    "human_in_loop": False,
                },
            )
            self.assertEqual(risky_resp.status_code, 201)
            risky_data = risky_resp.json()
            self.assertTrue(risky_data["human_in_loop"])
        finally:
            self.mod._run_hive_agent = orig

    def test_tool_requires_approval_matrix(self):
        self.assertFalse(self.mod._tool_requires_approval("browser_navigate", {"url": "https://example.com"}))
        self.assertFalse(self.mod._tool_requires_approval("workspace_write_file", {"path": "app.py"}))
        self.assertTrue(self.mod._tool_requires_approval("delete_file", {"path": "important.txt"}))
        self.assertTrue(self.mod._tool_requires_approval("send_email", {"to": "a@example.com"}))
        self.assertTrue(self.mod._tool_requires_approval("terminal", {"command": "rm -rf build"}))
        self.assertFalse(self.mod._tool_requires_approval("terminal", {"command": "ls -la"}))


if __name__ == "__main__":
    unittest.main()
