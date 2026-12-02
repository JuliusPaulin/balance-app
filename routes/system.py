"""The app's own endpoints: the page itself, who the user is, health checks,
backups and quit."""

from flask import Blueprint, request, jsonify, render_template
from data.schema import db_conn, backup_db, list_backups
import config
from core import current_user_id, _ensure_csrf_token
from services import updates
from services.update_session import UpdateActionError

bp = Blueprint("system", __name__)


@bp.route("/healthz")
def healthz():
    """Liveness probe for Render health checks. No auth, minimal work (no DB)."""
    return jsonify({"status": "ok"})


@bp.route("/healthz/db")
def healthz_db():
    """DB keep-alive probe: runs a trivial query so a periodic ping keeps the
    Supabase free-tier project from pausing after ~7 days idle. Kept separate
    from /healthz so Render's frequent liveness checks stay DB-free."""
    try:
        with db_conn() as conn:
            conn.execute("SELECT 1")
        return jsonify({"status": "ok", "db": True})
    except Exception:
        return jsonify({"status": "error", "db": False}), 503


# ── Pages ──────────────────────────────────────────────────────────────

@bp.route("/")
def index():
    # `desktop_shell` is set by main.py and absent when the server is run on
    # its own for development. It reserves the strip the window's own
    # close/minimise/zoom buttons are drawn into, which exists in the app and
    # not in a browser tab.
    return render_template(
        "index.html", desktop_shell=getattr(config, "DESKTOP_SHELL", False))


@bp.route("/api/window/appearance", methods=["POST"])
def window_appearance():
    """The page telling the window which theme it is wearing.

    The title bar is drawn by macOS in an appearance of its own, and on a Mac
    set to Dark Mode that is a black strip above a white sidebar — the "black
    bar" the window used to wear. The theme lives in the browser's
    localStorage, so only the page can say which one is on.

    This works because the server runs inside the desktop process: the hook
    main.py registers reaches the real window. Outside it there is no hook and
    this does nothing, which is right for a browser tab.
    """
    theme = (request.get_json(silent=True) or {}).get("theme")
    if theme not in ("light", "dark"):
        return jsonify({"error": "theme must be 'light' or 'dark'"}), 400
    hook = getattr(config, "WINDOW_THEME_HOOK", None)
    if hook is not None:
        hook(theme)
    return jsonify({"applied": hook is not None, "theme": theme})


@bp.route("/api/window/<action>", methods=["POST"])
def window_action(action):
    """Close, minimise or zoom the window.

    The window is frameless — macOS draws it no title bar and therefore no
    buttons — so the page draws its own, and they call this. Same trick as the
    appearance route: the server runs inside the desktop process, so the hook
    main.py registers reaches the real window.
    """
    if action not in ("close", "minimise", "zoom"):
        return jsonify({"error": f"unknown window action {action!r}"}), 400
    hook = getattr(config, "WINDOW_ACTION_HOOK", None)
    if hook is not None:
        hook(action)
    return jsonify({"applied": hook is not None, "action": action})


@bp.route("/api/me")
def me():
    """Minimal app-state endpoint for the SPA.

    Single-user local app — no login, so there is no identity to report. This
    carries the per-session CSRF token the fetch wrapper echoes back, and the
    version, so Settings can show which build you are on.
    """
    return jsonify({
        "csrf_token": _ensure_csrf_token(),
        "version": config.APP_VERSION,
    })


# ── Native app updates ───────────────────────────────────────────────

def _update_error_response(exc):
    """Translate updater state errors into a clear local API response."""
    if isinstance(exc, updates.MainThreadTimeout) and exc.operation_started:
        return jsonify({
            "pending": True,
            "message": "The native update operation is still running; refresh status shortly.",
        }), 202
    if isinstance(exc, (updates.UpdateBusy,
                        updates.UpdatePreferenceNotSupported)):
        status_code = 409
    else:
        status_code = 503
    return jsonify({"error": str(exc)}), status_code


@bp.route("/api/updates")
def get_update_status():
    try:
        return jsonify(updates.status())
    except updates.MainThreadTimeout as exc:
        return _update_error_response(exc)
    except updates.UpdateUnavailable as exc:
        return _update_error_response(exc)


@bp.route("/api/updates/check", methods=["POST"])
def check_for_updates():
    """Start Sparkle's user-initiated check. The card draws the progress."""
    try:
        updates.check_for_updates()
        return jsonify(updates.status()), 202
    except (updates.UpdateUnavailable, updates.UpdateBusy,
            updates.MainThreadTimeout) as exc:
        return _update_error_response(exc)


@bp.route("/api/updates/session", methods=["POST"])
def update_session_action():
    """Answer the update card: install, later, skip, cancel, retry, or close."""
    body = request.get_json(silent=True)
    if (not isinstance(body, dict) or set(body) != {"action"}
            or not isinstance(body.get("action"), str)):
        return jsonify({"error": "An update action is required."}), 400
    action = body["action"]
    try:
        updates.act(action)
        return jsonify(updates.status())
    except UpdateActionError as exc:
        return jsonify({"error": str(exc)}), 409
    except (updates.UpdateUnavailable, updates.UpdateBusy,
            updates.MainThreadTimeout) as exc:
        return _update_error_response(exc)


@bp.route("/api/updates/preferences", methods=["PUT"])
def update_preferences():
    """Persist the user's Sparkle automatic-check/download preferences."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not body:
        return jsonify({"error": "A JSON object with update preferences is required."}), 400
    allowed = {"automatic_checks", "automatic_installation"}
    if set(body) - allowed:
        return jsonify({"error": "Unknown update preference."}), 400
    if any(type(value) is not bool for value in body.values()):
        return jsonify({"error": "Update preferences must be booleans."}), 400
    try:
        updates.set_preferences(body)
        return jsonify(updates.status())
    except (updates.UpdateUnavailable, updates.UpdateBusy,
            updates.UpdatePreferenceNotSupported,
            updates.MainThreadTimeout) as exc:
        return _update_error_response(exc)


# ── Backups ────────────────────────────────────────────────────────

@bp.route("/api/backups")
def get_backups():
    current_user_id()
    return jsonify(list_backups())


@bp.route("/api/backups", methods=["POST"])
def create_backup():
    current_user_id()
    reason = (request.json or {}).get("reason", "manual")
    path = backup_db(reason)
    return jsonify({"path": path, "ok": path is not None})


# ── Quit ──────────────────────────────────────────────────────────

@bp.route("/api/quit", methods=["POST"])
def quit_app():
    # AppKit must receive the quit so Sparkle can install a queued update.
    hook = getattr(config, "WINDOW_QUIT_HOOK", None)
    if hook is not None:
        hook()
        return "", 204
    import os, signal
    backup_db("on-quit")
    os.kill(os.getpid(), signal.SIGTERM)
    return "", 204
