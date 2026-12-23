import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.backup_snapshot import snapshot
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


class BackupSnapshot(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source"
        self.restored = self.root / "restored"
        self.restored.mkdir(mode=0o700)
        self.target = self.restored / "memory.sqlite3"
        self.memory = Memory(self.source, HashFixture())
        self.addCleanup(self.memory.close)

    def test_pins_active_wal_revision_and_restores_exact_original(self):
        first = self.memory.ingest("Fictional gate name: Kék-híd.", "test")
        # A concurrent write begins after the read view has been pinned.
        real_connect = sqlite3.connect
        owner = self.memory

        class ReadConnection(sqlite3.Connection):
            def backup(self, *args, **kwargs):
                owner.ingest("Later fictional gate name: Blue gate.", "test")
                return super().backup(*args, **kwargs)

        def connect(path, *args, **kwargs):
            if kwargs.get("uri"):
                kwargs["factory"] = ReadConnection
            return real_connect(path, *args, **kwargs)

        with patch("scripts.backup_snapshot.sqlite3.connect", side_effect=connect):
            result = snapshot(self.source, self.target)
        self.assertEqual(result["revision"], 1)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.restored.iterdir()), [self.target])
        restored = Memory(self.restored, HashFixture())
        self.addCleanup(restored.close)
        self.assertEqual(restored.source(first["id"])["sources"][0]["content"], "Fictional gate name: Kék-híd.")
        self.assertEqual(restored.db.execute("SELECT count(*) FROM node").fetchone()[0], 1)
        self.assertEqual(self.memory.db.execute("SELECT count(*) FROM node").fetchone()[0], 2)

    def test_existing_destination_or_link_is_never_replaced(self):
        self.target.write_text("untouched")
        with self.assertRaises(FileExistsError):
            snapshot(self.source, self.target)
        self.assertEqual(self.target.read_text(), "untouched")
        dangling = self.restored / "dangling"
        dangling.symlink_to(self.restored / "missing")
        with self.assertRaises(FileExistsError):
            snapshot(self.source, dangling)
        self.assertTrue(dangling.is_symlink())

    def test_private_destination_and_regular_source_are_required(self):
        public = self.root / "public"
        public.mkdir(mode=0o755)
        with self.assertRaises(ValueError):
            snapshot(self.source, public / "snapshot")
        other = self.root / "linked-db"
        other.mkdir(mode=0o700)
        (other / "memory.sqlite3").symlink_to(self.source / "memory.sqlite3")
        with self.assertRaises(ValueError):
            snapshot(other, self.target)
        self.assertFalse(self.target.exists())

    def test_racer_cannot_be_overwritten(self):
        real_link = os.link

        def race(staged, target, **kwargs):
            target.write_bytes(b"racer")
            return real_link(staged, target, **kwargs)

        with patch("scripts.backup_snapshot.os.link", side_effect=race), self.assertRaises(FileExistsError):
            snapshot(self.source, self.target)
        self.assertEqual(self.target.read_bytes(), b"racer")
        self.assertEqual(list(self.restored.iterdir()), [self.target])

    def test_timeout_never_publishes(self):
        with patch("scripts.backup_snapshot.time.monotonic", side_effect=[0, 60]), self.assertRaises(TimeoutError):
            snapshot(self.source, self.target)
        self.assertEqual(list(self.restored.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
