"""The category icon set, and the keyword step of choosing one.

The icons are Lucide, built into ``static/icons/category-icons.json`` by
``scripts/build_category_icons.py``. That one file is the source: the server
reads it to validate and suggest, and the browser gets the same icons from the
generated ``static/js/category-icons.js``.

``keyword_icon`` must pick the same icon as ``categoryIconName`` in
``static/js/core.js`` for the same name, so a category looks the same on
screen as the suggestion endpoint said it would. If you change one, change
the other.
"""

import json
import os
import re
import sys
import unicodedata

FALLBACK = "circle-ellipsis"

# Default category name (normalised) -> icon.
DEFAULT_ICONS = {
    "car charging": "plug-zap", "car maintenance": "wrench",
    "car parking": "square-parking", "car payment": "car",
    "clothing": "shirt", "condo fees": "building-2", "debt": "hand-coins",
    "dog": "dog", "electronics": "laptop", "entertainment": "clapperboard",
    "exercise": "dumbbell", "gas": "fuel", "gifts": "gift",
    "going out": "wine", "groceries": "shopping-cart",
    "home maintenance": "hammer", "insurance": "shield-check",
    "investments": "trending-up", "lunch": "sandwich", "medical": "pill",
    "other": "circle-ellipsis", "public transportation": "tram-front",
    "rent": "house", "restaurant": "utensils-crossed",
    "telecom": "smartphone", "travel": "plane", "utilities": "zap",
    "work": "briefcase", "job": "banknote", "side project": "lightbulb",
    "kela": "landmark", "expense reimbursement": "receipt",
}


def _app_root():
    """The folder holding ``static/``: the bundle's own, or the checkout."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for base in (getattr(sys, "_MEIPASS", None), here):
        if base and os.path.isfile(
                os.path.join(base, "static", "icons", "category-icons.json")):
            return base
    return here


def normalise(text):
    """Lowercase, accents stripped, anything but letters and digits a space."""
    text = unicodedata.normalize("NFD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _load():
    path = os.path.join(_app_root(), "static", "icons", "category-icons.json")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["icons"]


ICONS = _load()
"""``{name: {"svg": ..., "keywords": [...]}}``, loaded once."""

_ORDER = list(ICONS)  # curated order: general icons first, ties go to the earlier
_WORDS = {name: set(normalise(" ".join(info["keywords"] + [name])).split())
          for name, info in ICONS.items()}


def _hit(word, keyword):
    if word == keyword:
        return 2
    if len(word) >= 4 and len(keyword) >= 4 and (
            word.startswith(keyword) or keyword.startswith(word)):
        return 1
    return 0


def keyword_icon(name):
    """The icon a name points to without asking anyone, or None.

    The default names first; then the icon whose keywords match most of the
    name's words (an exact word counts twice a stem; the last word, usually the
    main noun, gets +0.5 when it hits), ties to the earlier icon in the set.
    """
    norm = normalise(name)
    if norm in DEFAULT_ICONS:
        return DEFAULT_ICONS[norm]
    words = norm.split()
    best, best_score = None, 0
    for icon in _ORDER:
        score = 0
        for i, w in enumerate(words):
            top = max((_hit(w, k) for k in _WORDS[icon]), default=0)
            if top and i == len(words) - 1:
                top += 0.5
            score += top
        if score > best_score:
            best, best_score = icon, score
    return best


def icon_names():
    return list(_ORDER)
