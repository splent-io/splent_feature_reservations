"""Booking the machines: rules, calendar, cancelling and approval."""

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from splent_framework.db import db
from splent_framework.helpers.test_helpers_auth import login
from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_reservations import timeutil
from splent_io.splent_feature_reservations.models import (
    CANCELLED,
    CONFIRMED,
    PENDING,
    Reservation,
)

MADRID = ZoneInfo("Europe/Madrid")


@pytest.fixture(autouse=True)
def two_sparks(test_app, monkeypatch):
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


def _make_user(client, email, role="user"):
    with client.application.app_context():
        user = User(email=email, active=True, role=role)
        user.set_password("test1234")
        db.session.add(user)
        db.session.commit()
        return user.id


def _slot(days=1, hour=10, hours=4, minute=0):
    """Form values for a booking ``days`` from today at ``hour`` (Madrid)."""
    today = datetime.now(MADRID).date()
    start = datetime.combine(today + timedelta(days=days), datetime.min.time()).replace(
        hour=hour, minute=minute
    )
    end = start + timedelta(hours=hours)
    return start.strftime("%Y-%m-%dT%H:%M"), end.strftime("%Y-%m-%dT%H:%M")


def _book(
    client, gb=40, days=1, hour=10, hours=4, model="Qwen/Qwen2.5-32B-Instruct", minute=0
):
    start, end = _slot(days, hour, hours, minute)
    return client.post(
        "/book",
        data={
            "model": model,
            "memory_gb": str(gb),
            "mode": "model",
            "start": start,
            "end": end,
        },
        follow_redirects=True,
    )


def _all(client):
    with client.application.app_context():
        return [
            (r.user.email, r.nodes, r.status)
            for r in db.session.query(Reservation).order_by(Reservation.id).all()
        ]


def _utc_naive(delta):
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) + delta


def test_the_calendar_needs_an_account(test_client):
    response = test_client.get("/calendar", follow_redirects=False)
    assert response.status_code == 302


def test_a_short_booking_is_confirmed_on_the_first_spark(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    html = _book(test_client).get_data(as_text=True)
    assert "Reserva confirmada: Spark 1" in html
    assert _all(test_client) == [("ada@us.es", "1", CONFIRMED)]
    calendar = test_client.get("/calendar?week=" + _slot()[0][:10]).get_data(
        as_text=True
    )
    assert "ada · Qwen/Qwen2.5-32B-Instruct" in calendar


def test_overlapping_bookings_take_the_other_spark_then_are_refused(test_client):
    for email in ("a@us.es", "b@us.es", "c@us.es"):
        _make_user(test_client, email)
    login(test_client, "a@us.es", "test1234")
    _book(test_client, gb=80)
    test_client.get("/logout")
    login(test_client, "b@us.es", "test1234")
    _book(test_client, gb=80, hour=12)
    test_client.get("/logout")
    login(test_client, "c@us.es", "test1234")
    response = _book(test_client, gb=80, hour=11, hours=2)
    assert response.status_code == 400
    html = response.get_data(as_text=True)
    assert "Ningún equipo tiene 80 GB libres" in html
    assert "el que más tiene, 30 GB" in html
    assert _all(test_client) == [
        ("a@us.es", "1", CONFIRMED),
        ("b@us.es", "2", CONFIRMED),
    ]


def test_a_model_that_needs_both_sparks_waits_for_approval(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    html = _book(test_client, gb=150).get_data(as_text=True)
    assert "pendiente de aprobación" in html
    assert _all(test_client) == [("ada@us.es", "1,2", PENDING)]


def test_a_long_booking_waits_for_approval(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client, hours=80)
    assert _all(test_client) == [("ada@us.es", "1", PENDING)]


def test_what_does_not_fit_anywhere_is_refused(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    response = _book(test_client, gb=300)
    assert response.status_code == 400
    assert "no caben ni juntando" in response.get_data(as_text=True)
    assert _all(test_client) == []


def test_past_starts_are_refused(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    assert "ya ha pasado" in _book(test_client, days=-2).get_data(as_text=True)
    assert _all(test_client) == []


def test_any_minute_will_do(test_client):
    """«30 minutes from now» is from now: 19:12 to 19:42, not 19:00 to 20:00."""
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client, minute=12, hours=0.5)
    with test_client.application.app_context():
        r = db.session.query(Reservation).one()
        assert timeutil.to_local(r.start).minute == 12
        assert r.end - r.start == timedelta(minutes=30)


def test_two_live_bookings_at_most(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client, days=1)
    _book(test_client, days=2)
    html = _book(test_client, days=3).get_data(as_text=True)
    assert "Ya tienes 2 reservas" in html
    assert len(_all(test_client)) == 2


def test_cancelling_a_future_booking_and_ending_a_running_one(test_client):
    uid = _make_user(test_client, "ada@us.es")
    with test_client.application.app_context():
        future = Reservation(
            user_id=uid,
            model="m",
            memory_gb=10,
            mode="model",
            nodes="1",
            start=_utc_naive(timedelta(days=1)),
            end=_utc_naive(timedelta(days=1, hours=2)),
        )
        running = Reservation(
            user_id=uid,
            model="m",
            memory_gb=10,
            mode="code",
            nodes="2",
            start=_utc_naive(-timedelta(hours=1)),
            end=_utc_naive(timedelta(hours=3)),
        )
        db.session.add_all([future, running])
        db.session.commit()
        future_id, running_id = future.id, running.id
    login(test_client, "ada@us.es", "test1234")
    mine = test_client.get("/my-bookings").get_data(as_text=True)
    assert "Terminar ya" in mine
    # Both buttons ask first, in the page's modal: one click is not enough.
    assert mine.count('data-confirm="') == 2
    html = test_client.post(
        f"/bookings/{future_id}/cancel", follow_redirects=True
    ).get_data(as_text=True)
    assert "Reserva cancelada" in html
    html = test_client.post(
        f"/bookings/{running_id}/cancel", follow_redirects=True
    ).get_data(as_text=True)
    assert "Reserva terminada" in html
    with test_client.application.app_context():
        assert db.session.get(Reservation, future_id).status == CANCELLED
        ended = db.session.get(Reservation, running_id)
        assert ended.status == CONFIRMED
        assert ended.end <= _utc_naive(timedelta(seconds=5))


def test_nobody_cancels_someone_elses_booking(test_client):
    owner = _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    with test_client.application.app_context():
        r = Reservation(
            user_id=owner,
            model="m",
            memory_gb=10,
            mode="model",
            nodes="1",
            start=_utc_naive(timedelta(days=1)),
            end=_utc_naive(timedelta(days=1, hours=2)),
        )
        db.session.add(r)
        db.session.commit()
        rid = r.id
    login(test_client, "eve@us.es", "test1234")
    assert test_client.post(f"/bookings/{rid}/cancel").status_code == 403


def test_an_administrator_approves_a_pending_booking(test_client):
    _make_user(test_client, "ada@us.es")
    _make_user(test_client, "admin@us.es", role="admin")
    login(test_client, "ada@us.es", "test1234")
    assert test_client.get("/admin/bookings", follow_redirects=False).status_code in (
        302,
        403,
    )
    _book(test_client, gb=150)
    test_client.get("/logout")
    login(test_client, "admin@us.es", "test1234")
    page = test_client.get("/admin/bookings").get_data(as_text=True)
    assert "ada@us.es" in page
    with test_client.application.app_context():
        rid = db.session.query(Reservation).one().id
    html = test_client.post(
        f"/admin/bookings/{rid}/approve", follow_redirects=True
    ).get_data(as_text=True)
    assert "aprobada" in html
    with test_client.application.app_context():
        r = db.session.get(Reservation, rid)
        assert r.status == CONFIRMED
        assert r.decided_by.email == "admin@us.es"


def test_administrators_skip_the_limits(test_client):
    _make_user(test_client, "admin@us.es", role="admin")
    login(test_client, "admin@us.es", "test1234")
    _book(test_client, gb=150, hours=100)
    assert _all(test_client) == [("admin@us.es", "1,2", CONFIRMED)]


def test_deleting_the_account_removes_its_bookings(test_client):
    uid = _make_user(test_client, "ada@us.es")
    with test_client.application.app_context():
        db.session.add(
            Reservation(
                user_id=uid,
                model="m",
                memory_gb=10,
                mode="model",
                nodes="1",
                start=_utc_naive(timedelta(days=1)),
                end=_utc_naive(timedelta(days=1, hours=2)),
            )
        )
        db.session.commit()
        db.session.delete(db.session.get(User, uid))
        db.session.commit()
        assert db.session.query(Reservation).count() == 0


def test_the_rules_page_shows_the_limits(test_client):
    html = test_client.get("/rules").get_data(as_text=True)
    assert "72 h" in html and "30 días" in html and "2 reservas" in html


# -- what nobody should be able to do ---------------------------------------


def _future(client, owner_id, status=CONFIRMED, nodes="1", days=1):
    with client.application.app_context():
        r = Reservation(
            user_id=owner_id,
            model="m",
            memory_gb=10,
            mode="model",
            nodes=nodes,
            status=status,
            start=_utc_naive(timedelta(days=days)),
            end=_utc_naive(timedelta(days=days, hours=2)),
        )
        db.session.add(r)
        db.session.commit()
        return r.id


def test_every_page_but_help_needs_an_account(test_client):
    for path in ("/calendar", "/book", "/my-bookings", "/admin/bookings"):
        assert test_client.get(path).status_code == 302, path
    for path in (
        "/book",
        "/bookings/1/cancel",
        "/admin/bookings/1/approve",
        "/admin/bookings/1/reject",
    ):
        assert test_client.post(path).status_code == 302, path
    assert test_client.get("/rules").status_code == 200


def test_people_cannot_decide_on_bookings(test_client):
    ada = _make_user(test_client, "ada@us.es")
    rid = _future(test_client, ada, status=PENDING, nodes="1,2")
    login(test_client, "ada@us.es", "test1234")
    assert test_client.get("/admin/bookings").status_code in (302, 403)
    for verb in ("approve", "reject"):
        assert test_client.post(f"/admin/bookings/{rid}/{verb}").status_code in (
            302,
            403,
        )
    with test_client.application.app_context():
        assert db.session.get(Reservation, rid).status == PENDING


def test_rejecting_frees_the_slot_and_a_second_decision_changes_nothing(test_client):
    ada = _make_user(test_client, "ada@us.es")
    _make_user(test_client, "admin@us.es", role="admin")
    rid = _future(test_client, ada, status=PENDING, nodes="1,2")
    login(test_client, "admin@us.es", "test1234")
    html = test_client.post(
        f"/admin/bookings/{rid}/reject", follow_redirects=True
    ).get_data(as_text=True)
    assert "rechazada" in html
    html = test_client.post(
        f"/admin/bookings/{rid}/approve", follow_redirects=True
    ).get_data(as_text=True)
    assert "ya no está pendiente" in html
    with test_client.application.app_context():
        assert db.session.get(Reservation, rid).status == "rejected"
    assert (
        test_client.post(
            "/admin/bookings/999/approve", follow_redirects=True
        ).status_code
        == 200
    )


def test_cancelling_what_does_not_exist_is_a_404(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    assert test_client.post("/bookings/999/cancel").status_code == 404


@pytest.mark.parametrize(
    "back, where",
    [
        ("/calendar?week=2026-11-16", "/calendar?week=2026-11-16"),
        ("https://evil.example/", "/my-bookings"),
        ("//evil.example/", "/my-bookings"),
        ("/\\evil.example/", "/my-bookings"),
        ("/\t/evil.example/", "/my-bookings"),
        ("javascript:alert(1)", "/my-bookings"),
        ("", "/my-bookings"),
    ],
)
def test_after_cancelling_you_only_go_back_to_this_site(test_client, back, where):
    ada = _make_user(test_client, "ada@us.es")
    rid = _future(test_client, ada)
    login(test_client, "ada@us.es", "test1234")
    response = test_client.post(f"/bookings/{rid}/cancel", data={"back": back})
    assert response.status_code == 302
    assert response.headers["Location"] == where


@pytest.mark.parametrize(
    "week",
    [
        "",
        "nonsense",
        "2026-13-01",
        "0001-01-01",
        "9999-12-31",
        "1999-12-31",
        "2026-11-18",
    ],
)
def test_the_calendar_survives_any_week(test_client, week):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    assert test_client.get("/calendar?week=" + week).status_code == 200


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?start=nonsense",
        "?start=9999-12-31T23:30",
        "?start=0001-01-01T00:00",
        "?start=2020-01-01T10:00",
        "?gb=abc&model=%3Cscript%3E",
    ],
)
def test_the_booking_form_survives_any_link(test_client, query):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    response = test_client.get("/book" + query)
    assert response.status_code == 200
    assert "<script>" not in response.get_data(
        as_text=True
    )  # what a link carries is escaped


@pytest.mark.parametrize(
    "start, end",
    [
        ("9999-12-31T23:00", "9999-12-31T23:30"),
        ("0001-01-01T00:00", "0001-01-01T02:00"),
        ("", ""),
        ("x", "y"),
    ],
)
def test_impossible_dates_are_refused_not_crashed(test_client, start, end):
    _make_user(test_client, "admin@us.es", role="admin")
    login(test_client, "admin@us.es", "test1234")
    response = test_client.post(
        "/book",
        data={
            "model": "m/m",
            "memory_gb": "10",
            "mode": "model",
            "start": start,
            "end": end,
        },
    )
    assert response.status_code == 400
    assert _all(test_client) == []


@pytest.mark.parametrize("gb", ["-5", "0", "abc", "1e9", "9" * 30, ""])
def test_nonsense_memory_is_refused(test_client, gb):
    _make_user(test_client, "admin@us.es", role="admin")
    login(test_client, "admin@us.es", "test1234")
    start, end = _slot()
    response = test_client.post(
        "/book",
        data={
            "model": "m/m",
            "memory_gb": gb,
            "mode": "model",
            "start": start,
            "end": end,
        },
    )
    assert response.status_code == 400
    assert _all(test_client) == []


def test_my_bookings_lists_only_mine(test_client):
    ada = _make_user(test_client, "ada@us.es")
    eve = _make_user(test_client, "eve@us.es")
    with test_client.application.app_context():
        db.session.add_all(
            [
                Reservation(
                    user_id=ada,
                    model="ada/model",
                    memory_gb=10,
                    mode="model",
                    nodes="1",
                    start=_utc_naive(timedelta(days=1)),
                    end=_utc_naive(timedelta(days=1, hours=2)),
                ),
                Reservation(
                    user_id=eve,
                    model="eve/model",
                    memory_gb=10,
                    mode="model",
                    nodes="2",
                    start=_utc_naive(timedelta(days=1)),
                    end=_utc_naive(timedelta(days=1, hours=2)),
                ),
            ]
        )
        db.session.commit()
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get("/my-bookings").get_data(as_text=True)
    assert "ada/model" in html and "eve/model" not in html


# -- without approval (the default) -----------------------------------------


@pytest.fixture
def no_approval(test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL", "never")


def test_without_approval_a_long_booking_on_both_sparks_is_confirmed(
    test_client, no_approval
):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    html = _book(test_client, gb=150, hours=80).get_data(as_text=True)
    assert "Reserva confirmada" in html and "pendiente" not in html
    assert _all(test_client) == [("ada@us.es", "1,2", CONFIRMED)]


def test_without_approval_no_screen_talks_about_approving(test_client, no_approval):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    for path in ("/calendar", "/book", "/rules"):
        html = test_client.get(path).get_data(as_text=True)
        assert "aproba" not in html and "aprueba" not in html, path


def test_without_approval_the_admin_page_only_lists_bookings(test_client, no_approval):
    _make_user(test_client, "admin@us.es", role="admin")
    login(test_client, "admin@us.es", "test1234")
    html = test_client.get("/admin/bookings").get_data(as_text=True)
    assert "Próximas" in html and "Pendientes" not in html


def test_a_booking_left_pending_still_shows_when_approval_is_switched_off(
    test_client, no_approval
):
    ada = _make_user(test_client, "ada@us.es")
    _future(test_client, ada, status=PENDING, nodes="1,2")
    _make_user(test_client, "admin@us.es", role="admin")
    login(test_client, "admin@us.es", "test1234")
    html = test_client.get("/admin/bookings").get_data(as_text=True)
    assert "Pendientes" in html and "Aprobar" in html


def test_with_approval_always_the_form_says_so(test_client, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_APPROVAL", "always")
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    html = _book(test_client, hours=2).get_data(as_text=True)
    assert "pendiente de aprobación" in html
    assert _all(test_client) == [("ada@us.es", "1", PENDING)]


# -- the browser must be allowed to run what the pages carry ----------------


def test_every_inline_script_and_style_carries_the_csp_nonce(test_client):
    import re

    _make_user(test_client, "admin@us.es", role="admin")
    login(test_client, "admin@us.es", "test1234")
    for path in ("/calendar", "/book", "/my-bookings", "/rules", "/admin/bookings"):
        html = test_client.get(path).get_data(as_text=True)
        for tag in re.findall(r"<(?:script|style)\b[^>]*>", html):
            if re.search(r"\bsrc=", tag):
                continue
            assert "nonce=" in tag, f"{path}: {tag}"


def _post(client, **data):
    start, end = _slot()
    base = {"mode": "model", "start": start, "end": end}
    base.update(data)
    return client.post("/book", data=base, follow_redirects=True)


@pytest.mark.parametrize("code_gb", ["16", "32", "64", "110"])
def test_a_notebook_takes_the_memory_picked_on_one_machine_and_no_model(
    test_client, code_gb
):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _post(test_client, mode="code", code_gb=code_gb, model="ignored", memory_gb="1")
    with test_client.application.app_context():
        r = db.session.query(Reservation).one()
        assert (r.model, r.nodes, r.memory_gb) == ("JupyterLab", "1", int(code_gb))


@pytest.mark.parametrize("code_gb", ["", "abc", "0", "500", "-16"])
def test_a_notebook_with_an_odd_size_books_nothing(test_client, code_gb):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    response = _post(test_client, mode="code", code_gb=code_gb)
    assert response.status_code == 400
    assert _all(test_client) == []


@pytest.mark.parametrize("typed", ["8", "24", "100"])
def test_a_notebook_takes_the_gb_typed_by_hand(test_client, typed):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _post(test_client, mode="code", code_gb="other", code_gb_other=typed)
    with test_client.application.app_context():
        r = db.session.query(Reservation).one()
        assert (r.model, r.nodes, r.memory_gb) == ("JupyterLab", "1", int(typed))


@pytest.mark.parametrize("typed", ["", "2", "7", "111", "x"])
def test_a_notebook_typed_by_hand_out_of_range_books_nothing(test_client, typed):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    response = _post(test_client, mode="code", code_gb="other", code_gb_other=typed)
    assert response.status_code == 400
    assert _all(test_client) == []


def test_booking_again_a_size_typed_by_hand_types_it_again(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get("/book?mode=code&code_gb=24").get_data(as_text=True)
    inputs = re.findall(r"<input[^>]*>", html)
    assert any(
        'name="code_gb"' in i and 'value="other"' in i and " checked" in i
        for i in inputs
    ), inputs
    assert any('name="code_gb_other"' in i and 'value="24"' in i for i in inputs)
    assert 'min="8"' in html and 'max="110"' in html


def test_with_a_resolver_the_ram_comes_from_the_model(test_client, monkeypatch):
    from splent_io.splent_feature_reservations import registry

    sizes = {"acme/small": 30, "acme/big": 200}
    monkeypatch.setattr(
        registry,
        "_resolvers",
        [lambda m: (sizes[m], None) if m in sizes else (None, "No existe.")],
    )
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _post(test_client, model_pick="__other__", model="acme/big", memory_gb="5")
    html = _post(
        test_client, model_pick="__other__", model="acme/nope", memory_gb="5"
    ).get_data(as_text=True)
    assert "No existe." in html
    with test_client.application.app_context():
        assert [
            (r.model, r.memory_gb, r.nodes) for r in db.session.query(Reservation)
        ] == [("acme/big", 200, "1,2")]
    html = test_client.get("/book").get_data(as_text=True)
    assert 'name="memory_gb"' not in html


def test_a_pick_from_the_list_wins_over_what_was_typed(test_client, monkeypatch):
    from splent_io.splent_feature_reservations import registry

    monkeypatch.setattr(registry, "_suggestions", [lambda: [("acme/listed", 24)]])
    monkeypatch.setattr(registry, "_cached", [lambda: ["ACME/listed"]])
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    form = test_client.get("/book?model=acme/listed").get_data(as_text=True)
    assert '<input type="radio" name="model_pick" value="acme/listed" checked>' in form
    row = form.split('value="acme/listed"', 1)[1].split("</li>", 1)[0]
    assert '<span class="name">listed</span><span class="org">acme</span>' in row
    assert '<span class="tag">24 GB de RAM</span>' in row
    assert 'class="tag is-cached"' in row and ">descargado</span>" in row
    assert "<option" not in form
    _post(test_client, model_pick="acme/listed", model="something/else", memory_gb="24")
    with test_client.application.app_context():
        assert db.session.query(Reservation).one().model == "acme/listed"


def test_the_list_says_roughly_how_long_each_model_takes_to_start(
    test_client, monkeypatch
):
    from splent_io.splent_feature_reservations import registry

    monkeypatch.setattr(
        registry,
        "_suggestions",
        [lambda: [("acme/slow", 60), ("acme/quick", 16), ("acme/new", 8)]],
    )
    monkeypatch.setattr(
        registry, "_start_times", [lambda: {"ACME/slow": 152, "acme/quick": 20}]
    )
    monkeypatch.setattr(registry, "_estimators", [])
    assert registry.start_minutes() == {"acme/slow": 3, "acme/quick": 1}
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    form = test_client.get("/book").get_data(as_text=True)

    def row(name):
        return form.split(f'value="{name}"', 1)[1].split("</li>", 1)[0]

    assert ">arranca en ~3 min</span>" in row("acme/slow")
    assert ">arranca en ~1 min</span>" in row("acme/quick")
    # Never started: nothing to go by, so nothing is said.
    assert "arranca en" not in row("acme/new")


def test_with_an_estimator_every_model_says_what_its_start_will_take(
    test_client, monkeypatch
):
    from splent_io.splent_feature_reservations import registry

    monkeypatch.setattr(
        registry,
        "_suggestions",
        [lambda: [("acme/slow", 60), ("acme/new", 8)]],
    )
    monkeypatch.setattr(registry, "_cached", [lambda: ["acme/slow"]])
    asked = []

    def estimator(models):
        asked.extend(models)
        return {"acme/slow": (152, True), "ACME/new": (610, False)}

    monkeypatch.setattr(registry, "_estimators", [estimator])
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    form = test_client.get("/book").get_data(as_text=True)

    def row(name):
        return form.split(f'value="{name}"', 1)[1].split("</li>", 1)[0]

    assert ("acme/slow", 60, True) in asked and ("acme/new", 8, False) in asked
    assert ">arranca en ~3 min</span>" in row("acme/slow")
    assert "descarga incluida" not in row("acme/slow")
    assert ">arranca en ~10 min (estimado)</span>" in row("acme/new")
    assert "is-guess" in row("acme/new") and "descarga incluida" in row("acme/new")
    assert registry.start_estimate("acme/new", 8, False) == {
        "minutes": 10,
        "measured": False,
        "download": True,
    }


# -- more time, like a padel court -------------------------------------------


def _running(client, owner_id, left=timedelta(minutes=10), nodes="1"):
    with client.application.app_context():
        r = Reservation(
            user_id=owner_id,
            model="m",
            memory_gb=10,
            mode="code",
            nodes=nodes,
            start=_utc_naive(-timedelta(hours=1)),
            end=_utc_naive(left),
        )
        db.session.add(r)
        db.session.commit()
        return r.id


def _end_of(client, rid):
    with client.application.app_context():
        return db.session.get(Reservation, rid).end


def test_the_warning_is_empty_with_nothing_ending(test_client):
    uid = _make_user(test_client, "ada@us.es")
    _future(test_client, uid)
    login(test_client, "ada@us.es", "test1234")
    assert test_client.get("/bookings/ending-soon").get_json() == {"reservation": None}


def test_the_warning_offers_the_free_steps(test_client):
    uid = _make_user(test_client, "ada@us.es")
    rid = _running(test_client, uid)
    login(test_client, "ada@us.es", "test1234")
    r = test_client.get("/bookings/ending-soon").get_json()["reservation"]
    assert r["id"] == rid
    assert r["action"] == f"/bookings/{rid}/extend"
    assert [o["minutes"] for o in r["options"]] == [30, 60, 120]
    assert [o["label"] for o in r["options"]] == ["30 min", "1 h", "2 h"]
    assert 9 <= r["left"] <= 10
    assert r["where"] == "Spark 1"
    assert r["key"].startswith(f"{rid}@")


def test_the_warning_needs_an_account_and_shows_only_mine(test_client):
    uid = _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    _running(test_client, uid)
    assert test_client.get("/bookings/ending-soon").status_code in (302, 401)
    login(test_client, "eve@us.es", "test1234")
    assert test_client.get("/bookings/ending-soon").get_json() == {"reservation": None}


def test_extending_from_the_pop_up(test_client):
    uid = _make_user(test_client, "ada@us.es")
    rid = _running(test_client, uid)
    before = _end_of(test_client, rid)
    login(test_client, "ada@us.es", "test1234")
    response = test_client.post(
        f"/bookings/{rid}/extend", data={"minutes": "60", "back": "/calendar"}
    )
    assert response.status_code == 302 and response.headers["Location"].endswith(
        "/calendar"
    )
    assert _end_of(test_client, rid) == before + timedelta(hours=1)
    html = test_client.get("/calendar").get_data(as_text=True)
    assert "Alargada hasta las" in html


def test_extending_when_someone_booked_after_says_so(test_client):
    uid = _make_user(test_client, "ada@us.es")
    eve = _make_user(test_client, "eve@us.es")
    rid = _running(test_client, uid, left=timedelta(minutes=10))
    with test_client.application.app_context():
        db.session.add(
            Reservation(
                user_id=eve,
                model="m",
                memory_gb=101,
                mode="model",
                nodes="1",
                start=_utc_naive(timedelta(minutes=10)),
                end=_utc_naive(timedelta(hours=2)),
            )
        )
        db.session.commit()
    before = _end_of(test_client, rid)
    login(test_client, "ada@us.es", "test1234")
    html = test_client.post(
        f"/bookings/{rid}/extend", data={"minutes": "30"}, follow_redirects=True
    ).get_data(as_text=True)
    assert "alguien ha reservado después" in html
    assert _end_of(test_client, rid) == before


@pytest.mark.parametrize(
    "minutes", ["", "abc", "45", "0", "-30", "1e3", "99999999999999999999"]
)
def test_extending_by_odd_amounts_is_a_400(test_client, minutes):
    uid = _make_user(test_client, "ada@us.es")
    rid = _running(test_client, uid)
    before = _end_of(test_client, rid)
    login(test_client, "ada@us.es", "test1234")
    assert (
        test_client.post(
            f"/bookings/{rid}/extend", data={"minutes": minutes}
        ).status_code
        == 400
    )
    assert _end_of(test_client, rid) == before


def test_nobody_extends_someone_elses_booking(test_client):
    uid = _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    rid = _running(test_client, uid)
    before = _end_of(test_client, rid)
    login(test_client, "eve@us.es", "test1234")
    assert (
        test_client.post(f"/bookings/{rid}/extend", data={"minutes": "30"}).status_code
        == 403
    )
    assert (
        test_client.post("/bookings/999/extend", data={"minutes": "30"}).status_code
        == 404
    )
    assert _end_of(test_client, rid) == before


def test_extending_needs_an_account(test_client):
    uid = _make_user(test_client, "ada@us.es")
    rid = _running(test_client, uid)
    before = _end_of(test_client, rid)
    assert test_client.post(
        f"/bookings/{rid}/extend", data={"minutes": "30"}
    ).status_code in (302, 401)
    assert _end_of(test_client, rid) == before


def test_my_bookings_offers_alargar_only_where_it_can(test_client):
    uid = _make_user(test_client, "ada@us.es")
    eve = _make_user(test_client, "eve@us.es")
    free = _running(test_client, uid, left=timedelta(hours=1), nodes="1")
    blocked = _running(test_client, uid, left=timedelta(hours=1), nodes="2")
    with test_client.application.app_context():
        db.session.add(
            Reservation(
                user_id=eve,
                model="m",
                memory_gb=101,
                mode="model",
                nodes="2",
                start=_utc_naive(timedelta(hours=1)),
                end=_utc_naive(timedelta(hours=3)),
            )
        )
        db.session.commit()
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get("/my-bookings").get_data(as_text=True)
    assert f'action="/bookings/{free}/extend"' in html
    assert f'action="/bookings/{blocked}/extend"' not in html
    assert "+2 h · hasta" in html


def test_the_pop_up_is_on_every_page_once_signed_in(test_client):
    _make_user(test_client, "ada@us.es")
    assert 'id="extend-prompt"' not in test_client.get("/rules").get_data(as_text=True)
    login(test_client, "ada@us.es", "test1234")
    for path in ("/calendar", "/book", "/my-bookings", "/rules"):
        html = test_client.get(path).get_data(as_text=True)
        assert html.count('id="extend-prompt"') == 1, path


def test_the_model_list_marks_what_needs_more_than_one_machine(
    test_client, monkeypatch
):
    """A model bigger than one machine says how many it takes, the first one
    is picked when nothing was asked, and «Another» comes last."""
    from splent_io.splent_feature_reservations import registry

    monkeypatch.setattr(
        registry, "_suggestions", [lambda: [("acme/small", 24), ("acme/huge", 200)]]
    )
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    form = test_client.get("/book").get_data(as_text=True)
    assert '<input type="radio" name="model_pick" value="acme/small" checked>' in form
    small = form.split('value="acme/small"', 1)[1].split("</li>", 1)[0]
    huge = form.split('value="acme/huge"', 1)[1].split("</li>", 1)[0]
    assert "is-many" not in small
    assert '<span class="tag is-many">2 equipos</span>' in huge
    assert form.index('value="acme/huge"') < form.index('value="__other__"')


def test_without_a_model_checker_the_button_is_never_held(test_client):
    """With no feature to check models, the form asks for the RAM instead
    and sends whatever is typed: the server says what is wrong."""
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get("/book").get_data(as_text=True)
    assert 'id="book-submit"' in html
    assert "var GATE = false;" in html
    assert 'name="memory_gb"' in html


# -- the calendar: dragging and booking without leaving it -------------------

JSON = {"Accept": "application/json"}


def _id_of(client, email):
    with client.application.app_context():
        return (
            db.session.query(Reservation)
            .join(User, Reservation.user_id == User.id)
            .filter(User.email == email)
            .one()
            .id
        )


def _times(client, rid):
    with client.application.app_context():
        r = db.session.get(Reservation, rid)
        return r.start, r.end, r.nodes, r.status


def _drag(client, rid, start, end):
    return client.post(f"/bookings/{rid}/reschedule", json={"start": start, "end": end})


def test_dragging_a_booking_moves_it_and_says_so(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    start, end = _slot(days=2, hour=16, hours=3)
    response = _drag(test_client, rid, start, end)
    assert response.status_code == 200
    body = response.get_json()
    assert body["ok"] is True and body["tone"] == "success"
    assert body["message"].startswith("Reserva cambiada: Spark 1")
    assert (body["booking"]["start"], body["booking"]["end"]) == (start, end)
    assert body["booking"]["id"] == rid and body["booking"]["nodes"] == [1]
    assert _times(test_client, rid)[3] == CONFIRMED


def test_dragging_someone_elses_booking_is_a_403(test_client):
    _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    before = _times(test_client, rid)
    test_client.get("/logout")
    login(test_client, "eve@us.es", "test1234")
    response = _drag(test_client, rid, *_slot(days=2))
    assert response.status_code == 403
    assert response.get_json() == {"ok": False, "errors": ["Esa reserva no es tuya."]}
    assert _times(test_client, rid) == before


def test_an_administrator_can_drag_anyones_booking(test_client):
    _make_user(test_client, "ada@us.es")
    _make_user(test_client, "boss@us.es", role="admin")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    test_client.get("/logout")
    login(test_client, "boss@us.es", "test1234")
    start, end = _slot(days=3)
    body = _drag(test_client, rid, start, end).get_json()
    assert body["ok"] and (body["booking"]["start"], body["booking"]["end"]) == (
        start,
        end,
    )


def test_dragging_a_booking_that_does_not_exist_is_a_404(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    response = _drag(test_client, 999, *_slot())
    assert response.status_code == 404
    assert response.get_json()["errors"] == ["Esa reserva no existe."]


@pytest.mark.parametrize(
    "body, reason",
    [
        ({"start": "2020-01-01T10:00", "end": "2020-01-01T12:00"}, "ya ha pasado"),
        ({}, "cuándo empieza"),
        ({"start": "nonsense", "end": 5}, "cuándo empieza"),
    ],
)
def test_a_drag_the_rules_refuse_is_a_409_and_changes_nothing(
    test_client, body, reason
):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    before = _times(test_client, rid)
    response = test_client.post(f"/bookings/{rid}/reschedule", json=body)
    assert response.status_code == 409
    assert any(reason in e for e in response.get_json()["errors"]), response.get_json()
    assert _times(test_client, rid) == before


def test_a_drag_that_is_not_json_changes_nothing(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    before = _times(test_client, rid)
    start, end = _slot(days=2)
    response = test_client.post(
        f"/bookings/{rid}/reschedule", data={"start": start, "end": end}
    )
    assert response.status_code == 409
    assert _times(test_client, rid) == before


def test_a_drag_onto_a_full_machine_goes_to_the_other(test_client):
    _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    login(test_client, "eve@us.es", "test1234")
    _book(test_client, gb=100, days=2, hour=16)
    test_client.get("/logout")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client, gb=40)
    rid = _id_of(test_client, "ada@us.es")
    body = _drag(test_client, rid, *_slot(days=2, hour=16)).get_json()
    assert body["ok"] and body["booking"]["nodes"] == [2]
    assert body["message"].startswith("Reserva cambiada: Spark 2")


def test_a_drag_into_a_full_week_says_why(test_client):
    _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    _make_user(test_client, "bea@us.es")
    login(test_client, "eve@us.es", "test1234")
    _book(test_client, gb=100, days=2, hour=16)
    test_client.get("/logout")
    login(test_client, "bea@us.es", "test1234")
    _book(test_client, gb=100, days=2, hour=16)
    test_client.get("/logout")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client, gb=40)
    rid = _id_of(test_client, "ada@us.es")
    before = _times(test_client, rid)
    response = _drag(test_client, rid, *_slot(days=2, hour=16))
    assert response.status_code == 409
    assert "Ningún equipo tiene 40 GB libres" in response.get_json()["errors"][0]
    assert _times(test_client, rid) == before


def test_stretching_past_the_limit_waits_for_approval_and_says_so(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    start, _end = _slot()
    _s, end = _slot(days=5, hour=10, hours=0)
    body = _drag(test_client, rid, start, end).get_json()
    assert body["ok"] and body["tone"] == "warning"
    assert "pendiente de aprobación" in body["message"]
    assert body["booking"]["status"] == PENDING


def test_booking_from_the_calendar_answers_json(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    start, end = _slot()
    response = test_client.post(
        "/book",
        data={"mode": "code", "code_gb": "32", "start": start, "end": end},
        headers=JSON,
    )
    assert response.status_code == 200
    body = response.get_json()
    assert body["ok"] and body["message"].startswith("Reserva confirmada: Spark 1")
    assert body["booking"]["start"] == start and body["booking"]["end"] == end
    with test_client.application.app_context():
        r = db.session.get(Reservation, body["booking"]["id"])
        assert (r.mode, r.memory_gb, r.model) == ("code", 32, "JupyterLab")


def test_a_booking_the_rules_refuse_from_the_calendar_is_a_409(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    response = test_client.post(
        "/book",
        data={
            "mode": "code",
            "code_gb": "32",
            "start": "2020-01-01T10:00",
            "end": "2020-01-01T12:00",
        },
        headers=JSON,
    )
    assert response.status_code == 409
    body = response.get_json()
    assert body["ok"] is False and any("ya ha pasado" in e for e in body["errors"])
    assert _all(test_client) == []


def test_a_broken_form_from_the_calendar_is_a_400_in_json(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    start, end = _slot()
    response = test_client.post(
        "/book", data={"mode": "nonsense", "start": start, "end": end}, headers=JSON
    )
    assert response.status_code == 400
    assert response.get_json()["errors"] == [
        "El formulario ha caducado: recarga la página."
    ]
    assert _all(test_client) == []


def test_the_form_opens_with_what_the_calendar_chose(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    start, end = _slot(days=2, hour=9, hours=3)
    html = test_client.get(
        f"/book?start={start}&end={end}&mode=code&code_gb=64"
    ).get_data(as_text=True)
    assert f'value="{start}"' in html and f'value="{end}"' in html
    checked = [
        i
        for i in re.findall(r"<input[^>]*>", html)
        if " checked" in i and 'type="radio"' in i
    ]
    assert any('name="mode"' in i and 'value="code"' in i for i in checked), checked
    assert any('name="code_gb"' in i and 'value="64"' in i for i in checked), checked


def test_an_end_before_the_start_is_ignored_by_the_form(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    start, _e = _slot(days=2, hour=9)
    early, _x = _slot(days=2, hour=8)
    html = test_client.get(f"/book?start={start}&end={early}").get_data(as_text=True)
    four_later = (
        datetime.strptime(start, "%Y-%m-%dT%H:%M") + timedelta(hours=4)
    ).strftime("%Y-%m-%dT%H:%M")
    assert f'value="{four_later}"' in html


def test_the_calendar_marks_what_the_viewer_can_drag(test_client):
    _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    login(test_client, "eve@us.es", "test1234")
    _book(test_client, days=1, hour=8)
    test_client.get("/logout")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client, days=1, hour=14)
    mine, theirs = _id_of(test_client, "ada@us.es"), _id_of(test_client, "eve@us.es")
    monday = datetime.now(MADRID).date() + timedelta(days=1)
    monday -= timedelta(days=monday.weekday())
    html = test_client.get(f"/calendar?week={monday.isoformat()}").get_data(
        as_text=True
    )
    assert html.count(f'data-id="{mine}"') >= 1
    assert html.count(f'data-id="{theirs}"') >= 1
    block_mine = html[
        html.index(f'data-id="{mine}"') - 400 : html.index(f'data-id="{mine}"') + 400
    ]
    block_theirs = html[
        html.index(f'data-id="{theirs}"') - 400 : html.index(f'data-id="{theirs}"')
        + 400
    ]
    assert "can-edit" in block_mine and "can-edit" not in block_theirs


# -- everyone's bookings ----------------------------------------------------


def test_everyone_sees_every_booking_and_whose_it_is(test_client):
    ada = _make_user(test_client, "ada@us.es")
    eve = _make_user(test_client, "eve@us.es")
    _future(test_client, ada)
    _future(test_client, eve, nodes="2")
    login(test_client, "ada@us.es", "test1234")
    response = test_client.get("/bookings")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "ada@us.es" in html and "eve@us.es" in html
    # Nobody gets someone else's buttons there.
    assert "End now" not in html and ">Cancel<" not in html
    test_client.get("/logout")


def test_everyone_needs_an_account(test_client):
    response = test_client.get("/bookings")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_cancelled_bookings_are_not_in_everyone(test_client):
    eve = _make_user(test_client, "eve@us.es")
    _make_user(test_client, "ada@us.es")
    _future(test_client, eve, status="cancelled")
    login(test_client, "ada@us.es", "test1234")
    assert "eve@us.es" not in test_client.get("/bookings").get_data(as_text=True)
    test_client.get("/logout")


def test_the_calendar_says_whose_booking_it_is(test_client):
    eve = _make_user(test_client, "eve@us.es")
    _make_user(test_client, "ada@us.es")
    _future(test_client, eve)
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get(
        "/calendar?week=" + _utc_naive(timedelta(days=1)).date().isoformat()
    ).get_data(as_text=True)
    assert 'data-owner="eve@us.es"' in html
    test_client.get("/logout")


def test_an_entry_button_comes_from_another_feature(test_client):
    """A feature can put a button on a booking's row (row_entry)."""
    ada = _make_user(test_client, "ada@us.es")
    _future(test_client, ada)
    app = test_client.application

    def row_entry(r):
        return {"url": f"/enter/{r.id}", "label": "Go in"}

    # The last context processor wins, so this one also beats the row_entry
    # of a feature that provides it in the product (lab_sessions does).
    processors = app.template_context_processors[None]
    processor = lambda: {"row_entry": row_entry}  # noqa: E731
    processors.append(processor)
    try:
        login(test_client, "ada@us.es", "test1234")
        assert "/enter/" in test_client.get("/my-bookings").get_data(as_text=True)
    finally:
        processors.remove(processor)
        test_client.get("/logout")


def test_the_form_offers_to_start_now_for_a_while(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get("/book").get_data(as_text=True)
    assert 'id="quick-times"' in html and "Empezar ya" in html
    for minutes, label in ((30, "30 min"), (60, "1 h"), (120, "2 h")):
        assert f'data-minutes="{minutes}"' in html and f">{label}</button>" in html
    # The calendar's panel picks the times on the grid: no buttons there.
    assert 'id="quick-times"' not in test_client.get("/calendar").get_data(as_text=True)


def _earlier(client, owner_id, mode="model", model="Qwen/Qwen3-8B", gb=40):
    with client.application.app_context():
        r = Reservation(
            user_id=owner_id,
            model=model,
            memory_gb=gb,
            mode=mode,
            nodes="1",
            note="tests",
            start=_utc_naive(-timedelta(hours=5)),
            end=_utc_naive(-timedelta(hours=3)),
        )
        db.session.add(r)
        db.session.commit()
        return r.id


def test_an_earlier_booking_can_be_booked_again(test_client):
    uid = _make_user(test_client, "ada@us.es")
    _earlier(test_client, uid)
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get("/my-bookings").get_data(as_text=True)
    assert "/book?" in html and "minutes=120" in html
    assert "model=Qwen%2FQwen3-8B" in html or "model=Qwen/Qwen3-8B" in html


def test_book_again_fills_the_form_as_long_as_before(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get(
        "/book?mode=code&code_gb=60&minutes=120&note=again"
    ).get_data(as_text=True)
    start = timeutil.next_half_hour()
    end = start + timedelta(hours=2)
    assert end.strftime(timeutil.FIELD_FORMAT) in html
    assert "again</textarea>" in html


def test_the_form_does_not_recite_the_rules(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get("/book").get_data(as_text=True)
    assert 'href="/rules"' not in html
    assert "reservas a la vez como mucho" not in html
    assert "bookings at a time at most" not in html


def test_a_model_on_some_machine_is_marked_downloaded(test_client, monkeypatch):
    from splent_io.splent_feature_reservations import registry

    monkeypatch.setattr(
        registry, "_cached", [lambda: {"Qwen/Qwen3-8B": [2]}, lambda: ["Other/X"]]
    )
    assert registry.cached_where() == {"qwen/qwen3-8b": [2], "other/x": []}
    assert registry.cached_models() == {"qwen/qwen3-8b", "other/x"}


# -- the form asks first when, then what and how much ----------------------


def test_the_room_needs_an_account(test_client):
    response = test_client.get("/book/room")
    assert response.status_code in (302, 401)


def test_the_room_answers_free_memory_and_no_one_s_name(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client, gb=100)
    start, end = _slot()
    data = test_client.get(f"/book/room?start={start}&end={end}").get_json()
    assert data["free"] == [10, 110] and data["whole"] == 110
    assert data["names"] == ["Spark 1", "Spark 2"] and data["errors"] == []
    assert "ada" not in str(data)


def test_the_room_says_when_the_times_are_wrong(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    start, end = _slot()
    data = test_client.get(f"/book/room?start={end}&end={start}").get_json()
    assert data["errors"] and data["free"] == []
    assert test_client.get("/book/room").get_json()["errors"]


def test_the_form_starts_with_the_times(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get("/book").get_data(as_text=True)
    assert (
        html.index('id="start"')
        < html.index('name="mode"')
        < html.index('name="model_pick"')
    )
    assert 'id="book-room"' in html and 'id="book-where"' in html
    assert "/book/room" in html


# -- changing a booking, from wherever it shows --------------------------------


def _change(client, rid, **data):
    return client.post(f"/bookings/{rid}/change", data=data)


def _field(client, delta):
    """The form value of now + ``delta``, in local time."""
    with client.application.app_context():
        return timeutil.field_value(_utc_naive(delta))


def _local(client, utc):
    with client.application.app_context():
        return timeutil.field_value(utc)


def test_my_bookings_offers_cambiar_on_what_is_live(test_client):
    uid = _make_user(test_client, "ada@us.es")
    rid = _future(test_client, uid)
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get("/my-bookings").get_data(as_text=True)
    assert f'href="/bookings/{rid}/change?back=/my-bookings"' in html
    assert ">Cambiar</a>" in html
    assert "«Cambiar» la mueve, la alarga" in html


def test_after_booking_the_message_says_it_can_be_changed(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    html = _book(test_client).get_data(as_text=True)
    assert "Reserva confirmada: Spark 1" in html
    assert "¿Te has equivocado de hora? «Cambiar» lo arregla." in html


def test_booking_from_the_calendar_says_how_to_change_it(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    start, end = _slot()
    body = test_client.post(
        "/book",
        data={
            "model": "m",
            "memory_gb": "40",
            "mode": "model",
            "start": start,
            "end": end,
        },
        headers={"Accept": "application/json"},
    ).get_json()
    assert body["ok"] and body["message"].endswith("Púlsala para cambiarla.")


def test_the_calendar_says_yours_can_be_changed(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    day = _slot()[0][:10]
    html = test_client.get(f"/calendar?week={day}").get_data(as_text=True)
    assert "Tuyas: pulsa una para cambiarla" in html
    assert "· pulsa para cambiarla" in html


def test_the_calendar_does_not_offer_to_change_someone_elses(test_client):
    _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    test_client.get("/logout")
    login(test_client, "eve@us.es", "test1234")
    day = _slot()[0][:10]
    html = test_client.get(f"/calendar?week={day}").get_data(as_text=True)
    assert "· pulsa para cambiarla" not in html


def test_the_pop_up_also_offers_another_time(test_client):
    uid = _make_user(test_client, "ada@us.es")
    rid = _running(test_client, uid)
    login(test_client, "ada@us.es", "test1234")
    r = test_client.get("/bookings/ending-soon").get_json()["reservation"]
    assert r["change"] == f"/bookings/{rid}/change"
    html = test_client.get("/my-bookings").get_data(as_text=True)
    assert 'id="extend-other"' in html and "Hasta la hora que quieras…" in html


def test_home_and_rules_point_to_changing_it(test_client):
    _make_user(test_client, "ada@us.es")
    rules = test_client.get("/rules").get_data(as_text=True)
    assert "¿Te has equivocado de hora? «Cambiar» en" in rules


def test_the_change_page_shows_the_booking_and_its_times(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    start, end = _slot()
    html = test_client.get(f"/bookings/{rid}/change").get_data(as_text=True)
    assert "Cambiar la reserva" in html and "Qwen/Qwen2.5-32B-Instruct" in html
    assert f'name="start" value="{start}"' in html
    assert f'name="end" value="{end}"' in html
    assert "Después no hay nada reservado en Spark 1: puede durar más." in html
    assert 'data-minutes="-30"' in html and 'data-minutes="120"' in html


def test_making_a_booking_longer_when_the_memory_is_free(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client, hours=2)
    rid = _id_of(test_client, "ada@us.es")
    start, _end = _slot(hours=2)
    _start, later = _slot(hours=5)
    response = _change(test_client, rid, start=start, end=later, back="/my-bookings")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/my-bookings")
    s, e, _nodes, status = _times(test_client, rid)
    assert (_local(test_client, s), _local(test_client, e)) == (start, later)
    assert status == CONFIRMED
    html = test_client.get("/my-bookings").get_data(as_text=True)
    assert "Reserva cambiada: Spark 1" in html


def test_making_a_booking_shorter(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client, hours=4)
    rid = _id_of(test_client, "ada@us.es")
    start, sooner = _slot(hours=1)
    assert _change(test_client, rid, start=start, end=sooner).status_code == 302
    assert _local(test_client, _times(test_client, rid)[1]) == sooner


def test_moving_a_booking_to_another_day(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    start, end = _slot(days=3, hour=16, hours=2)
    assert _change(test_client, rid, start=start, end=end).status_code == 302
    s, e, _nodes, _status = _times(test_client, rid)
    assert (_local(test_client, s), _local(test_client, e)) == (start, end)


def test_saving_without_changing_anything_says_nothing(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    test_client.get("/my-bookings")  # takes the booking's own message
    start, end = _slot()
    assert _change(test_client, rid, start=start, end=end).status_code == 302
    assert "Reserva cambiada" not in test_client.get("/my-bookings").get_data(
        as_text=True
    )


def test_a_running_booking_keeps_its_start(test_client):
    uid = _make_user(test_client, "ada@us.es")
    rid = _running(test_client, uid, left=timedelta(hours=1))
    login(test_client, "ada@us.es", "test1234")
    before = _times(test_client, rid)[0]
    html = test_client.get(f"/bookings/{rid}/change").get_data(as_text=True)
    assert "Ya ha empezado" in html
    assert re.search(r'id="change-start"[^>]*disabled', html)
    later = _field(test_client, timedelta(hours=2))
    elsewhere, _end = _slot(days=2)
    assert _change(test_client, rid, start=elsewhere, end=later).status_code == 302
    s, e, _nodes, _status = _times(test_client, rid)
    assert s == before and _local(test_client, e) == later


def _eve_after(client, eve, nodes="1", gb=101):
    """Eve books, on ``nodes``, from 10 minutes from now for three hours."""
    with client.application.app_context():
        db.session.add(
            Reservation(
                user_id=eve,
                model="m",
                memory_gb=gb,
                mode="model",
                nodes=nodes,
                start=_utc_naive(timedelta(minutes=10)),
                end=_utc_naive(timedelta(hours=3)),
            )
        )
        db.session.commit()


def test_the_change_page_says_until_when_it_can_last(test_client):
    uid = _make_user(test_client, "ada@us.es")
    eve = _make_user(test_client, "eve@us.es")
    rid = _running(test_client, uid)
    _eve_after(test_client, eve)
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get(f"/bookings/{rid}/change").get_data(as_text=True)
    assert "Donde está, puede durar hasta el" in html
    assert "después ha reservado otra persona" in html


def test_longer_into_someone_elses_booking_says_why_and_changes_nothing(
    test_client,
):
    uid = _make_user(test_client, "ada@us.es")
    eve = _make_user(test_client, "eve@us.es")
    rid = _running(test_client, uid)
    _eve_after(test_client, eve)
    login(test_client, "ada@us.es", "test1234")
    before = _times(test_client, rid)
    later = _field(test_client, timedelta(hours=2))
    response = _change(test_client, rid, end=later)
    assert response.status_code == 409
    html = response.get_data(as_text=True)
    assert "Alguien ha reservado esa memoria después" in html
    assert f'name="end" value="{later}"' in html
    assert _times(test_client, rid) == before


def test_what_the_rules_refuse_is_shown_and_changes_nothing(test_client):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    before = _times(test_client, rid)
    response = _change(
        test_client, rid, start="2020-01-01T10:00", end="2020-01-01T12:00"
    )
    assert response.status_code == 409
    assert "ya ha pasado" in response.get_data(as_text=True)
    assert _times(test_client, rid) == before


def test_nobody_changes_someone_elses_booking(test_client):
    _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    before = _times(test_client, rid)
    test_client.get("/logout")
    login(test_client, "eve@us.es", "test1234")
    assert test_client.get(f"/bookings/{rid}/change").status_code == 403
    assert (
        _change(
            test_client, rid, **dict(zip(("start", "end"), _slot(days=2)))
        ).status_code
        == 403
    )
    assert _times(test_client, rid) == before
    assert test_client.get("/bookings/999/change").status_code == 404


def test_an_administrator_can_change_anyones_booking(test_client):
    _make_user(test_client, "ada@us.es")
    _make_user(test_client, "boss@us.es", role="admin")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    test_client.get("/logout")
    login(test_client, "boss@us.es", "test1234")
    start, end = _slot(days=2)
    assert _change(test_client, rid, start=start, end=end).status_code == 302
    assert _local(test_client, _times(test_client, rid)[1]) == end


def test_a_booking_that_is_over_cannot_be_changed(test_client):
    uid = _make_user(test_client, "ada@us.es")
    rid = _future(test_client, uid, status=CANCELLED)
    login(test_client, "ada@us.es", "test1234")
    response = test_client.get(f"/bookings/{rid}/change")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/my-bookings")
    html = test_client.get("/my-bookings").get_data(as_text=True)
    assert "Esa reserva ya no está activa." in html


@pytest.mark.parametrize(
    "back", ["https://evil.example/", "//evil.example/", "/\\evil.example"]
)
def test_after_changing_you_only_go_back_to_this_site(test_client, back):
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    _book(test_client)
    rid = _id_of(test_client, "ada@us.es")
    start, end = _slot(days=2)
    response = _change(test_client, rid, start=start, end=end, back=back)
    assert response.headers["Location"].endswith("/my-bookings")
    html = test_client.get(f"/bookings/{rid}/change?back={back}").get_data(as_text=True)
    assert "evil.example" not in html


def test_changing_needs_an_account(test_client):
    uid = _make_user(test_client, "ada@us.es")
    rid = _future(test_client, uid)
    assert test_client.get(f"/bookings/{rid}/change").status_code in (302, 401)
    assert _change(test_client, rid, end="2030-01-01T10:00").status_code in (302, 401)


def test_other_features_get_where_to_change_a_booking(test_client):
    """A session page (lab_sessions) links to it through a template global."""
    uid = _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    live = _future(test_client, uid)
    over = _future(test_client, uid, status=CANCELLED, days=2)
    app = test_client.application
    login(test_client, "ada@us.es", "test1234")
    change_url = app.jinja_env.globals["reservations_change_url"]
    with app.app_context():
        live_r, over_r = (
            db.session.get(Reservation, live),
            db.session.get(Reservation, over),
        )
        with app.test_request_context("/sessions/1"):
            from flask_login import login_user

            login_user(db.session.get(User, uid))
            assert change_url(live_r) == f"/bookings/{live}/change?back=/sessions/1"
            assert change_url(over_r) is None
            login_user(db.session.query(User).filter_by(email="eve@us.es").one())
            assert change_url(live_r) is None


# -- as long as you like ---------------------------------------------------------


def _eve_moves(client, hours):
    """Eve's booking starts ``hours`` from now instead, for three hours."""
    with client.application.app_context():
        r = db.session.get(Reservation, _id_of(client, "eve@us.es"))
        r.start = _utc_naive(timedelta(hours=hours))
        r.end = _utc_naive(timedelta(hours=hours + 3))
        db.session.commit()


def test_alargar_also_offers_all_that_is_free_and_any_time(test_client):
    uid = _make_user(test_client, "ada@us.es")
    eve = _make_user(test_client, "eve@us.es")
    rid = _running(test_client, uid, left=timedelta(minutes=10))
    _eve_after(test_client, eve, gb=101)
    _eve_moves(test_client, hours=5)
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get("/my-bookings").get_data(as_text=True)
    menu = html.split(f'action="/bookings/{rid}/extend"', 1)[1].split("</ul>", 1)[0]
    assert "Todo lo libre: hasta el" in menu
    assert f'action="/bookings/{rid}/change"' in menu
    limit = _field(test_client, timedelta(hours=5))
    assert f'name="end" value="{limit}"' in menu
    assert "Hasta la hora que quieras…" in menu
    assert f'href="/bookings/{rid}/change?back=/my-bookings"' in menu


def test_all_that_is_free_extends_it_up_to_the_next_booking(test_client):
    uid = _make_user(test_client, "ada@us.es")
    eve = _make_user(test_client, "eve@us.es")
    rid = _running(test_client, uid, left=timedelta(minutes=10))
    _eve_after(test_client, eve, gb=101)
    _eve_moves(test_client, hours=5)
    login(test_client, "ada@us.es", "test1234")
    limit = _field(test_client, timedelta(hours=5))
    response = _change(test_client, rid, end=limit, back="/my-bookings")
    assert response.status_code == 302
    assert _local(test_client, _times(test_client, rid)[1]) == limit


def test_with_nothing_after_it_can_last_as_long_as_you_like(test_client, no_approval):
    """No step and no ceiling (with no approval, as the portal runs): a
    running booking with nothing booked after it can end days later."""
    uid = _make_user(test_client, "ada@us.es")
    rid = _running(test_client, uid, left=timedelta(minutes=10))
    login(test_client, "ada@us.es", "test1234")
    much_later = _field(test_client, timedelta(days=6, hours=3))
    assert _change(test_client, rid, end=much_later).status_code == 302
    assert _local(test_client, _times(test_client, rid)[1]) == much_later
    html = test_client.get("/my-bookings").get_data(as_text=True)
    assert "Todo lo libre" not in html  # nothing after it: no limit to offer
    assert "Hasta la hora que quieras…" in html


def test_the_change_page_offers_as_far_as_it_is_free(test_client):
    uid = _make_user(test_client, "ada@us.es")
    eve = _make_user(test_client, "eve@us.es")
    rid = _running(test_client, uid)
    _eve_after(test_client, eve)
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get(f"/bookings/{rid}/change").get_data(as_text=True)
    limit = _field(test_client, timedelta(minutes=10))
    assert f'data-end="{limit}"' in html and "Hasta donde esté libre" in html
    assert 'data-minutes="240"' in html and 'data-minutes="1440"' in html


# -- where a person's group has its data -------------------------------------------


def test_a_booking_goes_where_its_owner_had_better_be_when_it_fits(
    test_client, monkeypatch
):
    from splent_io.splent_feature_reservations import registry

    ada = _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    monkeypatch.setattr(
        registry, "_preferences", [lambda user: {2} if user.id == ada else set()]
    )
    login(test_client, "ada@us.es", "test1234")
    _book(test_client, gb=40)  # both free: Spark 2, where ada's data is
    _book(test_client, gb=60, days=2)  # Spark 2 again
    test_client.get("/logout")
    login(test_client, "eve@us.es", "test1234")
    _book(test_client, gb=40, days=3)  # eve has no preference: Spark 1
    assert _all(test_client) == [
        ("ada@us.es", "2", CONFIRMED),
        ("ada@us.es", "2", CONFIRMED),
        ("eve@us.es", "1", CONFIRMED),
    ]


def test_a_preferred_machine_that_is_full_leaves_the_other(test_client, monkeypatch):
    from splent_io.splent_feature_reservations import registry

    _make_user(test_client, "ada@us.es")
    _make_user(test_client, "eve@us.es")
    login(test_client, "eve@us.es", "test1234")
    _book(test_client, gb=100)  # Spark 1
    _book(test_client, gb=100)  # Spark 2
    test_client.get("/logout")
    monkeypatch.setattr(registry, "_preferences", [lambda user: {2}])
    login(test_client, "ada@us.es", "test1234")
    _book(test_client, gb=10)  # Spark 2 has 10 left as well as Spark 1
    assert _all(test_client)[-1][1] == "2"
    _book(test_client, gb=10, days=1)  # Spark 2 is full now: Spark 1
    assert _all(test_client)[-1][1] == "1"


def test_a_preference_that_fails_never_refuses_a_booking(test_client, monkeypatch):
    from splent_io.splent_feature_reservations import registry

    def broken(user):
        raise RuntimeError("boom")

    monkeypatch.setattr(registry, "_preferences", [broken])
    _make_user(test_client, "ada@us.es")
    login(test_client, "ada@us.es", "test1234")
    assert "Reserva confirmada" in _book(test_client).get_data(as_text=True)


# -- a notebook's memory, from «Cambiar» -----------------------------------------


def _memory_of(client, rid):
    with client.application.app_context():
        return db.session.get(Reservation, rid).memory_gb


def test_the_change_page_offers_a_notebook_its_memory(test_client, monkeypatch):
    from splent_io.splent_feature_reservations import registry

    monkeypatch.setattr(registry, "_floors", [lambda r: (9, None)])
    uid = _make_user(test_client, "ada@us.es")
    rid = _running(test_client, uid, left=timedelta(hours=2))
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get(f"/bookings/{rid}/change").get_data(as_text=True)
    assert 'name="code_gb"' in html
    assert re.search(r'id="change-gb-other"[^>]*checked', html)
    assert 'name="code_gb_other" min="8" max="110"' in html and 'value="10"' in html
    assert "puede tener hasta 110 GB" in html
    assert "Puede bajar hasta 9 GB" in html


@pytest.mark.parametrize(
    "floor, gb, says, not_says",
    [
        (3, 10, "Puede bajar hasta 8 GB, lo mínimo para un cuaderno", "por lo que"),
        (0, 10, "Puede bajar hasta 8 GB, lo mínimo", "por lo que"),
        (3, 8, "en menos de un minuto.</li>", "Puede bajar"),
        (None, 8, "en menos de un minuto.</li>", "cuando veamos"),
    ],
)
def test_the_page_never_offers_less_than_a_notebook_has(
    test_client, monkeypatch, floor, gb, says, not_says
):
    from splent_io.splent_feature_reservations import registry

    monkeypatch.setattr(registry, "_floors", [lambda r: (floor, None)])
    uid = _make_user(test_client, "ada@us.es")
    rid = _running(test_client, uid, left=timedelta(hours=2))
    with test_client.application.app_context():
        db.session.get(Reservation, rid).memory_gb = gb
        db.session.commit()
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get(f"/bookings/{rid}/change").get_data(as_text=True)
    assert says in html and not_says not in html


def test_a_running_notebook_changes_its_memory_from_the_page(test_client, monkeypatch):
    from splent_io.splent_feature_reservations import registry

    monkeypatch.setattr(registry, "_floors", [lambda r: (20, None)])
    uid = _make_user(test_client, "ada@us.es")
    rid = _running(test_client, uid, left=timedelta(hours=2))
    login(test_client, "ada@us.es", "test1234")
    end = _local(test_client, _times(test_client, rid)[1])
    response = _change(test_client, rid, end=end, code_gb="32", back="/my-bookings")
    assert response.status_code == 302 and _memory_of(test_client, rid) == 32
    html = test_client.get("/my-bookings").get_data(as_text=True)
    assert "Reserva cambiada a 32 GB en Spark 1" in html
    response = _change(test_client, rid, end=end, code_gb="other", code_gb_other="12")
    assert response.status_code == 409
    html = response.get_data(as_text=True)
    assert "al menos 20 GB" in html and 'value="12"' in html
    assert _memory_of(test_client, rid) == 32


def test_a_model_has_no_memory_to_change(test_client):
    uid = _make_user(test_client, "ada@us.es")
    rid = _future(test_client, uid)
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get(f"/bookings/{rid}/change").get_data(as_text=True)
    assert 'name="code_gb"' not in html
    start, end = (_local(test_client, t) for t in _times(test_client, rid)[:2])
    assert (
        _change(test_client, rid, start=start, end=end, code_gb="64").status_code == 302
    )
    assert _memory_of(test_client, rid) == 10


def test_dragging_can_change_a_notebooks_memory(test_client):
    uid = _make_user(test_client, "ada@us.es")
    rid = _running(test_client, uid, left=timedelta(hours=2))
    login(test_client, "ada@us.es", "test1234")
    start, end = (_local(test_client, t) for t in _times(test_client, rid)[:2])
    response = test_client.post(
        f"/bookings/{rid}/reschedule",
        json={"start": start, "end": end, "memory_gb": 24},
    )
    assert response.get_json()["ok"] and _memory_of(test_client, rid) == 24
