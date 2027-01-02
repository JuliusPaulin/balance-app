"""Sign the bundled "Send to Balance" Shortcut and open it in Shortcuts.app.

Primary setup path for the iPhone inbox: one click in Balance runs
``shortcuts sign --mode anyone`` on the shipped unsigned recipe, then
``open``s the signed file so Shortcuts shows its Add Shortcut sheet. The
shortcut then syncs to the iPhone through Shortcuts iCloud sync.

Signing needs a Mac signed into iCloud. It does **not** need a paid Apple
Developer account. ``--mode anyone`` is the right choice for installing on
your own devices (``people`` / contacts is stricter and worse for this).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import Callable

import config

SHORTCUT_FILENAME = "Send to Balance.shortcut"
# Must be exactly this basename: Shortcuts' Add Shortcut sheet takes the
# import name from the file (minus .shortcut). "Send to Balance.signed"
# was what Julius got when the signed copy kept a ".signed" infix.
SIGNED_FILENAME = "Send to Balance.shortcut"
SHORTCUT_DISPLAY_NAME = "Send to Balance"

# Injected in tests. Production uses shutil.which / subprocess.run / open.
_Which = Callable[[str], str | None]
_Runner = Callable[..., subprocess.CompletedProcess]
_Opener = Callable[[str], None]


def unsigned_recipe_path() -> str | None:
    """Path to the unsigned recipe in the checkout or PyInstaller bundle."""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(os.path.dirname(here), "shortcuts", SHORTCUT_FILENAME),
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, os.path.join(meipass, "shortcuts", SHORTCUT_FILENAME))
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def signed_output_path() -> str:
    """Writable signed copy beside the database (Application Support).

    Lives in a different directory from the bundled unsigned recipe, so the
    shared ``Send to Balance.shortcut`` basename is safe and is what Shortcuts
    shows as the install name.
    """
    base = os.path.dirname(os.path.abspath(config.SQLITE_PATH))
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, SIGNED_FILENAME)


def _default_open(path: str) -> None:
    subprocess.Popen(["open", path])  # noqa: S603


def _classify_sign_failure(returncode: int, stderr: str, stdout: str) -> tuple[str, str]:
    """Map shortcuts CLI failure text to a stable error code + user message."""
    blob = f"{stderr}\n{stdout}".lower()
    if any(
        needle in blob
        for needle in (
            "icloud",
            "not signed in",
            "sign in",
            "apple account",
            "apple id",
            "no account",
        )
    ):
        return (
            "icloud_required",
            "Sign in to iCloud on this Mac (System Settings → Apple Account), "
            "then try again. Or set it up manually below.",
        )
    if "command not found" in blob or "no such file" in blob and "shortcuts" in blob:
        return (
            "cli_missing",
            "The shortcuts command is missing. Open the Shortcuts app once, "
            "then try again. Or set it up manually below.",
        )
    detail = (stderr or stdout or f"exit {returncode}").strip()
    if len(detail) > 280:
        detail = detail[:277] + "…"
    return (
        "sign_failed",
        f"Could not sign the Shortcut ({detail}). Set it up manually below.",
    )


def sign_and_open(
    *,
    platform: str | None = None,
    which: _Which | None = None,
    run: _Runner | None = None,
    open_path: _Opener | None = None,
    unsigned_path: str | None = None,
    output_path: str | None = None,
    mode: str = "anyone",
) -> dict:
    """Sign the bundled recipe and open the signed file.

    Returns ``{"ok": True, "signed_path": ...}`` or
    ``{"ok": False, "error": <code>, "message": ...}``.
    """
    plat = sys.platform if platform is None else platform
    which_fn = shutil.which if which is None else which
    run_fn = subprocess.run if run is None else run
    open_fn = _default_open if open_path is None else open_path

    if plat != "darwin":
        return {
            "ok": False,
            "error": "macos_only",
            "message": (
                "Signing the Shortcut only works on a Mac. "
                "Set it up manually below, or run Balance on your Mac."
            ),
        }

    if which_fn("shortcuts") is None:
        return {
            "ok": False,
            "error": "cli_missing",
            "message": (
                "The shortcuts command is missing. Open the Shortcuts app once "
                "(it installs the CLI), then try again. Or set it up manually below."
            ),
        }

    src = unsigned_path if unsigned_path is not None else unsigned_recipe_path()
    if not src or not os.path.isfile(src):
        return {
            "ok": False,
            "error": "recipe_missing",
            "message": (
                "This build does not include the Shortcut recipe. "
                "Set it up manually below."
            ),
        }

    dest = output_path if output_path is not None else signed_output_path()
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)

    try:
        completed = run_fn(
            [
                "shortcuts",
                "sign",
                "--mode",
                mode,
                "--input",
                src,
                "--output",
                dest,
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except FileNotFoundError:
        return {
            "ok": False,
            "error": "cli_missing",
            "message": (
                "The shortcuts command is missing. Open the Shortcuts app once, "
                "then try again. Or set it up manually below."
            ),
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": "sign_failed",
            "message": "Signing timed out. Set it up manually below.",
        }
    except OSError as exc:
        return {
            "ok": False,
            "error": "sign_failed",
            "message": f"Could not run shortcuts ({exc}). Set it up manually below.",
        }

    if getattr(completed, "returncode", 1) != 0:
        code, message = _classify_sign_failure(
            getattr(completed, "returncode", 1),
            getattr(completed, "stderr", "") or "",
            getattr(completed, "stdout", "") or "",
        )
        return {"ok": False, "error": code, "message": message}

    if not os.path.isfile(dest):
        return {
            "ok": False,
            "error": "sign_failed",
            "message": (
                "Signing reported success but no file was written. "
                "Set it up manually below."
            ),
        }

    # Defence in depth: if a caller still passed a "*.signed.shortcut" path,
    # copy to the canonical basename before opening so Add Shortcut never
    # offers "Send to Balance.signed". The watcher never looks the Shortcut
    # up by name — renamed / leftover ".signed" installs keep working.
    open_dest = dest
    base = os.path.basename(dest)
    if base != SIGNED_FILENAME and base.lower().endswith(".shortcut"):
        canonical = os.path.join(os.path.dirname(dest) or ".", SIGNED_FILENAME)
        if os.path.abspath(canonical) != os.path.abspath(dest):
            try:
                shutil.copy2(dest, canonical)
                open_dest = canonical
            except OSError:
                open_dest = dest

    try:
        open_fn(open_dest)
    except OSError as exc:
        return {
            "ok": False,
            "error": "open_failed",
            "message": (
                f"Signed, but could not open Shortcuts ({exc}). "
                f"Open this file yourself: {open_dest}"
            ),
            "signed_path": open_dest,
        }

    return {
        "ok": True,
        "signed_path": open_dest,
        "shortcut_name": SHORTCUT_DISPLAY_NAME,
        "message": (
            "Shortcuts should ask you to Add Shortcut as "
            f"“{SHORTCUT_DISPLAY_NAME}”. After that it syncs "
            "to your iPhone when Shortcuts iCloud sync is on."
        ),
    }
