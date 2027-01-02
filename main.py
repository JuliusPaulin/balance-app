"""Launch Expense Tracker as a desktop app using pywebview."""
import os
import sys
import threading
import webview
import config
from app import app, SERVER_PORT
from data.schema import init_db, seed_local_user, backup_db


def start_server():
    app.run(port=SERVER_PORT, use_reloader=False)


TITLEBAR_H = 32.0      # the strip the controls and drag region sit in; must agree with --titlebar-h
CONTROLS_W = 96.0      # what the buttons occupy, and must not drag: 20 padding + 3 * --wc-size + 2 * --wc-gap, plus slack


def _browser_view(window):
    """pywebview's own object for this window, or None.

    Keyed by window rather than by uid: `BrowserView.instances[uid]` handed
    back an object whose webview had no superview, which is how an hour went
    into resizing a view that was not on screen.
    """
    from webview.platforms.cocoa import BrowserView

    return next((i for i in BrowserView.instances.values()
                 if i.window is window.native), None)


def _add_drag_strip(window):
    """Make the top strip drag the window, and only the top strip.

    A frameless window has no title bar to drag, and pywebview's own
    ``easy_drag`` drags from anywhere in the page — so selecting a figure or
    dragging across a chart would move the window instead. This is a single
    transparent view over the top strip, starting after the buttons so it
    cannot swallow their clicks.

    ``performWindowDragWithEvent:`` is AppKit's own drag, so the window snaps
    to edges and to other Spaces exactly as a title bar would.
    """
    try:
        import AppKit
        from PyObjCTools import AppHelper

        class BalanceDragStrip(AppKit.NSView):
            def mouseDown_(self, event):
                self.window().performWindowDragWithEvent_(event)

        def apply():
            try:
                view = _browser_view(window)
                if view is None:
                    print("[balance] no window to attach the drag strip to")
                    return
                host = view.webview
                bounds = host.bounds()
                # WebKitHost is a flipped view, so y=0 is its TOP edge.
                top = AppKit.NSMakeRect(CONTROLS_W, 0.0,
                                        bounds.size.width - CONTROLS_W, TITLEBAR_H)
                strip = BalanceDragStrip.alloc().initWithFrame_(top)
                strip.setAutoresizingMask_(
                    AppKit.NSViewWidthSizable | AppKit.NSViewMaxYMargin)
                host.addSubview_(strip)
                # pywebview's WebKitHost.addSubview_ flips the frame's y on the
                # way in, which put this strip along the BOTTOM edge: nothing
                # at the top dragged, and the bottom 32px ate clicks. Set the
                # frame again once it is in, past that override.
                strip.setFrame_(top)
            except Exception as exc:
                print(f"[balance] could not add the drag strip: {exc}")

        AppHelper.callAfter(apply)
    except Exception as exc:  # pragma: no cover - cosmetic, and Mac-only
        print(f"[balance] could not add the drag strip: {exc}")


_restore_frame = {}   # the size to come back to when un-zooming


def _window_action(window, action):
    """Close, minimise or zoom — what the title bar's buttons used to do.

    The window is frameless, so those buttons are drawn by the page and this
    is what they call. Main thread, like everything else that touches AppKit.

    Zoom is done by hand rather than with ``zoom:``. The app launches
    maximized by setting the frame outright, so AppKit's idea of the
    "standard" frame is already the whole screen and its toggle has nowhere to
    go — the button posted, the route answered 200, and the window did not
    move. Remembering the frame we zoomed away from is the only way it can
    come back.
    """
    try:
        from PyObjCTools import AppHelper

        def apply():
            try:
                native = window.native
                if action == "minimise":
                    native.miniaturize_(None)
                elif action == "quit":
                    import AppKit
                    AppKit.NSApplication.sharedApplication().terminate_(None)
                elif action == "close":
                    window.destroy()
                elif action == "zoom":
                    screen = native.screen()
                    if screen is None:
                        return
                    full = screen.visibleFrame()
                    now = native.frame()
                    filled = (abs(now.size.width - full.size.width) < 2
                              and abs(now.size.height - full.size.height) < 2)
                    if filled:
                        # First zoom of a session that launched maximized has
                        # nothing remembered, so fall back to the window's own
                        # default size, centred. A button that does nothing on
                        # its first press is the same bug as before.
                        import AppKit
                        back = _restore_frame.get("f")
                        if back is None:
                            w, h = 1200.0, 800.0
                            back = AppKit.NSMakeRect(
                                full.origin.x + (full.size.width - w) / 2,
                                full.origin.y + (full.size.height - h) / 2, w, h)
                        native.setFrame_display_animate_(back, True, True)
                    else:
                        _restore_frame["f"] = now
                        native.setFrame_display_animate_(full, True, True)
            except Exception as exc:
                print(f"[balance] window action {action} failed: {exc}")

        AppHelper.callAfter(apply)
    except Exception as exc:  # pragma: no cover
        print(f"[balance] window action {action} failed: {exc}")


def _match_window_to_theme(window, theme):
    """Keep the window's own appearance in step with the page's theme.

    With no title bar there is no grey strip left to match, but the window's
    appearance still decides how AppKit draws everything it owns rather than
    the page: scrollbars, the resize cursor, any sheet the system puts up. A
    light window under a dark page shows itself the moment you scroll.

    Main thread only: AppKit changes a window's appearance from nowhere else,
    and from a worker it fails silently rather than loudly. Best-effort — a
    failure here is cosmetic.
    """
    try:
        import AppKit
        from PyObjCTools import AppHelper

        name = ("NSAppearanceNameDarkAqua" if theme == "dark"
                else "NSAppearanceNameAqua")

        def apply():
            try:
                window.native.setAppearance_(
                    AppKit.NSAppearance.appearanceNamed_(name))
            except Exception as exc:
                print(f"[balance] could not set the window appearance: {exc}")

        AppHelper.callAfter(apply)
    except Exception as exc:  # pragma: no cover - cosmetic, and Mac-only
        print(f"[balance] could not set the window appearance: {exc}")


def _warm_model():
    """Start the bundled model server if its weights are already here.

    Loading three gigabytes takes a few seconds, and they can pass while the
    dashboard draws rather than after the first question is asked. Allowed to
    fail quietly: no model yet is an ordinary first run, and the panel says so.
    """
    try:
        from ai.runtime import ensure_running
        if ensure_running():
            # And read the instructions while the dashboard draws, so the
            # first question does not spend twenty seconds on them.
            from ai.chat import warm_up
            warm_up()
    except Exception:
        pass


def _warm_recurring():
    """Scan recurring series while the dashboard draws.

    Same idea as the model warm-up: the Subscriptions tab's detection walk is
    the expensive part, and it can finish before anyone opens that tab. Failures
    are logged inside warm_recurring_cache — never block or crash launch.
    """
    from services.recurring import warm_recurring_cache
    warm_recurring_cache()


def _install_open_file_handler():
    """Accept images/PDFs dropped on Balance.app while it is already open.

    ``argv_emulation`` covers the cold-start case (AirDrop / Open With before
    launch). This catches the warm case: macOS sends ``openFiles_`` to the
    app delegate. Best-effort and Mac-only.
    """
    if sys.platform != "darwin":
        return
    try:
        import AppKit
        from Foundation import NSURL
        from PyObjCTools import AppHelper

        def apply():
            try:
                app = AppKit.NSApplication.sharedApplication()
                delegate = app.delegate()
                if delegate is None:
                    return
                if getattr(delegate, "_balance_open_files_hooked", False):
                    return

                def open_files(_self, _app, filenames):
                    paths = []
                    for name in filenames or []:
                        if isinstance(name, NSURL):
                            path = name.path()
                        else:
                            path = str(name)
                        if path and os.path.isfile(path):
                            paths.append(path)
                    if not paths:
                        return
                    def work():
                        try:
                            from services import receipt_inbox
                            receipt_inbox.ingest_open_files(paths)
                        except Exception as exc:
                            print(f"[balance] openFiles ingest failed: {exc}")
                    threading.Thread(
                        target=work, daemon=True, name="receipt-open-files"
                    ).start()

                # Bind onto the live delegate instance without replacing it —
                # pywebview owns the real one.
                import types
                delegate.application_openFiles_ = types.MethodType(
                    open_files, delegate
                )
                # Also the single-file selector some paths still call.
                def open_file(_self, _app, filename):
                    open_files(_self, _app, [filename])
                delegate.application_openFile_ = types.MethodType(
                    open_file, delegate
                )
                delegate._balance_open_files_hooked = True
            except Exception as exc:
                print(f"[balance] could not install open-file handler: {exc}")

        AppHelper.callAfter(apply)
    except Exception as exc:  # pragma: no cover - Mac-only
        print(f"[balance] could not install open-file handler: {exc}")


def _launch_screen():
    """Return the screen geometry for a full-size launch, when requested.

    pywebview applies ``maximized=True`` in ``first_show()`` — after it has
    already shown the 1200x800 window and started laying out the page. That
    second resize is the visible launch jerk. Supplying the screen-sized frame
    up front keeps the web view at one size from its first paint onward.
    """
    if not (config.START_MAXIMIZED or config.START_FULLSCREEN):
        return None
    try:
        screens = webview.screens
        return screens[0] if screens else None
    except Exception as exc:  # pragma: no cover - macOS display setup only
        print(f"[balance] could not determine launch screen: {exc}")
        return None


if __name__ == "__main__":
    # Tell the page it is running inside the desktop window. It uses this to
    # relay its theme, so the title bar can be drawn to match.
    config.DESKTOP_SHELL = True

    # Local SQLite bootstrap: create the schema, take a safety backup of any
    # existing DB, and ensure the single local user + default categories exist.
    init_db()
    backup_db("launch")
    seed_local_user()

    # Re-link receipt originals that still exist under the old timestamp names
    # or in the iCloud inbox's processed/ folder. Missing ones stay missing —
    # the detail window says "Original not saved".
    def _backfill_receipt_originals():
        try:
            from services import receipt_inbox, receipt_store
            processed = None
            try:
                processed = receipt_inbox.processed_path()
            except Exception:
                processed = None
            result = receipt_store.backfill_originals(inbox_processed=processed)
            if any(result.get(k) for k in ("migrated", "from_inbox", "missing")):
                print(
                    "[balance] receipt originals: "
                    f"migrated={result.get('migrated', 0)} "
                    f"from_inbox={result.get('from_inbox', 0)} "
                    f"missing={result.get('missing', 0)}"
                )
        except Exception as exc:
            print(f"[balance] receipt original backfill skipped: {exc}")

    threading.Thread(target=_backfill_receipt_originals, daemon=True,
                     name="receipt-originals-backfill").start()

    server = threading.Thread(target=start_server, daemon=True)
    server.start()

    # Warm the model up while the dashboard draws, so the first question does
    # not pay for loading it. Backgrounded and allowed to fail: no model yet is
    # an ordinary first run, and the panel offers the download itself.
    if config.AI_BACKEND == "bundled":
        threading.Thread(target=_warm_model, daemon=True).start()

    # Same for Subscriptions: detect_recurring can take seconds on a large
    # ledger. Warm the shared cache off the critical path so a later click
    # hits memory. Not started on import — only this launcher path — so the
    # test suite never inherits a background thread.
    threading.Thread(target=_warm_recurring, daemon=True,
                     name="recurring-warm").start()

    # iCloud Drive inbox: scan once at launch, then poll while the opt-in is on.
    # Failures stay inside the service — never block the window.
    def _start_inbox():
        try:
            from services import receipt_inbox
            if receipt_inbox.is_enabled():
                receipt_inbox.scan_inbox()
                receipt_inbox.start_watcher()
        except Exception as exc:
            print(f"[balance] receipt inbox did not start: {exc}")

    threading.Thread(target=_start_inbox, daemon=True,
                     name="receipt-inbox-boot").start()

    # AirDrop / "Open with Balance" — files on argv (PyInstaller argv_emulation)
    # are copied into the inbox and ingested through the same pipeline.
    open_paths = [
        p for p in sys.argv[1:]
        if isinstance(p, str) and os.path.isfile(p)
    ]
    if open_paths:
        def _ingest_opened():
            try:
                from services import receipt_inbox
                receipt_inbox.ingest_open_files(open_paths)
            except Exception as exc:
                print(f"[balance] could not ingest opened files: {exc}")
        threading.Thread(target=_ingest_opened, daemon=True,
                         name="receipt-open-files").start()

    # Fill the screen on launch. Resolve the geometry before creating the
    # window: pywebview's maximized=True resizes after first_show(), which
    # makes the page paint at 1200x800 and then jump to the screen size.
    # width/height remain the fallback size when the window is un-maximized.
    # See config.START_MAXIMIZED / START_FULLSCREEN.
    launch_screen = _launch_screen()
    launch_width = launch_screen.width if launch_screen else 1200
    launch_height = launch_screen.height if launch_screen else 800
    window = webview.create_window(
        "Balance.",
        f"http://127.0.0.1:{SERVER_PORT}",
        width=launch_width,
        height=launch_height,
        min_size=(900, 600),
        screen=launch_screen,
        # The initial frame is already screen-sized. Passing maximized=True
        # would apply another resize after the window becomes visible.
        maximized=False,
        fullscreen=config.START_FULLSCREEN,
        # No title bar at all. A native one is drawn by macOS in macOS's own
        # grey and cannot be given the app's colours — the page does not reach
        # that band and neither does the window's background, both tested by
        # painting them red. Frameless is the only way the sidebar reaches the
        # top edge. The close, minimise and zoom buttons are drawn by the page
        # and the strip beside them drags the window; see _add_drag_strip.
        frameless=True,
        # pywebview's own easy_drag drags from anywhere in the page, so
        # selecting a figure would move the window.
        easy_drag=False,
    )

    def on_closed():
        # The model server is a child process, not a thread. Without this,
        # closing the window leaves three gigabytes resident with nothing left
        # to talk to it.
        try:
            from services.receipt_inbox import stop_watcher
            stop_watcher()
        except Exception:
            pass
        try:
            from ai.runtime import stop
            stop()
        except Exception:
            pass
        sys.exit(0)

    def prepare_for_update(reason="before-update"):
        """Stop local work and back up the database before Sparkle relaunches."""
        try:
            from ai.runtime import stop
            stop()
        except Exception as exc:
            print(f"[balance] could not stop the local model before update: {exc}")
        try:
            backup_db(reason)
        except Exception as exc:
            print(f"[balance] could not back up the database before update: {exc}")

    window.events.closed += on_closed
    window.events.closing += lambda: prepare_for_update("on-quit")

    # How the page tells the window it has changed theme. The Flask server runs
    # in this very process, so the route can reach AppKit directly.
    config.WINDOW_THEME_HOOK = lambda theme: _match_window_to_theme(window, theme)
    config.WINDOW_ACTION_HOOK = lambda action: _window_action(window, action)
    if sys.platform == "darwin":
        config.WINDOW_QUIT_HOOK = lambda: _window_action(window, "quit")

    def dress_the_window():
        _match_window_to_theme(window, "light")
        _add_drag_strip(window)
        _install_open_file_handler()
        # Sparkle must be created on AppKit's main thread, and only after the
        # native window has appeared. Source runs and browser mode remain
        # updater-free inside services.updates.
        from services.updates import initialize_native_updater
        initialize_native_updater(prepare_for_update)

    window.events.shown += dress_the_window

    webview.start()
    # Closing pywebview's last window stops its run loop without sending the
    # AppKit termination notification Sparkle needs to install a queued update.
    if sys.platform == "darwin":
        import AppKit
        AppKit.NSApplication.sharedApplication().terminate_(None)
    sys.exit(0)
