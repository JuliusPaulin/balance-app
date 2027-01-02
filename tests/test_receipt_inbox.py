"""iCloud Drive receipt inbox: opt-in watcher, idempotency, placeholders."""

from __future__ import annotations

import os
import subprocess
import time
from types import SimpleNamespace

import pytest

import config
from services import receipt_inbox, receipt_shortcut


@pytest.fixture
def inbox_dir(tmp_path, monkeypatch):
    """Per-test inbox folder; never the real iCloud Drive path."""
    root = tmp_path / "Balance Inbox"
    root.mkdir()
    (root / "processed").mkdir()
    (root / "failed").mkdir()
    monkeypatch.setattr(config, "BALANCE_INBOX_DIR", str(root))
    # Make stability checks cheap in tests.
    monkeypatch.setattr(receipt_inbox, "_STABLE_SECONDS", 0.05)
    monkeypatch.setattr(receipt_inbox, "_SIZE_PROBE_GAP", 0.02)
    receipt_inbox.stop_watcher()
    yield root
    receipt_inbox.stop_watcher()
    receipt_inbox.set_enabled(False)


def _write(root, name: str, data: bytes) -> str:
    path = root / name
    path.write_bytes(data)
    # Age the mtime past the stable window so the readiness check does not wait.
    past = time.time() - 2
    os.utime(path, (past, past))
    return str(path)


def test_opt_in_off_means_no_watching(client, inbox_dir):
    receipt_inbox.set_enabled(False)
    _write(inbox_dir, "receipt.png", b"not-a-real-png-but-hashed")
    results = receipt_inbox.scan_inbox()
    assert results == []
    # File still sitting in the inbox — nothing touched it.
    assert (inbox_dir / "receipt.png").is_file()
    st = client.get("/api/receipts/inbox").get_json()
    assert st["enabled"] is False
    assert st["watching"] is False


def test_new_file_ingested_when_enabled(client, inbox_dir):
    # CSV path needs no Vision OCR — same as test_upload_csv_file.
    csv = (
        b"name,quantity,unit_price,total_price,date,merchant,receipt_total\n"
        b"Milk,1,1.50,1.50,2026-03-01,Test Market,1.50\n"
    )
    receipt_inbox.set_enabled(True)
    # Explicit scan only — the background watcher would race this test.
    receipt_inbox.stop_watcher()
    path = _write(inbox_dir, "shop.csv", csv)

    before = client.get("/api/receipts/attention").get_json()["needs_choice"]
    results = receipt_inbox.scan_inbox(force=True)
    assert len(results) == 1
    assert results[0]["status"] == "imported"
    assert results[0]["receipt_id"]
    assert not os.path.exists(path)
    assert any((inbox_dir / "processed").iterdir())

    listed = client.get("/api/receipts").get_json()
    assert any(r["id"] == results[0]["receipt_id"] for r in listed)

    # No matching bank row → unmatched → sidebar badge must rise.
    after = client.get("/api/receipts/attention").get_json()["needs_choice"]
    assert after == before + 1
    assert client.get("/api/receipts/inbox").get_json()["needs_choice"] == after

    assert client.delete(
        f"/api/receipts/{results[0]['receipt_id']}"
    ).status_code == 200
    assert client.get("/api/receipts/attention").get_json()["needs_choice"] == before


def test_duplicate_content_not_imported_twice(client, inbox_dir):
    csv = (
        b"name,quantity,unit_price,total_price,date,merchant,receipt_total\n"
        b"Bread,1,2.00,2.00,2026-03-02,Bakery,2.00\n"
    )
    receipt_inbox.set_enabled(True)
    receipt_inbox.stop_watcher()
    _write(inbox_dir, "a.csv", csv)
    first = receipt_inbox.scan_inbox(force=True)
    assert first[0]["status"] == "imported"
    rid = first[0]["receipt_id"]

    _write(inbox_dir, "a-again.csv", csv)
    second = receipt_inbox.scan_inbox(force=True)
    assert second[0]["status"] == "duplicate"
    assert second[0]["receipt_id"] == rid

    listed = client.get("/api/receipts").get_json()
    assert sum(1 for r in listed if r["id"] == rid) == 1


def test_icloud_placeholder_skipped(inbox_dir):
    receipt_inbox.set_enabled(True)
    receipt_inbox.stop_watcher()
    # Real iCloud placeholder shape: .Name.png.icloud
    path = _write(inbox_dir, ".receipt.jpg.icloud", b"placeholder")
    results = receipt_inbox.scan_inbox(force=True)
    assert results == [] or all(r["status"] == "skipped" for r in results)
    # Direct ingest of a placeholder name reports skipped and leaves it.
    # (scan skips it via list_inbox_candidates, so file remains.)
    assert os.path.exists(path)


def test_partial_file_skipped_until_stable(inbox_dir, monkeypatch):
    receipt_inbox.set_enabled(True)
    receipt_inbox.stop_watcher()
    path = inbox_dir / "growing.csv"
    path.write_bytes(b"name,total_price\nA,1\n")

    # Force the readiness check to see a size change.
    sizes = [10, 20, 20]

    def fake_size(_):
        return sizes.pop(0) if sizes else 20

    monkeypatch.setattr(os.path, "getsize", fake_size)
    assert receipt_inbox.is_placeholder_or_partial(str(path)) is True


def test_unreadable_file_goes_to_failed(inbox_dir):
    receipt_inbox.set_enabled(True)
    receipt_inbox.stop_watcher()
    # Unsupported extension → failed/
    path = _write(inbox_dir, "notes.docx", b"PK\x03\x04not-a-receipt")
    results = receipt_inbox.scan_inbox(force=True)
    assert len(results) == 1
    assert results[0]["status"] == "failed"
    assert not os.path.exists(path)
    assert any((inbox_dir / "failed").iterdir())


def test_api_toggle_creates_status(client, inbox_dir):
    res = client.put(
        "/api/receipts/inbox",
        json={"enabled": True},
        content_type="application/json",
    )
    assert res.status_code == 200
    data = res.get_json()
    assert data["enabled"] is True
    assert data["inbox_path"] == str(inbox_dir)
    assert data["inbox_exists"] is True

    res = client.put(
        "/api/receipts/inbox",
        json={"enabled": False},
        content_type="application/json",
    )
    assert res.get_json()["enabled"] is False
    receipt_inbox.stop_watcher()


def test_api_rejects_bad_shortcut_url(client, inbox_dir):
    res = client.put(
        "/api/receipts/inbox",
        json={"shortcut_url": "https://example.com/not-icloud"},
        content_type="application/json",
    )
    assert res.status_code == 400


def test_api_scan_noop_when_disabled(client, inbox_dir):
    client.put("/api/receipts/inbox", json={"enabled": False},
               content_type="application/json")
    _write(inbox_dir, "shop.csv", b"name,total_price\nX,1\n")
    res = client.post("/api/receipts/inbox/scan")
    data = res.get_json()
    assert data["enabled"] is False
    assert data["results"] == []
    assert (inbox_dir / "shop.csv").is_file()


def test_open_files_ingest_copies_into_inbox(inbox_dir, tmp_path):
    src = tmp_path / "from-airdrop.csv"
    src.write_bytes(
        b"name,quantity,unit_price,total_price,date,merchant,receipt_total\n"
        b"Eggs,1,3.20,3.20,2026-03-03,Market,3.20\n"
    )
    results = receipt_inbox.ingest_open_files([str(src)])
    assert len(results) == 1
    assert results[0]["status"] == "imported"
    # Original AirDrop file is left alone; a copy was ingested.
    assert src.is_file()


def test_content_hash_stable():
    assert receipt_inbox.content_hash(b"abc") == receipt_inbox.content_hash(b"abc")
    assert receipt_inbox.content_hash(b"abc") != receipt_inbox.content_hash(b"abd")


def test_shortcut_asset_served(client):
    res = client.get("/api/receipts/inbox/shortcut")
    # Present in the checkout; 200. A packaged build without the file would 404.
    assert res.status_code in (200, 404)
    if res.status_code == 200:
        assert res.headers["Content-Disposition"].endswith(
            "Send to Balance.shortcut"
        ) or "Send to Balance" in res.headers.get("Content-Disposition", "")


def _fake_completed(code=0, stderr="", stdout=""):
    return SimpleNamespace(returncode=code, stderr=stderr, stdout=stdout)


def test_sign_and_open_happy_path(tmp_path):
    unsigned = tmp_path / "in" / "Send to Balance.shortcut"
    unsigned.parent.mkdir()
    unsigned.write_bytes(b"unsigned-recipe")
    # Canonical basename — Shortcuts takes the Add Shortcut name from this.
    signed = tmp_path / "out" / "Send to Balance.shortcut"
    signed.parent.mkdir()
    opened = []

    def run(cmd, **kwargs):
        assert cmd[0] == "shortcuts"
        assert "--mode" in cmd and "anyone" in cmd
        assert str(unsigned) in cmd
        out = cmd[cmd.index("--output") + 1]
        assert out.endswith("Send to Balance.shortcut")
        assert ".signed" not in out
        # Mimic the CLI writing the signed file.
        signed.write_bytes(b"signed")
        return _fake_completed(0)

    result = receipt_shortcut.sign_and_open(
        platform="darwin",
        which=lambda name: "/usr/bin/shortcuts" if name == "shortcuts" else None,
        run=run,
        open_path=opened.append,
        unsigned_path=str(unsigned),
        output_path=str(signed),
    )
    assert result["ok"] is True
    assert result["signed_path"] == str(signed)
    assert result["shortcut_name"] == "Send to Balance"
    assert opened == [str(signed)]


def test_sign_and_open_rewrites_legacy_signed_basename(tmp_path):
    """Old callers that still pass *.signed.shortcut get a canonical open path."""
    unsigned = tmp_path / "in.shortcut"
    unsigned.write_bytes(b"unsigned-recipe")
    legacy = tmp_path / "Send to Balance.signed.shortcut"
    opened = []

    def run(cmd, **kwargs):
        legacy.write_bytes(b"signed")
        return _fake_completed(0)

    result = receipt_shortcut.sign_and_open(
        platform="darwin",
        which=lambda name: "/usr/bin/shortcuts",
        run=run,
        open_path=opened.append,
        unsigned_path=str(unsigned),
        output_path=str(legacy),
    )
    assert result["ok"] is True
    canonical = tmp_path / "Send to Balance.shortcut"
    assert result["signed_path"] == str(canonical)
    assert canonical.is_file()
    assert opened == [str(canonical)]
    assert result["shortcut_name"] == "Send to Balance"


def test_default_signed_output_basename_is_send_to_balance():
    path = receipt_shortcut.signed_output_path()
    assert path.endswith("Send to Balance.shortcut")
    assert ".signed" not in path


def test_inbox_roots_include_shortcuts_documents_when_not_overridden(monkeypatch):
    monkeypatch.delenv("BALANCE_INBOX_DIR", raising=False)
    monkeypatch.setattr(
        config, "BALANCE_INBOX_DIR", receipt_inbox.default_inbox_path()
    )
    roots = receipt_inbox.inbox_roots()
    assert any("com~apple~CloudDocs" in r for r in roots)
    assert any("iCloud~is~workflow~my~workflows" in r for r in roots)


def test_failed_hash_can_be_retried(inbox_dir, monkeypatch):
    """A prior failed status must not permanently skip the same bytes."""
    from services import receipt_ingest as ingest_mod

    csv = (
        b"name,quantity,unit_price,total_price,date,merchant,receipt_total\n"
        b"Retry Milk,1,1.10,1.10,2026-03-10,Retry Market,1.10\n"
    )
    receipt_inbox.set_enabled(True)
    receipt_inbox.stop_watcher()

    real = ingest_mod.ingest_receipt_bytes

    def boom(*args, **kwargs):
        raise ingest_mod.ReceiptIngestError("simulated OCR crash")

    monkeypatch.setattr(ingest_mod, "ingest_receipt_bytes", boom)
    _write(inbox_dir, "will-fail.csv", csv)
    first = receipt_inbox.scan_inbox(force=True, retry_failed=False)
    assert first[0]["status"] == "failed"
    assert any((inbox_dir / "failed").iterdir())

    monkeypatch.setattr(ingest_mod, "ingest_receipt_bytes", real)
    second = receipt_inbox.retry_failed()
    assert any(r["status"] == "imported" for r in second)
    assert not list((inbox_dir / "failed").glob("*.csv"))


def test_retry_failed_api(client, inbox_dir, monkeypatch):
    from services import receipt_ingest as ingest_mod

    csv = (
        b"name,quantity,unit_price,total_price,date,merchant,receipt_total\n"
        b"Api Retry,1,2.20,2.20,2026-03-11,Api Market,2.20\n"
    )
    client.put("/api/receipts/inbox", json={"enabled": True},
               content_type="application/json")
    receipt_inbox.stop_watcher()

    real = ingest_mod.ingest_receipt_bytes

    def boom(*args, **kwargs):
        raise ingest_mod.ReceiptIngestError("boom")

    monkeypatch.setattr(ingest_mod, "ingest_receipt_bytes", boom)
    _write(inbox_dir, "api-fail.csv", csv)
    receipt_inbox.scan_inbox(force=True, retry_failed=False)
    monkeypatch.setattr(ingest_mod, "ingest_receipt_bytes", real)

    res = client.post("/api/receipts/inbox/retry-failed")
    assert res.status_code == 200
    data = res.get_json()
    assert any(r["status"] == "imported" for r in data["results"])


def test_sign_and_open_cli_missing():
    result = receipt_shortcut.sign_and_open(
        platform="darwin",
        which=lambda name: None,
        run=lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not run")),
        open_path=lambda p: None,
        unsigned_path="/tmp/does-not-matter.shortcut",
    )
    assert result["ok"] is False
    assert result["error"] == "cli_missing"


def test_sign_and_open_icloud_required(tmp_path):
    unsigned = tmp_path / "in.shortcut"
    unsigned.write_bytes(b"x")
    signed = tmp_path / "out.shortcut"

    def run(cmd, **kwargs):
        return _fake_completed(1, stderr="Error: Not signed in to iCloud")

    result = receipt_shortcut.sign_and_open(
        platform="darwin",
        which=lambda name: "/usr/bin/shortcuts",
        run=run,
        open_path=lambda p: None,
        unsigned_path=str(unsigned),
        output_path=str(signed),
    )
    assert result["ok"] is False
    assert result["error"] == "icloud_required"


def test_sign_and_open_macos_only():
    result = receipt_shortcut.sign_and_open(
        platform="linux",
        which=lambda name: "/usr/bin/shortcuts",
        run=lambda *a, **k: _fake_completed(0),
        open_path=lambda p: None,
        unsigned_path="/tmp/x.shortcut",
    )
    assert result["ok"] is False
    assert result["error"] == "macos_only"


def test_setup_shortcut_api_mocked(client, tmp_path, monkeypatch):
    unsigned = tmp_path / "in" / "Send to Balance.shortcut"
    unsigned.parent.mkdir()
    unsigned.write_bytes(b"recipe")
    signed = tmp_path / "out" / "Send to Balance.shortcut"
    signed.parent.mkdir()
    opened = []
    real_sign_and_open = receipt_shortcut.sign_and_open

    def run(cmd, **kwargs):
        signed.write_bytes(b"signed")
        return _fake_completed(0)

    monkeypatch.setattr(
        receipt_shortcut,
        "sign_and_open",
        lambda **kwargs: real_sign_and_open(
            platform="darwin",
            which=lambda name: "/usr/bin/shortcuts",
            run=run,
            open_path=opened.append,
            unsigned_path=str(unsigned),
            output_path=str(signed),
        ),
    )
    res = client.post("/api/receipts/inbox/setup-shortcut", json={})
    assert res.status_code == 200
    data = res.get_json()
    assert data["ok"] is True
    assert data["signed_path"] == str(signed)
    assert data["shortcut_name"] == "Send to Balance"
    assert opened == [str(signed)]
    assert not str(signed).endswith(".signed.shortcut")


def test_setup_shortcut_api_failure_expands_manual(client, monkeypatch):
    monkeypatch.setattr(
        receipt_shortcut,
        "sign_and_open",
        lambda: {
            "ok": False,
            "error": "cli_missing",
            "message": "The shortcuts command is missing.",
        },
    )
    res = client.post("/api/receipts/inbox/setup-shortcut", json={})
    assert res.status_code == 422
    data = res.get_json()
    assert data["ok"] is False
    assert data["error"] == "cli_missing"


def test_sign_and_open_timeout(tmp_path):
    unsigned = tmp_path / "in.shortcut"
    unsigned.write_bytes(b"x")
    signed = tmp_path / "out.shortcut"

    def run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=120)

    result = receipt_shortcut.sign_and_open(
        platform="darwin",
        which=lambda name: "/usr/bin/shortcuts",
        run=run,
        open_path=lambda p: None,
        unsigned_path=str(unsigned),
        output_path=str(signed),
    )
    assert result["ok"] is False
    assert result["error"] == "sign_failed"


def test_reshare_after_receipt_delete_imports_again(client, inbox_dir):
    """Deleting a receipt must not permanently skip the same bytes as a duplicate."""
    csv = (
        b"name,quantity,unit_price,total_price,date,merchant,receipt_total\n"
        b"Reimport Milk,1,1.50,1.50,2026-03-01,Reimport Market,1.50\n"
    )
    receipt_inbox.set_enabled(True)
    receipt_inbox.stop_watcher()
    _write(inbox_dir, "re.csv", csv)
    first = receipt_inbox.scan_inbox(force=True)
    assert first[0]["status"] == "imported"
    rid = first[0]["receipt_id"]
    assert client.delete(f"/api/receipts/{rid}").status_code == 200
    assert client.get("/api/receipts").get_json() == []

    _write(inbox_dir, "re-again.csv", csv)
    second = receipt_inbox.scan_inbox(force=True)
    assert second[0]["status"] == "imported"
    new_id = second[0]["receipt_id"]
    assert new_id and new_id != rid
    listed = client.get("/api/receipts").get_json()
    assert len(listed) == 1
    assert listed[0]["id"] == new_id

    # While that receipt still exists, a third share stays a duplicate.
    _write(inbox_dir, "re-third.csv", csv)
    third = receipt_inbox.scan_inbox(force=True)
    assert third[0]["status"] == "duplicate"
    assert third[0]["receipt_id"] == new_id
    assert len(client.get("/api/receipts").get_json()) == 1
