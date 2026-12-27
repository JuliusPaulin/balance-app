"""Native Sparkle updater for the packaged macOS app.

The Flask routes call this module from worker threads. Sparkle and AppKit stay
on pywebview's main thread; source runs and ordinary browser launches do not
load any Objective-C frameworks.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import threading
from collections.abc import Callable
from urllib.parse import urlparse

import config
from services.update_session import (
    CHOICE_INSTALL, UpdateDriver, UpdateSession, error_kind,
)


MAIN_THREAD_TIMEOUT = 5.0
# The quiet probe: first one shortly after launch (the window has to be up and
# Sparkle started), then every six hours for as long as the app stays open.
PROBE_FIRST_DELAY = 20.0
PROBE_INTERVAL = 6 * 60 * 60.0
_UNAVAILABLE_MESSAGE = (
    "Automatic updates are available only in the packaged macOS desktop app."
)


class UpdateUnavailable(RuntimeError):
    """The native updater is not present in this process."""


class UpdateBusy(RuntimeError):
    """Sparkle cannot start another user-initiated check right now."""


class UpdatePreferenceNotSupported(RuntimeError):
    """Sparkle or the app bundle does not support the requested preference."""


class MainThreadTimeout(RuntimeError):
    """The AppKit main thread did not answer within the bounded wait."""

    def __init__(self, message: str, *, operation_started: bool = False):
        super().__init__(message)
        self.operation_started = operation_started


def _update_config_path(bundle=None) -> Path:
    """Find the same update settings in a checkout and a PyInstaller bundle."""
    candidates = []
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        candidates.append(Path(bundle_root) / "services" / "update_config.json")
    if bundle is not None:
        resource_path = bundle.resourcePath()
        if resource_path:
            candidates.append(Path(str(resource_path)) / "services" / "update_config.json")
    candidates.append(Path(__file__).with_name("update_config.json"))
    return next((path for path in candidates if path.is_file()), candidates[-1])


def _read_update_config(bundle=None) -> dict:
    try:
        with _update_config_path(bundle).open(encoding="utf-8") as handle:
            settings = json.load(handle)
    except (OSError, ValueError) as exc:
        raise UpdateUnavailable("Sparkle update settings are missing or invalid.") from exc
    if not isinstance(settings, dict):
        raise UpdateUnavailable("Sparkle update settings are missing or invalid.")
    feed_url = settings.get("feed_url")
    parsed = urlparse(feed_url if isinstance(feed_url, str) else "")
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise UpdateUnavailable("Sparkle requires a valid HTTPS update feed.")
    if not isinstance(settings.get("public_key"), str) or not settings["public_key"].strip():
        raise UpdateUnavailable("Sparkle's public key is missing from app settings.")
    return settings


def _timestamp(value) -> str | None:
    """Convert Sparkle's NSDate (or a datetime in tests) to an ISO timestamp."""
    if value is None:
        return None
    try:
        if isinstance(value, datetime):
            moment = value
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
        else:
            moment = datetime.fromtimestamp(
                float(value.timeIntervalSince1970()), tz=timezone.utc)
        return moment.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def _is_sparkle_no_update_error(error) -> bool:
    """SUNoUpdateError (1001) is a normal result, including OS incompatibility."""
    if error is None:
        return False
    try:
        return (str(error.domain()) == "SUSparkleErrorDomain"
                and int(error.code()) == 1001)
    except Exception:
        return False


def _error_message(error) -> str | None:
    if error is None or _is_sparkle_no_update_error(error):
        return None
    try:
        return str(error.localizedDescription())
    except Exception:
        return str(error)


def _unavailable_status(message: str = _UNAVAILABLE_MESSAGE) -> dict:
    return {
        "available": False,
        "version": config.APP_VERSION,
        "update_available": None,
        "available_version": None,
        # Match the packaged Info.plist defaults. No live updater exists here
        # to read a user's persisted Sparkle choice.
        "automatic_checks": True,
        "automatic_installation": False,
        "can_check": False,
        "checking": False,
        "last_check": None,
        "message": message,
        "session": UpdateSession(config.APP_VERSION).view(),
    }


def _status_message(phase: str, session: dict, state: dict, checking: bool) -> str:
    """One sentence for Settings, keyed off the card's phase when a session is live."""
    target = session.get("version") or state.get("available_version")
    current = session.get("current_version") or config.APP_VERSION
    if phase == "checking" or checking:
        return "Checking for updates…"
    if phase == "downloading":
        if session.get("detail") == "extract":
            return f"Preparing {target}…" if target else "Preparing the update…"
        progress = session.get("progress")
        if isinstance(progress, (int, float)):
            pct = int(round(max(0.0, min(1.0, float(progress))) * 100))
            if target:
                return f"Downloading {target}… {pct}%"
            return f"Downloading… {pct}%"
        return f"Downloading {target}…" if target else "Downloading the update…"
    if phase == "ready":
        return f"{target} is ready to install." if target else "An update is ready to install."
    if phase == "installing":
        return f"Installing {target}…" if target else "Installing the update…"
    if phase == "uptodate":
        return f"Balance {current} is up to date."
    if phase == "error":
        return session.get("error") or "The update didn't finish. Nothing was changed."
    if phase == "available":
        if target:
            return f"Version {target} is available. You have {current}."
        return "An update is available."
    if state.get("error"):
        return f"Update check failed: {state['error']}"
    if state.get("available") is True:
        avail = state.get("available_version")
        if avail:
            return f"Version {avail} is available. You have {current}."
        return "An update is available."
    if state.get("available") is False:
        return "No compatible updates were available at the last check."
    return "Check for updates to see whether a newer version is available."


class _UpdateState:
    """State delivered asynchronously by Sparkle's updater delegate."""

    def __init__(self, feed_url: str, cleanup: Callable[[], None] | None):
        self.feed_url = feed_url
        self.cleanup = cleanup
        self._lock = threading.RLock()
        self._available: bool | None = None
        self._available_version: str | None = None
        self._checking = False
        self._last_check: str | None = None
        self._error: str | None = None
        self._cleaned_up = False

    def begin_check(self):
        with self._lock:
            self._available = None
            self._available_version = None
            self._checking = True
            self._error = None

    def found_update(self, version):
        with self._lock:
            self._available = True
            self._available_version = str(version) if version else None

    def found_no_update(self, error=None):
        with self._lock:
            self._available = False
            self._available_version = None
            self._error = _error_message(error)

    def finished_check(self, error=None):
        with self._lock:
            self._checking = False
            self._last_check = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if _is_sparkle_no_update_error(error):
                if self._available is None:
                    self._available = False
                    self._available_version = None
                self._error = None
            elif error is not None:
                self._error = _error_message(error)

    def prepare_for_relaunch(self):
        """Run the app-provided cleanup at most once during an update cycle."""
        with self._lock:
            if self._cleaned_up:
                return
            self._cleaned_up = True
        if self.cleanup is not None:
            self.cleanup()

    def snapshot(self):
        with self._lock:
            return {
                "available": self._available,
                "available_version": self._available_version,
                "checking": self._checking,
                "last_check": self._last_check,
                "error": self._error,
            }


class NativeUpdateManager:
    """Small main-thread facade around Sparkle's standard updater controller."""

    def __init__(self, controller, updater, state: _UpdateState,
                 main_dispatch=None, driver: UpdateDriver | None = None):
        self.controller = controller  # Keep Sparkle alive for the app lifetime.
        self.updater = updater
        self.state = state
        self.driver = driver or UpdateDriver(UpdateSession(config.APP_VERSION))
        self._main_dispatch = main_dispatch or _dispatch_to_main

    def _read_status_on_main(self):
        state = self.state.snapshot()
        session = self.driver.session.view()
        phase = session["phase"]
        try:
            last_check = _timestamp(self.updater.lastUpdateCheckDate())
        except AttributeError:
            last_check = None
        last_check = last_check or state["last_check"]
        # `checking` is only the brief lookup. Sparkle's sessionInProgress stays
        # true for the whole card (available → download → install), and treating
        # that as "checking" left Settings stuck on a spinner while the real
        # progress lived under the global loading overlay.
        checking = phase == "checking" or (state["checking"] and phase == "idle")
        message = _status_message(phase, session, state, checking)
        return {
            # `available` means that this build has a usable native updater.
            # Whether Sparkle found a new version is separate state.
            # `version` is always the running binary — never the target.
            "available": True,
            "version": config.APP_VERSION,
            "update_available": state["available"],
            "available_version": state["available_version"],
            "automatic_checks": bool(self.updater.automaticallyChecksForUpdates()),
            "automatic_installation": bool(self.updater.automaticallyDownloadsUpdates()),
            "can_check": bool(self.updater.canCheckForUpdates()),
            "checking": checking,
            "last_check": last_check,
            "message": message,
            "session": session,
        }

    def status(self):
        return self._main_dispatch(self._read_status_on_main)

    def check(self):
        def start():
            if not self.updater.canCheckForUpdates():
                raise UpdateBusy("Sparkle is already checking or installing an update.")
            self.state.begin_check()
            self.driver.session.check_started()
            # The custom user driver draws the card. A test double that has
            # no checkForUpdates still goes through the controller.
            direct = getattr(self.updater, "checkForUpdates", None)
            if direct is not None:
                direct()
            else:
                self.controller.checkForUpdates_(None)

        self._main_dispatch(start)

    def act(self, name: str):
        """Answer the card: install, later, skip, cancel, retry, or close."""
        def run():
            instruction = self.driver.perform(name)
            kind = instruction["kind"]
            # Cancel / dismiss / acknowledge must not leave `_checking` stuck
            # true waiting for a Sparkle cycle callback that may never arrive
            # (or arrives after the UI has already moved on).
            if kind in {"cancel", "ack"} or (
                    kind == "choice"
                    and instruction.get("choice") != CHOICE_INSTALL):
                self.state.finished_check(None)
            if kind != "retry":
                return
            if not self.updater.canCheckForUpdates():
                raise UpdateBusy("Sparkle is already checking or installing an update.")
            self.state.begin_check()
            direct = getattr(self.updater, "checkForUpdates", None)
            if direct is not None:
                direct()
            elif self.controller is not None:
                self.controller.checkForUpdates_(None)

        self._main_dispatch(run)

    def probe(self) -> bool:
        """Ask Sparkle, with no window, whether a newer version exists.

        The answer arrives through the delegate callbacks that already feed
        `state`, so `status()` reports it. Skipped (False) while a session is
        running, when the user turned automatic checks off, or when this
        Sparkle has no information-only probe.
        """
        def start():
            if not self.updater.automaticallyChecksForUpdates():
                return False
            if self.updater.sessionInProgress() or not self.updater.canCheckForUpdates():
                return False
            probe = getattr(self.updater, "checkForUpdateInformation", None)
            if probe is None:
                return False
            probe()
            return True

        return bool(self._main_dispatch(start))

    def set_preferences(self, preferences: dict):
        def apply():
            old_checks = bool(self.updater.automaticallyChecksForUpdates())
            old_downloads = bool(self.updater.automaticallyDownloadsUpdates())
            target_checks = preferences.get("automatic_checks", old_checks)
            target_downloads = preferences.get("automatic_installation", old_downloads)

            try:
                if "automatic_checks" in preferences and target_checks != old_checks:
                    self.updater.setAutomaticallyChecksForUpdates_(target_checks)
                if ("automatic_installation" in preferences and target_downloads
                        and not self.updater.allowsAutomaticUpdates()):
                    raise UpdatePreferenceNotSupported(
                        "This app build does not allow automatic update installation.")
                if "automatic_installation" in preferences:
                    self.updater.setAutomaticallyDownloadsUpdates_(target_downloads)
                if ("automatic_installation" in preferences
                        and bool(self.updater.automaticallyDownloadsUpdates())
                        != target_downloads):
                    raise UpdatePreferenceNotSupported(
                        "Sparkle did not accept the automatic installation setting.")
            except Exception as exc:
                # Avoid leaving the first preference changed if the requested
                # pair cannot be represented by this app's Sparkle settings.
                if old_checks != target_checks:
                    try:
                        self.updater.setAutomaticallyChecksForUpdates_(old_checks)
                    except Exception:
                        pass
                if old_downloads != target_downloads:
                    try:
                        self.updater.setAutomaticallyDownloadsUpdates_(old_downloads)
                    except Exception:
                        pass
                if isinstance(exc, UpdatePreferenceNotSupported):
                    raise
                raise UpdatePreferenceNotSupported(
                    "Sparkle could not apply the requested update preferences.") from exc

        self._main_dispatch(apply)


class ProbeScheduler:
    """Run `manager.probe()` after a delay, then on a fixed interval.

    Timers are daemon threads, so they never hold the app open. A failed probe
    is logged and the next one still runs.
    """

    def __init__(self, manager, first_delay: float = PROBE_FIRST_DELAY,
                 interval: float = PROBE_INTERVAL, timer_factory=threading.Timer):
        self.manager = manager
        self.first_delay = first_delay
        self.interval = interval
        self._timer_factory = timer_factory
        self._timer = None
        self._stopped = False
        self._lock = threading.Lock()

    def start(self):
        self._arm(self.first_delay)

    def stop(self):
        with self._lock:
            self._stopped = True
            if self._timer is not None:
                self._timer.cancel()

    def _arm(self, delay: float):
        with self._lock:
            if self._stopped:
                return
            timer = self._timer_factory(delay, self._tick)
            timer.daemon = True
            self._timer = timer
        timer.start()

    def _tick(self):
        try:
            self.manager.probe()
        except Exception as exc:
            print(f"[balance] Sparkle background probe failed: {exc}")
        finally:
            self._arm(self.interval)


def _queue_on_main(function):
    """Enqueue a callable on pywebview's AppKit main run loop."""
    from PyObjCTools import AppHelper
    AppHelper.callAfter(function)


def _dispatch_to_main(function):
    """Run an AppKit/Sparkle operation on the Python main thread with a bound."""
    if threading.current_thread() is threading.main_thread():
        return function()

    done = threading.Event()
    state_lock = threading.Lock()
    phase = {"value": "pending"}
    result = {}

    def invoke():
        with state_lock:
            if phase["value"] != "pending":
                return
            phase["value"] = "running"
        try:
            result["value"] = function()
        except BaseException as exc:
            result["error"] = exc
        finally:
            with state_lock:
                phase["value"] = "finished"
                done.set()

    try:
        _queue_on_main(invoke)
    except Exception as exc:  # pragma: no cover - only on a broken Mac install
        raise UpdateUnavailable("The macOS main-thread dispatcher is unavailable.") from exc
    if not done.wait(MAIN_THREAD_TIMEOUT):
        with state_lock:
            if phase["value"] == "pending":
                phase["value"] = "cancelled"
                raise MainThreadTimeout("The app is busy; try again in a moment.")
            operation_started = phase["value"] == "running"

        # A callback that just started gets one more bounded interval to finish.
        # This prevents a timeout response while a preference setter is still
        # applying. Work that has not started is cancelled above.
        if not done.wait(MAIN_THREAD_TIMEOUT):
            raise MainThreadTimeout(
                "The native update operation is still running; check its status.",
                operation_started=operation_started)
    if "error" in result:
        raise result["error"]
    return result.get("value")


def _native_bundle_and_framework():
    """Return the actual app bundle and its private Sparkle framework path."""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        raise UpdateUnavailable()
    from Foundation import NSBundle

    bundle = NSBundle.mainBundle()
    bundle_path = str(bundle.bundlePath())
    frameworks_path = bundle.privateFrameworksPath()
    if (not bundle_path.endswith(".app") or not frameworks_path):
        raise UpdateUnavailable()
    framework = os.path.join(str(frameworks_path), "Sparkle.framework")
    if not os.path.isdir(framework):
        raise UpdateUnavailable()
    return bundle, framework


def _make_native_manager(cleanup=None) -> NativeUpdateManager:
    """Load bundled Sparkle, configure its delegate and start its scheduler."""
    bundle, framework_path = _native_bundle_and_framework()
    settings = _read_update_config(bundle)
    plist_key = bundle.objectForInfoDictionaryKey_("SUPublicEDKey")
    if str(plist_key or "") != settings["public_key"]:
        raise UpdateUnavailable("The Sparkle public key is missing from this app bundle.")

    import objc
    from Foundation import NSObject

    objc.loadBundle("Sparkle", globals(), bundle_path=framework_path,
                    scan_classes=False)
    updater_class = objc.lookUpClass("SPUUpdater")
    updater_protocol = objc.protocolNamed("SPUUpdaterDelegate")
    user_driver_protocol = objc.protocolNamed("SPUUserDriver")
    state = _UpdateState(settings["feed_url"], cleanup)
    session = UpdateSession(config.APP_VERSION)
    bridge = UpdateDriver(session)

    class BalanceSparkleDelegate(NSObject, protocols=[updater_protocol]):
        def feedURLStringForUpdater_(self, updater):
            return state.feed_url

        def updater_didFindValidUpdate_(self, updater, item):
            state.found_update(item.displayVersionString())

        def updaterDidNotFindUpdate_(self, updater):
            state.found_no_update()

        def updaterDidNotFindUpdate_error_(self, updater, error):
            state.found_no_update(error)

        def updater_didFinishUpdateCycleForUpdateCheck_error_(
                self, updater, update_check, error):
            state.finished_check(error)

        def updater_willInstallUpdate_(self, updater, item):
            state.prepare_for_relaunch()

        def updaterWillRelaunchApplication_(self, updater):
            state.prepare_for_relaunch()

    class BalanceUserDriver(NSObject, protocols=[user_driver_protocol]):
        """Sparkle's UI callbacks, drawn by the in-app card instead of AppKit."""

        def showUpdatePermissionRequest_reply_(self, request, reply):
            # The Settings card already holds these choices. Answering here
            # keeps Sparkle from putting up its own first-run alert.
            response_class = objc.lookUpClass("SUUpdatePermissionResponse")
            response = response_class.alloc().initWithAutomaticUpdateChecks_sendSystemProfile_(
                True, False)
            reply(response)

        def showUserInitiatedUpdateCheckWithCancellation_(self, cancellation):
            bridge.user_check(cancellation)

        def showUpdateFoundWithAppcastItem_state_reply_(self, item, update_state, reply):
            version = _objc_string(_objc_call(item, "displayVersionString"))
            if not version:
                version = _objc_string(_objc_call(item, "versionString"))
            bridge.found(
                version=version,
                notes=_objc_string(_objc_call(item, "itemDescription")),
                stage=int(update_state.stage()),
                information_only=bool(_objc_call(item, "informationOnlyUpdate")),
                reply=reply,
            )

        def showUpdateReleaseNotesWithDownloadData_(self, download_data):
            try:
                text = bytes(download_data.data()).decode("utf-8", "replace")
            except Exception:
                return
            bridge.notes(text)

        def showUpdateReleaseNotesFailedToDownloadWithError_(self, error):
            return None

        def showUpdateNotFoundWithError_acknowledgement_(self, error, acknowledgement):
            kind = error_kind(
                _objc_call(error, "domain"), _objc_call(error, "code"),
                _error_message(error) or "")
            bridge.not_found(
                offline=kind == "offline" and not _is_sparkle_no_update_error(error),
                acknowledgement=acknowledgement,
            )

        def showUpdaterError_acknowledgement_(self, error, acknowledgement):
            kind = error_kind(
                _objc_call(error, "domain"), _objc_call(error, "code"),
                _error_message(error) or "")
            phase = bridge.session.view()["phase"]
            if kind != "offline" and phase in {"idle", "checking", "available", "uptodate"}:
                kind = "check"
            bridge.failed(kind, acknowledgement)

        def showDownloadInitiatedWithCancellation_(self, cancellation):
            bridge.download(cancellation)

        def showDownloadDidReceiveExpectedContentLength_(self, length):
            bridge.expected(length)

        def showDownloadDidReceiveDataOfLength_(self, length):
            bridge.received(length)

        def showDownloadDidStartExtractingUpdate(self):
            bridge.extracting()

        def showExtractionReceivedProgress_(self, progress):
            bridge.extraction(progress)

        def showReadyToInstallAndRelaunch_(self, reply):
            bridge.ready(reply)

        def showInstallingUpdateWithApplicationTerminated_retryTerminatingApplication_(
                self, application_terminated, retry):
            bridge.installing()

        def showUpdateInstalledAndRelaunched_acknowledgement_(
                self, relaunched, acknowledgement):
            acknowledgement()
            bridge.dismissed()

        def dismissUpdateInstallation(self):
            bridge.dismissed()

        def showUpdateInFocus(self):
            bridge.focus()

    delegate = BalanceSparkleDelegate.alloc().init()
    user_driver = BalanceUserDriver.alloc().init()
    if user_driver is None:
        raise UpdateUnavailable("Sparkle could not create its update UI.")
    updater = updater_class.alloc().initWithHostBundle_applicationBundle_userDriver_delegate_(
        bundle, bundle, user_driver, delegate)
    if updater is None:
        raise UpdateUnavailable("Sparkle could not create its updater.")
    started = updater.startUpdater_(None)
    if isinstance(started, tuple):
        started, error = started
    else:
        error = None
    if not started:
        detail = error.localizedDescription() if error else "Sparkle could not start."
        raise UpdateUnavailable(str(detail))

    manager = NativeUpdateManager(None, updater, state, driver=bridge)
    manager.delegate = delegate  # Sparkle holds delegates weakly.
    manager.user_driver = user_driver  # and the driver that draws the card.
    return manager


def _objc_call(value, name):
    method = getattr(value, name, None)
    if method is None:
        return None
    try:
        return method()
    except Exception:
        return None


def _objc_string(value):
    if value is None:
        return None
    text = str(value).strip()
    return text or None


_manager = None
_initialization_attempted = False
_initialization_lock = threading.RLock()
_initialization_message: str | None = None
_probe_scheduler: ProbeScheduler | None = None


def initialize_native_updater(cleanup=None):
    """Start Sparkle once, after the desktop window has been shown."""
    global _manager, _initialization_attempted, _initialization_message
    with _initialization_lock:
        if _manager is not None:
            return _manager
        if _initialization_attempted:
            return None
        _initialization_attempted = True

    try:
        def create_and_retain_manager():
            global _manager, _initialization_message
            manager = _make_native_manager(cleanup)
            # Retain the controller on the main thread before returning to the
            # worker. If the bounded wait expires after creation starts, this
            # still keeps Sparkle and its weakly-held delegate alive.
            with _initialization_lock:
                _manager = manager
                _initialization_message = None
            return manager

        manager = _dispatch_to_main(create_and_retain_manager)
    except UpdateUnavailable as exc:
        if sys.platform != "darwin" or not getattr(sys, "frozen", False):
            _initialization_message = _UNAVAILABLE_MESSAGE
        else:
            if str(exc):
                print(f"[balance] Sparkle updater unavailable: {exc}")
            _initialization_message = "Updates are unavailable in this build."
        return None
    except Exception as exc:  # Keep a broken/native-less build usable.
        _initialization_message = "Updates are unavailable in this build."
        print(f"[balance] Sparkle updater could not start: {exc}")
        return None

    global _probe_scheduler
    _probe_scheduler = ProbeScheduler(manager)
    _probe_scheduler.start()
    return manager


def status() -> dict:
    manager = _manager
    if manager is None:
        return _unavailable_status(_initialization_message or _UNAVAILABLE_MESSAGE)
    return manager.status()


def check_for_updates():
    manager = _manager
    if manager is None:
        raise UpdateUnavailable(_initialization_message or _UNAVAILABLE_MESSAGE)
    manager.check()


def act(name: str):
    manager = _manager
    if manager is None:
        raise UpdateUnavailable(_initialization_message or _UNAVAILABLE_MESSAGE)
    manager.act(name)


def set_preferences(preferences: dict):
    manager = _manager
    if manager is None:
        raise UpdateUnavailable(_initialization_message or _UNAVAILABLE_MESSAGE)
    manager.set_preferences(preferences)
