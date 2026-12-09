"""R-23: a Lineup Window takes lineups from its opening time until its cut-off,
which must fall after it opens and lie in the future.

Pure checks with fixed times, so each boundary instant is tested exactly."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.models import LineupWindow
from app.models.enums import LineupWindowStatus
from app.services.windows import (
    LineupWindowCutOffError,
    closed_reason,
    ensure_cut_off,
    is_closed,
    window_status,
)

OPENS_AT = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
CLOSES_AT = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
TICK = timedelta(microseconds=1)

NOT_OPEN_YET = "The Lineup Window is not open yet."
CLOSED = "The Lineup Window is closed."


def _window(closes_at: datetime | None = CLOSES_AT) -> LineupWindow:
    return LineupWindow(
        tournament_id=uuid.uuid4(), opens_at=OPENS_AT, closes_at=closes_at
    )


# Opening time


def test_submissions_are_refused_just_before_the_opening_time() -> None:
    assert closed_reason(_window(), OPENS_AT - TICK) == NOT_OPEN_YET


def test_submissions_are_taken_at_the_opening_time() -> None:
    assert closed_reason(_window(), OPENS_AT) is None


# Cut-off


def test_submissions_are_taken_just_before_the_cut_off() -> None:
    window = _window()
    assert closed_reason(window, CLOSES_AT - TICK) is None
    assert not is_closed(window, CLOSES_AT - TICK)
    assert window_status(window, CLOSES_AT - TICK) == LineupWindowStatus.OPEN


def test_the_window_is_closed_at_the_cut_off() -> None:
    window = _window()
    assert closed_reason(window, CLOSES_AT) == CLOSED
    assert is_closed(window, CLOSES_AT)
    assert window_status(window, CLOSES_AT) == LineupWindowStatus.CLOSED


def test_the_window_stays_closed_after_the_cut_off() -> None:
    later = CLOSES_AT + timedelta(days=1)
    assert closed_reason(_window(), later) == CLOSED
    assert window_status(_window(), later) == LineupWindowStatus.CLOSED


# No cut-off


def test_a_window_without_a_cut_off_never_closes() -> None:
    window = _window(closes_at=None)
    far_future = OPENS_AT + timedelta(days=365)
    assert closed_reason(window, far_future) is None
    assert not is_closed(window, far_future)
    assert window_status(window, far_future) == LineupWindowStatus.OPEN


# Setting a cut-off


def test_a_cut_off_at_the_current_time_is_rejected() -> None:
    now = OPENS_AT + timedelta(minutes=30)
    with pytest.raises(LineupWindowCutOffError, match="must be in the future"):
        ensure_cut_off(OPENS_AT, now, now)


def test_a_cut_off_just_after_the_current_time_is_accepted() -> None:
    now = OPENS_AT + timedelta(minutes=30)
    ensure_cut_off(OPENS_AT, now + TICK, now)


def test_a_cut_off_at_the_opening_time_is_rejected() -> None:
    # Checked before opening, so the cut-off is still in the future.
    now = OPENS_AT - timedelta(hours=1)
    with pytest.raises(LineupWindowCutOffError, match="must fall after it opens"):
        ensure_cut_off(OPENS_AT, OPENS_AT, now)


def test_a_cut_off_just_after_the_opening_time_is_accepted() -> None:
    now = OPENS_AT - timedelta(hours=1)
    ensure_cut_off(OPENS_AT, OPENS_AT + TICK, now)
