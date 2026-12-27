"""The update card's state, with no AppKit and no Sparkle.

Sparkle's user driver (services/updates.py) reports what the engine is doing
and carries the user's answer back. This module decides which screen that is
and which actions it offers. The integers match Sparkle 2.10.1's
SPUUserUpdateChoice and SPUUserUpdateStage enums, in declared order.
"""

from __future__ import annotations

from html.parser import HTMLParser
import threading


# SPUUserUpdateChoice in Sparkle/SPUUserUpdateState.h at tag 2.10.1.
CHOICE_SKIP = 0
CHOICE_INSTALL = 1
CHOICE_DISMISS = 2

# SPUUserUpdateStage, same header.
STAGE_NOT_DOWNLOADED = 0
STAGE_DOWNLOADED = 1
STAGE_INSTALLING = 2

_NOTES_LIMIT = 400

_ERROR_TEXT = {
    "offline": "Balance couldn't reach the update server. Check your connection and try again.",
    "download": "The update didn't download. Nothing on this Mac was changed.",
    "check": "Balance couldn't check for updates. Try again in a moment.",
}


class UpdateActionError(RuntimeError):
    """The card offered no such action in its current phase."""


class _NotesText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self._skip += 1
        if tag in {"p", "br", "li", "div", "h1", "h2", "h3", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self._skip:
            self._skip -= 1
        if tag in {"p", "li", "div", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def plain_notes(value, limit: int = _NOTES_LIMIT) -> str | None:
    """Release notes as a short plain paragraph. Markup is not kept."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    parser = _NotesText()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        raw = text
    else:
        raw = "".join(parser.parts)
    lines = [" ".join(line.split()) for line in raw.splitlines()]
    cleaned = "\n".join(line for line in lines if line).strip()
    if not cleaned:
        return None
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned[:limit].rsplit(" ", 1)[0].rstrip(" .,;:") or cleaned[:limit]
    return cut + "…"


def error_kind(domain, code, description) -> str:
    """Classify a Sparkle or URL error for the card. Anything else is a failed download."""
    try:
        number = int(code)
    except (TypeError, ValueError):
        number = None
    if domain == "NSURLErrorDomain" and number in {-1009, -1005, -1004, -1003, -1001, -1006}:
        return "offline"
    text = (description or "").lower()
    if any(word in text for word in ("offline", "not connected", "internet connection", "network connection")):
        return "offline"
    return "download"


class UpdateSession:
    """One update, from the moment Sparkle shows it until the card closes."""

    def __init__(self, current_version: str):
        self.current_version = current_version
        self._lock = threading.RLock()
        self._phase = "idle"
        self._version: str | None = None
        self._notes: str | None = None
        self._received = 0
        self._expected: int | None = None
        self._extract: float | None = None
        self._detail: str | None = None
        self._error: str | None = None
        self._error_kind: str | None = None
        self._information_only = False
        self._awaiting: str | None = None
        self._skipped: str | None = None
        self._focus = 0
        self._prompt = 0

    def view(self) -> dict:
        with self._lock:
            progress = self._progress()
            return {
                "phase": self._phase,
                "current_version": self.current_version,
                "version": self._version,
                "notes": self._notes,
                "progress": progress,
                "received": self._received or None,
                "expected": self._expected,
                "detail": self._detail,
                "error": self._error,
                "error_kind": self._error_kind,
                "actions": self._actions(),
                "skipped_version": self._skipped,
                "focus": self._focus,
                "prompt": self._prompt,
            }

    def _touch(self):
        self._prompt += 1

    def check_started(self):
        with self._lock:
            self._touch()
            self._phase = "checking"
            self._error = None
            self._error_kind = None
            self._detail = None
            self._extract = None
            self._received = 0
            self._expected = None
            self._awaiting = "cancel"
            self._information_only = False

    def update_found(self, *, version, notes, stage, information_only):
        with self._lock:
            self._touch()
            self._version = str(version) if version else None
            self._notes = plain_notes(notes)
            self._information_only = bool(information_only)
            self._error = None
            self._error_kind = None
            stage = int(stage)
            if stage == STAGE_INSTALLING:
                self._phase = "installing"
                self._awaiting = None
            elif stage == STAGE_DOWNLOADED:
                self._phase = "ready"
                self._awaiting = "choice"
            else:
                self._phase = "available"
                self._awaiting = "choice"
            self._detail = None

    def notes_arrived(self, text):
        with self._lock:
            notes = plain_notes(text)
            if notes:
                self._notes = notes

    def download_started(self):
        with self._lock:
            self._touch()
            self._phase = "downloading"
            self._detail = "download"
            self._awaiting = "cancel"
            self._received = 0
            self._expected = None
            self._extract = None

    def expected_length(self, length):
        with self._lock:
            try:
                value = int(length)
            except (TypeError, ValueError):
                return
            if value > 0:
                self._expected = value

    def received(self, length):
        with self._lock:
            try:
                value = int(length)
            except (TypeError, ValueError):
                return
            if value > 0:
                self._received += value

    def extracting(self):
        with self._lock:
            self._phase = "downloading"
            self._detail = "extract"
            self._awaiting = None
            self._extract = None

    def extraction_progress(self, progress):
        with self._lock:
            self._phase = "downloading"
            self._detail = "extract"
            self._awaiting = None
            try:
                value = float(progress)
            except (TypeError, ValueError):
                value = 0.0
            self._extract = min(1.0, max(0.0, value))

    def ready(self):
        with self._lock:
            self._touch()
            self._phase = "ready"
            self._detail = None
            self._awaiting = "choice"
            self._error = None

    def installing(self):
        with self._lock:
            self._touch()
            self._phase = "installing"
            self._detail = None
            self._awaiting = None

    def up_to_date(self):
        with self._lock:
            self._touch()
            self._phase = "uptodate"
            self._version = None
            self._awaiting = "ack"
            self._error = None
            self._error_kind = None

    def failed(self, kind: str):
        with self._lock:
            self._touch()
            if kind not in _ERROR_TEXT:
                kind = "download"
            self._phase = "error"
            self._error_kind = kind
            self._error = _ERROR_TEXT[kind]
            self._awaiting = "ack"
            self._detail = None

    def focus(self):
        with self._lock:
            self._focus += 1

    def dismissed(self):
        """Sparkle closed the interaction. The skipped version stays skipped."""
        with self._lock:
            self._close()

    def perform(self, action: str) -> dict:
        """Accept one card action and say which Sparkle reply it is.

        `choice` is an SPUUserUpdateChoice. `cancel` and `ack` are the other
        blocks Sparkle hands the driver. `retry` means the error was
        acknowledged and a new check should start.
        """
        with self._lock:
            if action not in self._actions():
                raise UpdateActionError("That update action isn't available.")
            if action == "install":
                self._awaiting = None
                return {"kind": "choice", "choice": CHOICE_INSTALL}
            if action == "later":
                self._close()
                return {"kind": "choice", "choice": CHOICE_DISMISS}
            if action == "skip":
                self._skipped = self._version
                self._close()
                return {"kind": "choice", "choice": CHOICE_SKIP}
            if action == "cancel":
                self._close()
                return {"kind": "cancel"}
            if action == "close":
                self._close()
                return {"kind": "ack"}
            if action == "retry":
                self._close()
                self._phase = "checking"
                self._awaiting = "cancel"
                return {"kind": "retry"}
            raise UpdateActionError("That update action isn't available.")

    def _close(self):
        """Return to idle without claiming the target version was installed.

        Keeps `skipped_version` and `current_version`. Clears the target
        version, progress and errors so a cancelled download cannot leave
        the card or Settings describing an install that did not happen.
        """
        self._phase = "idle"
        self._awaiting = None
        self._detail = None
        self._extract = None
        self._information_only = False
        self._version = None
        self._notes = None
        self._received = 0
        self._expected = None
        self._error = None
        self._error_kind = None

    def _progress(self):
        if self._detail == "extract":
            return self._extract
        if self._expected:
            ratio = self._received / self._expected
            if ratio > 1:
                return None
            return ratio
        return None

    def _actions(self) -> list[str]:
        if self._phase == "checking":
            return ["cancel"]
        if self._phase == "available":
            actions = ["skip", "later"]
            if not self._information_only:
                actions.append("install")
            return actions
        if self._phase == "downloading" and self._detail == "download":
            return ["cancel"]
        if self._phase == "ready":
            if self._information_only:
                return ["skip", "later"]
            return ["later", "install"]
        if self._phase == "error":
            return ["close", "retry"]
        if self._phase == "uptodate":
            return ["close"]
        return []


class UpdateDriver:
    """Holds Sparkle's reply blocks and applies them to one UpdateSession."""

    def __init__(self, session: UpdateSession):
        self.session = session
        self._reply = None
        self._cancel = None
        self._ack = None

    def user_check(self, cancel):
        self._cancel = cancel
        self._reply = None
        self._ack = None
        self.session.check_started()

    def found(self, *, version, notes, stage, information_only, reply):
        self._reply = reply
        self._cancel = None
        self._ack = None
        self.session.update_found(
            version=version, notes=notes, stage=stage,
            information_only=information_only)

    def notes(self, text):
        self.session.notes_arrived(text)

    def download(self, cancel):
        self._cancel = cancel
        self._reply = None
        self._ack = None
        self.session.download_started()

    def expected(self, length):
        self.session.expected_length(length)

    def received(self, length):
        self.session.received(length)

    def extracting(self):
        self._cancel = None
        self.session.extracting()

    def extraction(self, progress):
        self.session.extraction_progress(progress)

    def ready(self, reply):
        self._reply = reply
        self._cancel = None
        self._ack = None
        self.session.ready()

    def installing(self):
        self.session.installing()

    def not_found(self, *, offline, acknowledgement):
        self._ack = acknowledgement
        self._reply = None
        self._cancel = None
        if offline:
            self.session.failed("offline")
        else:
            self.session.up_to_date()

    def failed(self, kind, acknowledgement):
        self._ack = acknowledgement
        self._reply = None
        self._cancel = None
        self.session.failed(kind)

    def dismissed(self):
        self._reply = None
        self._cancel = None
        self._ack = None
        self.session.dismissed()

    def focus(self):
        self.session.focus()

    def perform(self, action: str) -> dict:
        if action not in self.session.view()["actions"]:
            raise UpdateActionError("That update action isn't available.")
        needs_reply = action in {"install", "later", "skip"}
        if needs_reply and self._reply is None:
            raise UpdateActionError("That update action isn't available.")
        instruction = self.session.perform(action)
        kind = instruction["kind"]
        if kind == "choice":
            reply, self._reply = self._reply, None
            reply(instruction["choice"])
        elif kind == "cancel":
            cancel, self._cancel = self._cancel, None
            if cancel is not None:
                cancel()
        elif kind in {"ack", "retry"}:
            ack, self._ack = self._ack, None
            if ack is not None:
                ack()
        return instruction
