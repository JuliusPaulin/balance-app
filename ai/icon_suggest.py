"""Ask the local model which icon fits a category name.

Only a fallback for ``services.category_icons.keyword_icon``, and only when a
model is already up: this never downloads weights and never starts a server,
because the person is typing a name into a box, not asking the assistant a
question. The cloud backend is skipped on purpose: a category name is a small
thing, but this app's rule is that nothing leaves the disk unasked.
"""

import concurrent.futures
import re

from ai.backends import get_backend

TIMEOUT_SECONDS = 8

_SYSTEM = (
    "Pick the one icon name from this list that best fits a spending category "
    "called {name!r}. Answer with the icon name only.\n\nIcons: {icons}"
)


def _ready(backend):
    if getattr(backend, "name", "") == "anthropic":
        return False
    state = backend.status()
    if "state" in state:  # the bundled server: ready means up, not startable
        return state.get("state") == "ready"
    return bool(state.get("reachable") and state.get("model_installed"))


def _ask(backend, name, names):
    system = _SYSTEM.format(name=name, icons=", ".join(names))
    turn = backend.complete(system, [{"role": "user", "content": name}])
    valid = set(names)
    for token in re.findall(r"[a-z0-9-]+", (turn.text or "").lower()):
        if token in valid:
            return token
    return None


def model_icon(name, names):
    """An icon from ``names``, or None for not ready, slow, wrong or failed."""
    try:
        backend = get_backend()
        if not _ready(backend):
            return None
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            return pool.submit(_ask, backend, name, names).result(
                timeout=TIMEOUT_SECONDS)
        finally:
            pool.shutdown(wait=False)
    except Exception:
        return None
