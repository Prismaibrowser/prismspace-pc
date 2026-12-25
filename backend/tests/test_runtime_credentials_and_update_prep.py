import importlib
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient


class RuntimeCredentialsAndUpdatePrepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._prev_data_dir = os.environ.get("PRISM_DATA_DIR")
        cls._prev_desktop_mode = os.environ.get("PRISM_DESKTOP_MODE")
        cls._prev_groq = os.environ.get("GROQ_API_KEY")
        cls._tmp = tempfile.TemporaryDirectory()
        os.environ["PRISM_DATA_DIR"] = cls._tmp.name
        os.environ["PRISM_DESKTOP_MODE"] = "1"
        backend_dir = Path(__file__).resolve().parents[1]
        if str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))
        if "langgraph_swarm" in sys.modules:
            importlib.reload(sys.modules["langgraph_swarm"])
        spec = importlib.util.spec_from_file_location(
            "prismspace_backend_creds_test", backend_dir / "muliti-agent.py"
        )
        assert spec and spec.loader
        cls.mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.mod
        spec.loader.exec_module(cls.mod)
        cls.client = TestClient(cls.mod.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()
        for key, prev in (
            ("PRISM_DATA_DIR", cls._prev_data_dir),
            ("PRISM_DESKTOP_MODE", cls._prev_desktop_mode),
            ("GROQ_API_KEY", cls._prev_groq),
        ):
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev

    def test_runtime_credentials_updates_and_clears_memory_only(self):
        os.environ["PRISM_DESKTOP_MODE"] = "1"
        res = self.client.post(
            "/api/internal/runtime-credentials",
            json={"env_key": "GROQ_API_KEY", "value": "gsk_test_runtime_value"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(os.environ.get("GROQ_API_KEY"), "gsk_test_runtime_value")

        # Never written into settings.json or secure_settings.db by this endpoint
        self.assertFalse((Path(self._tmp.name) / "secure_settings.db").exists())

        res_del = self.client.post(
            "/api/internal/runtime-credentials",
            json={"env_key": "GROQ_API_KEY", "remove": True},
        )
        self.assertEqual(res_del.status_code, 200)
        self.assertIsNone(os.environ.get("GROQ_API_KEY"))

        bad = self.client.post(
            "/api/internal/runtime-credentials",
            json={"env_key": "UNSUPPORTED_KEY", "value": "abc"},
        )
        self.assertEqual(bad.status_code, 400)

    def test_prepare_update_cancels_active_runs_and_preserves_db(self):
        agent_id = "test-update-prep-run"
        self.mod._agents[agent_id] = {
            "id": agent_id,
            "objective": "Active run before update",
            "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
            "provider": "nvidia",
            "max_agents": 1,
            "human_in_loop": False,
            "status": "running",
            "created_at": "2026-12-25T10:00:00",
            "updated_at": "2026-12-25T10:00:00",
            "result": None,
            "approved": True,
            "resumable": False,
            "graph_node": "single_worker",
        }
        self.mod.save_run_record(self.mod._agents[agent_id])

        res = self.client.post("/api/system/prepare-update")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.mod._agents[agent_id]["status"], "cancelled")
        self.assertTrue(self.mod._agents[agent_id]["resumable"])
        self.assertTrue((Path(self._tmp.name) / ".swarm_runs.db").exists())
