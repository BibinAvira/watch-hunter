"""Encrypted backup and restore of the SQLite database.

    BACKUP_PASSPHRASE=... python -m tools.backup backup  [--db data/watch_hunter.db] [--out watch-hunter.db.enc]
    BACKUP_PASSPHRASE=... python -m tools.backup restore backup.enc [--db data/watch_hunter.db] [--force]

The repository is public, so a backup uploaded as a workflow artifact must be unreadable without the passphrase.
Format: b"WHBK1" + 16-byte salt + 12-byte nonce + AES-256-GCM(gzip(database)); key = scrypt(passphrase, salt).
The passphrase is read from the environment only (never a command-line argument, which shows up in process lists).
A consistent snapshot is taken with SQLite's online backup API, so it is safe while the database is in use.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"WHBK1"
SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024, "dklen": 32}
MIN_PASSPHRASE = 12


class BackupError(Exception):
    pass


def _key(passphrase: str, salt: bytes) -> bytes:
    return hashlib.scrypt(passphrase.encode(), salt=salt, **SCRYPT)


def _check_passphrase(passphrase: str | None) -> str:
    if not passphrase or len(passphrase) < MIN_PASSPHRASE:
        raise BackupError(f"BACKUP_PASSPHRASE must be set and at least {MIN_PASSPHRASE} characters")
    return passphrase


def snapshot(db_path: Path) -> bytes:
    """Consistent copy of the database as bytes."""
    if not db_path.exists():
        raise BackupError(f"No database at {db_path}")
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "copy.db"
        src, dst = sqlite3.connect(db_path), sqlite3.connect(copy)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return copy.read_bytes()


def encrypt(data: bytes, passphrase: str) -> bytes:
    _check_passphrase(passphrase)
    salt, nonce = os.urandom(16), os.urandom(12)
    return MAGIC + salt + nonce + AESGCM(_key(passphrase, salt)).encrypt(nonce, gzip.compress(data), MAGIC)


def decrypt(blob: bytes, passphrase: str) -> bytes:
    _check_passphrase(passphrase)
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 28 + 16:
        raise BackupError("Not a Watch Hunter backup file")
    salt, nonce, body = blob[5:21], blob[21:33], blob[33:]
    try:
        return gzip.decompress(AESGCM(_key(passphrase, salt)).decrypt(nonce, body, MAGIC))
    except InvalidTag as exc:
        raise BackupError("Wrong passphrase, or the file is damaged") from exc


def verify_sqlite(data: bytes) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "check.db"
        path.write_bytes(data)
        conn = sqlite3.connect(path)
        try:
            ok = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            conn.close()
    if not ok or "products" not in tables:
        raise BackupError("Backup decrypted but is not a healthy Watch Hunter database")


def backup(db_path: Path, out: Path, passphrase: str | None) -> Path:
    out.write_bytes(encrypt(snapshot(db_path), _check_passphrase(passphrase)))
    return out


def restore(blob_path: Path, db_path: Path, passphrase: str | None, force: bool = False) -> Path:
    data = decrypt(blob_path.read_bytes(), _check_passphrase(passphrase))
    verify_sqlite(data)
    if db_path.exists():
        if not force:
            raise BackupError(f"{db_path} already exists; pass --force to replace it (the old file is kept as .bak)")
        db_path.replace(db_path.with_name(db_path.name + ".bak"))
    for suffix in ("-wal", "-shm"):  # stale journals from the replaced database must not be applied to the restored one
        db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.write_bytes(data)
    return db_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--db", default=os.getenv("DATABASE_PATH", "data/watch_hunter.db"))
    b.add_argument("--out", default="watch-hunter.db.enc")
    r = sub.add_parser("restore")
    r.add_argument("file")
    r.add_argument("--db", default=os.getenv("DATABASE_PATH", "data/watch_hunter.db"))
    r.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    passphrase = os.getenv("BACKUP_PASSPHRASE")
    try:
        if args.cmd == "backup":
            print(f"Wrote {backup(Path(args.db), Path(args.out), passphrase)}")
        else:
            print(f"Restored {restore(Path(args.file), Path(args.db), passphrase, args.force)}")
    except BackupError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
