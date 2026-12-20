"""Concurrent business traffic must survive a large snapshot and failed publication."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import base64
import os
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from a2n_node import backups
from a2n_node.daemon import Daemon
from a2n_node.protection import EnvironmentProtector
from a2n_sdk.storage import LocalStore


def key():
    return EnvironmentProtector(base64.b64encode(os.urandom(32)).decode())


def test_wal_snapshot_is_pinned_before_copy_without_blocking_a_writer(tmp_path, monkeypatch):
    destination = tmp_path / "new #1.db"
    entered, finish = threading.Event(), threading.Event()
    real = sqlite3.connect

    class BlockCopy(sqlite3.Connection):
        def backup(self, *args, **kwargs):
            entered.set()
            assert finish.wait(10)
            return super().backup(*args, **kwargs)

    def intercept(*args, **kwargs):
        if kwargs.get("uri"):
            kwargs["factory"] = BlockCopy
        return real(*args, **kwargs)

    new_key = key()
    with closing(LocalStore(tmp_path / "work #1.db", key())) as store:
        store.track_changes({"business"})
        store.put("business", "one", {"revision": 1})
        store.claim("order", "first", "freeze", {"amount": 1})
        monkeypatch.setattr(sqlite3, "connect", intercept)
        with ThreadPoolExecutor(max_workers=2) as pool:
            copy = pool.submit(store.export_snapshot, destination, new_key)
            try:
                assert entered.wait(5)
                pool.submit(store.put, "business", "one", {"revision": 2}).result(timeout=3)
                store.finish("order", "first", {"state": "COMPLETED", "result": "later"})
                assert not destination.exists()
            finally:
                finish.set()
            copy.result(timeout=10)
        assert store.get("business", "one")["revision"] == 2
        assert store.change_head() == 2
        with closing(LocalStore(destination, new_key)) as frozen:
            assert frozen.get("business", "one")["revision"] == 1
            assert frozen.task("order", "first")["outcome"] is None
            assert frozen.change_head() == 1 and len(frozen.changes()) == 1


def test_rewrap_multiple_batches_preserves_opaque_keys_gaps_and_index(tmp_path):
    new_key = key()
    target = tmp_path / "published.db"
    with closing(LocalStore(tmp_path / "original.db", key())) as store:
        with store.tx():
            for i in range(2200):
                store.put("facts", str(i), {"n": i, "text": "公开"})
            store.delete("facts", "502")
            store.put("facts", "0", {"revised": True})
            store._db.execute("UPDATE settings SET rowid=-1 WHERE key='1'")
            store._db.execute("UPDATE settings SET rowid=0 WHERE key='2'")
            for i in range(1030):
                store.claim("scope", str(i), "fixed", {"i": i})
                if i % 2:
                    store.finish("scope", str(i), {"state": "COMPLETED", "result": i, "receipt": {"ok": True}})
        store.export_snapshot(target, new_key)
        assert not list(tmp_path.glob("published.db-*"))
        with closing(LocalStore(target, new_key)) as copy:
            assert copy.items("facts") == store.items("facts")
            assert copy.task("scope", "1029") == store.task("scope", "1029")
            assert copy.task("scope", "1024") == store.task("scope", "1024")
            assert copy.recent_settlements(10) == store.recent_settlements(10)
            assert copy._db.execute("PRAGMA quick_check").fetchall()[0][0] == "ok"
            assert copy._db.execute("SELECT count(*) FROM calls").fetchone()[0] == 1030


def test_failed_export_never_publishes_partial_batches(tmp_path):
    class Broken:
        calls = 0

        def seal(self, value):
            self.calls += 1
            if self.calls > 1024:
                raise RuntimeError("interrupted")
            return key_out.seal(value)

    key_out = key()
    target = tmp_path / "backup.db"
    with closing(LocalStore(tmp_path / "source.db", key())) as src:
        with src.tx():
            for i in range(1200):
                src.put("s", str(i), i)
        with pytest.raises(RuntimeError, match="interrupted"):
            src.export_snapshot(target, Broken())
        assert not target.exists() and not list(tmp_path.glob("a2n-snapshot-*"))
        assert src.get("s", "1199") == 1199
        with src.tx(), pytest.raises(RuntimeError, match="SNAPSHOT_IN_WRITE_TXN"):
            src.export_snapshot(target, key_out)
        src.export_snapshot(target, key_out)
        with pytest.raises(ValueError, match="SNAPSHOT_TARGET_MUST_BE_NEW"):
            src.export_snapshot(target, key_out)


def test_destination_race_cannot_replace_a_file_or_publish_cleartext(tmp_path):
    target = tmp_path / "backup.db"
    new_key = key()

    class Racing:
        def seal(self, value):
            target.write_bytes(b"already here")
            return new_key.seal(value)

    with closing(LocalStore()) as store:
        store.put("secrets", "one", "sensitive-private-payload")
        with pytest.raises(ValueError, match="SNAPSHOT_TARGET_MUST_BE_NEW"):
            store.export_snapshot(target, Racing())
        assert target.read_bytes() == b"already here"
        sensitive = tmp_path / "memory-snapshot.db"
        store.export_snapshot(sensitive, new_key)
        assert b"sensitive-private-payload" not in sensitive.read_bytes()
        with closing(LocalStore(sensitive, new_key)) as exported:
            assert exported.get("secrets", "one") == "sensitive-private-payload"


def test_public_directory_remains_available_during_backup_and_shutdown_waits(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    daemon = Daemon(tmp_path, port=0, protector=key(), beacon=False, load_payment_environment=False).start()
    m = daemon.management
    m.discovery_public_base = daemon.runtime.local_base_url
    original = daemon.store.export_snapshot

    def pause(*args):
        started.set()
        assert release.wait(12)
        return original(*args)

    monkeypatch.setattr(daemon.store, "export_snapshot", pause)
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            backup = pool.submit(m.command, "/v1/backups", {"password": "transient-test-backup"})
            try:
                assert started.wait(5)
                pool.submit(m.public_directory, "public-tool").result(timeout=3)
                for command in ("/v1/backups", "/v1/maintenance/backup-now", "/v1/maintenance/archive"):
                    with pytest.raises(ValueError, match="LOCAL_MAINTENANCE_BUSY"):
                        m.command(command, {})
                with pytest.raises(ValueError, match="BACKUP_BUSY"):
                    daemon.backups.create("another-test-password")
                stopped = pool.submit(m.stop_maintenance)
                assert not stopped.done()
            finally:
                release.set()
            status, result = backup.result(timeout=10)
            assert status == 201 and result["valid"]
            stopped.result(timeout=5)
            for command in ("/v1/backups", "/v1/maintenance/backup-now", "/v1/maintenance/configure"):
                with pytest.raises(ValueError, match="LOCAL_MAINTENANCE_STOPPED"):
                    m.command(command, {})
    finally:
        daemon.stop()


@pytest.mark.parametrize("succeeds", [True, False])
def test_windows_backup_priority_preserves_previous_state_on_error(monkeypatch, succeeds):
    calls = []

    def setter(mode):
        calls.append(mode)
        return succeeds

    monkeypatch.setattr(backups, "_windows_priority", lambda: setter)
    with pytest.raises(RuntimeError, match="interrupted"):
        with backups._maintenance_io():
            raise RuntimeError("interrupted")
    assert calls == ([0x10000, 0x20000] if succeeds else [0x10000])


@pytest.mark.parametrize("failure", ["interrupted", "collision", "identity"])
def test_backup_only_publishes_new_verified_archives(tmp_path, monkeypatch, failure):
    home = tmp_path / "home"
    home.mkdir()
    with closing(LocalStore(home / "runtime.db", key())) as store:
        service = backups.BackupService(home, store, SimpleNamespace(did="test"))
        monkeypatch.setattr(backups.secrets, "token_hex", lambda _: "fixed")
        output = home / "backups" / "bk_fixed.a2nbak"

        def fake_encrypt(source, staged, password):
            assert staged.parent != output.parent and not output.exists()
            staged.write_bytes(b"partial")
            if failure == "interrupted":
                raise OSError("disk full")
            staged.write_bytes(b"complete")

        def fake_validate(candidate, password):
            assert not output.exists() and candidate.read_bytes() == b"complete"
            if failure == "collision":
                output.write_bytes(b"untouched")
            return {"same_identity": failure != "identity"}

        monkeypatch.setattr(backups, "_encrypt", fake_encrypt)
        monkeypatch.setattr(service, "_validate", fake_validate)
        message = {"interrupted": "disk full", "collision": "BACKUP_ALREADY_EXISTS",
                   "identity": "BACKUP_VERIFY_FAILED"}[failure]
        with pytest.raises((OSError, ValueError), match=message):
            service.create("sample-backup-password")
        if failure == "collision":
            assert output.read_bytes() == b"untouched"
        else:
            assert not output.exists()
        assert not list(output.parent.glob("a2n-backup-create-*"))
        assert not store.items("backups")
