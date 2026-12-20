"""Portable password protected backups, including identity and rewrapped payloads."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import struct
import tempfile
import threading
import time
import zipfile

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from a2n_p2p import Identity
from a2n_sdk.storage import LocalStore
from a2n_sdk.projection import canonical_json

from .protection import EnvironmentProtector

MAGIC = b"A2NBAK1\x00"
ITERATIONS = 600000
MAX_DATABASE = 16 * 1024**3
MAX_ARCHIVE = MAX_DATABASE + 1024**2
MAX_NETWORK = 16384
CHUNK = 262144


def _windows_priority():
    """Only alter the calling worker. Never change task or process settings."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    library = ctypes.WinDLL("kernel32")
    current = library.GetCurrentThread
    current.argtypes, current.restype = [], wintypes.HANDLE
    priority = library.SetThreadPriority
    priority.argtypes, priority.restype = [wintypes.HANDLE, ctypes.c_int], wintypes.BOOL
    handle = current()
    return lambda mode: priority(handle, mode)


@contextmanager
def _maintenance_io():
    # Windows THREAD_MODE_BACKGROUND_BEGIN lowers I/O priority too. BEGIN
    # fails for an already background thread, whose state we must preserve.
    try:
        priority = _windows_priority()
        entered = priority is not None and priority(0x10000)
    except (OSError, AttributeError):
        entered = False
    try:
        yield
    finally:
        if entered:
            priority(0x20000)  # THREAD_MODE_BACKGROUND_END


def _require_space(directory, needed):
    # ZIP_STORED keeps the on-disk size predictable. Leave room for SQLite
    # bookkeeping and the running node, even on a nearly full device.
    if shutil.disk_usage(directory).free < needed + 64 * 1024**2:
        raise ValueError("BACKUP_SPACE_LOW: 备份或恢复工作目录的可用空间不足")


def _check_database_size(size):
    if size > MAX_DATABASE:
        raise ValueError("BACKUP_TOO_LARGE: 备份体积超过当前导出上限")


def _keys(password, salt):
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise ValueError("RESTORE_PASSPHRASE_INVALID: 恢复口令须为 12–1024 个字符")
    root = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITERATIONS).derive(password.encode())
    container = hmac.new(root, b"a2n-backup-container/1", hashlib.sha256).digest()
    database = hmac.new(root, b"a2n-backup-database/1", hashlib.sha256).digest()
    return container, EnvironmentProtector(base64.b64encode(database).decode())


def _encrypt(source, output, password):
    if Path(source).stat().st_size > MAX_ARCHIVE - 4096:
        raise ValueError("BACKUP_TOO_LARGE: 备份体积超过当前导出上限")
    salt, nonce = os.urandom(16), os.urandom(12)
    key, _ = _keys(password, salt)
    header = canonical_json({"v": 1, "kdf": "PBKDF2-SHA256", "iterations": ITERATIONS,
        "salt": base64.b64encode(salt).decode(), "nonce": base64.b64encode(nonce).decode()}).encode()
    encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(MAGIC + header)
    with Path(source).open("rb") as reader, Path(output).open("xb") as writer:
        writer.write(MAGIC + struct.pack(">I", len(header)) + header)
        while chunk := reader.read(CHUNK):
            writer.write(encryptor.update(chunk))
        writer.write(encryptor.finalize() + encryptor.tag)


@contextmanager
def opened_backup(path, password, *, work_dir=None):
    path = Path(path)
    if not path.is_file() or not 32 <= path.stat().st_size <= MAX_ARCHIVE:
        raise ValueError("BACKUP_FILE_INVALID: 备份文件不存在或体积不合范围")
    work_dir = Path(work_dir or tempfile.gettempdir())
    _require_space(work_dir, 2 * path.stat().st_size)
    with tempfile.TemporaryDirectory(prefix="a2n-backup-read-", dir=work_dir) as tmp, path.open("rb") as reader:
        if reader.read(len(MAGIC)) != MAGIC:
            raise ValueError("BACKUP_FORMAT_UNSUPPORTED: 不支持的备份格式")
        raw_size = reader.read(4)
        if len(raw_size) != 4:
            raise ValueError("BACKUP_CORRUPT: 备份文件损坏")
        size = struct.unpack(">I", raw_size)[0]
        if not 1 <= size <= 4096:
            raise ValueError("BACKUP_HEADER_CORRUPT: 备份头部损坏")
        header = reader.read(size)
        spec = json.loads(header)
        if set(spec) != {"v", "kdf", "iterations", "salt", "nonce"} or spec["v"] != 1 or spec["kdf"] != "PBKDF2-SHA256" or spec["iterations"] != ITERATIONS:
            raise ValueError("BACKUP_KDF_UNSUPPORTED: 不支持的备份加密参数")
        salt, nonce = base64.b64decode(spec["salt"], validate=True), base64.b64decode(spec["nonce"], validate=True)
        if len(salt) != 16 or len(nonce) != 12:
            raise ValueError("BACKUP_KDF_CORRUPT: 备份加密参数损坏")
        key, protector = _keys(password, salt)
        start = reader.tell()
        reader.seek(-16, 2)
        tag = reader.read(16)
        remaining = reader.tell() - 16 - start
        if remaining <= 0:
            raise ValueError("BACKUP_CORRUPT: 备份文件损坏")
        reader.seek(start)
        decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(MAGIC + header)
        decrypted = Path(tmp) / "payload.zip"
        try:
            with decrypted.open("xb") as writer:
                while remaining:
                    chunk = reader.read(min(CHUNK, remaining))
                    if not chunk:
                        raise ValueError("BACKUP_INCOMPLETE: 备份文件不完整")
                    remaining -= len(chunk)
                    writer.write(decryptor.update(chunk))
                writer.write(decryptor.finalize())
        except Exception as exc:
            raise ValueError("RESTORE_PASSPHRASE_WRONG: 恢复口令不正确或备份已损坏") from exc
        with zipfile.ZipFile(decrypted) as archive:
            names = archive.namelist()
            allowed = {"runtime.db", "metadata.json", "network.json"}
            if set(names) - allowed or len(names) != len(set(names)) or not {"runtime.db", "metadata.json"} <= set(names):
                raise ValueError("BACKUP_CONTENT_NOT_NODE: 备份内容不符合节点格式")
            if any(i.file_size != i.compress_size or i.compress_type != zipfile.ZIP_STORED
                   for i in archive.infolist()) or archive.getinfo("runtime.db").file_size > MAX_DATABASE:
                raise ValueError("BACKUP_CONTENT_INVALID: 备份内容体积或编码异常")
            if archive.getinfo("metadata.json").file_size > 4096:
                raise ValueError("BACKUP_MANIFEST_INVALID: 备份说明体积异常")
            if "network.json" in names and archive.getinfo("network.json").file_size > MAX_NETWORK:
                raise ValueError("BACKUP_NETWORK_INVALID: 网络配置体积异常")
            metadata = json.loads(archive.read("metadata.json"))
            database_salt = base64.b64decode(metadata.get("database_salt", ""), validate=True)
            if len(database_salt) != 16:
                raise ValueError("BACKUP_DB_KEY_INVALID: 备份数据库密钥参数损坏")
            _, protector = _keys(password, database_salt)
            db = Path(tmp) / "runtime.db"
            with archive.open("runtime.db") as source, db.open("xb") as target:
                while chunk := source.read(CHUNK):
                    target.write(chunk)
            network = archive.read("network.json") if "network.json" in names else None
        decrypted.unlink()
        store = LocalStore(db, protector)
        try:
            seed = store.get("identity", "seed")
            did = Identity.from_private_bytes(base64.b64decode(seed)).did
            if (metadata.get("v") != 1 or metadata.get("node_did") != did
                    or store._db.execute("PRAGMA quick_check").fetchone()[0] != "ok"):
                raise ValueError("BACKUP_VERIFY_FAILED: 备份身份或数据库校验失败")
            # Check every encrypted payload; a key that unlocks one row is insufficient.
            for row in store._db.execute("SELECT value FROM settings"):
                store._decode(row[0])
            for row in store._db.execute("SELECT request,outcome FROM calls"):
                for sealed in row:
                    if sealed:
                        store._decode(sealed)
            yield store, metadata, network
        finally:
            store.close()


class BackupService:
    def __init__(self, home, store, identity):
        self.home, self.store, self.identity = Path(home), store, identity
        self._gate = threading.Lock()

    @contextmanager
    def _exclusive(self):
        if not self._gate.acquire(blocking=False):
            raise ValueError("BACKUP_BUSY: 当前节点已有备份或校验正在进行")
        try:
            with _maintenance_io():
                yield
        finally:
            self._gate.release()

    def create(self, password):
        with self._exclusive():
            return self._create(password)

    def _create(self, password):
        # Derive first: invalid passwords must not create even temporary snapshots.
        _keys(password, os.urandom(16))
        backup_id = "bk_" + secrets.token_hex(16)
        directory = self.home / "backups"
        database = self.home / "runtime.db"
        if database.is_file():
            _check_database_size(database.stat().st_size)
        network = self.home / "network.json"
        if network.is_file() and network.stat().st_size > MAX_NETWORK:
            raise ValueError("BACKUP_NETWORK_INVALID: 网络配置体积异常")
        directory.mkdir(exist_ok=True)
        if database.is_file():
            _require_space(directory, 3 * database.stat().st_size)
        output = directory / (backup_id + ".a2nbak")
        # The container salt is independent; export key is derived from a private
        # salt stored inside the authenticated archive metadata.
        database_salt = os.urandom(16)
        _, export_protector = _keys(password, database_salt)
        metadata = {"v": 1, "node_did": self.identity.did, "created_at": time.time(),
            "scope": ["database", "identity", "node_configuration"],
            "database_salt": base64.b64encode(database_salt).decode(), "portable": True}
        with tempfile.TemporaryDirectory(prefix="a2n-backup-create-", dir=directory) as tmp:
            db = Path(tmp) / "runtime.db"
            self.store.export_snapshot(db, export_protector)
            _check_database_size(db.stat().st_size)
            _require_space(directory, 2 * db.stat().st_size)
            container = Path(tmp) / "payload.zip"
            with zipfile.ZipFile(container, "w", compression=zipfile.ZIP_STORED) as archive:
                archive.write(db, "runtime.db")
                archive.writestr("metadata.json", canonical_json(metadata))
                if network.is_file():
                    with network.open("rb") as stream:
                        content = stream.read(MAX_NETWORK + 1)
                    if len(content) > MAX_NETWORK:
                        raise ValueError("BACKUP_NETWORK_INVALID: 网络配置体积异常")
                    archive.writestr("network.json", content)
            candidate = Path(tmp) / "verified.a2nbak"
            _encrypt(container, candidate, password)
            # Make room for authentication and extraction before re-opening.
            db.unlink()
            container.unlink()
            result = self._validate(candidate, password)
            if not result["same_identity"]:
                raise ValueError("BACKUP_VERIFY_FAILED: 备份身份与当前节点不一致")
            fingerprint = hashlib.sha256()
            with candidate.open("rb") as stream:
                while chunk := stream.read(CHUNK):
                    fingerprint.update(chunk)
            row = {"backup_id": backup_id, "path": str(output), "bytes": candidate.stat().st_size,
                   "created_at": metadata["created_at"], "sha256": fingerprint.hexdigest(), **result}
            # Never expose a partial file, or delete an earlier backup on a
            # collision. If the registry fails, retain the verified archive.
            try:
                if os.name == "nt":
                    candidate.rename(output)
                else:
                    os.link(candidate, output)
            except FileExistsError:
                raise ValueError("BACKUP_ALREADY_EXISTS: 备份文件已存在") from None
            self.store.put("backups", backup_id, row)
            return row

    def validate(self, path, password):
        with self._exclusive():
            return self._validate(path, password)

    def _validate(self, path, password):
        with opened_backup(path, password, work_dir=self.home) as (store, metadata, _):
            return {"valid": True, "portable": True, "node_did": metadata["node_did"],
                "same_identity": metadata["node_did"] == self.identity.did,
                "calls": store._db.execute("SELECT count(*) FROM calls").fetchone()[0],
                "requires_stopped_node": True, "scope": metadata["scope"],
                "notice": "含节点身份；恢复前须停止同一 DID 的原节点，避免并行分叉。"}


def restore_offline(path, password, home, protector, *, replace_identity=False, restore_network=False):
    """Explicit offline action; an active home lock prevents replacing a live node."""
    from .home import acquire_home_lock
    home = Path(home).expanduser().resolve()
    lock = acquire_home_lock(home)
    try:
        with _maintenance_io(), opened_backup(path, password, work_dir=home) as (exported, metadata, network):
            destination = home / "runtime.db"
            old_size = destination.stat().st_size if destination.is_file() else 0
            new_size = Path(exported.path).stat().st_size
            _require_space(home, max(2 * old_size, old_size + 2 * new_size))
            rollback = None
            if destination.exists():
                current = LocalStore(destination, protector)
                try:
                    seed = current.get("identity", "seed")
                    current_did = Identity.from_private_bytes(base64.b64decode(seed)).did
                    if current_did != metadata["node_did"] and not replace_identity:
                        raise ValueError("RESTORE_REPLACES_IDENTITY: 恢复会替换本机身份；需明确指定 --replace-identity")
                    directory = home / "backups"
                    directory.mkdir(exist_ok=True)
                    rollback = directory / ("before-restore-" + secrets.token_hex(8) + ".db")
                    current.export_snapshot(rollback, protector)
                    current._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                finally:
                    current.close()
            with tempfile.TemporaryDirectory(prefix="a2n-restore-", dir=home) as tmp:
                replacement = Path(tmp) / "runtime.db"
                exported.export_snapshot(replacement, protector)
                new_network = Path(tmp) / "network.json"
                if restore_network and network is not None:
                    json.loads(network)
                    new_network.write_bytes(network)
                for suffix in ("-wal", "-shm"):
                    stale = home / ("runtime.db" + suffix)
                    if stale.exists():
                        raise RuntimeError("RESTORE_WAL_REMAINS: 停机后仍有数据库日志文件；保留原目录，请先检查其他实例")
                previous_network = (home / "network.json").read_bytes() if (home / "network.json").exists() else None
                try:
                    os.replace(replacement, destination)
                    if new_network.exists():
                        os.replace(new_network, home / "network.json")
                except BaseException:
                    if rollback:
                        shutil.copy2(rollback, destination)
                    if previous_network is not None:
                        (home / "network.json").write_bytes(previous_network)
                    raise
            return {"restored": True, "node_did": metadata["node_did"], "home": str(home),
                    "rollback_path": str(rollback) if rollback else None, "started": False,
                    "network_restored": bool(restore_network and network is not None)}
    finally:
        lock.close()
