"""What an assistant can ask about the bookings, through MCP.

A product with an MCP server (a feature that reads ``MCP_TOOLS`` from a
feature's ``mcp_tools`` module) offers these tools; one without it never
imports this module. Nothing here imports that feature, so reservations
does not depend on it.

Every tool only reads, under the scope ``reservations:read``, and sees what
the account the token belongs to sees on the site: the free memory of each
machine, never whose it is, its own bookings, and what the calendar shows
anyone signed in. Times come and go as the booking form takes them, local
to RESERVATIONS_TIMEZONE, ``YYYY-MM-DDTHH:MM``. A request the rules refuse
raises ValueError, which the server gives the assistant as a tool error.
"""

from __future__ import annotations

from datetime import timedelta

from flask import current_app
from flask_babel import lazy_gettext as _l
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_reservations import timeutil
from splent_io.splent_feature_reservations.models import MODE_CODE, MODE_MODEL, MODES
from splent_io.splent_feature_reservations.services import (
    approval_mode,
    approval_modes,
    code_min_gb,
    code_sizes,
    node_memory_gb,
    node_names,
    suggested_start,
)

reservations = service_proxy("ReservationService")

SCOPE = "reservations:read"
SCOPE_LABEL = _l("See the calendar, the free memory and your bookings")

TIME = {
    "type": "string",
    "description": "Local time, YYYY-MM-DDTHH:MM (see booking_rules for the zone).",
}


def _zone() -> str:
    return str(current_app.config.get("RESERVATIONS_TIMEZONE", "Europe/Madrid"))


def _parse(value: str, what: str):
    """A time the assistant wrote, as the form would take it, to naive UTC."""
    text = (value or "").strip().replace(" ", "T")[:16]
    parsed = timeutil.parse_field(text)
    if parsed is None:
        raise ValueError(
            f"{what} has to be a local time like 2026-12-01T10:00 ({_zone()})."
        )
    return parsed


def _when(utc) -> str:
    return timeutil.field_value(utc)


def _machines(numbers) -> list[str]:
    names = node_names()
    return [names[n - 1] for n in numbers if 1 <= n <= len(names)]


def booking_rules(user) -> dict:
    """The rules a booking follows on this site, and the time it is now."""
    return {
        "now": _when(timeutil.now()),
        "timezone": _zone(),
        "machines": node_names(),
        "memory_per_machine_gb": node_memory_gb(),
        "modes": {MODE_MODEL: str(MODES[MODE_MODEL]), MODE_CODE: str(MODES[MODE_CODE])},
        "notebook_sizes_gb": code_sizes(),
        "notebook_min_gb": code_min_gb(),
        "approval": approval_mode(),
        "approval_modes": sorted(approval_modes()),
        "max_hours_without_approval": current_app.config.get(
            "RESERVATIONS_MAX_AUTO_HOURS"
        ),
        "horizon_days": current_app.config.get("RESERVATIONS_HORIZON_DAYS"),
        "max_live_bookings_per_person": current_app.config.get(
            "RESERVATIONS_MAX_ACTIVE"
        ),
    }


def machines_now(user) -> dict:
    """How busy each machine is now. What an assistant reads goes to whoever
    runs it, so it gets the memory and when it frees up, never who booked it
    or which model they run: that is other people's business. The caller's
    own bookings are marked as theirs."""
    state = reservations.now_by_node()
    names = node_names()
    out = []
    for n, s in sorted(state.items()):
        out.append(
            {
                "machine": names[n - 1] if n <= len(names) else str(n),
                "total_gb": s["total"],
                "used_gb": s["used"],
                "free_gb": max(s["free"], 0),
                "running": [
                    {
                        "gb": r.gb_per_node,
                        "until": _when(r.end),
                        "yours": r.user_id == user.id,
                    }
                    for r in s["bookings"]
                ],
            }
        )
    return {"now": _when(timeutil.now()), "timezone": _zone(), "machines": out}


def availability(user, start: str, end: str) -> dict:
    """The memory each machine has free for the whole of [start, end)."""
    s, e = _parse(start, "start"), _parse(end, "end")
    room = reservations.room(user, s, e)
    names = room["names"]
    free = room["free"] or [None] * len(names)
    return {
        "start": _when(s),
        "end": _when(e),
        "timezone": _zone(),
        "machines": [
            {"machine": name, "free_gb": f, "total_gb": room["whole"]}
            for name, f in zip(names, free)
        ],
        "problems": [str(p) for p in room["errors"]],
    }


def next_free_slot(
    user, memory_gb: int, minutes: int, mode: str = MODE_MODEL, start: str | None = None
) -> dict:
    """The first slot that long, from ``start`` (the next half hour by
    default), where ``memory_gb`` fits, within the horizon."""
    begin = _parse(start, "start") if start else timeutil.parse_field(suggested_start())
    finish = begin + timedelta(minutes=minutes)
    slot = reservations.next_free(memory_gb, mode, begin, finish)
    if slot is None:
        return {
            "found": False,
            "memory_gb": memory_gb,
            "minutes": minutes,
            "mode": mode,
            "timezone": _zone(),
            "why": "Nothing that long fits that memory within the horizon, or it needs more memory than the machines have.",
        }
    s, e, nodes = slot
    return {
        "found": True,
        "start": _when(s),
        "end": _when(e),
        "machines": _machines(nodes),
        "memory_gb": memory_gb,
        "mode": mode,
        "timezone": _zone(),
    }


def _booking(r) -> dict:
    return {
        "id": r.id,
        "model": r.model,
        "mode": r.mode,
        "memory_gb": r.memory_gb,
        "machines": _machines(r.node_list),
        "start": _when(r.start),
        "end": _when(r.end),
        "status": r.status,
        "note": r.note or "",
    }


def my_bookings(user, include_past: bool = False) -> dict:
    """The bookings of the token's account: upcoming and running, and the
    last ten past ones when asked."""
    out = {
        "timezone": _zone(),
        "upcoming": [_booking(r) for r in reservations.upcoming_of(user)],
    }
    if include_past:
        out["past"] = [_booking(r) for r in reservations.past_of(user)[:10]]
    return out


MCP_TOOLS = [
    {
        "name": "reservations_booking_rules",
        "title": _l("Booking rules"),
        "description": (
            "The rules bookings follow on this site: the machines and the memory "
            "each has, the time zone and the time now, how long a booking may be "
            "without approval, how far ahead one can book, how many live bookings "
            "a person may hold, and the notebook sizes. Call it first to learn the "
            "time zone and the current time."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "handler": booking_rules,
    },
    {
        "name": "reservations_machines_now",
        "title": _l("The machines now"),
        "description": (
            "How busy each machine is right now: its memory in use and free, and "
            "for each running booking how much memory it holds, until when, and "
            "whether it is the caller's. Never who booked it or which model runs."
        ),
        "input_schema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "handler": machines_now,
    },
    {
        "name": "reservations_availability",
        "title": _l("Free memory between two times"),
        "description": (
            "The memory (GB) each machine has free for the whole of a span, the way "
            "the booking form shows it, and any problem the rules see with the times "
            "(in the past, too long, beyond the horizon)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"start": TIME, "end": TIME},
            "required": ["start", "end"],
            "additionalProperties": False,
        },
        "handler": availability,
    },
    {
        "name": "reservations_next_free_slot",
        "title": _l("Next free slot"),
        "description": (
            "The first slot, from a time on (the next half hour by default), where "
            "a booking of that many minutes holding that much memory fits, and the "
            "machines it would go to. mode is 'model' (serve a model, may span "
            "machines) or 'code' (a notebook, one machine)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "memory_gb": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Memory the booking holds, in GB.",
                },
                "minutes": {
                    "type": "integer",
                    "minimum": 30,
                    "maximum": 43200,
                    "description": "How long, in minutes.",
                },
                "mode": {"type": "string", "enum": [MODE_MODEL, MODE_CODE]},
                "start": TIME,
            },
            "required": ["memory_gb", "minutes"],
            "additionalProperties": False,
        },
        "handler": next_free_slot,
    },
    {
        "name": "reservations_my_bookings",
        "title": _l("My bookings"),
        "description": (
            "The bookings of the person the token belongs to: upcoming and running "
            "ones, with id, model, memory, machines, times and status; and the last "
            "ten past ones when include_past is true."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"include_past": {"type": "boolean"}},
            "additionalProperties": False,
        },
        "handler": my_bookings,
    },
]

for _tool in MCP_TOOLS:
    _tool.update(scope=SCOPE, scope_label=SCOPE_LABEL, read_only=True)
