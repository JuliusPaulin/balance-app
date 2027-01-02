"""Personal CPI — summary, history, contributors, products, category map."""

from flask import Blueprint, jsonify, request

from core import current_user_id
from data.schema import db_conn
from services import cpi as cpi_service
from services import cpi_statfin

bp = Blueprint("cpi", __name__)


def _as_of_arg():
    value = (request.args.get("as_of") or "").strip()
    return value or None


def _months_arg(default=12):
    raw = request.args.get("months")
    if raw is None or raw == "":
        return default
    try:
        return max(1, min(60, int(raw)))
    except ValueError:
        return default


@bp.get("/api/cpi/summary")
def cpi_summary():
    """Dashboard card: Personal CPI vs Finland for the last completed month."""
    with db_conn() as conn:
        data = cpi_service.compute_personal_cpi(
            conn, current_user_id(),
            as_of=_as_of_arg(),
            months=_months_arg(13),
            offline=request.args.get("offline") == "1",
        )
    # Slim payload for the card — Trends asks /history for the rest.
    return jsonify({
        "as_of": data["as_of"],
        "personal_yoy": data["personal_yoy"],
        "personal_yoy_pct": data["personal_yoy_pct"],
        "finland_as_of": data.get("finland_as_of"),
        "finland_yoy": data["finland_yoy"],
        "finland_yoy_pct": data["finland_yoy_pct"],
        "grocery_layer_active": data["grocery_layer_active"],
        "basis": data["basis"],
        "sufficiency": data["sufficiency"],
        "official": data["official"],
    })


@bp.get("/api/cpi")
@bp.get("/api/cpi/history")
def cpi_history():
    """Full Personal CPI detail for the Trends section."""
    with db_conn() as conn:
        data = cpi_service.compute_personal_cpi(
            conn, current_user_id(),
            as_of=_as_of_arg(),
            months=_months_arg(13),
            offline=request.args.get("offline") == "1",
        )
    return jsonify(data)


@bp.get("/api/cpi/products")
def cpi_products():
    with db_conn() as conn:
        data = cpi_service.compute_personal_cpi(
            conn, current_user_id(),
            as_of=_as_of_arg(),
            months=_months_arg(13),
            offline=request.args.get("offline") == "1",
        )
    q = (request.args.get("q") or "").strip().lower()
    products = data.get("products") or []
    if q:
        products = [p for p in products if q in (p.get("key") or "").lower()
                    or q in (p.get("label") or "").lower()]
    return jsonify({
        "as_of": data["as_of"],
        "basis": data["basis"],
        "grocery_layer_active": data["grocery_layer_active"],
        "products": products,
    })


@bp.get("/api/cpi/category-map")
def get_category_map():
    with db_conn() as conn:
        mapping = cpi_service.load_category_map(conn, current_user_id())
    return jsonify({
        "items": [
            {"category": k, "coicop": v["coicop"], "label": v.get("label")}
            for k, v in sorted(mapping.items())
        ]
    })


@bp.put("/api/cpi/category-map")
def put_category_map():
    body = request.get_json(silent=True) or {}
    category = (body.get("category") or body.get("category_name") or "").strip()
    coicop = (body.get("coicop") or "").strip()
    label = body.get("label")
    if not category or not coicop:
        return jsonify({"error": "category and coicop are required"}), 400
    with db_conn() as conn:
        cpi_service.save_category_map_entry(
            conn, current_user_id(), category, coicop,
            label=label if isinstance(label, str) else None,
        )
        mapping = cpi_service.load_category_map(conn, current_user_id())
    return jsonify({
        "ok": True,
        "items": [
            {"category": k, "coicop": v["coicop"], "label": v.get("label")}
            for k, v in sorted(mapping.items())
        ],
    })


@bp.post("/api/cpi/refresh")
def cpi_refresh():
    """Fetch Statistics Finland CPI into the local cache."""
    try:
        with db_conn() as conn:
            data = cpi_statfin.get_cached_cpi(
                conn, force=True, offline=False,
            )
        return jsonify({
            "ok": True,
            "cached_at": data.get("cached_at") or data.get("fetched_at"),
            "source": data.get("source"),
            "table": data.get("table"),
            "n_coicops": len(data.get("series") or {}),
        })
    except cpi_statfin.StatFinError as exc:
        return jsonify({"error": str(exc)}), 502
