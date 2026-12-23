from contextlib import closing
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.backup_snapshot import snapshot
from scripts.restore_snapshot import prepare_restore
from ulm_mcp.encoder import HashFixture
from ulm_mcp.storage import Memory


class RecoveryCopy(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.source, self.backup_dir, self.target = (root / n for n in ("source", "backup", "target"))
        for directory in (self.source, self.backup_dir, self.target):
            directory.mkdir(mode=0o700)
        self.memory = Memory(self.source, HashFixture())
        self.addCleanup(self.memory.close)
        self.row = self.memory.ingest("Kitalált döntés: a kék kapu marad.", "synthetic")
        self.space = HashFixture.space
        self.backup = self.backup_dir / "checkpoint.sqlite3"
        self.receipt = snapshot(self.source, self.backup)

    def test_exact_restore_and_no_overwrite(self):
        contents = self.backup.read_bytes()
        restored = prepare_restore(self.backup, self.target, expected_space=self.space)
        self.assertEqual(restored, self.receipt)
        self.assertEqual(self.backup.read_bytes(), contents)
        self.assertEqual(list(self.backup_dir.iterdir()), [self.backup])
        file = self.target / "memory.sqlite3"
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            prepare_restore(self.backup, self.target, expected_space=self.space)
        new = Memory(self.target, HashFixture())
        self.addCleanup(new.close)
        self.assertEqual(new.source(self.row["id"])["sources"][0]["content"],
                         "Kitalált döntés: a kék kapu marad.")

    def test_wrong_space_never_publishes(self):
        with self.assertRaisesRegex(ValueError, "Embedding space"):
            prepare_restore(self.backup, self.target, expected_space="other-space")
        self.assertEqual(list(self.target.iterdir()), [])

    def test_unrelated_database_with_matching_metadata_is_refused(self):
        other = self.backup_dir / "unrelated.sqlite3"
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            db.executemany("INSERT INTO meta VALUES (?, ?)", [("space", self.space), ("revision", "1")])
        other.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "missing current"):
            prepare_restore(other, self.target, expected_space=self.space)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_busy_or_untrusted_inputs_refused(self):
        live = self.source / "memory.sqlite3"
        for backup in [live, self.backup.with_name("link")]:
            if backup != live:
                backup.symlink_to(self.backup)
            with self.assertRaises(ValueError):
                prepare_restore(backup, self.target, expected_space=self.space)
        sidecar = self.backup.with_name(self.backup.name + "-journal")
        sidecar.symlink_to(self.target / "nonexistent")
        with self.assertRaisesRegex(ValueError, "sidecars"):
            prepare_restore(self.backup, self.target, expected_space=self.space)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_corrupted_input_and_late_source_change(self):
        corrupted = self.backup_dir / "corrupted"
        corrupted.write_bytes(self.backup.read_bytes()[:512])
        corrupted.chmod(0o600)
        with self.assertRaises((ValueError, sqlite3.Error)):
            prepare_restore(corrupted, self.target, expected_space=self.space)
        self.assertEqual(list(self.target.iterdir()), [])

        real_sync = os.fsync

        def change_backup(fd):
            os.chmod(self.backup, 0o400)
            return real_sync(fd)

        with patch("scripts.backup_snapshot.os.fsync", side_effect=change_backup):
            with self.assertRaisesRegex(ValueError, "Backup changed"):
                prepare_restore(self.backup, self.target, expected_space=self.space)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_destination_created_during_recovery_not_replaced(self):
        real_sync = os.fsync

        def compete(fd):
            (self.target / "memory.sqlite3").write_bytes(b"other store")
            return real_sync(fd)

        with patch("scripts.backup_snapshot.os.fsync", side_effect=compete):
            with self.assertRaises(FileExistsError):
                prepare_restore(self.backup, self.target, expected_space=self.space)
        self.assertEqual((self.target / "memory.sqlite3").read_bytes(), b"other store")
