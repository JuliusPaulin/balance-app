"""Content-addressed receipt originals: store, dedupe, delete, backfill, export."""

from __future__ import annotations

import io
import os

import config
from data.schema import db_conn
from services import receipt_ingest, receipt_ocr, receipt_store


PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
    b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)

_FAKE_OCR = "KAUPPA TESTI\n1.3.2026\nLeipä 1,00\nYHTEENSÄ EUR 1,00\n"


def _point_receipts_dir(tmp_path, monkeypatch):
    root = tmp_path / "receipts"
    monkeypatch.setattr(config, "RECEIPTS_DIR", str(root))
    return root


def _stub_image_ocr(monkeypatch):
    # Tiny synthetic PNGs are not meant to OCR — keep the store tests focused
    # on the blob, not on the recognition engine.
    monkeypatch.setattr(
        receipt_ocr, "ocr_image_bytes",
        lambda data, filename="receipt.jpg", engine=None: _FAKE_OCR,
    )


def test_store_bytes_is_content_addressed(tmp_path, monkeypatch):
    root = _point_receipts_dir(tmp_path, monkeypatch)
    a = receipt_store.store_bytes(PNG_1X1, "a.png")
    b = receipt_store.store_bytes(PNG_1X1, "b.png")
    assert a["content_hash"] == b["content_hash"]
    assert a["rel_name"] == b["rel_name"]
    assert a["byte_size"] == len(PNG_1X1)
    assert a["source_type"] == "image"
    files = list(root.iterdir())
    assert len(files) == 1
    assert files[0].name == a["rel_name"]
    assert files[0].read_bytes() == PNG_1X1


def test_upload_stores_hash_and_export(client, tmp_path, monkeypatch):
    _point_receipts_dir(tmp_path, monkeypatch)
    _stub_image_ocr(monkeypatch)
    res = client.post(
        "/api/receipts/upload",
        data={"file": (io.BytesIO(PNG_1X1), "slip.png")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 201, res.get_json()
    data = res.get_json()
    assert data["has_original"] is True
    assert data["original_missing"] is False
    assert data["content_hash"]
    assert data["byte_size"] == len(PNG_1X1)
    rid = data["id"]

    preview = client.get(f"/api/receipts/{rid}/file")
    assert preview.status_code == 200
    assert preview.data == PNG_1X1

    download = client.get(f"/api/receipts/{rid}/file?download=1")
    assert download.status_code == 200
    assert download.data == PNG_1X1
    # Flask sets Content-Disposition for attachments.
    disp = download.headers.get("Content-Disposition", "")
    assert "attachment" in disp.lower()
    assert "slip.png" in disp

    stats = client.get("/api/receipts/storage").get_json()
    assert stats["file_count"] == 1
    assert stats["bytes"] == len(PNG_1X1)
    assert stats["path"].endswith("receipts")


def test_dedupe_shared_blob_and_refcount_delete(client, tmp_path, monkeypatch):
    root = _point_receipts_dir(tmp_path, monkeypatch)
    _stub_image_ocr(monkeypatch)
    r1 = client.post(
        "/api/receipts/upload",
        data={"file": (io.BytesIO(PNG_1X1), "one.png")},
        content_type="multipart/form-data",
    ).get_json()
    r2 = client.post(
        "/api/receipts/upload",
        data={"file": (io.BytesIO(PNG_1X1), "two.png")},
        content_type="multipart/form-data",
    ).get_json()
    assert r1["content_hash"] == r2["content_hash"]
    assert len(list(root.iterdir())) == 1

    assert client.delete(f"/api/receipts/{r1['id']}").status_code == 200
    assert (root / f"{r2['content_hash']}.png").is_file()
    # Blob must still be there for the second receipt.
    assert client.get(f"/api/receipts/{r2['id']}/file").status_code == 200

    assert client.delete(f"/api/receipts/{r2['id']}").status_code == 200
    assert list(root.iterdir()) == []


def test_delete_removes_unreferenced_blob(client, tmp_path, monkeypatch):
    root = _point_receipts_dir(tmp_path, monkeypatch)
    _stub_image_ocr(monkeypatch)
    data = client.post(
        "/api/receipts/upload",
        data={"file": (io.BytesIO(PNG_1X1), "alone.png")},
        content_type="multipart/form-data",
    ).get_json()
    assert list(root.iterdir())
    assert client.delete(f"/api/receipts/{data['id']}").status_code == 200
    assert list(root.iterdir()) == []


def test_text_receipt_has_no_original(client):
    res = client.post("/api/receipts/upload", json={
        "text": "KAUPPA\n1.1.2026\nYHTEENSÄ 12,50\n",
    })
    assert res.status_code == 201
    data = res.get_json()
    assert data["source_type"] == "text"
    assert data["has_original"] is False
    assert data["original_missing"] is False
    assert client.get(f"/api/receipts/{data['id']}/file").status_code == 404


def test_missing_original_flag(client, tmp_path, monkeypatch):
    root = _point_receipts_dir(tmp_path, monkeypatch)
    _stub_image_ocr(monkeypatch)
    data = client.post(
        "/api/receipts/upload",
        data={"file": (io.BytesIO(PNG_1X1), "gone.png")},
        content_type="multipart/form-data",
    ).get_json()
    # Simulate a lost blob (disk wiped, row left behind).
    for path in root.iterdir():
        path.unlink()
    view = client.get(f"/api/receipts/{data['id']}").get_json()
    assert view["has_original"] is False
    assert view["original_missing"] is True


def test_backfill_migrates_timestamp_named_file(tmp_path, monkeypatch):
    root = _point_receipts_dir(tmp_path, monkeypatch)
    root.mkdir(parents=True, exist_ok=True)
    old_name = "20260101-120000-deadbeef.png"
    (root / old_name).write_bytes(PNG_1X1)

    # Insert a pre-hash row the way older builds did.
    with db_conn() as conn:
        row = conn.execute(
            """
            INSERT INTO receipts (
                user_id, merchant, receipt_date, total, currency, ocr_text,
                source_filename, source_path, source_type, match_status
            ) VALUES (%s,%s,%s,%s,'EUR','',%s,%s,'image','unmatched')
            RETURNING id
            """,
            (config.LOCAL_USER_ID, "Old Shop", "2026-01-01", 1.0,
             "old.png", old_name),
        ).fetchone()
        rid = row["id"]

    result = receipt_store.backfill_originals()
    assert result["migrated"] == 1
    with db_conn() as conn:
        row = conn.execute(
            "SELECT source_path, content_hash, byte_size FROM receipts WHERE id = %s",
            (rid,),
        ).fetchone()
    assert row["content_hash"] == receipt_store.content_hash(PNG_1X1)
    assert row["byte_size"] == len(PNG_1X1)
    assert row["source_path"].startswith(row["content_hash"])
    assert (root / row["source_path"]).is_file()
    assert not (root / old_name).exists()


def test_backfill_from_inbox_processed(tmp_path, monkeypatch):
    root = _point_receipts_dir(tmp_path, monkeypatch)
    root.mkdir(parents=True, exist_ok=True)
    processed = tmp_path / "processed"
    processed.mkdir()
    digest = receipt_store.content_hash(PNG_1X1)
    (processed / "phone-shot.jpg").write_bytes(PNG_1X1)

    with db_conn() as conn:
        row = conn.execute(
            """
            INSERT INTO receipts (
                user_id, merchant, receipt_date, total, currency, ocr_text,
                source_filename, source_path, source_type, match_status
            ) VALUES (%s,%s,%s,%s,'EUR','',%s,%s,'image','unmatched')
            RETURNING id
            """,
            (config.LOCAL_USER_ID, "Phone", "2026-02-01", 2.0,
             "phone-shot.jpg", f"{digest}.jpg"),
        ).fetchone()
        rid = row["id"]
        conn.execute(
            """
            INSERT INTO receipt_inbox_seen
                (user_id, content_hash, source_filename, receipt_id, status)
            VALUES (%s,%s,%s,%s,'imported')
            """,
            (config.LOCAL_USER_ID, digest, "phone-shot.jpg", rid),
        )

    assert not (root / f"{digest}.jpg").exists()
    result = receipt_store.backfill_originals(inbox_processed=str(processed))
    assert result["from_inbox"] == 1
    assert (root / f"{digest}.jpg").read_bytes() == PNG_1X1
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM receipts WHERE id = %s", (rid,),
        ).fetchone()
        assert row["content_hash"] == digest
        assert row["byte_size"] == len(PNG_1X1)
        assert receipt_ingest.serialize_receipt(conn, row)["has_original"] is True


def test_reveal_reports_path(client, tmp_path, monkeypatch):
    _point_receipts_dir(tmp_path, monkeypatch)
    _stub_image_ocr(monkeypatch)
    data = client.post(
        "/api/receipts/upload",
        data={"file": (io.BytesIO(PNG_1X1), "reveal.png")},
        content_type="multipart/form-data",
    ).get_json()
    res = client.post(f"/api/receipts/{data['id']}/reveal")
    assert res.status_code == 200
    body = res.get_json()
    assert body["ok"] is True
    assert os.path.isfile(body["path"])
