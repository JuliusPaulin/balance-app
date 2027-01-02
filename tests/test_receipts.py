"""Receipts: parse, match, upload API, AI line-item search."""

import io
import json
import re
from pathlib import Path

import config
from services import receipt_match, receipt_parse
from tests.helpers import add_tx, cat_id

FIXTURES = Path(__file__).resolve().parents[1] / "evals" / "receipts"


def test_parse_finnish_fixtures():
    index = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
    for entry in index:
        text = (FIXTURES / entry["text"]).read_text(encoding="utf-8")
        expected = json.loads(
            (FIXTURES / entry["expected"]).read_text(encoding="utf-8")
        )
        got = receipt_parse.parse_receipt_heuristic(text)
        assert got["merchant"] == expected["merchant"]
        assert got["receipt_date"] == expected["receipt_date"]
        assert abs(got["total"] - expected["total"]) <= 0.02
        got_map = {i["name"].lower(): i["total_price"] for i in got["items"]}
        for item in expected["items"]:
            assert item["name"].lower() in got_map
            assert abs(got_map[item["name"].lower()] - item["total_price"]) <= 0.02


def test_parse_total_on_next_line_and_ocr_noise():
    """Vision often splits SUMMA / YHTEENSÄ from the figure."""
    text = (
        "S-Market Töölö\n"
        "15.02.2026\n"
        "Oivariini 550g 3,15\n"
        "Leipä Vaasan 2,49\n"
        "SUMMA\n"
        "5,64\n"
    )
    got = receipt_parse.parse_receipt_heuristic(text)
    assert abs(got["total"] - 5.64) <= 0.02
    assert got["receipt_date"] == "2026-02-15"
    assert len(got["items"]) == 2

    # Spaced cents + OCR-mangled YHTEENSÄ; items sum reconciles a bad label grab.
    noisy = (
        "Lidl Suomi Ky\n"
        "22.01.2026\n"
        "Tuoremaito 1l 0,95\n"
        "Voi 500g 3,49\n"
        "YHTEENSA\n"
        "4 44\n"
    )
    got2 = receipt_parse.parse_receipt_heuristic(noisy)
    assert abs(got2["total"] - 4.44) <= 0.02


def test_reconstruct_lines_keeps_price_on_item_row():
    from services.receipt_ocr import reconstruct_lines

    # Vision coords: origin bottom-left. Two boxes on one row, then a total.
    boxes = [
        {"text": "Maito 1L", "x": 0.05, "y": 0.70, "w": 0.40, "h": 0.05},
        {"text": "1,59", "x": 0.75, "y": 0.70, "w": 0.15, "h": 0.05},
        {"text": "YHTEENSÄ", "x": 0.05, "y": 0.55, "w": 0.30, "h": 0.05},
        {"text": "1,59", "x": 0.75, "y": 0.55, "w": 0.15, "h": 0.05},
    ]
    text = reconstruct_lines(boxes)
    lines = text.splitlines()
    assert any("Maito" in ln and "1,59" in ln for ln in lines)
    assert any("YHTEENSÄ" in ln and "1,59" in ln for ln in lines)


def test_ocr_engine_registry_lists_and_resolves():
    from services import receipt_ocr
    engines = receipt_ocr.describe_engines()
    assert {e["id"] for e in engines} >= {
        "tesseract", "vision", "rapidocr", "easyocr",
    }
    # On Linux CI / this agent, tesseract should resolve via auto when installed.
    available = receipt_ocr.available_engines()
    if available:
        assert receipt_ocr.resolve_engine("auto") in available
    if "tesseract" in available:
        text = receipt_ocr.ocr_image_path(
            str(FIXTURES / "smarket_basics.png"), engine="tesseract"
        )
        assert "SUMMA" in text or "11" in text


def test_parse_year_ocr_slip_and_vat_letter_prices():
    got = receipt_parse.parse_receipt_heuristic(
        (FIXTURES / "prisma_rotated.txt").read_text(encoding="utf-8")
    )
    assert got["receipt_date"] == "2026-03-03"
    lidl = receipt_parse.parse_receipt_heuristic(
        (FIXTURES / "lidl_plus_vat.txt").read_text(encoding="utf-8")
    )
    assert abs(lidl["total"] - 64.18) <= 0.02
    assert len(lidl["items"]) >= 5
    assert not any("säästö" in i["name"].lower() for i in lidl["items"])
    assert any("pantti" in i["name"].lower() for i in lidl["items"])


def test_parse_vision_spaced_decimal_qty_keeps_pending_name():
    """Apple Vision sometimes emits '1, 5 kg' and a Viite total echo."""
    text = (
        "Prisma Itis\n"
        "05.04.2026\n"
        "Fusilli pasta\n"
        "2 kpl x 1,25 2,50\n"
        "Omena\n"
        "1, 5 kg x 2,49 3,74\n"
        "YHTEENSÄ 6,24\n"
    )
    got = receipt_parse.parse_receipt_heuristic(text)
    names = {i["name"].lower() for i in got["items"]}
    assert "omena" in names
    assert not any(re.match(r"^\d+[.,]?$", i["name"]) for i in got["items"])
    assert abs(got["total"] - 6.24) <= 0.02

    alko = (
        "Alko Oy\n"
        "NORDIC JUNIPER GIN 31,50\n"
        "YHTEENSÄ 31,50\n"
        "Viite: 31,50 EUR\n"
    )
    got_alko = receipt_parse.parse_receipt_heuristic(alko)
    assert len(got_alko["items"]) == 1
    assert not any("viite" in i["name"].lower() for i in got_alko["items"])


def test_orientation_rejects_sideways_vision_collapse():
    """A keyword hit in a 2-line jumble must not skip rotation search."""
    from services.receipt_engines.orient import _looks_complete_receipt

    sideways = (
        "KIITOS KÄYNNISTÄ YHTEENSA ShaveKit Pro Trim "
        "03.03.2006 09:41 Testiosuuskauppa PRISMA TESTILAHTI\n"
        "41,50 41,50\n"
    )
    assert not _looks_complete_receipt(sideways)
    upright = (FIXTURES / "prisma_rotated.txt").read_text(encoding="utf-8")
    assert _looks_complete_receipt(upright)


def test_orientation_picks_complete_receipt_over_sideways_jumble():
    from services.receipt_engines.orient import pick_best_ocr_candidate

    sideways = (
        "KIITOS KÄYNNISTÄ YHTEENSA ShaveKit Pro Trim "
        "03.03.2006 09:41 Testiosuuskauppa PRISMA TESTILAHTI\n"
        "41,50 41,50\n"
    )
    upright = (FIXTURES / "prisma_rotated.txt").read_text(encoding="utf-8")
    # Sideways can still score high on keywords; completeness must win.
    chosen = pick_best_ocr_candidate([
        (sideways, 40.0, None),
        (upright, 20.0, 90),
    ])
    assert "ShaveKit Pro Trim" in chosen
    assert chosen.count("\n") >= 4


def test_ocr_with_orientation_tries_rotations_when_first_pass_incomplete(tmp_path):
    """Mock engine: tall frame → jumble, landscape frame → real receipt."""
    from PIL import Image
    from services.receipt_engines.orient import ocr_with_orientation

    tall = Image.new("RGB", (200, 400), (246, 241, 230))
    path = tmp_path / "sideways.png"
    tall.save(path)

    calls = []

    def engine_fn(p):
        with Image.open(p) as im:
            w, h = im.size
        calls.append((w, h))
        if h >= w:
            return (
                "KIITOS YHTEENSA ShaveKit 03.03.2006 PRISMA\n"
                "41,50 41,50\n"
            )
        return (
            "PRISMA TESTILAHTI\n"
            "Testiosuuskauppa\n"
            "03.03.2006 09:41\n"
            "ShaveKit Pro Trim          41,50\n"
            "YHTEENSÄ                   41,50\n"
            "KIITOS KÄYNNISTÄ\n"
        )

    text = ocr_with_orientation(str(path), engine_fn)
    assert "YHTEENSÄ" in text
    assert "ShaveKit Pro Trim" in text
    assert any(w > h for w, h in calls), calls


def test_ocr_with_orientation_skips_rotation_when_already_complete(tmp_path):
    from PIL import Image
    from services.receipt_engines.orient import ocr_with_orientation

    img = Image.new("RGB", (400, 200), (246, 241, 230))
    path = tmp_path / "upright.png"
    img.save(path)
    calls = []

    def engine_fn(p):
        calls.append(p)
        return (
            "PRISMA TESTILAHTI\n"
            "03.03.2026\n"
            "ShaveKit Pro Trim 41,50\n"
            "YHTEENSÄ 41,50\n"
            "KIITOS\n"
        )

    text = ocr_with_orientation(str(path), engine_fn)
    assert "YHTEENSÄ" in text
    assert len(calls) == 1


def test_null_expected_merchant_is_not_a_miss():
    from scripts.eval_receipts import _field_ok

    assert _field_ok(
        {"merchant": None, "receipt_date": None, "total": 25.3},
        {"merchant": None, "receipt_date": None, "total": 25.3},
    )["merchant_ok"] is True
    assert _field_ok(
        {"merchant": "Prisma", "receipt_date": "2026-03-03", "total": 41.5},
        {"merchant": "Prisma", "receipt_date": "2026-03-03", "total": 41.5},
    )["merchant_ok"] is True


def test_photo_like_png_fixtures_are_readable_size():
    """Synthetic PNGs should be phone-photo scale, not OCR-hostile thumbnails."""
    index = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
    try:
        from PIL import Image
    except ImportError:
        return
    for entry in index:
        with Image.open(FIXTURES / entry["image"]) as im:
            assert max(im.size) >= 700, (entry["id"], im.size)


def test_parse_receipt_csv():
    csv_text = (
        "name,quantity,unit_price,total_price,date,merchant,receipt_total\n"
        "Barilla Spaghetti,1,1.89,1.89,2026-03-01,K-Market,3.78\n"
        "Rummo Penne,1,1.89,1.89,2026-03-01,K-Market,3.78\n"
    )
    got = receipt_parse.parse_receipt_csv(csv_text)
    assert got["merchant"] == "K-Market"
    assert got["receipt_date"] == "2026-03-01"
    assert abs(got["total"] - 3.78) <= 0.02
    assert len(got["items"]) == 2


def test_match_auto_unique(client):
    groceries = cat_id(client, "Groceries")
    add_tx(client, "2026-03-01", "K MARKET 1824 HELSINKI", groceries, 11.88)
    add_tx(client, "2026-03-02", "Other shop", groceries, 5.00)
    from data.schema import db_conn
    with db_conn() as conn:
        result = receipt_match.match_receipt(
            conn, config.LOCAL_USER_ID, "2026-03-01", 11.88
        )
    assert result["match_status"] == "auto"
    assert result["transaction_id"] is not None
    assert len(result["candidates"]) == 1


def test_match_split_uses_original_amount(client):
    """÷2 Split costs stores the share in amount; receipts still show the till total."""
    groceries = cat_id(client, "Groceries")
    res = client.post("/api/transactions", json={
        "date": "2026-03-15",
        "store": "LIDL TESTIKAUPUNKI",
        "category_id": groceries,
        "amount": 32.09,
        "original_amount": 64.18,
        "type": "expense",
    })
    assert res.status_code == 201, res.get_json()
    tx = res.get_json()
    assert tx["original_amount"] == 64.18
    assert "Split" in (
        f"Split · your share {tx['amount']} of {tx['original_amount']}"
    )

    from data.schema import db_conn
    with db_conn() as conn:
        # Half alone must not match the full receipt total.
        half = receipt_match.match_receipt(
            conn, config.LOCAL_USER_ID, "2026-03-15", 32.09
        )
        full = receipt_match.match_receipt(
            conn, config.LOCAL_USER_ID, "2026-03-15", 64.18
        )
    assert half["match_status"] == "unmatched"
    assert full["match_status"] == "auto"
    assert full["transaction_id"] == tx["id"]


def test_import_confirm_stores_original_amount(client):
    groceries = cat_id(client, "Groceries")
    # Stage one expense via the CSV upload path's staging table directly.
    from data.schema import db_conn
    with db_conn() as conn:
        batch = conn.execute(
            "INSERT INTO import_batches (user_id, filename, status) "
            "VALUES (%s, %s, 'pending') RETURNING id",
            (config.LOCAL_USER_ID, "split.csv"),
        ).fetchone()["id"]
        staging = conn.execute(
            """INSERT INTO import_staging
                   (user_id, date, store, suggested_category, amount, type,
                    confirmed, import_batch_id)
               VALUES (%s, %s, %s, %s, %s, 'expense', 0, %s) RETURNING id""",
            (config.LOCAL_USER_ID, "2026-03-01", "K-Market", "Groceries",
             20.00, batch),
        ).fetchone()["id"]

    res = client.post("/api/import/confirm", json={
        "batch_id": batch,
        "items": [{
            "id": staging,
            "category_id": groceries,
            "type": "expense",
            "store": "K-Market",
            "date": "2026-03-01",
            "amount": 10.00,
            "original_amount": 20.00,
        }],
    })
    assert res.status_code == 200, res.get_json()
    with db_conn() as conn:
        row = conn.execute(
            "SELECT amount, original_amount FROM transactions "
            "WHERE import_batch_id = %s",
            (batch,),
        ).fetchone()
    assert abs(row["amount"] - 10.00) < 0.01
    assert abs(row["original_amount"] - 20.00) < 0.01


def test_match_ambiguous_and_none(client):
    groceries = cat_id(client, "Groceries")
    add_tx(client, "2026-03-01", "Shop A", groceries, 10.00)
    add_tx(client, "2026-03-02", "Shop B", groceries, 10.00)
    from data.schema import db_conn
    with db_conn() as conn:
        amb = receipt_match.match_receipt(
            conn, config.LOCAL_USER_ID, "2026-03-01", 10.00
        )
        none = receipt_match.match_receipt(
            conn, config.LOCAL_USER_ID, "2026-03-01", 99.99
        )
    assert amb["match_status"] == "ambiguous"
    assert amb["transaction_id"] is None
    assert len(amb["candidates"]) == 2
    assert none["match_status"] == "unmatched"
    assert none["candidates"] == []


def test_upload_text_auto_links(client):
    groceries = cat_id(client, "Groceries")
    tx = add_tx(client, "2026-03-01", "K MARKET HELSINKI", groceries, 11.88)
    text = (FIXTURES / "kmarket_pasta.txt").read_text(encoding="utf-8")
    res = client.post("/api/receipts/upload", json={
        "text": text, "filename": "kmarket_pasta.txt", "prefer_ai": False,
    })
    assert res.status_code == 201, res.get_json()
    data = res.get_json()
    assert data["merchant"] == "K-Market"
    assert abs(data["total"] - 11.88) < 0.02
    assert data["match_status"] == "auto"
    assert data["transaction_id"] == tx["id"]
    assert len(data["items"]) >= 4


def test_get_one_transaction(client):
    groceries = cat_id(client, "Groceries")
    tx = add_tx(client, "2026-03-01", "Solo Shop", groceries, 4.50)
    res = client.get(f"/api/transactions/{tx['id']}")
    assert res.status_code == 200
    assert res.get_json()["store"] == "Solo Shop"
    assert client.get("/api/transactions/999999").status_code == 404


def test_manual_link_unlink_and_transaction_view(client):
    groceries = cat_id(client, "Groceries")
    tx = add_tx(client, "2026-02-15", "S-MARKET", groceries, 11.02)
    text = (FIXTURES / "smarket_basics.txt").read_text(encoding="utf-8")
    # Use a date window miss on purpose: change expected by posting then unlinking
    created = client.post("/api/receipts/upload", json={"text": text}).get_json()
    rid = created["id"]

    # Clear any auto link, then manual link.
    res = client.post(f"/api/receipts/{rid}/link", json={"transaction_id": None})
    assert res.status_code == 200
    assert res.get_json()["match_status"] == "unmatched"

    res = client.post(f"/api/receipts/{rid}/link", json={"transaction_id": tx["id"]})
    assert res.status_code == 200
    body = res.get_json()
    assert body["match_status"] == "manual"
    assert body["transaction_id"] == tx["id"]

    view = client.get(f"/api/transactions/{tx['id']}/receipt")
    assert view.status_code == 200
    receipt = view.get_json()["receipt"]
    assert receipt is not None
    assert receipt["id"] == rid
    assert any("Leipä" in i["name"] or "Leipa" in i["name"]
               or "Vaasan" in i["name"] for i in receipt["items"])


def test_deleting_linked_transaction_unlinks_receipt(client):
    """ON DELETE SET NULL must not leave match_status as Linked."""
    groceries = cat_id(client, "Groceries")
    tx = add_tx(client, "2026-02-15", "S-MARKET", groceries, 11.02)
    text = (FIXTURES / "smarket_basics.txt").read_text(encoding="utf-8")
    created = client.post("/api/receipts/upload", json={"text": text}).get_json()
    rid = created["id"]
    client.post(f"/api/receipts/{rid}/link", json={"transaction_id": tx["id"]})
    assert client.delete(f"/api/transactions/{tx['id']}").status_code == 204

    listed = next(r for r in client.get("/api/receipts").get_json() if r["id"] == rid)
    assert listed["transaction_id"] is None
    assert listed["match_status"] == "unmatched"
    detail = client.get(f"/api/receipts/{rid}").get_json()
    assert detail["match_status"] == "unmatched"
    assert detail["transaction"] is None
    assert _attention(client)["needs_choice"] == 1


def test_undo_import_unlinks_receipt(client):
    groceries = cat_id(client, "Groceries")
    from data.schema import db_conn
    with db_conn() as conn:
        batch = conn.execute(
            "INSERT INTO import_batches (user_id, filename, status) "
            "VALUES (%s, %s, 'completed') RETURNING id",
            (config.LOCAL_USER_ID, "undo-receipt.csv"),
        ).fetchone()["id"]
        tx_id = conn.execute(
            "INSERT INTO transactions "
            "(user_id, date, store, category_id, amount, type, import_batch_id) "
            "VALUES (%s, %s, %s, %s, %s, 'expense', %s) RETURNING id",
            (config.LOCAL_USER_ID, "2026-02-15", "S-MARKET", groceries, 11.02, batch),
        ).fetchone()["id"]
    text = (FIXTURES / "smarket_basics.txt").read_text(encoding="utf-8")
    created = client.post("/api/receipts/upload", json={"text": text}).get_json()
    rid = created["id"]
    client.post(f"/api/receipts/{rid}/link", json={"transaction_id": tx_id})
    res = client.post(f"/api/import/batch/{batch}/undo")
    assert res.status_code == 200, res.get_json()
    listed = next(r for r in client.get("/api/receipts").get_json() if r["id"] == rid)
    assert listed["match_status"] == "unmatched"
    assert listed["transaction_id"] is None
    assert _attention(client)["needs_choice"] == 1


def test_dangling_linked_receipt_is_repaired_on_read(client):
    """Rows left Linked after the FK cleared transaction_id heal on list/badge."""
    from data.schema import db_conn
    text = (FIXTURES / "smarket_basics.txt").read_text(encoding="utf-8")
    created = client.post("/api/receipts/upload", json={"text": text}).get_json()
    rid = created["id"]
    client.post(f"/api/receipts/{rid}/link", json={"transaction_id": None})
    with db_conn() as conn:
        conn.execute(
            "UPDATE receipts SET match_status = 'manual', transaction_id = NULL "
            "WHERE id = %s",
            (rid,),
        )
    listed = next(r for r in client.get("/api/receipts").get_json() if r["id"] == rid)
    assert listed["match_status"] == "unmatched"
    assert _attention(client)["needs_choice"] == 1


def test_upload_csv_file(client, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RECEIPTS_DIR", str(tmp_path / "receipts"))
    csv_bytes = (
        b"name,quantity,unit_price,total_price,date,merchant,receipt_total\n"
        b"Barilla Spaghetti,1,1.89,1.89,2026-03-01,K-Market,1.89\n"
    )
    res = client.post(
        "/api/receipts/upload",
        data={"file": (io.BytesIO(csv_bytes), "items.csv")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 201, res.get_json()
    data = res.get_json()
    assert data["source_type"] == "csv"
    assert data["items"][0]["name"] == "Barilla Spaghetti"


def test_search_receipt_items_and_ai_tool(client, monkeypatch):
    text = (FIXTURES / "kmarket_pasta.txt").read_text(encoding="utf-8")
    client.post("/api/receipts/upload", json={"text": text})
    # Second receipt with more pasta
    client.post("/api/receipts/upload", json={
        "text": (FIXTURES / "lidl_mixed.txt").read_text(encoding="utf-8")
    })

    res = client.get("/api/receipts/items?q=pasta|spaghetti|penne|barilla|rummo")
    assert res.status_code == 200
    data = res.get_json()
    assert data["count"] >= 3
    assert data["total"] > 0
    assert data["total_eur"]

    from ai.tools import expand_item_query, search_receipt_items
    assert "spaghetti" in expand_item_query("pasta")
    assert "barilla" in expand_item_query("pasta")

    # Tool goes through the same Flask routes in-process.
    result = search_receipt_items(q="pasta", period="all_time")
    assert result["count"] >= 3
    assert result["total_eur"]
    names = " ".join(i["name"].lower() for i in result["items"])
    assert "barilla" in names or "spaghetti" in names
    assert "rummo" in names or "penne" in names or "pirkka" in names


def test_receipt_items_count_at_split_share(client):
    groceries = cat_id(client, "Groceries")
    tx = client.post("/api/transactions", json={
        "date": "2026-03-01",
        "store": "K MARKET",
        "category_id": groceries,
        "amount": 5.94,
        "original_amount": 11.88,
        "type": "expense",
    }).get_json()
    text = (FIXTURES / "kmarket_pasta.txt").read_text(encoding="utf-8")
    up = client.post("/api/receipts/upload", json={
        "text": text, "prefer_ai": False,
    }).get_json()
    assert up["match_status"] == "auto"
    assert up["transaction_id"] == tx["id"]

    res = client.get("/api/receipts/items?q=barilla|spaghetti|pasta")
    data = res.get_json()
    assert data["counted_at_share"] is True
    assert data["share_note"]
    # Full Barilla on the receipt is 1,89; at ½ share → 0,95.
    barilla = next(i for i in data["items"] if "barilla" in i["name"].lower())
    assert abs(barilla["total_price"] - 0.95) <= 0.02
    assert "share" in (barilla.get("share_note") or "").lower()

    from ai.tools import search_receipt_items
    tool = search_receipt_items(q="barilla", period="all_time")
    assert tool.get("counted_at_share") is True
    assert tool.get("share_note")


def test_photo_like_png_fixtures_exist():
    index = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
    for entry in index:
        png = FIXTURES / entry["image"]
        assert png.is_file() and png.stat().st_size > 1000


def test_schema_has_receipt_tables():
    from data import db
    with db.db_conn() as conn:
        tables = {
            r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert "receipts" in tables
    assert "receipt_items" in tables


def test_init_db_keeps_receipts_additive(tmp_path):
    """Creating receipts tables does not rewrite existing transactions."""
    from data import db
    from data.schema import init_db, seed_local_user

    original = config.SQLITE_PATH
    path = str(tmp_path / "older.db")
    db.reset_pool(path)
    try:
        init_db()
        seed_local_user()
        with db.db_conn() as conn:
            conn.execute("DROP TABLE receipt_items")
            conn.execute("DROP TABLE receipts")
            groceries = conn.execute(
                "SELECT id FROM categories WHERE name='Groceries' AND type='expense'"
            ).fetchone()["id"]
            conn.execute(
                "INSERT INTO transactions (user_id, date, store, category_id, amount, type) "
                "VALUES (%s, '2026-01-01', 'Keep me', %s, 4.2, 'expense')",
                (config.LOCAL_USER_ID, groceries),
            )
        before = None
        with db.db_conn() as conn:
            before = conn.execute(
                "SELECT store, amount FROM transactions"
            ).fetchone()
        init_db()
        with db.db_conn() as conn:
            after = conn.execute(
                "SELECT store, amount FROM transactions"
            ).fetchone()
            receipts = conn.execute(
                "SELECT name FROM sqlite_master WHERE name='receipts'"
            ).fetchone()
        assert after["store"] == before["store"]
        assert after["amount"] == before["amount"]
        assert receipts is not None
    finally:
        db.reset_pool(original)


def _attention(client):
    res = client.get("/api/receipts/attention")
    assert res.status_code == 200
    return res.get_json()


def test_attention_counts_unlinked_receipts_only(client):
    """Badge fodder: existing receipts that are not linked — not inbox-seen."""
    assert _attention(client)["needs_choice"] == 0

    text = (FIXTURES / "smarket_basics.txt").read_text(encoding="utf-8")
    created = client.post("/api/receipts/upload", json={"text": text}).get_json()
    rid = created["id"]
    # Force unmatched so the badge must show it (auto-link would zero it).
    client.post(f"/api/receipts/{rid}/link", json={"transaction_id": None})
    assert _attention(client)["needs_choice"] == 1

    groceries = cat_id(client, "Groceries")
    tx = add_tx(client, created["receipt_date"] or "2026-02-15",
                "S-MARKET", groceries, created["total"] or 11.02)
    client.post(f"/api/receipts/{rid}/link", json={"transaction_id": tx["id"]})
    assert _attention(client)["needs_choice"] == 0

    client.post(f"/api/receipts/{rid}/link", json={"transaction_id": None})
    assert _attention(client)["needs_choice"] == 1

    assert client.delete(f"/api/receipts/{rid}").status_code == 200
    assert client.get("/api/receipts").get_json() == []
    assert _attention(client)["needs_choice"] == 0


def test_attention_survives_orphan_inbox_seen_row(client):
    """Deleting a receipt must clear the badge even if inbox_seen is left behind."""
    from data.schema import db_conn
    from core import current_user_id

    text = (FIXTURES / "kmarket_pasta.txt").read_text(encoding="utf-8")
    created = client.post("/api/receipts/upload", json={"text": text}).get_json()
    rid = created["id"]
    client.post(f"/api/receipts/{rid}/link", json={"transaction_id": None})
    assert _attention(client)["needs_choice"] == 1

    # Simulate an inbox import trail pointing at this receipt.
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO receipt_inbox_seen "
            "(user_id, content_hash, source_filename, receipt_id, status, error, seen_at) "
            "VALUES (%s, %s, %s, %s, 'imported', NULL, datetime('now'))",
            (current_user_id(), "fakehash-attention", "k.pdf", rid),
        )

    assert client.delete(f"/api/receipts/{rid}").status_code == 200
    # Orphan seen row may still say imported (receipt_id SET NULL) — badge
    # must follow the receipts table, not that trail.
    with db_conn() as conn:
        seen = conn.execute(
            "SELECT status, receipt_id FROM receipt_inbox_seen "
            "WHERE content_hash = %s",
            ("fakehash-attention",),
        ).fetchone()
    assert seen["status"] == "imported"
    assert seen["receipt_id"] is None
    assert _attention(client)["needs_choice"] == 0
