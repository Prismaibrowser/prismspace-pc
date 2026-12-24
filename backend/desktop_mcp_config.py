# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""Desktop MCP metadata for built-in Python tool implementations."""

from __future__ import annotations

from copy import deepcopy

BUILT_IN_TOOLS = {"google_drive", "gmail", "github", "filesystem", "browser"}


def normalize_desktop_mcp_servers(mcp_servers: dict, desktop_mode: bool) -> dict:
    result = deepcopy(mcp_servers)
    if not desktop_mode:
        return result
    for name in BUILT_IN_TOOLS:
        config = result.get(name)
        if not isinstance(config, dict):
            continue
        if config.get("command") in {"npx", "python", "python3"}:
            config["transport"] = "in-process"
            config["command"] = "internal"
            config["args"] = []
    return result
