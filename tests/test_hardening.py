from __future__ import annotations

import sqlite3

import pytest

from database.repos.brands import record_poll, sync_brands, sync_sources
from intel.config import load_sources
from intel.source_health import send_source_health_alerts
from notifier.base import Notifier
from tools import backup as bk
from pathlib import Path

CONFIG = load_sources(Path(__file__).resolve().parent.parent / "sources.json")
PASS = "correct horse battery"


class Chan(Notifier):
    name = "fake"

    def __init__(self):
        self.sent = []

    def notify(self, alert):
        return False

    def send(self, message):
        self.sent.append(message)
        return True


def fail(db, source, n):
    for _ in range(n):
        record_poll(db.conn, source, ok=False, status="error", error="HTTP 500")


def test_source_down_alert_after_threshold_once_per_outage(db):
    sync_brands(db.conn, CONFIG)
    sync_sources(db.conn, CONFIG)
    chan = Chan()
    fail(db, "dwc-shopify", 4)
    assert send_source_health_alerts(db.conn, [chan]) == 0           # below threshold
    fail(db, "dwc-shopify", 1)
    assert send_source_health_alerts(db.conn, [chan]) == 1
    fail(db, "dwc-shopify", 3)
    assert send_source_health_alerts(db.conn, [chan]) == 0           # same outage: no repeat
    assert "dwc-shopify" in chan.sent[0].title and "HTTP 500" in chan.sent[0].body and "never" in chan.sent[0].body
    record_poll(db.conn, "dwc-shopify", ok=True, status="ok")        # recovers...
    fail(db, "dwc-shopify", 5)                                       # ...then a new outage
    assert send_source_health_alerts(db.conn, [chan]) == 1


def test_source_down_alert_can_be_disabled(db):
    sync_brands(db.conn, CONFIG)
    sync_sources(db.conn, CONFIG)
    fail(db, "dwc-shopify", 6)
    chan = Chan()
    assert send_source_health_alerts(db.conn, [chan], disabled=["source_down"]) == 0 and not chan.sent


def make_db(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO products (name) VALUES ('kept')")
    conn.commit()
    conn.close()


def test_backup_is_encrypted_and_restores(tmp_path):
    src, out, dst = tmp_path / "a.db", tmp_path / "a.enc", tmp_path / "restored.db"
    make_db(src)
    bk.backup(src, out, PASS)
    blob = out.read_bytes()
    assert blob.startswith(b"WHBK1") and b"SQLite format" not in blob and b"kept" not in blob
    bk.restore(out, dst, PASS)
    assert sqlite3.connect(dst).execute("SELECT name FROM products").fetchone()[0] == "kept"


def test_two_backups_differ(tmp_path):
    src = tmp_path / "a.db"
    make_db(src)
    assert bk.encrypt(b"same", PASS) != bk.encrypt(b"same", PASS)


def test_wrong_passphrase_corruption_and_short_passphrase(tmp_path):
    src, out = tmp_path / "a.db", tmp_path / "a.enc"
    make_db(src)
    bk.backup(src, out, PASS)
    with pytest.raises(bk.BackupError, match="Wrong passphrase"):
        bk.restore(out, tmp_path / "x.db", "another long passphrase")
    damaged = bytearray(out.read_bytes())
    damaged[-5] ^= 1
    out.write_bytes(bytes(damaged))
    with pytest.raises(bk.BackupError):
        bk.restore(out, tmp_path / "x.db", PASS)
    with pytest.raises(bk.BackupError, match="at least"):
        bk.backup(src, tmp_path / "b.enc", "short")
    with pytest.raises(bk.BackupError, match="at least"):
        bk.backup(src, tmp_path / "b.enc", None)
    assert not (tmp_path / "x.db").exists()


def test_restore_refuses_to_overwrite_without_force_and_keeps_old(tmp_path):
    src, out, dst = tmp_path / "a.db", tmp_path / "a.enc", tmp_path / "live.db"
    make_db(src)
    bk.backup(src, out, PASS)
    dst.write_bytes(b"old live data")
    with pytest.raises(bk.BackupError, match="--force"):
        bk.restore(out, dst, PASS)
    assert dst.read_bytes() == b"old live data"
    bk.restore(out, dst, PASS, force=True)
    assert (tmp_path / "live.db.bak").read_bytes() == b"old live data"
    assert sqlite3.connect(dst).execute("SELECT COUNT(*) FROM products").fetchone()[0] == 1


def test_restore_rejects_non_watch_hunter_database(tmp_path):
    other = tmp_path / "o.db"
    sqlite3.connect(other).execute("CREATE TABLE x (a)").connection.commit()
    out = tmp_path / "o.enc"
    bk.backup(other, out, PASS)
    with pytest.raises(bk.BackupError, match="not a healthy"):
        bk.restore(out, tmp_path / "r.db", PASS)


def test_cli_reads_passphrase_from_env_only(tmp_path, monkeypatch, capsys):
    src, out = tmp_path / "a.db", tmp_path / "a.enc"
    make_db(src)
    monkeypatch.delenv("BACKUP_PASSPHRASE", raising=False)
    assert bk.main(["backup", "--db", str(src), "--out", str(out)]) == 1
    monkeypatch.setenv("BACKUP_PASSPHRASE", PASS)
    assert bk.main(["backup", "--db", str(src), "--out", str(out)]) == 0
    assert bk.main(["restore", str(out), "--db", str(tmp_path / "r.db")]) == 0
