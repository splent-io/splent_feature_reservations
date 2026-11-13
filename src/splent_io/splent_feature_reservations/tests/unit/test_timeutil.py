"""Local time, UTC and the two days a year that are not 24 hours long."""

from datetime import date, datetime

import pytest

from splent_io.splent_feature_reservations import timeutil


@pytest.fixture(autouse=True)
def madrid(test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_TIMEZONE", "Europe/Madrid")
    with test_app.app_context():
        yield


def test_winter_and_summer_offsets():
    assert timeutil.to_utc(datetime(2026, 12, 1, 10, 0)) == datetime(2026, 12, 1, 9, 0)
    assert timeutil.to_utc(datetime(2027, 7, 1, 10, 0)) == datetime(2027, 7, 1, 8, 0)
    assert timeutil.to_local(datetime(2027, 7, 1, 8, 0)) == datetime(2027, 7, 1, 10, 0)


@pytest.mark.parametrize(
    "local",
    [
        datetime(2026, 11, 14, 0, 0),
        datetime(2027, 3, 27, 23, 30),
        datetime(2027, 3, 28, 4, 0),
        datetime(2026, 10, 25, 4, 0),
    ],
)
def test_round_trip(local):
    assert timeutil.to_local(timeutil.to_utc(local)) == local


def test_day_lengths_on_dst_changes():
    for d, hours in [
        (date(2026, 10, 25), 25),
        (date(2027, 3, 28), 23),
        (date(2026, 11, 14), 24),
    ]:
        start, end = timeutil.day_bounds(d)
        assert (end - start).total_seconds() / 3600 == hours


def test_a_time_that_does_not_exist_moves_forward():
    """02:30 on the spring change never happens on the clock; it is read as
    the instant 01:30 UTC, which the clock shows as 03:30."""
    utc = timeutil.parse_field("2027-03-28T02:30")
    assert utc == datetime(2027, 3, 28, 1, 30)
    assert timeutil.field_value(utc) == "2027-03-28T03:30"


def test_a_time_that_happens_twice_is_the_first_one():
    assert timeutil.parse_field("2026-10-25T02:30") == datetime(2026, 10, 25, 0, 30)


@pytest.mark.parametrize(
    "value",
    [
        "",
        None,
        "mañana",
        "2026-11-14",
        "2026-13-01T10:00",
        "2026-11-14T25:00",
        "2026-11-14 10:00",
    ],
)
def test_bad_fields_are_none(value):
    assert timeutil.parse_field(value) is None


def test_field_round_trip_and_pretty():
    utc = timeutil.parse_field(" 2026-11-16T10:30 ")
    assert utc == datetime(2026, 11, 16, 9, 30)
    assert timeutil.field_value(utc) == "2026-11-16T10:30"
    assert timeutil.pretty(utc) == "lun 16 nov 10:30"
    assert timeutil.pretty(utc, with_day=False) == "10:30"


def test_monday_of():
    assert timeutil.monday_of(date(2026, 11, 22)) == date(2026, 11, 16)
    assert timeutil.monday_of(date(2026, 11, 16)) == date(2026, 11, 16)


def test_next_half_hour(monkeypatch):
    for now, expected in [
        (datetime(2026, 11, 16, 8, 5), datetime(2026, 11, 16, 9, 30)),
        (datetime(2026, 11, 16, 8, 30), datetime(2026, 11, 16, 10, 0)),
        (datetime(2026, 11, 16, 8, 59, 59), datetime(2026, 11, 16, 10, 0)),
        (datetime(2026, 11, 16, 22, 45), datetime(2026, 11, 17, 0, 0)),
    ]:
        monkeypatch.setattr(timeutil, "now", lambda now=now: now)
        assert timeutil.next_half_hour() == expected


@pytest.mark.parametrize(
    "value",
    [
        "0001-01-01T00:00",
        "9999-12-31T23:30",
        "1999-12-31T23:30",
        "2101-01-01T00:00",
        None,
        42,
    ],
)
def test_years_out_of_range_are_not_dates(value):
    assert timeutil.parse_field(value) is None


def test_the_range_ends_are_dates():
    assert timeutil.parse_field("2000-01-01T00:00") == datetime(1999, 12, 31, 23, 0)
    assert timeutil.parse_field("2100-12-31T23:30") == datetime(2100, 12, 31, 22, 30)
