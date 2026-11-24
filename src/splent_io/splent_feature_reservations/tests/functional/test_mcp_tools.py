"""The tools an assistant reaches through MCP, called as the server calls
them: the token's account first, then the arguments by name.

Now is Monday 16 November 2026, 09:05 in Madrid (08:05 UTC).
"""

from datetime import datetime

import pytest

from splent_framework.db import db
from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_reservations import mcp_tools, timeutil
from splent_io.splent_feature_reservations.services import ReservationService

NOW = datetime(2026, 11, 16, 8, 5)


@pytest.fixture
def app(test_client, test_app, monkeypatch):
    for key, value in {
        "RESERVATIONS_NODES": "Spark 1,Spark 2",
        "RESERVATIONS_NODE_MEMORY_GB": 110,
        "RESERVATIONS_APPROVAL": "never",
        "RESERVATIONS_MAX_AUTO_HOURS": 72,
        "RESERVATIONS_HORIZON_DAYS": 30,
        "RESERVATIONS_MAX_ACTIVE": 2,
        "RESERVATIONS_TIMEZONE": "Europe/Madrid",
    }.items():
        monkeypatch.setitem(test_app.config, key, value)
    monkeypatch.setattr(timeutil, "now", lambda: NOW)
    with test_client.application.test_request_context():
        yield


def person(email="ada@us.es"):
    u = User(email=email, active=True, role="user")
    u.set_password("test1234")
    db.session.add(u)
    db.session.commit()
    return u


def at(day, hour, minute=0):
    return timeutil.to_utc(datetime(2026, 11, day, hour, minute))


def book(who, start, end, gb=40, model="openai/gpt-oss-20b"):
    r, errors = ReservationService().book(who, model, gb, "model", start, end)
    assert errors == [] and r is not None
    return r


def test_every_tool_is_well_declared():
    names = [t["name"] for t in mcp_tools.MCP_TOOLS]
    assert len(names) == len(set(names)) == 5
    for tool in mcp_tools.MCP_TOOLS:
        assert tool["scope"] == "reservations:read" and tool["read_only"] is True
        assert tool["input_schema"]["type"] == "object"
        assert callable(tool["handler"]) and tool["description"]


def test_the_rules_say_the_zone_and_the_time(app):
    rules = mcp_tools.booking_rules(person())
    assert rules["now"] == "2026-11-16T09:05"
    assert rules["timezone"] == "Europe/Madrid"
    assert rules["machines"] == ["Spark 1", "Spark 2"]
    assert rules["memory_per_machine_gb"] == 110 and rules["horizon_days"] == 30


def test_availability_is_the_free_memory_never_whose(app):
    ada, bob = person(), person("bob@us.es")
    book(bob, at(16, 10), at(16, 12), gb=60)
    free = mcp_tools.availability(ada, "2026-11-16T10:00", "2026-11-16 11:00")
    assert free["start"] == "2026-11-16T10:00" and free["end"] == "2026-11-16T11:00"
    assert sorted(m["free_gb"] for m in free["machines"]) == [50, 110]
    assert "bob" not in str(free)
    assert free["problems"] == []
    past = mcp_tools.availability(ada, "2026-11-15T10:00", "2026-11-15T11:00")
    assert past["problems"]
    with pytest.raises(ValueError):
        mcp_tools.availability(ada, "tomorrow", "2026-11-16T11:00")


def test_the_next_free_slot_waits_for_room(app):
    ada, bob = person(), person("bob@us.es")
    book(bob, at(16, 10), at(16, 14), gb=100)
    book(bob, at(16, 10), at(16, 14), gb=100)
    slot = mcp_tools.next_free_slot(
        ada, memory_gb=80, minutes=60, start="2026-11-16T10:00"
    )
    assert (
        slot["found"]
        and slot["start"] == "2026-11-16T14:00"
        and slot["end"] == "2026-11-16T15:00"
    )
    assert len(slot["machines"]) == 1
    nothing = mcp_tools.next_free_slot(ada, memory_gb=500, minutes=60)
    assert nothing["found"] is False


def test_my_bookings_are_mine_alone(app):
    ada, bob = person(), person("bob@us.es")
    mine = book(ada, at(16, 10), at(16, 12), gb=20, model="Qwen/Qwen3-8B")
    book(bob, at(16, 10), at(16, 12))
    listed = mcp_tools.my_bookings(ada)
    assert [b["id"] for b in listed["upcoming"]] == [mine.id]
    assert listed["upcoming"][0]["model"] == "Qwen/Qwen3-8B"
    assert listed["upcoming"][0]["start"] == "2026-11-16T10:00"
    assert "past" not in listed and "past" in mcp_tools.my_bookings(
        ada, include_past=True
    )


def test_the_machines_now_show_how_busy_they_are(app, monkeypatch):
    ada = person()
    book(ada, at(16, 10), at(16, 12), gb=30)
    monkeypatch.setattr(timeutil, "now", lambda: at(16, 11))
    now = mcp_tools.machines_now(ada)
    running = [r for m in now["machines"] for r in m["running"]]
    assert running == [{"gb": 30, "until": "2026-11-16T12:00", "yours": True}]
    assert sum(m["used_gb"] for m in now["machines"]) == 30


def test_the_machines_now_never_say_who_or_which_model(app, monkeypatch):
    """What an assistant reads goes to whoever runs it: someone else's
    booking is memory and an end, nothing about the person or the model."""
    ada, eve = person(), person("eve@us.es")
    book(eve, at(16, 10), at(16, 12), gb=30, model="secret-lab/unreleased-7b")
    monkeypatch.setattr(timeutil, "now", lambda: at(16, 11))
    now = mcp_tools.machines_now(ada)
    running = [r for m in now["machines"] for r in m["running"]]
    assert running == [{"gb": 30, "until": "2026-11-16T12:00", "yours": False}]
    text = repr(now)
    assert "eve" not in text and "unreleased" not in text and "secret-lab" not in text
