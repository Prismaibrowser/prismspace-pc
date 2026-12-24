import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from legacy_data_migration import MigrationError, import_database


class LegacyDataMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_db(self, path: Path, statements: list[tuple[str, tuple]]):
        connection = sqlite3.connect(path)
        try:
            for statement, values in statements:
                connection.execute(statement, values)
            connection.commit()
        finally:
            connection.close()

    def test_merges_rows_without_overwriting_and_creates_backup(self):
        source = self.root / "legacy.db"
        target = self.root / "active.db"
        self.make_db(source, [
            ("CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT NOT NULL)", ()),
            ("INSERT INTO notes VALUES (?, ?)", (1, "legacy wins only if missing")),
            ("INSERT INTO notes VALUES (?, ?)", (2, "legacy row")),
        ])
        self.make_db(target, [
            ("CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT NOT NULL)", ()),
            ("INSERT INTO notes VALUES (?, ?)", (1, "active row")),
        ])

        result = import_database(source, target)
        self.assertEqual(result["rowsImported"], 1)
        self.assertTrue((self.root / result["backup"]).is_file())
        connection = sqlite3.connect(target)
        try:
            rows = connection.execute("SELECT id, text FROM notes ORDER BY id").fetchall()
        finally:
            connection.close()
        self.assertEqual(rows, [(1, "active row"), (2, "legacy row")])

    def test_rejects_missing_legacy_encryption_key_without_mutation(self):
        source = self.root / "user_tokens.db"
        target = self.root / "active.db"
        self.make_db(source, [
            ("CREATE TABLE user_tokens (user_id TEXT PRIMARY KEY, email TEXT, access_enc TEXT, refresh_enc TEXT, expiry INTEGER)", ()),
            ("INSERT INTO user_tokens VALUES (?, ?, ?, ?, ?)", ("u1", "u@example.com", "encrypted", "", 0)),
        ])
        with self.assertRaisesRegex(MigrationError, "previous FERNET_KEY"):
            import_database(source, target)
        self.assertFalse(target.exists())

    @unittest.skipUnless(importlib.util.find_spec("cryptography"), "cryptography is installed in desktop builds")
    def test_reencrypts_oauth_tokens_with_new_key(self):
        from cryptography.fernet import Fernet

        source = self.root / "user_tokens.db"
        target = self.root / "active.db"
        old_key = Fernet.generate_key()
        new_key = Fernet.generate_key()
        encrypted = Fernet(old_key).encrypt(b"oauth-access-token").decode()
        self.make_db(source, [
            ("CREATE TABLE user_tokens (user_id TEXT PRIMARY KEY, email TEXT, access_enc TEXT, refresh_enc TEXT, expiry INTEGER)", ()),
            ("INSERT INTO user_tokens VALUES (?, ?, ?, ?, ?)", ("u1", "u@example.com", encrypted, "", 123)),
        ])

        import_database(source, target, old_key.decode(), new_key.decode())
        connection = sqlite3.connect(target)
        try:
            stored = connection.execute("SELECT access_enc FROM user_tokens WHERE user_id='u1'").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(Fernet(new_key).decrypt(stored.encode()), b"oauth-access-token")
        with self.assertRaises(Exception):
            Fernet(old_key).decrypt(stored.encode())


if __name__ == "__main__":
    unittest.main()
