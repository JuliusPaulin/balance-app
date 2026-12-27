"""What the update card shows, and what each of its actions tells Sparkle."""

import pytest

from services.update_session import (
    CHOICE_DISMISS, CHOICE_INSTALL, CHOICE_SKIP,
    STAGE_DOWNLOADED, STAGE_INSTALLING, STAGE_NOT_DOWNLOADED,
    UpdateActionError, UpdateDriver, UpdateSession, error_kind, plain_notes,
)


def _driver():
    return UpdateDriver(UpdateSession("1.21.2"))


def test_a_new_version_offers_download_later_and_skip_with_plain_notes():
    driver = _driver()
    replies = []
    driver.found(
        version="1.22.0",
        notes="<p>Faster import.</p><script>alert(1)</script><p>And quieter charts.</p>",
        stage=STAGE_NOT_DOWNLOADED,
        information_only=False,
        reply=replies.append,
    )

    view = driver.session.view()
    assert view["phase"] == "available"
    assert view["current_version"] == "1.21.2"
    assert view["version"] == "1.22.0"
    assert view["notes"] == "Faster import.\nAnd quieter charts."
    assert "alert" not in view["notes"]
    assert view["actions"] == ["skip", "later", "install"]

    driver.perform("install")
    assert replies == [CHOICE_INSTALL]
    assert driver.session.view()["phase"] == "available"


def test_download_progress_then_ready_to_install_and_relaunch():
    driver = _driver()
    replies = []
    driver.found(
        version="1.22.0", notes=None, stage=STAGE_NOT_DOWNLOADED,
        information_only=False, reply=replies.append,
    )
    driver.perform("install")

    cancelled = []
    driver.download(lambda: cancelled.append(True))
    driver.expected(1000)
    driver.received(250)
    driver.received(250)
    view = driver.session.view()
    assert view["phase"] == "downloading"
    assert view["detail"] == "download"
    assert view["progress"] == pytest.approx(0.5)
    assert view["actions"] == ["cancel"]

    driver.extracting()
    driver.extraction(0.4)
    view = driver.session.view()
    assert view["detail"] == "extract"
    assert view["progress"] == pytest.approx(0.4)
    assert view["actions"] == []

    driver.ready(lambda choice: replies.append(("ready", choice)))
    view = driver.session.view()
    assert view["phase"] == "ready"
    assert view["actions"] == ["later", "install"]
    driver.perform("install")
    assert replies[-1] == ("ready", CHOICE_INSTALL)


def test_later_dismisses_and_skip_remembers_the_version():
    driver = _driver()
    replies = []
    driver.found(
        version="1.22.0", notes="Notes", stage=STAGE_NOT_DOWNLOADED,
        information_only=False, reply=replies.append,
    )
    driver.perform("later")
    assert replies == [CHOICE_DISMISS]
    assert driver.session.view()["phase"] == "idle"
    assert driver.session.view()["skipped_version"] is None

    driver.found(
        version="1.22.0", notes=None, stage=STAGE_NOT_DOWNLOADED,
        information_only=False, reply=replies.append,
    )
    driver.perform("skip")
    assert replies[-1] == CHOICE_SKIP
    view = driver.session.view()
    assert view["phase"] == "idle"
    assert view["skipped_version"] == "1.22.0"


def test_an_already_downloaded_update_opens_ready_to_install():
    driver = _driver()
    driver.found(
        version="1.22.0", notes=None, stage=STAGE_DOWNLOADED,
        information_only=False, reply=lambda choice: None,
    )
    view = driver.session.view()
    assert view["phase"] == "ready"
    assert view["actions"] == ["later", "install"]


def test_an_installing_update_has_no_actions():
    driver = _driver()
    driver.found(
        version="1.22.0", notes=None, stage=STAGE_INSTALLING,
        information_only=False, reply=lambda choice: None,
    )
    assert driver.session.view()["phase"] == "installing"
    assert driver.session.view()["actions"] == []


def test_information_only_update_cannot_be_installed():
    driver = _driver()
    driver.found(
        version="1.22.0", notes="Read this first.", stage=STAGE_NOT_DOWNLOADED,
        information_only=True, reply=lambda choice: None,
    )
    view = driver.session.view()
    assert view["actions"] == ["skip", "later"]
    with pytest.raises(UpdateActionError):
        driver.perform("install")


def test_cancel_stops_a_download_and_a_second_choice_is_refused():
    driver = _driver()
    replies = []
    driver.found(
        version="1.22.0", notes=None, stage=STAGE_NOT_DOWNLOADED,
        information_only=False, reply=replies.append,
    )
    driver.perform("install")
    cancelled = []
    driver.download(lambda: cancelled.append(True))
    driver.perform("cancel")
    assert cancelled == [True]
    view = driver.session.view()
    assert view["phase"] == "idle"
    # Cancel must not leave the target version hanging as if it installed.
    assert view["version"] is None
    assert view["current_version"] == "1.21.2"
    assert view["progress"] is None
    with pytest.raises(UpdateActionError):
        driver.perform("cancel")


def test_dismiss_also_clears_the_target_version():
    driver = _driver()
    driver.found(
        version="1.24.1", notes="Notes", stage=STAGE_NOT_DOWNLOADED,
        information_only=False, reply=lambda choice: None,
    )
    assert driver.session.view()["version"] == "1.24.1"
    driver.dismissed()
    view = driver.session.view()
    assert view["phase"] == "idle"
    assert view["version"] is None
    assert view["current_version"] == "1.21.2"


def test_offline_and_failed_download_can_be_retried_or_closed():
    driver = _driver()
    acks = []
    driver.failed("offline", lambda: acks.append("offline"))
    view = driver.session.view()
    assert view["phase"] == "error"
    assert view["error_kind"] == "offline"
    assert "connection" in view["error"]
    assert view["actions"] == ["close", "retry"]

    instruction = driver.perform("retry")
    assert instruction["kind"] == "retry"
    assert acks == ["offline"]
    assert driver.session.view()["phase"] == "checking"

    driver.failed("download", lambda: acks.append("download"))
    assert driver.session.view()["error"] == (
        "The update didn't download. Nothing on this Mac was changed.")
    driver.perform("close")
    assert acks[-1] == "download"
    assert driver.session.view()["phase"] == "idle"


def test_being_up_to_date_is_not_an_error():
    driver = _driver()
    acks = []
    driver.user_check(lambda: None)
    assert driver.session.view()["phase"] == "checking"
    driver.not_found(offline=False, acknowledgement=lambda: acks.append(True))
    view = driver.session.view()
    assert view["phase"] == "uptodate"
    assert view["current_version"] == "1.21.2"
    assert view["error"] is None
    driver.perform("close")
    assert acks == [True]
    assert driver.session.view()["phase"] == "idle"


def test_a_check_that_cannot_reach_the_server_is_offline():
    assert error_kind("NSURLErrorDomain", -1009, "The Internet connection appears to be offline.") == "offline"
    assert error_kind("SUSparkleErrorDomain", 2001, "A network connection is required.") == "offline"
    assert error_kind("SUSparkleErrorDomain", 2001, "The update archive could not be extracted.") == "download"


def test_notes_are_short_plain_text():
    long = "word " * 200
    notes = plain_notes(f"<div>{long}</div>")
    assert notes is not None
    assert len(notes) <= 401
    assert notes.endswith("…")
    assert "<" not in notes
    assert plain_notes("   ") is None
    assert plain_notes(None) is None


def test_an_unknown_length_does_not_invent_a_percentage():
    driver = _driver()
    driver.download(lambda: None)
    driver.received(50)
    assert driver.session.view()["progress"] is None
    driver.expected(10)
    driver.received(50)
    assert driver.session.view()["progress"] is None


def test_sparkle_choice_values_match_the_2_10_1_enum_order():
    # Declared order in SPUUserUpdateState.h: Skip, Install, Dismiss.
    assert (CHOICE_SKIP, CHOICE_INSTALL, CHOICE_DISMISS) == (0, 1, 2)
    assert (STAGE_NOT_DOWNLOADED, STAGE_DOWNLOADED, STAGE_INSTALLING) == (0, 1, 2)
