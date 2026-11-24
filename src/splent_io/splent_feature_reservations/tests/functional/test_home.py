"""The home page's hero: each machine free or busy now, and one way in."""

from datetime import datetime, timedelta, timezone

import pytest

from splent_framework.db import db
from splent_framework.hooks.template_hooks import get_template_hooks
from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_reservations.hooks import home_hero
from splent_io.splent_feature_reservations.models import CONFIRMED, Reservation


@pytest.fixture(autouse=True)
def two_sparks(test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_NODES", "Spark 1,Spark 2")
    monkeypatch.setitem(test_app.config, "RESERVATIONS_TIMEZONE", "Europe/Madrid")


def _utc_naive(delta):
    return (datetime.now(timezone.utc) + delta).replace(tzinfo=None)


def _hero(app):
    with app.test_request_context("/"):
        return home_hero()


def test_the_hero_is_drawn_in_the_home_page_slot(test_app):
    with test_app.test_request_context("/"):
        drawn = "".join(str(cb()) for cb in get_template_hooks("home.hero"))
    assert 'id="home-nodes"' in drawn


def test_with_nothing_running_every_machine_is_free(test_app):
    html = _hero(test_app)
    assert html.count("Libre ahora") == 2
    assert "Spark 1" in html and "Spark 2" in html
    assert "/login" in html and "/book" not in html


def test_a_running_booking_marks_its_machine_busy_without_naming_its_owner(test_app):
    with test_app.app_context():
        user = User(email="ada@us.es", active=True, role="user")
        user.set_password("test1234")
        db.session.add(user)
        db.session.commit()
        db.session.add(
            Reservation(
                user_id=user.id,
                model="m",
                memory_gb=10,
                mode="model",
                nodes="2",
                status=CONFIRMED,
                start=_utc_naive(-timedelta(hours=1)),
                end=_utc_naive(timedelta(hours=3)),
            )
        )
        db.session.commit()
    html = _hero(test_app)
    assert html.count("Libre ahora") == 1
    assert html.count("En uso") == 1
    assert "100 de 110 GB libres" in html
    assert "Lleno" not in html
    assert (
        html.index("Spark 1")
        < html.index("Libre ahora")
        < html.index("Spark 2")
        < html.index("En uso")
    )
    assert "ada" not in html


def test_a_machine_with_no_memory_left_is_full_until_the_first_end(test_app):
    with test_app.app_context():
        db.session.query(Reservation).delete()
        user = User(email="bea@us.es", active=True, role="user")
        user.set_password("test1234")
        db.session.add(user)
        db.session.commit()
        for gb, hours in ((70, 3), (40, 1)):
            db.session.add(
                Reservation(
                    user_id=user.id,
                    model="m",
                    memory_gb=gb,
                    mode="model",
                    nodes="1",
                    status=CONFIRMED,
                    start=_utc_naive(-timedelta(hours=1)),
                    end=_utc_naive(timedelta(hours=hours)),
                )
            )
        db.session.commit()
    html = _hero(test_app)
    assert html.count("Lleno") == 1 and html.count("Libre ahora") == 1
    assert "hasta" in html and "En uso" not in html
    assert html.index("Spark 1") < html.index("Lleno") < html.index("Spark 2")


def test_someone_outside_can_also_ask_for_an_account(test_app):
    """Where the product has signup the hero offers it; where it has not
    (the neutral app a release gates on), nothing leads to a missing page."""
    html = _hero(test_app)
    assert "Reserva por horas" in html
    if "signup.show_signup_form" in test_app.view_functions:
        assert "/signup/" in html
    else:
        assert "/signup/" not in html


def test_the_login_and_signup_column_says_what_the_site_is(test_app):
    with test_app.test_request_context("/login"):
        drawn = "".join(str(cb()) for cb in get_template_hooks("outside.aside"))
    assert "Dos NVIDIA DGX Spark" in drawn
    assert "Spark 1" in drawn and "Spark 2" in drawn
    assert 'id="home-nodes"' not in drawn
