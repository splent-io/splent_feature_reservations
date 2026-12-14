"""The booking rules, edge by edge, with the clock stopped.

Now is Monday 16 November 2026, 09:05 in Madrid (08:05 UTC).
"""

from datetime import datetime, timedelta

import pytest

from splent_framework.db import db
from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_reservations import services, timeutil
from splent_io.splent_feature_reservations.models import (
    CANCELLED,
    CONFIRMED,
    PENDING,
    REJECTED,
    Reservation,
)
from splent_io.splent_feature_reservations.services import ReservationService

NOW = datetime(2026, 11, 16, 8, 5)


@pytest.fixture
def app(test_client, test_app, monkeypatch):
    for key, value in {
        "RESERVATIONS_NODES": "Spark 1,Spark 2",
        "RESERVATIONS_NODE_MEMORY_GB": 110,
        "RESERVATIONS_APPROVAL": "long",
        "RESERVATIONS_MAX_AUTO_HOURS": 72,
        "RESERVATIONS_HORIZON_DAYS": 30,
        "RESERVATIONS_MAX_ACTIVE": 2,
        "RESERVATIONS_TIMEZONE": "Europe/Madrid",
    }.items():
        monkeypatch.setitem(test_app.config, key, value)
    monkeypatch.setattr(timeutil, "now", lambda: NOW)
    with test_client.application.app_context():
        yield


def user(email="ada@us.es", role="user"):
    u = User(email=email, active=True, role=role)
    u.set_password("test1234")
    db.session.add(u)
    db.session.commit()
    return u


def at(day, hour, minute=0, month=11, year=2026):
    """A Madrid wall-clock time, as stored (UTC)."""
    return timeutil.to_utc(datetime(year, month, day, hour, minute))


def book(who, start, end, gb=40, mode="model"):
    return ReservationService().book(who, "openai/gpt-oss-20b", gb, mode, start, end)


def ok(result):
    r, errors = result
    assert errors == [], errors
    return r


def refused(result, text):
    r, errors = result
    assert r is None
    assert any(text in e for e in errors), errors
    return errors


# -- what is required ------------------------------------------------------


def test_every_field_is_required(app):
    errors = refused(
        ReservationService().propose(user(), " ", 0, "other", None, None), "modelo"
    )
    assert len(errors) == 4


# -- length and times ------------------------------------------------------


def test_exactly_one_hour_is_enough(app):
    assert ok(book(user(), at(17, 10), at(17, 11))).hours == 1


def test_half_an_hour_is_enough_to_try_it(app):
    assert ok(book(user(), at(17, 10), at(17, 10, 30))).hours == 0.5


def test_less_than_half_an_hour_is_too_short(app):
    refused(book(user(), at(17, 10), at(17, 10, 15)), "mínima")


def test_the_end_must_follow_the_start(app):
    ada = user()
    refused(book(ada, at(17, 10), at(17, 10)), "posterior")
    refused(book(ada, at(17, 11), at(17, 10)), "posterior")


@pytest.mark.parametrize("minute", [1, 15, 45, 59])
def test_any_minute_will_do(app, minute):
    ok(book(user(), at(17, 10, minute), at(17, 12, minute)))


def test_starting_now_is_allowed_with_a_little_grace(app):
    ok(book(user(), at(16, 9), at(16, 11)))  # started 5 minutes ago


def test_the_half_hour_under_way_still_counts_as_now(app, monkeypatch):
    monkeypatch.setattr(timeutil, "now", lambda: NOW + timedelta(minutes=24))
    ok(book(user(), at(16, 9), at(16, 9, 30)))  # 29 minutes in, one left


def test_a_start_well_in_the_past_is_refused(app):
    refused(book(user(), at(16, 8, 30), at(16, 11)), "ya ha pasado")


def test_the_horizon_is_thirty_days(app):
    ada = user()
    ok(book(ada, at(16, 9, month=12), at(16, 10, month=12)))  # 30 days less 5 minutes
    refused(book(ada, at(16, 9, 30, month=12), at(16, 10, 30, month=12)), "30 días")


def test_administrators_book_beyond_the_horizon_and_the_limit(app):
    boss = user("boss@us.es", role="admin")
    for day in (1, 2, 3):
        ok(book(boss, at(day, 10, month=2, year=2027), at(day, 11, month=2, year=2027)))


# -- approval --------------------------------------------------------------


def test_seventy_two_hours_is_confirmed_half_an_hour_more_waits(app):
    ada, bea = user(), user("bea@us.es")
    assert ok(book(ada, at(17, 10), at(20, 10))).status == CONFIRMED
    assert ok(book(bea, at(17, 10), at(20, 10, 30))).status == PENDING


def test_without_approval_everything_is_confirmed_at_once(app, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL", "never")
    ada, bea = user(), user("bea@us.es")
    long_one = ok(book(ada, at(17, 10), at(24, 10)))  # a week
    both = ok(book(bea, at(25, 10), at(25, 12), gb=200))  # both machines
    assert (long_one.status, both.status) == (CONFIRMED, CONFIRMED)
    assert both.nodes == "1,2"
    assert ReservationService().count_pending() == 0


def test_with_approval_always_even_one_short_hour_waits(app, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL", "always")
    assert ok(book(user(), at(17, 10), at(17, 11))).status == PENDING


def test_with_approval_always_administrators_still_confirm_their_own(
    app, test_app, monkeypatch
):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL", "always")
    boss = user("boss@us.es", role="admin")
    assert ok(book(boss, at(17, 10), at(17, 11))).status == CONFIRMED


@pytest.mark.parametrize("value", ["", "yes", "LONGER", None])
def test_an_unknown_approval_value_counts_as_never(app, test_app, monkeypatch, value):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL", value)
    assert services.approval_mode() == "never"
    assert ok(book(user(), at(17, 10), at(24, 10))).status == CONFIRMED


@pytest.mark.parametrize("value", [" Long ", "ALWAYS"])
def test_the_approval_value_ignores_case_and_spaces(app, test_app, monkeypatch, value):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL", value)
    assert services.approval_mode() == value.strip().lower()


@pytest.mark.parametrize(
    "gb, nodes, status",
    [
        (1, "1", CONFIRMED),
        (110, "1", CONFIRMED),
        (111, "1,2", PENDING),
        (220, "1,2", PENDING),
    ],
)
def test_memory_decides_how_many_machines(app, gb, nodes, status):
    r = ok(book(user(), at(17, 10), at(17, 12), gb=gb))
    assert (r.nodes, r.status) == (nodes, status)


def test_what_does_not_fit_in_all_machines_is_refused(app):
    refused(book(user(), at(17, 10), at(17, 12), gb=221), "no caben")


def test_an_administrator_needs_no_approval(app):
    boss = user("boss@us.es", role="admin")
    assert ok(book(boss, at(17, 10), at(17, 12), gb=200)).status == CONFIRMED
    assert ok(book(boss, at(18, 10), at(22, 10))).status == CONFIRMED


# -- overlaps --------------------------------------------------------------


@pytest.mark.parametrize(
    "start, end, node",
    [
        ((17, 8), (17, 10), "1"),  # ends as the other starts
        ((17, 14), (17, 16), "1"),  # starts as the other ends
        ((17, 9), (17, 11), "2"),  # overlaps the start
        ((17, 13), (17, 15), "2"),  # overlaps the end
        ((17, 11), (17, 12), "2"),  # inside
        ((17, 9), (17, 15), "2"),  # around
        ((17, 10), (17, 14), "2"),  # the same
    ],
)
def test_overlaps_go_to_the_free_machine(app, start, end, node):
    # 80 GB leave 30 on the machine: another 80 at the same time goes to
    # the other one; touching at the edges it shares nothing.
    ok(book(user(), at(17, 10), at(17, 14), gb=80))
    r = ok(book(user("bea@us.es"), at(*start), at(*end), gb=80))
    assert r.nodes == node


def test_when_both_are_full_the_booking_is_refused(app):
    ok(book(user(), at(17, 10), at(17, 14), gb=80))
    ok(book(user("bea@us.es"), at(17, 12), at(17, 16), gb=80))
    errors = refused(
        book(user("cris@us.es"), at(17, 13), at(17, 14), gb=80),
        "Ningún equipo tiene 80 GB libres",
    )
    assert "el que más tiene, 30 GB" in errors[0]
    ok(book(user("dani@us.es"), at(17, 16), at(17, 17), gb=80))


def test_what_is_left_of_a_full_machine_can_still_be_booked(app):
    ok(book(user(), at(17, 10), at(17, 14), gb=80))
    ok(book(user("bea@us.es"), at(17, 10), at(17, 14), gb=80))
    small = ok(book(user("cris@us.es"), at(17, 11), at(17, 12), gb=30))
    assert small.nodes == "1"
    refused(book(user("dani@us.es"), at(17, 11), at(17, 12), gb=31), "Ningún equipo")


def test_a_two_machine_model_needs_room_on_both(app):
    ok(book(user(), at(17, 10), at(17, 14), gb=80))
    refused(
        book(user("bea@us.es"), at(17, 13), at(17, 15), gb=150),
        "necesita 75 GB en cada uno de 2 equipos",
    )
    assert ok(book(user("cris@us.es"), at(17, 14), at(17, 16), gb=150)).nodes == "1,2"


def test_a_two_machine_model_shares_what_it_leaves(app):
    big = ok(book(user(), at(17, 10), at(17, 14), gb=150))
    assert big.gb_per_node == 75
    small = ok(book(user("bea@us.es"), at(17, 11), at(17, 12), gb=35))
    assert small.nodes == "1"


def test_a_pending_booking_holds_its_memory(app):
    ok(book(user(), at(17, 10), at(17, 14), gb=150))  # waits: both machines
    refused(book(user("bea@us.es"), at(17, 11), at(17, 12)), "Ningún equipo")


def test_cancelled_and_rejected_bookings_free_the_slot(app):
    a = ok(book(user(), at(17, 10), at(17, 14)))
    b = ok(book(user("bea@us.es"), at(17, 10), at(17, 14)))
    a.status, b.status = CANCELLED, REJECTED
    db.session.commit()
    assert ok(book(user("cris@us.es"), at(17, 10), at(17, 14), gb=150)).nodes == "1,2"


def test_hours_are_real_hours_in_autumn(app, monkeypatch):
    """On 25 October 2026 the clock goes from 03:00 back to 02:00: from
    midnight to 05:00 is six hours, and 02:30 (the first one) is inside."""
    monkeypatch.setattr(timeutil, "now", lambda: datetime(2026, 10, 24, 12, 0))
    night = ok(book(user(), at(25, 0, month=10), at(25, 5, month=10), gb=80))
    assert night.hours == 6
    other = ok(
        book(user("bea@us.es"), at(25, 2, 30, month=10), at(25, 4, month=10), gb=80)
    )
    assert other.nodes == "2"
    after = ok(
        book(user("cris@us.es"), at(25, 5, month=10), at(25, 7, month=10), gb=80)
    )
    assert after.nodes == "1" and after.hours == 2


def test_hours_are_real_hours_in_spring(app, monkeypatch):
    monkeypatch.setattr(timeutil, "now", lambda: datetime(2027, 3, 27, 12, 0))
    r = ok(book(user(), at(28, 0, month=3, year=2027), at(28, 6, month=3, year=2027)))
    assert r.hours == 5


# -- limits per person -----------------------------------------------------


def test_two_live_bookings_per_person(app):
    ada = user()
    ok(book(ada, at(17, 10), at(17, 11)))
    ok(book(ada, at(18, 10), at(18, 11)))
    refused(book(ada, at(19, 10), at(19, 11)), "Ya tienes 2")


def test_finished_and_cancelled_bookings_do_not_count(app):
    ada = user()
    db.session.add(
        Reservation(
            user_id=ada.id,
            model="m",
            memory_gb=10,
            mode="model",
            nodes="1",
            start=NOW - timedelta(hours=5),
            end=NOW - timedelta(hours=1),
            status=CONFIRMED,
        )
    )
    db.session.add(
        Reservation(
            user_id=ada.id,
            model="m",
            memory_gb=10,
            mode="model",
            nodes="1",
            start=at(20, 10),
            end=at(20, 11),
            status=CANCELLED,
        )
    )
    db.session.commit()
    ok(book(ada, at(17, 10), at(17, 11)))
    ok(book(ada, at(18, 10), at(18, 11)))


# -- cancelling and deciding -----------------------------------------------


def test_cancelling_ends_a_running_booking_at_this_minute(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 11)))
    outcome, r = ReservationService().cancel(r.id, ada)
    assert outcome == "ended" and r.end == NOW and r.status == CONFIRMED
    assert ReservationService().cancel(r.id, ada)[0] == "gone"


def test_cancelling_a_future_booking_and_twice(app):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 11)))
    assert ReservationService().cancel(r.id, ada)[0] == "cancelled"
    assert ReservationService().cancel(r.id, ada)[0] == "gone"
    assert ReservationService().cancel(9999, ada)[0] == "missing"


def test_nobody_else_cancels_but_an_administrator_does(app):
    ada, bea, boss = user(), user("bea@us.es"), user("boss@us.es", role="admin")
    r = ok(book(ada, at(17, 10), at(17, 11)))
    with pytest.raises(PermissionError):
        ReservationService().cancel(r.id, bea)
    assert ReservationService().cancel(r.id, boss)[0] == "cancelled"


def test_a_decision_is_taken_once(app):
    ada, boss = user(), user("boss@us.es", role="admin")
    r = ok(book(ada, at(17, 10), at(17, 12), gb=150))
    assert ReservationService().approve(r.id, boss).status == CONFIRMED
    assert ReservationService().approve(r.id, boss) is None
    assert ReservationService().reject(r.id, boss) is None


# -- the week --------------------------------------------------------------


def test_the_week_draws_time_down_and_memory_across(app):
    """Height is time (percent of the day), width the memory it holds; a
    booking overnight is cut in two."""
    ok(book(user(), at(17, 18), at(18, 6)))
    week = ReservationService().week(datetime(2026, 11, 16).date())
    tue, wed = week[1], week[2]
    (block,) = tue["lanes"][1]
    assert block["top"] == pytest.approx(75) and block["height"] == pytest.approx(25)
    assert block["cut_end"] and not block["cut_start"]
    assert block["left"] == 0 and block["width"] == pytest.approx(40 / 110 * 100)
    assert block["gb"] == 40 and block["fits"]
    (block,) = wed["lanes"][1]
    assert block["top"] == 0 and block["height"] == pytest.approx(25)
    assert block["cut_start"] and not block["cut_end"]
    assert week[0]["today"] and week[0]["now"] == pytest.approx(
        (9 * 60 + 5) / 1440 * 100
    )
    assert week[0]["past"] is False and week[1]["now"] is None
    assert tue["lanes"][2] == []


def test_the_week_puts_side_by_side_what_runs_at_once(app):
    ok(book(user(), at(17, 10), at(17, 14), gb=40))  # Spark 1
    ok(book(user("dani@us.es"), at(17, 10), at(17, 14), gb=100))  # Spark 2
    ok(book(user("bea@us.es"), at(17, 11), at(17, 12), gb=30))  # back to Spark 1
    blocks = ReservationService().week(datetime(2026, 11, 16).date())[1]["lanes"][1]
    lefts = sorted(b["left"] for b in blocks)
    assert lefts == [0, pytest.approx(40 / 110 * 100)]


def test_the_week_says_what_the_viewer_can_drag(app):
    ada, bea = user(), user("bea@us.es")
    ok(book(ada, at(16, 9), at(16, 11)))  # started
    ok(book(bea, at(17, 10), at(17, 12)))
    boss = user("boss@us.es", role="admin")
    mon, tue = (
        ReservationService().week(datetime(2026, 11, 16).date(), ada)[i] for i in (0, 1)
    )
    (mine,) = mon["lanes"][1]
    (theirs,) = tue["lanes"][1]
    assert mine["mine"] and mine["edit"] and mine["started"]
    assert (
        mine["start_field"] == "2026-11-16T09:00"
        and mine["end_field"] == "2026-11-16T11:00"
    )
    assert not theirs["mine"] and not theirs["edit"] and not theirs["started"]
    tue = ReservationService().week(datetime(2026, 11, 16).date(), boss)[1]
    assert tue["lanes"][1][0]["edit"]


def test_a_booking_over_is_not_draggable(app):
    ada = user()
    put(ada, at(16, 7), at(16, 8))
    (block,) = ReservationService().week(datetime(2026, 11, 16).date(), ada)[0][
        "lanes"
    ][1]
    assert block["mine"] and not block["edit"]


def test_the_week_of_the_autumn_change_follows_the_wall_clock(app, monkeypatch):
    """From midnight to 05:00 on 25 October 2026 are six real hours but five
    on the clock, and the calendar draws the clock."""
    monkeypatch.setattr(timeutil, "now", lambda: datetime(2026, 10, 24, 12, 0))
    r = ok(book(user(), at(25, 0, month=10), at(25, 5, month=10)))
    assert r.hours == 6
    week = ReservationService().week(datetime(2026, 10, 19).date())
    assert len(week) == 7
    (block,) = week[6]["lanes"][1]
    assert block["top"] == 0 and block["height"] == pytest.approx(5 / 24 * 100)


def test_nodes_needed_edges(app):
    assert services.nodes_needed(0) is None
    assert services.nodes_needed(110) == 1
    assert services.nodes_needed(111) == 2
    assert services.nodes_needed(221) is None


# -- more time, like a padel court -----------------------------------------


def put(who, start, end, nodes="1", status=CONFIRMED, gb=40):
    """A booking straight into the table, for times the form would refuse.
    ``gb`` is all it holds, split over ``nodes``."""
    r = Reservation(
        user_id=who.id,
        model="m",
        memory_gb=gb,
        mode="model",
        nodes=nodes,
        status=status,
        start=start,
        end=end,
    )
    db.session.add(r)
    db.session.commit()
    return r


def options(r, who):
    return ReservationService().extension_options(r, who)


def test_with_nothing_after_every_step_is_offered(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 10)))
    assert options(r, ada) == [30, 60, 120]


def test_extending_moves_the_end_and_nothing_else(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 10)))
    outcome, same = ReservationService().extend(r.id, ada, 60)
    assert outcome == "extended"
    assert (same.start, same.end, same.nodes, same.status) == (
        at(16, 9),
        at(16, 11),
        "1",
        CONFIRMED,
    )


def test_the_next_booking_on_the_same_machine_caps_the_steps(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 10), gb=80))
    later = ok(book(user("bea@us.es"), at(16, 11), at(16, 12), gb=80))
    assert later.nodes == "1"
    assert options(r, ada) == [30, 60]


def test_a_booking_after_that_leaves_room_does_not_cap_anything(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 10), gb=40))
    later = ok(book(user("bea@us.es"), at(16, 10), at(16, 12), gb=70))
    assert later.nodes == "1"
    assert options(r, ada) == [30, 60, 120]


def test_a_booking_right_after_leaves_nothing_to_offer(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 10), gb=80))
    ok(book(user("bea@us.es"), at(16, 10), at(16, 11), gb=80))
    assert options(r, ada) == []
    assert ReservationService().extend(r.id, ada, 30)[0] == "taken"
    assert db.session.get(Reservation, r.id).end == at(16, 10)


def test_a_pending_booking_after_also_holds_its_slot(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 10)))
    put(
        user("bea@us.es"),
        at(16, 10, 30),
        at(16, 12),
        nodes="1,2",
        status=PENDING,
        gb=160,
    )
    assert options(r, ada) == [30]


def test_the_other_machine_being_busy_does_not_matter(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 10), gb=80))
    other = ok(book(user("bea@us.es"), at(16, 9, 30), at(16, 12), gb=80))
    assert other.nodes == "2"
    assert options(r, ada) == [30, 60, 120]


def test_cancelled_and_rejected_bookings_after_do_not_block(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 10)))
    put(user("bea@us.es"), at(16, 10), at(16, 11), status=CANCELLED)
    put(user("cris@us.es"), at(16, 10), at(16, 11), status=REJECTED)
    assert options(r, ada) == [30, 60, 120]


def test_a_two_machine_booking_needs_both_free_after(app, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL", "never")
    ada = user()
    r = put(ada, at(16, 9), at(16, 10), nodes="1,2")  # 20 GB on each
    put(user("bea@us.es"), at(16, 11), at(16, 12), nodes="2", gb=100)
    assert options(r, ada) == [30, 60]


def test_with_approval_long_a_confirmed_two_machine_booking_does_not_grow(app):
    # Every machine at once waits for an administrator, so growing it would too.
    ada = user()
    r = put(ada, at(16, 9), at(16, 10), nodes="1,2")
    assert options(r, ada) == []


def test_only_the_owner_or_an_administrator_extends(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 10)))
    bea = user("bea@us.es")
    assert options(r, bea) == []
    with pytest.raises(PermissionError):
        ReservationService().extend(r.id, bea, 30)
    boss = user("boss@us.es", role="admin")
    assert ReservationService().extend(r.id, boss, 30)[0] == "extended"


def test_over_cancelled_or_missing_bookings_are_not_extended(app):
    ada = user()
    over = put(ada, at(16, 7), at(16, 8))
    assert options(over, ada) == []
    assert ReservationService().extend(over.id, ada, 30)[0] == "gone"
    gone = put(ada, at(16, 9), at(16, 10), status=CANCELLED)
    assert ReservationService().extend(gone.id, ada, 30)[0] == "gone"
    assert ReservationService().extend(9999, ada, 30) == ("missing", None)


@pytest.mark.parametrize("minutes", [0, 15, 45, 90, 240, -30])
def test_only_the_offered_steps(app, minutes):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 10)))
    assert ReservationService().extend(r.id, ada, minutes)[0] == "taken"
    assert db.session.get(Reservation, r.id).end == at(16, 10)


def test_extending_does_not_sneak_past_approval(app):
    # long: up to 72 h confirmed at once; a confirmed 72 h one cannot grow.
    ada = user()
    r = ok(book(ada, at(16, 9), at(19, 9)))
    assert r.status == CONFIRMED
    assert options(r, ada) == []
    # An administrator may.
    assert options(r, user("boss@us.es", role="admin")) == [30, 60, 120]


def test_a_pending_booking_can_grow_and_stays_pending(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(20, 9)))
    assert r.status == PENDING
    assert options(r, ada) == [30, 60, 120]
    assert ReservationService().extend(r.id, ada, 120)[0] == "extended"
    assert db.session.get(Reservation, r.id).status == PENDING


def test_without_approval_long_bookings_grow_too(app, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL", "never")
    ada = user()
    r = ok(book(ada, at(16, 9), at(19, 9)))
    assert options(r, ada) == [30, 60, 120]


def test_with_approval_always_a_confirmed_booking_does_not_grow(
    app, test_app, monkeypatch
):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL", "always")
    ada = user()
    r = put(ada, at(16, 9), at(16, 10))
    assert options(r, ada) == []


# The warning: Monday 09:05, 15 minutes ahead by default.


def test_the_warning_comes_in_the_last_quarter_of_an_hour(app):
    ada = user()
    r = put(ada, at(16, 8), at(16, 9, 20))
    found, steps = ReservationService().ending_soon(ada)
    assert found.id == r.id and steps == [30, 60, 120]


def test_no_warning_with_more_time_left(app):
    ada = user()
    put(ada, at(16, 8), at(16, 9, 30))  # 25 minutes left
    assert ReservationService().ending_soon(ada) == (None, [])


def test_no_warning_when_the_next_slot_is_taken(app):
    ada = user()
    put(ada, at(16, 8), at(16, 9, 15))
    put(user("bea@us.es"), at(16, 9, 15), at(16, 11), gb=110)
    assert ReservationService().ending_soon(ada) == (None, [])


def test_no_warning_for_someone_elses_booking_or_one_not_started(app):
    ada = user()
    put(ada, at(16, 8), at(16, 9, 15))
    put(ada, at(16, 9, 10), at(16, 9, 15), nodes="2")  # starts later
    assert ReservationService().ending_soon(user("bea@us.es")) == (None, [])
    assert ReservationService().ending_soon(ada)[0].nodes == "1"


def test_no_warning_for_a_pending_booking(app):
    ada = user()
    put(ada, at(16, 8), at(16, 9, 15), status=PENDING)
    assert ReservationService().ending_soon(ada) == (None, [])


def test_the_warning_window_is_configurable(app, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_EXTEND_WARN_MINUTES", 30)
    ada = user()
    put(ada, at(16, 8), at(16, 9, 30))
    assert ReservationService().ending_soon(ada)[0] is not None


# -- sharing the memory ----------------------------------------------------


def test_bookings_at_once_are_spread_and_then_share(app):
    people = [user(f"p{i}@us.es") for i in range(3)]
    rs = [ok(book(p, at(17, 10), at(17, 12), gb=36)) for p in people]
    assert [r.nodes for r in rs] == ["1", "2", "1"]
    assert ReservationService().free_gb(at(17, 10), at(17, 12)) == {1: 38, 2: 74}


def test_the_load_goes_to_the_machine_with_most_room(app):
    assert ok(book(user(), at(17, 10), at(17, 12), gb=20)).nodes == "1"
    # 110 free on Spark 2 against 90 on Spark 1.
    assert ok(book(user("bea@us.es"), at(17, 10), at(17, 12), gb=30)).nodes == "2"
    # 90 against 80.
    assert ok(book(user("cris@us.es"), at(17, 10), at(17, 12), gb=10)).nodes == "1"
    # 80 against 80: between equals the first.
    assert ok(book(user("dani@us.es"), at(17, 10), at(17, 12), gb=80)).nodes == "1"
    # What fits on one machine only goes there, however full.
    assert ok(book(user("eva@us.es"), at(17, 10), at(17, 12), gb=80)).nodes == "2"


def test_between_equals_the_first_machine(app):
    assert ok(book(user(), at(17, 10), at(17, 12), gb=10)).nodes == "1"


def test_the_whole_machine_fills_it(app):
    ok(book(user(), at(17, 10), at(17, 12), gb=110))
    assert ok(book(user("bea@us.es"), at(17, 11), at(17, 12), gb=110)).nodes == "2"
    refused(book(user("cris@us.es"), at(17, 11), at(17, 12), gb=1), "Ningún equipo")


def test_memory_is_counted_at_its_peak_not_added_up(app):
    # 60 from 10 to 11 and 60 from 11 to 12 never coincide: 50 more fits
    # from 10 to 12 on the same machine.
    ok(book(user("dani@us.es"), at(17, 10), at(17, 12), gb=60))  # Spark 1
    assert ok(book(user(), at(17, 10), at(17, 11), gb=60)).nodes == "2"
    assert ok(book(user("bea@us.es"), at(17, 11), at(17, 12), gb=60)).nodes == "2"
    assert ReservationService().free_gb(at(17, 10), at(17, 12)) == {1: 50, 2: 50}


# -- notebooks (code on the GPU) -------------------------------------------


@pytest.mark.parametrize("gb", [16, 32, 64, 110, 8, 20, 100])
def test_a_notebook_takes_the_memory_it_asks_on_one_machine(app, gb):
    r = ok(book(user(), at(17, 10), at(17, 12), gb=gb, mode="code"))
    assert (r.nodes, r.memory_gb, r.gb_per_node) == ("1", gb, gb)


def test_a_notebook_never_spans_two_machines(app):
    refused(
        book(user(), at(17, 10), at(17, 12), gb=111, mode="code"),
        "un solo equipo: 110 GB como máximo",
    )


@pytest.mark.parametrize("gb", [1, 2, 7])
def test_a_notebook_takes_a_sensible_least(app, gb):
    refused(
        book(user(), at(17, 10), at(17, 12), gb=gb, mode="code"),
        "Un cuaderno necesita al menos 8 GB.",
    )


def test_the_least_of_a_notebook_can_be_set(app, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_CODE_MIN_GB", 24)
    ada = user()
    refused(book(ada, at(17, 10), at(17, 12), gb=16, mode="code"), "al menos 24 GB")
    ok(book(ada, at(17, 10), at(17, 12), gb=24, mode="code"))
    monkeypatch.setitem(test_app.config, "RESERVATIONS_CODE_MIN_GB", 500)
    assert services.code_min_gb() == 110


def test_a_notebook_typed_by_hand_only_where_it_fits(app):
    ok(book(user("dani@us.es"), at(17, 10), at(17, 12), gb=100))  # Spark 1
    ok(book(user("bea@us.es"), at(17, 10), at(17, 12), gb=90))  # Spark 2
    ada = user()
    refused(book(ada, at(17, 10), at(17, 12), gb=21, mode="code"), "21 GB")
    assert ok(book(ada, at(17, 10), at(17, 12), gb=20, mode="code")).nodes == "2"


def test_notebooks_and_models_share_a_machine(app):
    ok(book(user("dani@us.es"), at(17, 10), at(17, 12), gb=100))  # Spark 1
    r = ok(book(user(), at(17, 10), at(17, 12), gb=64, mode="code"))
    assert r.nodes == "2"
    assert ok(book(user("bea@us.es"), at(17, 10), at(17, 12), gb=40)).nodes == "2"


def test_the_code_sizes_end_with_the_whole_machine(app, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_CODE_SIZES", "16,32,64")
    assert services.code_sizes() == [16, 32, 64, 110]
    monkeypatch.setitem(test_app.config, "RESERVATIONS_CODE_SIZES", "64, x,16,0,500,16")
    assert services.code_sizes() == [16, 64, 110]
    monkeypatch.setitem(test_app.config, "RESERVATIONS_CODE_SIZES", "")
    assert services.code_sizes() == [110]


# -- the pieces ------------------------------------------------------------


def shape(start, end, nodes="1", gb=40, rid=None):
    return Reservation(id=rid, memory_gb=gb, nodes=nodes, start=start, end=end)


def test_peak_gb_counts_what_coincides(app):
    a = shape(at(17, 10), at(17, 12), gb=30)
    b = shape(at(17, 11), at(17, 13), gb=50)
    c = shape(at(17, 12), at(17, 14), gb=70)
    d = shape(at(17, 10), at(17, 14), nodes="2", gb=100)
    s = services.peak_gb
    assert s([a, b, c, d], 1, at(17, 10), at(17, 14)) == 120  # b and c
    assert s([a, b, c, d], 1, at(17, 10), at(17, 11, 30)) == 80  # a and b
    assert s([a, b, c, d], 1, at(17, 14), at(17, 15)) == 0  # only touches
    assert s([a, b, c, d], 2, at(17, 10), at(17, 14)) == 100
    assert s([], 1, at(17, 10), at(17, 14)) == 0


def test_peak_gb_of_a_split_model_is_half_on_each(app):
    split = shape(at(17, 10), at(17, 12), nodes="1,2", gb=151)
    assert services.peak_gb([split], 1, at(17, 10), at(17, 12)) == 76
    assert services.peak_gb([split], 2, at(17, 10), at(17, 12)) == 76


def test_place_puts_what_coincides_side_by_side(app):
    a = shape(at(17, 10), at(17, 12), gb=40, rid=1)
    b = shape(at(17, 11), at(17, 13), gb=30, rid=2)
    c = shape(at(17, 12), at(17, 14), gb=40, rid=3)  # a has gone: back to 0
    assert services.place([a, b, c], 1, 110) == {
        1: (0, True),
        2: (40, True),
        3: (0, True),
    }


def test_place_draws_on_top_what_finds_no_single_gap(app):
    # 40, 35 and 30 GB side by side; the 35 leaves at 11 and 38 arrive:
    # 40 GB are free in all (35 + 5) but not together.
    a = shape(at(17, 10), at(17, 14), gb=40, rid=1)
    b = shape(at(17, 10), at(17, 11), gb=35, rid=2)
    c = shape(at(17, 10), at(17, 14), gb=30, rid=3)
    d = shape(at(17, 11), at(17, 14), gb=38, rid=4)
    assert services.peak_gb([a, b, c, d], 1, at(17, 10), at(17, 14)) <= 110
    assert services.place([a, b, c, d], 1, 110) == {
        1: (0, True),
        2: (40, True),
        3: (75, True),
        4: (0, False),
    }


def test_week_load_has_the_free_memory_of_every_half_hour(app):
    ok(book(user(), at(17, 10), at(17, 11, 30), gb=40))
    load = ReservationService().week_load(datetime(2026, 11, 16).date())
    assert sorted(load) == [f"2026-11-{d}" for d in range(16, 23)]
    tue = load["2026-11-17"]
    assert len(tue[1]) == 48 and len(tue[2]) == 48
    assert tue[1][19] == 110 and tue[1][20:23] == [70, 70, 70] and tue[1][23] == 110
    assert set(tue[2]) == {110}


def test_free_gb_can_leave_one_booking_out(app):
    r = ok(book(user(), at(17, 10), at(17, 12), gb=40))
    s = ReservationService()
    assert s.free_gb(at(17, 10), at(17, 12)) == {1: 70, 2: 110}
    assert s.free_gb(at(17, 10), at(17, 12), exclude_id=r.id) == {1: 110, 2: 110}


def test_now_by_node_adds_up_what_runs_now(app):
    put(user(), at(16, 9), at(16, 11), gb=40)
    put(user("bea@us.es"), at(16, 8), at(16, 10), gb=30)
    put(user("cris@us.es"), at(16, 10), at(16, 11), gb=50)  # not yet
    put(user("dani@us.es"), at(16, 9), at(16, 11), nodes="2", status=PENDING, gb=50)
    now = ReservationService().now_by_node()
    assert (now[1]["used"], now[1]["free"], now[1]["total"]) == (70, 40, 110)
    assert [r.memory_gb for r in now[1]["bookings"]] == [30, 40]  # by end
    assert now[2] == {"bookings": [], "used": 0, "free": 110, "total": 110}


def test_fit_says_why_not(app):
    assert services._fit(40, 1, {1: 50, 2: 45}) == ([1], [])
    assert services._fit(40, 1, {1: 45, 2: 50}) == ([2], [])
    assert services._fit(40, 2, {1: 50, 2: 45}) == ([1, 2], [])
    nodes, errors = services._fit(60, 1, {1: 50, 2: 45})
    assert nodes == [] and "50 GB" in errors[0]
    nodes, errors = services._fit(60, 2, {1: 70, 2: 45})
    assert nodes == [] and "2 equipos" in errors[0]


# -- moving and stretching, as the calendar does ---------------------------


def move(r, who, start, end):
    return ReservationService().reschedule(r.id, who, start, end)


def test_moving_a_future_booking(app):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12)))
    outcome, same, errors = move(r, ada, at(18, 15), at(18, 18, 30))
    assert (outcome, errors) == ("moved", [])
    assert (same.start, same.end, same.nodes, same.status) == (
        at(18, 15),
        at(18, 18, 30),
        "1",
        CONFIRMED,
    )


def test_stretching_and_shrinking(app):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12)))
    assert move(r, ada, at(17, 9), at(17, 14))[0] == "moved"
    assert move(r, ada, at(17, 11), at(17, 12))[0] == "moved"
    assert (r.start, r.end) == (at(17, 11), at(17, 12))


def test_moving_to_the_same_time_changes_nothing(app):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12)))
    assert move(r, ada, at(17, 10), at(17, 12)) == ("moved", r, [])


def test_a_move_keeps_the_booking_out_of_its_own_way(app):
    # 80 GB moved half an hour later overlaps itself: it must not count.
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12), gb=80))
    assert move(r, ada, at(17, 10, 30), at(17, 12, 30))[0] == "moved"
    assert r.nodes == "1"


def test_a_move_goes_to_the_other_machine_when_its_own_is_full(app):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12), gb=80))
    ok(book(user("bea@us.es"), at(18, 10), at(18, 12), gb=80))  # Spark 1 on Wednesday
    assert move(r, ada, at(18, 10), at(18, 12))[0] == "moved"
    assert r.nodes == "2"


def test_a_move_to_where_nothing_fits_is_refused_and_nothing_changes(app):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12), gb=80))
    ok(book(user("bea@us.es"), at(18, 10), at(18, 12), gb=80))
    ok(book(user("cris@us.es"), at(18, 10), at(18, 12), gb=80))
    outcome, same, errors = move(r, ada, at(18, 11), at(18, 13))
    assert outcome == "refused" and "Ningún equipo" in errors[0]
    db.session.expire_all()
    same = db.session.get(Reservation, r.id)
    assert (same.start, same.end, same.nodes) == (at(17, 10), at(17, 12), "1")


@pytest.mark.parametrize(
    "start, end, text",
    [
        (lambda: at(17, 12), lambda: at(17, 10), "posterior"),
        (lambda: at(17, 10), lambda: at(17, 10, 15), "mínima"),
        (lambda: at(16, 8), lambda: at(16, 10), "ya ha pasado"),
        (lambda: at(16, 9, 30, month=12), lambda: at(16, 11, month=12), "30 días"),
    ],
)
def test_a_move_follows_the_rules_of_a_new_booking(app, start, end, text):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12)))
    outcome, _r, errors = move(r, ada, start(), end())
    assert outcome == "refused" and any(text in x for x in errors), errors
    assert (r.start, r.end) == (at(17, 10), at(17, 12))


def test_a_move_without_times_is_refused(app):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12)))
    assert move(r, ada, None, at(17, 12))[0] == "refused"


def test_a_started_booking_keeps_its_start(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 11)))
    outcome, same, _e = move(r, ada, at(16, 10), at(16, 13))
    assert outcome == "moved"
    assert (same.start, same.end) == (at(16, 9), at(16, 13))


def test_a_started_booking_can_end_sooner_but_not_in_the_past(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 11)))
    assert move(r, ada, at(16, 9), at(16, 9, 30))[0] == "moved"
    outcome, _r, errors = move(r, ada, at(16, 9), at(16, 9))
    assert outcome == "refused" and "posterior a ahora" in errors[0]
    assert move(r, ada, at(16, 9), at(16, 10, 10))[0] == "moved"


def test_a_started_booking_does_not_jump_machines(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 10), gb=80))
    ok(book(user("bea@us.es"), at(16, 10), at(16, 12), gb=80))
    outcome, _r, errors = move(r, ada, at(16, 9), at(16, 11))
    assert outcome == "refused" and "Alguien ha reservado esa memoria" in errors[0]
    assert db.session.get(Reservation, r.id).nodes == "1"


def test_a_started_booking_does_not_grow_past_approval(app):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 11)))
    outcome, _r, errors = move(r, ada, at(16, 9), at(19, 10))
    assert outcome == "refused" and "aprobación" in errors[0]


def test_a_future_move_that_grows_too_long_waits_for_approval(app):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12)))
    assert move(r, ada, at(17, 10), at(21, 10))[0] == "moved"
    assert r.status == PENDING
    assert move(r, ada, at(17, 10), at(17, 14))[0] == "moved"
    assert r.status == CONFIRMED and r.decided_by_id is None


def test_an_administrator_moves_anything_and_keeps_its_status(app):
    ada, boss = user(), user("boss@us.es", role="admin")
    r = ok(book(ada, at(17, 10), at(17, 12)))
    assert move(r, boss, at(17, 10), at(21, 10))[0] == "moved"
    assert r.status == CONFIRMED


def test_nobody_else_moves_a_booking(app):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12)))
    with pytest.raises(PermissionError):
        move(r, user("bea@us.es"), at(18, 10), at(18, 12))


def test_missing_over_and_cancelled_bookings_do_not_move(app):
    ada = user()
    assert ReservationService().reschedule(9999, ada, at(17, 10), at(17, 12)) == (
        "missing",
        None,
        [],
    )
    over = put(ada, at(16, 7), at(16, 8))
    assert move(over, ada, at(17, 10), at(17, 12))[0] == "gone"
    gone = put(ada, at(17, 10), at(17, 12), status=CANCELLED)
    outcome, _r, errors = move(gone, ada, at(18, 10), at(18, 12))
    assert outcome == "gone" and "ya no está activa" in errors[0]


# -- a notebook's memory, changed as it runs --------------------------------


@pytest.fixture
def floor(monkeypatch):
    """What the memory floor answers: set ``floor.value`` to (gb, why) or to
    an exception to raise."""
    from splent_io.splent_feature_reservations import registry

    class Floor:
        value = (0, None)

        def __call__(self, r):
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    f = Floor()
    monkeypatch.setattr(registry, "_floors", [f])
    return f


def resize(r, who, gb, end=None):
    return ReservationService().reschedule(
        r.id, who, r.start, end or r.end, memory_gb=gb
    )


def test_a_running_notebook_gets_less_memory_down_to_what_it_uses(app, floor):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 11), gb=64, mode="code"))
    floor.value = (20, None)
    assert resize(r, ada, 24) == ("moved", r, [])
    assert (r.memory_gb, r.start, r.end, r.nodes) == (24, at(16, 9), at(16, 11), "1")
    outcome, _r, errors = resize(r, ada, 16)
    assert outcome == "refused" and "al menos 20 GB" in errors[0], errors
    assert db.session.get(Reservation, r.id).memory_gb == 24


def test_a_running_notebook_does_not_shrink_blind(app, floor):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 11), gb=64, mode="code"))
    floor.value = (None, None)
    outcome, _r, errors = resize(r, ada, 32)
    assert outcome == "refused" and "No vemos" in errors[0], errors
    floor.value = (None, "The machine has not reported.")
    assert resize(r, ada, 32)[2] == ["The machine has not reported."]
    floor.value = RuntimeError("boom")
    assert resize(r, ada, 32)[0] == "refused"
    assert r.memory_gb == 64


def test_a_notebook_that_has_not_started_shrinks_without_asking(app, floor):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12), gb=64, mode="code"))
    floor.value = (None, None)
    assert resize(r, ada, 16)[0] == "moved" and r.memory_gb == 16


def test_a_running_notebook_grows_only_into_what_its_machine_has_free(app, floor):
    ada = user()
    r = put(ada, at(16, 9), at(16, 11), gb=40)
    r.mode = "code"
    put(user("bea@us.es"), at(16, 9, 30), at(16, 12), gb=60)  # also Spark 1
    outcome, _r, errors = resize(r, ada, 64)
    assert outcome == "refused" and "solo tiene 50 GB" in errors[0], errors
    assert r.memory_gb == 40
    assert resize(r, ada, 48)[0] == "moved" and (r.memory_gb, r.nodes) == (48, "1")


def test_what_has_passed_does_not_stop_a_running_notebook_growing(app, floor):
    ada = user()
    r = put(ada, at(16, 8), at(16, 11), gb=40)
    r.mode = "code"
    put(user("bea@us.es"), at(16, 8), at(16, 9), gb=70)  # over already
    assert resize(r, ada, 100)[0] == "moved" and r.memory_gb == 100


def test_a_notebook_that_has_not_started_grows_where_it_fits(app, floor):
    ada = user()
    r = put(ada, at(17, 10), at(17, 12), gb=40)
    r.mode = "code"
    put(user("bea@us.es"), at(17, 10), at(17, 12), gb=60)  # Spark 1
    assert resize(r, ada, 64)[0] == "moved" and r.nodes == "2"


def test_memory_and_time_change_together(app, floor):
    ada = user()
    r = ok(book(ada, at(16, 9), at(16, 11), gb=64, mode="code"))
    floor.value = (10, None)
    assert resize(r, ada, 32, end=at(16, 13))[0] == "moved"
    assert (r.memory_gb, r.end) == (32, at(16, 13))


def test_the_same_memory_and_times_change_nothing(app, floor):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12), gb=32, mode="code"))
    assert resize(r, ada, 32) == ("moved", r, [])


@pytest.mark.parametrize(
    "gb, text",
    [(4, "al menos 8 GB"), (0, "al menos 8 GB"), (200, "110 GB como máximo")],
)
def test_a_notebook_keeps_its_bounds(app, floor, gb, text):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12), gb=32, mode="code"))
    outcome, _r, errors = resize(r, ada, gb)
    assert outcome == "refused" and text in errors[0], errors


def test_a_model_keeps_the_memory_of_the_model(app, floor):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12), gb=40))
    outcome, _r, errors = resize(r, ada, 20)
    assert outcome == "refused" and "depende del modelo" in errors[0], errors
    assert r.memory_gb == 40


def test_room_for_says_how_much_a_booking_can_hold(app):
    ada = user()
    r = put(ada, at(16, 8), at(16, 11), gb=40)
    put(user("bea@us.es"), at(16, 8), at(16, 9), gb=70)  # over already
    put(user("cris@us.es"), at(16, 10), at(16, 12), gb=30)
    assert ReservationService().room_for(r) == 80


def test_the_floor_takes_the_highest_and_none_without_any(app, floor, monkeypatch):
    from splent_io.splent_feature_reservations import registry

    r = ok(book(user(), at(16, 9), at(16, 11), gb=64, mode="code"))
    monkeypatch.setattr(registry, "_floors", [])
    assert registry.memory_floor(r) == (0, None)
    monkeypatch.setattr(
        registry, "_floors", [lambda r: (12, None), lambda r: (20, None)]
    )
    assert registry.memory_floor(r) == (20, None)


# -- where a model can be served -------------------------------------------


@pytest.fixture
def servable(monkeypatch):
    """The machines a model can be served on, as a feature would say."""
    from splent_io.splent_feature_reservations import registry

    said = {}
    monkeypatch.setattr(
        registry, "_model_nodes", [lambda name: said.get(name, (None, ""))]
    )
    return said


def test_a_model_goes_only_where_it_can_be_served(app, servable):
    servable["openai/gpt-oss-20b"] = ({2}, "")
    r = ok(book(user(), at(17, 10), at(17, 12), gb=40))
    assert r.node_list == [2]


def test_a_model_no_machine_can_serve_is_refused_saying_why(app, servable):
    servable["openai/gpt-oss-20b"] = (
        set(),
        "llama.cpp b12375 does not know the pre-tokenizer 'qwen4'",
    )
    refused(book(user(), at(17, 10), at(17, 12), gb=40), "pre-tokenizer 'qwen4'")


def test_a_model_for_two_machines_needs_both_able(app, servable):
    servable["openai/gpt-oss-20b"] = ({1}, "")
    refused(book(user(), at(17, 10), at(17, 12), gb=150), "No hay máquinas suficientes")


def test_where_a_model_goes_when_it_cannot_be_told(app, servable):
    # Nothing said (an older agent, the Hub down): any machine.
    r = ok(book(user(), at(17, 10), at(17, 12), gb=40))
    assert r.node_list in ([1], [2])


def test_a_notebook_goes_anywhere(app, servable):
    servable["openai/gpt-oss-20b"] = (set(), "nobody")
    ok(book(user(), at(17, 10), at(17, 12), gb=40, mode="code"))


def test_the_next_slot_offered_is_where_the_model_can_be_served(app, servable):
    servable["openai/gpt-oss-20b"] = ({1}, "")
    ok(book(user("bea@us.es"), at(17, 10), at(17, 12), gb=100))
    errors = refused(book(user(), at(17, 10), at(17, 12), gb=40), "Ningún equipo tiene")
    assert any("Siguiente hueco libre" in e and "Spark 1" in e for e in errors), errors


def test_a_booking_moved_stays_where_its_model_can_be_served(app, servable):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12), gb=40))
    servable["openai/gpt-oss-20b"] = ({r.node_list[0]}, "")
    other = 3 - r.node_list[0]
    # Its machine full then: it cannot go to the other one.
    bea = ok(book(user("bea@us.es"), at(18, 10), at(18, 12), gb=100, mode="code"))
    assert bea.node_list == r.node_list
    outcome, moved, _errors = ReservationService().reschedule(
        r.id, ada, at(18, 10), at(18, 12)
    )
    assert outcome == "refused" and other not in moved.node_list


def test_a_failing_check_refuses_nothing(app, monkeypatch):
    from splent_io.splent_feature_reservations import registry

    def broken(name):
        raise RuntimeError("down")

    monkeypatch.setattr(registry, "_model_nodes", [broken, lambda n: ({1, 2}, "")])
    assert registry.model_nodes("acme/m") == ({1, 2}, "")
    monkeypatch.setattr(
        registry, "_model_nodes", [lambda n: ({1, 2}, ""), lambda n: ({2}, "why")]
    )
    assert registry.model_nodes("acme/m") == ({2}, "why")


# -- what the form shows while the times are chosen -------------------------


def test_the_room_says_what_each_machine_has_free(app):
    ok(book(user("dani@us.es"), at(17, 10), at(17, 12), gb=100))
    room = ReservationService().room(user(), at(17, 11), at(17, 13))
    assert room["free"] == [10, 110] and room["whole"] == 110
    assert room["errors"] == [] and len(room["names"]) == 2
    assert "dani" not in str(room)


def test_the_room_says_what_is_wrong_with_the_times(app):
    ada = user()
    room = ReservationService().room(ada, at(17, 12), at(17, 11))
    assert room["errors"] and room["free"] == []
    room = ReservationService().room(ada, None, None)
    assert room["errors"] and room["free"] == []


# -- modes that always wait, and the word that a booking waits --------------


def test_a_mode_listed_for_approval_always_waits(app, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL_MODES", " Code ")
    ada = user()
    assert ok(book(ada, at(17, 10), at(17, 11), mode="code")).status == PENDING
    assert ok(book(ada, at(18, 10), at(18, 11))).status == CONFIRMED


def test_without_modes_listed_code_is_like_any_booking(app):
    assert ok(book(user(), at(17, 10), at(17, 11), mode="code")).status == CONFIRMED


def test_administrators_confirm_their_own_code_bookings(app, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL_MODES", "code")
    boss = user("boss@us.es", role="admin")
    assert ok(book(boss, at(17, 10), at(17, 11), mode="code")).status == CONFIRMED


def test_an_approved_code_booking_moved_stays_approved(app, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL_MODES", "code")
    ada, boss = user(), user("boss@us.es", role="admin")
    r = ok(book(ada, at(17, 10), at(17, 11), mode="code"))
    ReservationService().approve(r.id, boss)
    assert move(r, ada, at(17, 12), at(17, 13))[0] == "moved"
    assert r.status == CONFIRMED


@pytest.fixture
def told(test_app):
    from splent_io.splent_feature_reservations.signals import reservation_pending

    heard = []

    def listen(sender, reservation, **kwargs):
        heard.append(reservation)

    reservation_pending.connect(listen, test_app)
    yield heard
    reservation_pending.disconnect(listen, test_app)


def test_a_booking_that_waits_is_announced_once(app, told):
    ada = user()
    ok(book(ada, at(17, 10), at(17, 11)))
    assert told == []
    r = ok(book(ada, at(18, 10), at(22, 10)))
    assert told == [r]


def test_a_move_that_makes_a_booking_wait_is_announced(app, told):
    ada = user()
    r = ok(book(ada, at(17, 10), at(17, 12)))
    move(r, ada, at(17, 10), at(21, 10))
    assert told == [r]
    move(r, ada, at(17, 10), at(21, 11))  # still waiting: no new word
    assert told == [r]


def test_a_listener_that_fails_does_not_stop_the_booking(app, test_app):
    from splent_io.splent_feature_reservations.signals import reservation_pending

    def broken(sender, **kwargs):
        raise RuntimeError("down")

    reservation_pending.connect(broken, test_app)
    try:
        r = ok(book(user(), at(18, 10), at(22, 10)))
    finally:
        reservation_pending.disconnect(broken, test_app)
    assert r.status == PENDING and r.id


# -- the next free slot ----------------------------------------------------


def test_the_next_free_slot_follows_what_blocks(app):
    ada, bea = user(), user("bea@us.es")
    ok(book(ada, at(17, 10), at(17, 14), gb=200))  # both machines, nearly full
    slot = ReservationService().next_free(40, "model", at(17, 11), at(17, 12))
    assert slot is not None
    assert slot[0] == at(17, 14) and slot[1] == at(17, 15)
    errors = refused(book(bea, at(17, 11), at(17, 12)), "Siguiente hueco libre")
    assert any("Spark" in e for e in errors), errors


def test_a_slot_that_fits_is_its_own_next(app):
    slot = ReservationService().next_free(40, "model", at(17, 11), at(17, 12))
    assert slot[0] == at(17, 11)


def test_nothing_is_suggested_for_what_never_fits(app):
    assert ReservationService().next_free(500, "model", at(17, 11), at(17, 12)) is None
    assert ReservationService().next_free(120, "code", at(17, 11), at(17, 12)) is None


def test_the_form_asks_for_the_next_free_slot(app, test_client):
    ada = user()
    ok(book(ada, at(17, 10), at(17, 14), gb=200))
    from splent_framework.helpers.test_helpers_auth import login

    login(test_client, "ada@us.es", "test1234")
    reply = test_client.get(
        "/book/next-free",
        query_string={
            "start": timeutil.field_value(at(17, 11)),
            "end": timeutil.field_value(at(17, 12)),
            "gb": 40,
            "mode": "model",
        },
    )
    assert reply.status_code == 200
    slot = reply.get_json()["slot"]
    assert slot["start"] == timeutil.field_value(at(17, 14))
    assert test_client.get("/book/next-free").get_json() == {"slot": None}


# -- the owner hears the decision -----------------------------------------


def test_approving_and_rejecting_are_announced(app, test_app):
    from splent_io.splent_feature_reservations.signals import reservation_decided

    heard = []

    def listen(sender, reservation, approved, **kwargs):
        heard.append((reservation.id, approved, bool(kwargs.get("when"))))

    boss = user("boss@us.es", role="admin")
    ada, bea = user(), user("bea@us.es")
    one = ok(book(ada, at(18, 10), at(22, 10)))
    two = ok(book(bea, at(18, 10), at(22, 10)))
    reservation_decided.connect(listen, test_app)
    try:
        ReservationService().approve(one.id, boss)
        ReservationService().reject(two.id, boss)
        ReservationService().reject(two.id, boss)  # already decided: no word
    finally:
        reservation_decided.disconnect(listen, test_app)
    assert heard == [(one.id, True, True), (two.id, False, True)]
