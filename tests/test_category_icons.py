"""Category icons: storage, validation, and how a name gets one.

The model is faked. What is tested is the order (keyword, model, fallback), that
a model reply is only taken when it names a real icon, and that the browser and
the server hold the same set.
"""

import json
import os
import re
from types import SimpleNamespace

import pytest

import ai.icon_suggest as icon_suggest
from data import db
from services import category_icons

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_schema_has_icon_column(client):
    with db.db_conn() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(categories)").fetchall()}
    assert "icon" in cols


def test_create_and_update_icon(client, login, make_user):
    make_user()
    res = client.post("/api/categories", json={"name": "Sauna", "type": "expense",
                                               "icon": "bath", "color": "#10b981"})
    assert res.status_code == 201
    cat = res.get_json()
    assert cat["icon"] == "bath"
    res = client.put(f"/api/categories/{cat['id']}", json={"icon": "flame"})
    assert res.get_json()["icon"] == "flame"
    res = client.put(f"/api/categories/{cat['id']}", json={"icon": None})
    assert res.get_json()["icon"] is None


def test_unknown_icon_is_refused(client, login, make_user):
    make_user()
    res = client.post("/api/categories", json={"name": "X", "type": "expense", "icon": "nope"})
    assert res.status_code == 400 and "error" in res.get_json()
    made = client.post("/api/categories", json={"name": "Y", "type": "expense"}).get_json()
    res = client.put(f"/api/categories/{made['id']}", json={"icon": "<script>"})
    assert res.status_code == 400


def test_bad_color_is_refused(client, login, make_user):
    make_user()
    res = client.post("/api/categories", json={"name": "X", "type": "expense", "color": "red"})
    assert res.status_code == 400


def _suggest(client, name):
    return client.post("/api/categories/suggest-icon", json={"name": name, "type": "expense"}).get_json()


class _Backend:
    name = "fake"

    def __init__(self, reply=None, ready=True, boom=False):
        self.reply, self._ready, self.boom, self.calls = reply, ready, boom, 0

    def status(self):
        return {"reachable": self._ready, "model_installed": self._ready}

    def complete(self, system, messages, tools=None, on_token=None):
        self.calls += 1
        if self.boom:
            raise RuntimeError("down")
        return SimpleNamespace(text=self.reply, tool_calls=[])


def test_keyword_suggestions(client, login, make_user):
    make_user()
    assert _suggest(client, "Groceries") == {"icon": "shopping-cart", "source": "keyword"}
    res = _suggest(client, "Climbing")
    assert res["source"] == "keyword" and res["icon"] == "mountain"
    assert _suggest(client, "Kahvi")["icon"] == "coffee"


def test_last_word_and_curated_order_break_ties():
    assert category_icons.keyword_icon("Car insurance") == "shield-check"
    assert category_icons.keyword_icon("Bike repair") == "wrench"
    assert category_icons.keyword_icon("Pet food") != "bird"
    assert category_icons.keyword_icon("Cigarettes") == "cigarette"


def test_unplaced_name_without_a_ready_model_falls_back(client, login, make_user, monkeypatch):
    make_user()
    backend = _Backend(ready=False)
    monkeypatch.setattr(icon_suggest, "get_backend", lambda: backend)
    assert _suggest(client, "Zzqx") == {"icon": "circle-ellipsis", "source": "fallback"}
    assert backend.calls == 0


def test_model_reply_is_used_when_it_names_an_icon(client, login, make_user, monkeypatch):
    make_user()
    monkeypatch.setattr(icon_suggest, "get_backend", lambda: _Backend("  Bike.\n"))
    assert _suggest(client, "Zzqx") == {"icon": "bike", "source": "model"}


def test_model_reply_outside_the_list_falls_back(client, login, make_user, monkeypatch):
    make_user()
    monkeypatch.setattr(icon_suggest, "get_backend", lambda: _Backend("spaceship"))
    assert _suggest(client, "Zzqx")["source"] == "fallback"


def test_model_failure_falls_back(client, login, make_user, monkeypatch):
    make_user()
    monkeypatch.setattr(icon_suggest, "get_backend", lambda: _Backend(boom=True))
    assert _suggest(client, "Zzqx")["source"] == "fallback"


def test_cloud_backend_is_never_asked(client, login, make_user, monkeypatch):
    make_user()
    backend = _Backend("bike")
    backend.name = "anthropic"
    monkeypatch.setattr(icon_suggest, "get_backend", lambda: backend)
    assert _suggest(client, "Zzqx")["source"] == "fallback"
    assert backend.calls == 0


def test_json_and_js_hold_the_same_icons():
    with open(os.path.join(ROOT, "static", "icons", "category-icons.json"), encoding="utf-8") as fh:
        icons = json.load(fh)["icons"]
    with open(os.path.join(ROOT, "static", "js", "category-icons.js"), encoding="utf-8") as fh:
        js = fh.read()
    body = js[js.index("const CATEGORY_ICONS = ") + len("const CATEGORY_ICONS = "):].rstrip().rstrip(";")
    assert json.loads(body) == icons


def test_every_default_category_has_an_icon():
    from data.schema import EXPENSE_CATEGORIES, INCOME_CATEGORIES
    for name in EXPENSE_CATEGORIES + INCOME_CATEGORIES:
        key = category_icons.normalise(name)
        assert category_icons.DEFAULT_ICONS[key] in category_icons.ICONS, name


def test_icon_markup_is_plain():
    assert len(category_icons.ICONS) >= 150
    for name, info in category_icons.ICONS.items():
        svg = info["svg"]
        assert svg.strip(), name
        assert "<script" not in svg.lower(), name
        assert not re.search(r"\son\w+\s*=", svg, re.I), name
