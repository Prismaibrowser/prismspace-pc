import asyncio
import importlib
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient


class ExecutionPlanTests(unittest.TestCase):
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
        cls.exec_mod = importlib.import_module("execution_plan")
        cls.lg_mod = importlib.import_module("langgraph_swarm")
        spec = importlib.util.spec_from_file_location(
            "prismspace_backend_plan_test", backend_dir / "muliti-agent.py"
        )
        assert spec and spec.loader
        cls.backend_mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.backend_mod
        spec.loader.exec_module(cls.backend_mod)
        cls.client = TestClient(cls.backend_mod.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()
        if cls._prev_data_dir is None:
            os.environ.pop("PRISM_DATA_DIR", None)
        else:
            os.environ["PRISM_DATA_DIR"] = cls._prev_data_dir

    def test_build_and_transition_execution_plan_steps(self):
        sem_plan = {
            "tab_mode": "separate_tabs",
            "comparative": True,
            "assignments": [
                {"worker": "Agent-A", "role": "Navigator", "subtask": "Independently search and gather verified facts for 'Samsung S25'"},
                {"worker": "Agent-B", "role": "Analyst", "subtask": "Separately search and gather verified facts for 'Samsung S26'"},
                {"worker": "Agent-C", "role": "MCP Manager", "subtask": "Check configured MCP connections and gather extra specs"},
                {"worker": "Agent-D", "role": "Verifier", "subtask": "Verify findings across workers"},
            ],
        }
        steps = self.exec_mod.build_initial_execution_plan(
            "compare Samsung S25 and Samsung S26",
            4,
            sem_plan,
            plan_completed=True,
        )
        self.assertEqual([s["id"] for s in steps], ["step-plan", "step-worker-a", "step-worker-b", "step-worker-c", "step-verify"])
        self.assertEqual(steps[0]["status"], "done")
        self.assertTrue(all(s["status"] == "pending" for s in steps[1:]))
        self.assertFalse(any("Primary Objective:" in s["title"] for s in steps))

        # Parallel step transitions update each worker independently
        steps = self.exec_mod.update_plan_step(steps, step_id="step-worker-a", worker="Agent-A", status="in_progress")
        steps = self.exec_mod.update_plan_step(steps, step_id="step-worker-b", worker="Agent-B", status="in_progress")
        steps = self.exec_mod.update_plan_step(steps, step_id="step-worker-a", worker="Agent-A", status="done")
        by_id = {s["id"]: s for s in steps}
        self.assertEqual(by_id["step-worker-a"]["status"], "done")
        self.assertEqual(by_id["step-worker-b"]["status"], "in_progress")
        self.assertEqual(by_id["step-verify"]["status"], "pending")

        done_steps = self.exec_mod.finalize_plan_steps(steps, "completed")
        self.assertTrue(all(s["status"] == "done" for s in done_steps))

        prompt_block = self.exec_mod.format_plan_prompt_block(steps, worker="Agent-B")
        self.assertIn("## Execution Plan", prompt_block)
        self.assertIn("<-- YOUR STEP", prompt_block)

    def test_langgraph_passes_plan_to_workers_and_tracks_live_states(self):
        snapshots: list[list[dict]] = []
        current_steps: list[dict] = []
        seen_objectives: dict[str, str] = {}
        observed_during_ab: list[tuple[str, str]] = []

        def plan_fn(obj: str, max_agents: int) -> dict:
            return {
                "tab_mode": "separate_tabs",
                "comparative": True,
                "reason": "Comparative objective",
                "assignments": [
                    {"worker": "Agent-A", "role": "Navigator", "subtask": "Research option Alpha"},
                    {"worker": "Agent-B", "role": "Analyst", "subtask": "Research option Beta"},
                    {"worker": "Agent-C", "role": "MCP Manager", "subtask": "Gather supporting context"},
                    {"worker": "Agent-D", "role": "Verifier", "subtask": "Verify final comparison"},
                ],
                "semantic_model": {"backend": "test", "index_vectors": 1},
            }

        def on_plan_fn(aid: str, steps: list[dict]) -> None:
            current_steps[:] = [dict(s) for s in steps]
            snapshots.append([dict(s) for s in current_steps])

        def on_step_fn(aid: str, step_id, worker, status: str, detail=None) -> None:
            updated = self.exec_mod.update_plan_step(
                current_steps,
                step_id=step_id,
                worker=worker,
                status=status,
                detail=detail,
            )
            current_steps[:] = updated
            snapshots.append([dict(s) for s in current_steps])

        async def run_worker_fn(aid: str, *, worker: str, worker_objective: str, **kwargs) -> str:
            seen_objectives[worker] = worker_objective
            if worker == "Agent-A":
                # Observe live statuses while parallel execution is active
                observed_during_ab.extend((s["id"], s["status"]) for s in current_steps)
            return f"{worker} completed step with verified details."

        outcome = asyncio.run(
            self.lg_mod.run_or_resume_swarm_graph(
                agent_id="test-exec-plan-run",
                initial_state={
                    "agent_id": "test-exec-plan-run",
                    "objective": "compare Alpha and Beta",
                    "provider": "nvidia",
                    "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
                    "max_agents": 4,
                    "human_in_loop": False,
                    "execution_plan": [],
                    "is_followup": False,
                    "retry_count": 0,
                    "validation_passed": False,
                },
                plan_fn=plan_fn,
                init_browser_fn=lambda *a, **kw: None,
                get_browser_state_fn=lambda aid: {},
                run_single_fn=lambda aid: asyncio.sleep(0, result="Single done"),
                run_worker_fn=run_worker_fn,
                log_fn=lambda aid, msg: None,
                on_status_fn=lambda aid, st, node, extra: None,
                on_plan_fn=on_plan_fn,
                on_step_fn=on_step_fn,
            )
        )

        final_plan = outcome["state"]["execution_plan"]
        self.assertTrue(all(s["status"] == "done" for s in final_plan))
        for worker in ("Agent-A", "Agent-B", "Agent-C", "Agent-D"):
            self.assertIn("## Execution Plan", seen_objectives[worker])
            self.assertIn(f"({worker}) <-- YOUR STEP", seen_objectives[worker])
        # Plan step was done and verification was still pending while workers ran
        obs_map = dict(observed_during_ab)
        self.assertEqual(obs_map.get("step-plan"), "done")
        self.assertEqual(obs_map.get("step-verify"), "pending")

    def test_followup_merge_keeps_done_steps_and_adds_new_round(self):
        initial = self.exec_mod.build_initial_execution_plan("build weather app", 2, None, plan_completed=True)
        initial = self.exec_mod.finalize_plan_steps(initial, "completed")
        merged = self.exec_mod.merge_followup_execution_plan(initial, "add dark mode toggle", 2, None)
        self.assertEqual(len(merged), len(initial) * 2)
        self.assertTrue(all(s["status"] == "done" for s in merged[: len(initial)]))
        self.assertEqual(merged[len(initial)]["status"], "in_progress")
        self.assertIn("dark mode", merged[len(initial)]["title"].lower())
