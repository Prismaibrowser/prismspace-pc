import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from oauth_state import consume_state, create_state


class OAuthStateTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "oauth.db"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_state_is_random_and_consumed_once(self):
        first = create_state(self.database, "google")
        second = create_state(self.database, "google")

        self.assertNotEqual(first, second)
        self.assertGreaterEqual(len(first), 40)
        self.assertTrue(consume_state(self.database, "google", first))
        self.assertFalse(consume_state(self.database, "google", first))

    def test_state_is_bound_to_provider(self):
        state = create_state(self.database, "google")

        self.assertFalse(consume_state(self.database, "github", state))
        self.assertTrue(consume_state(self.database, "google", state))

    def test_state_expires(self):
        with patch("oauth_state.time.time", return_value=1_000):
            state = create_state(self.database, "github")

        with patch("oauth_state.time.time", return_value=1_601):
            self.assertFalse(consume_state(self.database, "github", state))

    def test_empty_state_is_rejected(self):
        self.assertFalse(consume_state(self.database, "google", ""))


if __name__ == "__main__":
    unittest.main()
