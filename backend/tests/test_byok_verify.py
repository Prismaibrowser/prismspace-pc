# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for /api/byok/verify in the desktop/bridge FastAPI backend."""

from __future__ import annotations

import importlib
import importlib.util
import os
import pathlib
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _load_backend_app():
    if "langgraph_swarm" in sys.modules:
        importlib.reload(sys.modules["langgraph_swarm"])
    spec = importlib.util.spec_from_file_location("muliti_agent_byok_test", BACKEND_DIR / "muliti-agent.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class ByokVerifyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._prev_data_dir = os.environ.get("PRISM_DATA_DIR")
        cls._tmp = tempfile.TemporaryDirectory()
        os.environ["PRISM_DATA_DIR"] = cls._tmp.name
        cls.app_mod = _load_backend_app()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()
        if cls._prev_data_dir is None:
            os.environ.pop("PRISM_DATA_DIR", None)
        else:
            os.environ["PRISM_DATA_DIR"] = cls._prev_data_dir
        if "langgraph_swarm" in sys.modules:
            importlib.reload(sys.modules["langgraph_swarm"])

    def test_verify_nvidia_success_and_network_error(self) -> None:
        class OkAsyncClient:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url, headers=None, params=None):
                return SimpleNamespace(
                    is_success=True,
                    status_code=200,
                    content=b'{"data":[]}',
                    json=lambda: {"data": []},
                )

        class FailAsyncClient:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url, headers=None, params=None):
                raise httpx.ConnectError("unreachable")

        with TestClient(self.app_mod.app) as client:
            with patch.object(self.app_mod.httpx, "AsyncClient", OkAsyncClient):
                ok_res = client.post(
                    "/api/byok/verify",
                    json={"provider": "nvidia", "apiKey": "test-key"},
                )
            self.assertEqual(ok_res.status_code, 200)
            self.assertTrue(ok_res.json()["valid"])

            with patch.object(self.app_mod.httpx, "AsyncClient", FailAsyncClient):
                err_res = client.post(
                    "/api/byok/verify",
                    json={"provider": "nvidia", "apiKey": "test-key"},
                )
            self.assertEqual(err_res.status_code, 502)
            self.assertFalse(err_res.json()["valid"])


if __name__ == "__main__":
    unittest.main()
