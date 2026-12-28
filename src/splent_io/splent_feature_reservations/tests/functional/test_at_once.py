"""Two people who ask for the last slot at the same time: one gets it.

Threads and the real database. Each looks for room and only then writes, and
they are made to wait for each other in between, which is where both used to
get in.
"""

import threading
from datetime import datetime, timedelta

import pytest

from splent_framework.db import db
from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_reservations import timeutil
from splent_io.splent_feature_reservations.models import LIVE, Reservation
from splent_io.splent_feature_reservations.services import ReservationService

NOW = datetime(2026, 11, 16, 8, 5)
TEN = datetime(2026, 11, 16, 10, 0)
HOUR = timedelta(hours=1)


@pytest.fixture
def app(test_client, test_app, monkeypatch):
    """One machine with 100 GB, and everybody books 80."""
    for key, value in {
        "RESERVATIONS_NODES": "Spark 1",
        "RESERVATIONS_NODE_MEMORY_GB": 100,
        "RESERVATIONS_APPROVAL": "never",
        "RESERVATIONS_HORIZON_DAYS": 30,
        "RESERVATIONS_MAX_ACTIVE": 5,
    }.items():
        monkeypatch.setitem(test_app.config, key, value)
    monkeypatch.setattr(timeutil, "now", lambda: NOW)
    return test_client.application


@pytest.fixture
def people(app):
    with app.app_context():
        users = [User(email=f"p{i}@us.es", active=True, role="user") for i in (1, 2)]
        for user in users:
            user.set_password("test1234")
        db.session.add_all(users)
        db.session.commit()
        return [user.id for user in users]


@pytest.fixture
def side_by_side(monkeypatch):
    """Whoever has looked for room waits a moment for the other to look too."""
    both = threading.Barrier(2)
    look = ReservationService.free_gb

    def free_gb(self, *args, **kwargs):
        found = look(self, *args, **kwargs)
        try:
            both.wait(1)
        except threading.BrokenBarrierError:
            both.reset()
        return found

    monkeypatch.setattr(ReservationService, "free_gb", free_gb)


def at_once(app, *calls):
    """Every call in a thread of its own; what each answered."""
    out = [None] * len(calls)

    def run(i, call):
        with app.app_context():
            try:
                out[i] = call(ReservationService())
            except Exception as exc:  # noqa: BLE001 - handed to the test
                out[i] = exc
            finally:
                db.session.remove()

    threads = [threading.Thread(target=run, args=c) for c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    return out


def book(user_id, start, end):
    def call(service):
        r, errors = service.book(
            db.session.get(User, user_id), "a/model", 80, "model", start, end
        )
        return "booked" if r else errors

    return call


def fits(app):
    """Nobody holds the machine while somebody else does."""
    with app.app_context():
        held = Reservation.query.filter(Reservation.status.in_(LIVE)).all()
        held.sort(key=lambda r: r.start)
        return all(a.end <= b.start for a, b in zip(held, held[1:]))


def test_two_who_book_the_same_slot(app, people, side_by_side):
    out = at_once(app, *[book(p, TEN, TEN + HOUR) for p in people])

    assert out.count("booked") == 1, out
    assert fits(app)


def test_one_moves_where_the_other_books(app, people, side_by_side):
    ada, grace = people
    assert at_once(app, book(ada, TEN + 4 * HOUR, TEN + 5 * HOUR)) == ["booked"]
    with app.app_context():
        booking = Reservation.query.one().id

    def move(service):
        return service.reschedule(booking, db.session.get(User, ada), TEN, TEN + HOUR)[
            0
        ]

    out = at_once(app, move, book(grace, TEN, TEN + HOUR))

    assert ("moved" in out) != ("booked" in out), out
    assert fits(app)


def test_one_stays_longer_where_the_other_books(app, people, monkeypatch):
    ada, grace = people
    assert at_once(app, book(ada, TEN, TEN + HOUR)) == ["booked"]
    with app.app_context():
        booking = Reservation.query.one().id
    looked = threading.Event()
    options = ReservationService.extension_options

    def slowly(self, *args):
        found = options(self, *args)
        looked.set()
        written.wait(1)
        return found

    written = threading.Event()
    monkeypatch.setattr(ReservationService, "extension_options", slowly)

    def extend(service):
        return service.extend(booking, db.session.get(User, ada), 60)[0]

    def book_after(service):
        looked.wait(10)
        try:
            return book(grace, TEN + HOUR, TEN + 2 * HOUR)(service)
        finally:
            written.set()

    out = at_once(app, extend, book_after)

    assert out[0] == "extended"
    assert out[1] != "booked"
    assert fits(app)
