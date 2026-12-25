import asyncio
import importlib
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient


class BackendLogsAndStopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._prev_data_dir = os.environ.get("PRISM_DATA_DIR")
        cls._tmp = tempfile.TemporaryDirectory()
        os.environ["PRISM_DATA_DIR"] = cls._tmp.name
        backend_dir = Path(__file__).resolve().parents[1]
        if str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))
        if "langgraph_swarm" in sys.modules:
            importlib.reload(sys.modules["langgraph_swarm"])
        spec = importlib.util.spec_from_file_location(
            "prismspace_backend_test", backend_dir / "muliti-agent.py"
        )
        assert spec and spec.loader
        cls.mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.mod
        spec.loader.exec_module(cls.mod)
        cls.client = TestClient(cls.mod.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()
        if cls._prev_data_dir is None:
            os.environ.pop("PRISM_DATA_DIR", None)
        else:
            os.environ["PRISM_DATA_DIR"] = cls._prev_data_dir

    def test_logs_snapshot_and_format_json_return_json(self):
        agent_id = "test-logs-agent"
        self.mod._agents[agent_id] = {
            "id": agent_id,
            "objective": "Test logs",
            "model": "test",
            "provider": "nvidia",
            "max_agents": 1,
            "human_in_loop": False,
            "status": "running",
            "created_at": "2026-12-24T00:00:00",
            "updated_at": "2026-12-24T00:00:00",
            "result": None,
            "approved": None,
            "resumable": False,
        }
        self.mod._logs[agent_id] = ["[00:00:01] line one", "[00:00:02] line two"]

        snap = self.client.get(f"/api/agents/{agent_id}/logs/snapshot?since=0")
        self.assertEqual(snap.status_code, 200)
        self.assertEqual(len(snap.json()["entries"]), 2)
        self.assertFalse(snap.json()["done"])

        compat = self.client.get(f"/api/agents/{agent_id}/logs?format=json&since=1")
        self.assertEqual(compat.status_code, 200)
        self.assertEqual(
            compat.json()["entries"], [{"index": 1, "line": "[00:00:02] line two"}]
        )

    def test_stop_endpoint_marks_running_agent_cancelled_and_resumable(self):
        agent_id = "test-stop-agent"
        self.mod._agents[agent_id] = {
            "id": agent_id,
            "objective": "Test stop",
            "model": "test",
            "provider": "nvidia",
            "max_agents": 1,
            "human_in_loop": False,
            "status": "running",
            "created_at": "2026-12-24T00:00:00",
            "updated_at": "2026-12-24T00:00:00",
            "result": None,
            "approved": None,
            "resumable": False,
        }
        self.mod._logs[agent_id] = []

        res = self.client.post(f"/api/agents/{agent_id}/stop")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["status"], "cancelled")
        self.assertTrue(body["resumable"])
        self.assertTrue(
            any("Stop requested by operator" in line for line in self.mod._logs[agent_id])
        )

    def test_stop_endpoint_cancels_active_asyncio_task(self):
        agent_id = "test-stop-task-agent"
        self.mod._agents[agent_id] = {
            "id": agent_id,
            "objective": "Test task cancel",
            "model": "test",
            "provider": "nvidia",
            "max_agents": 1,
            "human_in_loop": False,
            "status": "running",
            "created_at": "2026-12-24T00:00:00",
            "updated_at": "2026-12-24T00:00:00",
            "result": None,
            "approved": None,
            "resumable": False,
        }
        self.mod._logs[agent_id] = []

        async def _verify():
            async def sleeper():
                await asyncio.sleep(30)

            task = self.mod._start_agent_task(agent_id, sleeper())
            self.assertIn(agent_id, self.mod._active_run_tasks)
            result = await self.mod.stop_agent(agent_id)
            await asyncio.sleep(0)
            self.assertTrue(task.cancelled())
            self.assertEqual(result["status"], "cancelled")

        asyncio.run(_verify())

    def test_reply_while_running_continues_same_agent_run(self):
        agent_id = "test-midrun-reply-agent"
        self.mod._agents[agent_id] = {
            "id": agent_id,
            "objective": "Initial task",
            "model": "test",
            "provider": "nvidia",
            "max_agents": 1,
            "human_in_loop": False,
            "status": "running",
            "created_at": "2026-12-25T00:00:00",
            "updated_at": "2026-12-25T00:00:00",
            "result": None,
            "approved": None,
            "resumable": False,
        }
        self.mod._logs[agent_id] = []

        async def _verify():
            async def sleeper():
                await asyncio.sleep(30)

            old_task = self.mod._start_agent_task(agent_id, sleeper())
            old_gen = self.mod._run_generations[agent_id]

            # Patch _run_hive_agent so the new task finishes immediately without hitting an LLM
            async def noop_run(*_args, **_kwargs):
                return None

            orig = self.mod._run_hive_agent
            self.mod._run_hive_agent = noop_run
            try:
                body = self.mod.ReplyAgentRequest(message="Refine while running")
                updated = await self.mod.reply_to_agent(agent_id, body, background_tasks=None)
                await asyncio.sleep(0)
                self.assertTrue(old_task.cancelled())
                self.assertEqual(updated["id"], agent_id)
                self.assertGreater(self.mod._run_generations[agent_id], old_gen)
                self.assertTrue(
                    any("Operator follow-up: Refine while running" in line for line in self.mod._logs[agent_id])
                )
            finally:
                self.mod._run_hive_agent = orig

        asyncio.run(_verify())


if __name__ == "__main__":
    unittest.main()
