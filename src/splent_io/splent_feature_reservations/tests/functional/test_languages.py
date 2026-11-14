"""The same pages in English and in Spanish (the product's default)."""

from datetime import timedelta

from splent_framework.helpers.test_helpers_auth import login
from splent_io.splent_feature_reservations import services, timeutil
from splent_io.splent_feature_reservations.tests.functional.test_routes import (  # noqa: F401
    _book,
    _future,
    _make_user,
    _running,
    _slot,
    two_sparks,
)


def _signed_in(client, email="ada@us.es"):
    _make_user(client, email)
    login(client, email, "test1234")


def test_the_calendar_in_english(in_english):
    _signed_in(in_english)
    html = in_english.get("/calendar").get_data(as_text=True)
    for text in (
        "Calendar",
        "Previous",
        "Next",
        "Free now",
        "110 GB free to book",
        "My bookings",
    ):
        assert text in html, text
    for text in (
        "Calendario",
        "Anterior",
        "Siguiente",
        "Libre ahora",
        "libres para reservar",
        "Mis reservas",
    ):
        assert text not in html, text


def test_the_calendar_in_spanish(test_client):
    _signed_in(test_client)
    html = test_client.get("/calendar").get_data(as_text=True)
    for text in (
        "Calendario",
        "Anterior",
        "Siguiente",
        "Libre ahora",
        "110 GB libres para reservar",
        "Mis reservas",
    ):
        assert text in html, text
    assert "Previous" not in html


def test_the_booking_form_in_english(in_english):
    _signed_in(in_english)
    html = in_english.get("/book").get_data(as_text=True)
    for text in (
        "What will you do?",
        "Use a model",
        "Code on the GPU",
        "From",
        "Until",
        "See the calendar",
    ):
        assert text in html, text
    assert "¿Qué vas a hacer?" not in html


def test_the_booking_form_in_spanish(test_client):
    _signed_in(test_client)
    html = test_client.get("/book").get_data(as_text=True)
    for text in ("¿Qué vas a hacer?", "Usar un modelo", "Programar con la GPU"):
        assert text in html, text
    for text in ("What will you do?", "Use a model", "Code on the GPU"):
        assert text not in html, text


def test_every_lazy_label_has_its_spanish(test_client):
    """Labels made with _l() at import time (modes, states, form fields)
    are only in the catalog when extracted with -k _l."""
    import ast
    import os

    from babel.messages.pofile import read_po

    package = os.path.dirname(services.__file__)
    labels = set()
    for name in os.listdir(package):
        if name.endswith(".py"):
            with open(os.path.join(package, name), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and getattr(node.func, "id", None) == "_l"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                ):
                    labels.add(node.args[0].value)
    po = os.path.join(package, "translations", "es", "LC_MESSAGES", "messages.po")
    with open(po, "rb") as fh:
        catalog = read_po(fh)
    missing = sorted(
        label
        for label in labels
        if not (catalog.get(label) and catalog.get(label).string)
    )
    assert labels and not missing, missing


def test_booking_and_its_mistakes_in_english(in_english):
    _signed_in(in_english)
    html = _book(in_english).get_data(as_text=True)
    assert "Booking confirmed: Spark 1" in html
    start, end = _slot(hours=4)
    html = in_english.post(
        "/book",
        data={
            "model": "a/b",
            "memory_gb": "40",
            "mode": "model",
            "start": end,
            "end": start,
        },
        follow_redirects=True,
    ).get_data(as_text=True)
    assert "The end has to be after the start." in html
    assert "El final" not in html


def test_the_horizon_error_is_plural_aware(in_english, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "RESERVATIONS_HORIZON_DAYS", 1)
    _signed_in(in_english)
    html = _book(in_english, days=5).get_data(as_text=True)
    assert "You can only book 1 day ahead at most." in html


def test_my_bookings_in_english(in_english):
    uid = _make_user(in_english, "ada@us.es")
    _running(in_english, uid, left=timedelta(hours=1))
    login(in_english, "ada@us.es", "test1234")
    html = in_english.get("/my-bookings").get_data(as_text=True)
    for text in (
        "Upcoming and running",
        "Running",
        "Extend",
        "End now",
        "+2 h · until",
    ):
        assert text in html, text
    assert "Alargar" not in html and "hasta" not in html


def test_my_bookings_in_spanish(test_client):
    uid = _make_user(test_client, "ada@us.es")
    _running(test_client, uid, left=timedelta(hours=1))
    login(test_client, "ada@us.es", "test1234")
    html = test_client.get("/my-bookings").get_data(as_text=True)
    for text in (
        "Próximas y en curso",
        "En curso",
        "Alargar",
        "Terminar ya",
        "+2 h · hasta las",
    ):
        assert text in html, text


def test_the_rules_in_english(in_english):
    html = in_english.get("/rules").get_data(as_text=True)
    assert "Half an hour at least, up to 30 days ahead." in html
    assert "2 bookings at a time at most." in html
    assert "Mínimo 1 h" not in html


def test_the_pop_up_speaks_english(in_english):
    uid = _make_user(in_english, "ada@us.es")
    _running(in_english, uid)
    login(in_english, "ada@us.es", "test1234")
    r = in_english.get("/bookings/ending-soon").get_json()["reservation"]
    assert (
        r["text"].startswith("You have ") and "min left on Spark 1 (until " in r["text"]
    )
    assert r["options"][0]["text"].startswith("+30 min · until ")
    html = in_english.get("/calendar").get_data(as_text=True)
    assert "Your booking is ending" in html and "No, thanks" in html


def test_the_pop_up_speaks_spanish(test_client):
    uid = _make_user(test_client, "ada@us.es")
    _running(test_client, uid)
    login(test_client, "ada@us.es", "test1234")
    r = test_client.get("/bookings/ending-soon").get_json()["reservation"]
    assert (
        r["text"].startswith("Te quedan ") and "min en Spark 1 (hasta las " in r["text"]
    )
    assert r["options"][0]["text"].startswith("+30 min · hasta las ")


def test_admin_page_and_decision_in_english(in_english):
    admin = _make_user(in_english, "boss@us.es", role="admin")
    uid = _make_user(in_english, "ada@us.es")
    rid = _future(in_english, uid, status="pending")
    login(in_english, "boss@us.es", "test1234")
    html = in_english.get("/admin/bookings").get_data(as_text=True)
    for text in ("Bookings", "Pending", "Approve", "Reject", "Decision"):
        assert text in html, text
    html = in_english.post(
        f"/admin/bookings/{rid}/approve", follow_redirects=True
    ).get_data(as_text=True)
    assert "Booking by ada@us.es" in html and "approved." in html
    assert admin


def test_names_of_machines_days_and_months(in_english, test_app):
    with test_app.test_request_context():
        from flask import session

        session["locale"] = "en"
        assert services.nodes_label([1, 2]) == "Spark 1 and Spark 2"
        assert timeutil.day_name(4) == "Friday"
        assert timeutil.month_names()[10] == "Nov"
    with test_app.test_request_context():
        assert services.nodes_label([1, 2]) == "Spark 1 y Spark 2"
        assert timeutil.day_name(4) == "Viernes"
        assert timeutil.month_names()[10] == "nov"
