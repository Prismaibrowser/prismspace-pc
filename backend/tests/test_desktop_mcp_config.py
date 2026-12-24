import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop_mcp_config import normalize_desktop_mcp_servers


class DesktopMcpConfigTests(unittest.TestCase):
    def test_desktop_uses_builtin_tools_without_node_commands(self):
        source = {
            "github": {"transport": "stdio", "command": "npx", "args": ["-y", "pkg"]},
            "gmail": {"transport": "stdio", "command": "python", "args": ["google_oauth.py"]},
            "terminal": {"transport": "in-process", "command": "internal", "args": []},
        }
        result = normalize_desktop_mcp_servers(source, True)
        self.assertEqual(result["github"], {"transport": "in-process", "command": "internal", "args": []})
        self.assertEqual(result["gmail"]["command"], "internal")
        self.assertEqual(result["terminal"], source["terminal"])
        self.assertEqual(source["github"]["command"], "npx")

    def test_web_configuration_is_preserved(self):
        source = {"github": {"transport": "stdio", "command": "npx", "args": ["-y", "pkg"]}}
        self.assertEqual(normalize_desktop_mcp_servers(source, False), source)


if __name__ == "__main__":
    unittest.main()
