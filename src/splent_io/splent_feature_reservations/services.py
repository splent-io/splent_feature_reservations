"""The booking rules, the week calendar and the administrators' decisions."""

import math
from datetime import date, datetime, timedelta

from flask import current_app
from flask_babel import gettext as _
from flask_babel import ngettext
from splent_framework.db import db
from splent_framework.locks import lock
from splent_framework.roles import ADMIN_ROLES
from splent_framework.services.BaseService import BaseService

from splent_io.splent_feature_reservations import timeutil
from splent_io.splent_feature_reservations.models import (
    CANCELLED,
    CONFIRMED,
    LIVE,
    MODE_CODE,
    MODE_MODEL,
    MODES,
    PENDING,
    REJECTED,
    Reservation,
)
from splent_io.splent_feature_reservations.registry import (
    memory_floor,
    normalize_model,
    resolve_model,
    resolves_models,
    model_nodes,
    preferred_nodes,
)
from splent_io.splent_feature_reservations.repositories import ReservationRepository

#: Whoever looks for room and then takes it holds this meanwhile, so that two
#: people who ask at once are not both given the last of the memory.
SLOTS = "reservations"
#: People get one of these colours in the calendar, by account number.
COLOURS = 8
#: Half an hour, so that trying a model out does not take a whole hour.
MIN_LENGTH = timedelta(minutes=30)
#: The half hour under way still counts as "now": a booking can start at its
#: beginning, as the calendar offers (the «starting now» buttons start at the
#: minute the button was pressed).
GRACE = timedelta(minutes=30)
#: What «Alargar» offers, in minutes, like a padel court: more of the same
#: slot if nobody has the next one.
EXTEND_STEPS = (30, 60, 120)
#: The form's «starting now» buttons, in minutes: for those who only want to
#: try it a while.
QUICK_STEPS = (30, 60, 120)


def approval_mode() -> str:
    """``never``, ``long`` or ``always``; anything else counts as ``never``."""
    from splent_io.splent_feature_reservations.config import APPROVAL_MODES

    mode = str(current_app.config.get("RESERVATIONS_APPROVAL", "never")).strip().lower()
    return mode if mode in APPROVAL_MODES else "never"


def approval_modes() -> set[str]:
    """The booking modes that always wait (RESERVATIONS_APPROVAL_MODES)."""
    raw = str(current_app.config.get("RESERVATIONS_APPROVAL_MODES", "") or "")
    return {m.strip().lower() for m in raw.split(",") if m.strip()}


def needs_approval(r, node_count) -> bool:
    """Whether a booking by someone who is not an administrator waits."""
    if getattr(r, "mode", None) and r.mode in approval_modes():
        return True
    mode = approval_mode()
    if mode == "always":
        return True
    if mode == "long":
        everything = len(r.node_list) == node_count and node_count > 1
        return everything or r.hours > _cfg("RESERVATIONS_MAX_AUTO_HOURS", 72)
    return False


def node_names(app=None) -> list[str]:
    raw = (app or current_app).config.get("RESERVATIONS_NODES", "Spark 1,Spark 2")
    return [n.strip() for n in str(raw).split(",") if n.strip()] or ["Spark 1"]


def node_memory_gb(app=None) -> int:
    return int((app or current_app).config.get("RESERVATIONS_NODE_MEMORY_GB", 110))


def nodes_needed(memory_gb: int) -> int | None:
    """Machines a model of that size needs, or None if not even all fit it."""
    if memory_gb < 1:
        return None
    n = math.ceil(memory_gb / node_memory_gb())
    return n if n <= len(node_names()) else None


def code_min_gb(app=None) -> int:
    """The least a notebook can ask for, never more than the whole machine."""
    least = int((app or current_app).config.get("RESERVATIONS_CODE_MIN_GB", 8))
    return max(1, min(least, node_memory_gb(app)))


def code_sizes(app=None) -> list[int]:
    """The memory a notebook can ask for, smallest first; the last one is the
    whole machine, and with it the GPU to oneself."""
    whole = node_memory_gb(app)
    raw = str((app or current_app).config.get("RESERVATIONS_CODE_SIZES", "16,32,64"))
    sizes = set()
    for part in raw.split(","):
        try:
            gb = int(part.strip())
        except ValueError:
            continue
        if 0 < gb < whole:
            sizes.add(gb)
    return sorted(sizes) + [whole]


def peak_gb(bookings, node: int, start, end) -> int:
    """The most memory ``bookings`` hold on ``node`` at once within
    [start, end). Bookings that only touch the edges hold none of it."""
    events = []
    for r in bookings:
        if node not in r.node_list:
            continue
        a, b = max(r.start, start), min(r.end, end)
        if a < b:
            events.append((a, r.gb_per_node))
            events.append((b, -r.gb_per_node))
    # At the same instant one ends before the next begins.
    events.sort(key=lambda e: (e[0], e[1]))
    load = peak = 0
    for _at, gb in events:
        load += gb
        peak = max(peak, load)
    return peak


def place(bookings, node: int, capacity: int) -> dict[int, tuple[int, bool]]:
    """Where each booking on ``node`` sits across the machine's memory, for
    the calendar: {id: (first GB, fits)}. The rules never let the memory
    held at once pass the capacity, but a booking can still find no single
    gap of its size (they come and go); then it is drawn from 0, on top."""
    placed = []
    spots = {}
    mine = sorted(
        (r for r in bookings if node in r.node_list),
        key=lambda r: (r.start, -r.gb_per_node, r.id or 0),
    )
    for r in mine:
        size = r.gb_per_node
        taken = [
            (lo, lo + other.gb_per_node)
            for other, lo in placed
            if other.start < r.end and other.end > r.start
        ]
        offset, fits = 0, False
        for candidate in sorted({0} | {hi for _lo, hi in taken}):
            if candidate + size > capacity:
                break
            if all(candidate + size <= lo or candidate >= hi for lo, hi in taken):
                offset, fits = candidate, True
                break
        placed.append((r, offset))
        spots[r.id] = (offset, fits)
    return spots


def nodes_label(numbers) -> str:
    names = node_names()
    picked = [names[n - 1] for n in numbers if 0 < n <= len(names)]
    if len(picked) < 2:
        return "".join(picked)
    return _("%(first)s and %(last)s", first=", ".join(picked[:-1]), last=picked[-1])


def is_admin(user) -> bool:
    return bool(user and user.is_authenticated and user.has_role(*ADMIN_ROLES))


def may_change(r, user) -> bool:
    """Whether booking ``r`` is ``user``'s to change: theirs, or anybody's
    for an administrator."""
    return r.user_id == user.id or is_admin(user)


def _cfg(name, default):
    return int(current_app.config.get(name, default))


def _time_errors(start, end, admin, t) -> list[str]:
    """What is wrong with [start, end) as the time of a booking that has not
    started yet."""
    errors = []
    horizon = _cfg("RESERVATIONS_HORIZON_DAYS", 30)
    if end <= start:
        errors.append(_("The end has to be after the start."))
    elif end - start < MIN_LENGTH:
        errors.append(_("A booking is half an hour at least."))
    if start <= t - GRACE:
        errors.append(_("The start has already passed."))
    if not admin and start > t + timedelta(days=horizon):
        errors.append(
            ngettext(
                "You can only book %(num)d day ahead at most.",
                "You can only book %(num)d days ahead at most.",
                horizon,
            )
        )
    return errors


def _memory_errors(r, gb, started) -> list[str]:
    """What is wrong with giving booking ``r`` ``gb`` of memory."""
    if r.mode != MODE_CODE:
        return [_("A model's memory comes from the model, so it cannot change.")]
    if not gb or gb < code_min_gb():
        return [_("A notebook needs at least %(gb)s GB.", gb=code_min_gb())]
    if gb > node_memory_gb():
        return [
            _("A notebook runs on one machine: %(gb)s GB at most.", gb=node_memory_gb())
        ]
    if started and gb < r.memory_gb:
        least, why_not = memory_floor(r)
        if least is None:
            return [
                why_not
                or _(
                    "We cannot see what it is using right now, so it cannot have "
                    "less memory yet. Try again in a minute."
                )
            ]
        if gb < least:
            return [
                _(
                    "Right now it needs at least %(gb)s GB for what it is using.",
                    gb=least,
                )
            ]
    return []


def _only(free, allowed):
    """The free memory of the machines ``allowed`` (all, when None)."""
    if allowed is None:
        return free
    return {n: gb for n, gb in free.items() if n in allowed}


def _fit(share, needed, free, prefer=()) -> tuple[list[int], list[str]]:
    """The machines for something that holds ``share`` GB on each of
    ``needed`` of them, given the memory ``free`` on each.

    The load is spread: the machine with most room first, so two bookings
    at the same time land on different machines and do not share one GPU
    while the other sits idle. Between equals the first machine (the last
    serves the shared model). The price is that a whole machine is free
    less often; whoever needs one sees it in the calendar and on the form
    before booking."""
    fitting = [n for n in sorted(free) if free[n] >= share]
    if len(fitting) >= needed:
        # The machines the person had better use (``prefer``: where their
        # group's data is) first, when they fit.
        order = sorted(fitting, key=lambda n: (n not in prefer, -free[n], n))
        return sorted(order[:needed]), []
    if needed == 1:
        return [], [
            _(
                "No machine has %(gb)s GB free for all that time: the one with "
                "most room has %(free)s GB. Look at the calendar and pick another "
                "time, or something smaller.",
                gb=share,
                free=max(max(free.values(), default=0), 0),
            )
        ]
    return [], [
        _(
            "This model needs %(gb)s GB on each of %(num)s machines and not that "
            "many have it free at that time. Look at the calendar and pick another.",
            gb=share,
            num=needed,
        )
    ]


class ReservationService(BaseService):
    def __init__(self):
        super().__init__(ReservationRepository())

    # -- reading ---------------------------------------------------------

    def upcoming_of(self, user):
        return self.repository.upcoming_of(user.id, timeutil.now())

    def past_of(self, user):
        return self.repository.past_of(user.id, timeutil.now())

    def pending(self):
        return self.repository.pending(timeutil.now())

    def count_pending(self):
        return self.repository.count_pending(timeutil.now())

    def upcoming(self):
        return self.repository.upcoming(timeutil.now())

    def free_gb(self, start, end, exclude_id=None) -> dict[int, int]:
        """Memory each machine has free during all of [start, end)."""
        bookings = self.repository.live_between(start, end, exclude_id)
        whole = node_memory_gb()
        return {
            n: whole - peak_gb(bookings, n, start, end)
            for n in range(1, len(node_names()) + 1)
        }

    def room(self, user, start, end) -> dict:
        """What the booking form shows while the times are chosen: the
        memory each machine has free for all of [start, end), and what is
        wrong with the times themselves. Free memory only, never whose."""
        names = node_names()
        if start is None or end is None:
            return {
                "names": names,
                "whole": node_memory_gb(),
                "free": [],
                "errors": [_("Say when it starts and when it ends.")],
            }
        errors = _time_errors(start, end, is_admin(user), timeutil.now())
        free = self.free_gb(start, end) if end > start else {}
        return {
            "names": names,
            "whole": node_memory_gb(),
            "free": [max(free.get(n, 0), 0) for n in range(1, len(names) + 1)]
            if free
            else [],
            "errors": errors,
        }

    def now_by_node(self) -> dict[int, dict]:
        """What each machine is running now: its bookings and the memory
        they hold and leave."""
        whole = node_memory_gb()
        state = {
            i: {"bookings": [], "used": 0, "free": whole, "total": whole}
            for i in range(1, len(node_names()) + 1)
        }
        for r in sorted(
            self.repository.running_at(timeutil.now()), key=lambda r: r.end
        ):
            for n in r.node_list:
                if n in state:
                    state[n]["bookings"].append(r)
                    state[n]["used"] += r.gb_per_node
        for s in state.values():
            s["free"] = max(whole - s["used"], 0)
        return state

    def week(self, monday: date, viewer=None) -> list[dict]:
        """The calendar of the week that starts on ``monday`` (a local date):
        one column per day, one lane per machine inside it. A booking is a
        block: its height is its time (in percent of the local day, by the
        wall clock) and its width the share of the machine's memory it
        holds, so what is left blank is what is left free."""
        start, _end = timeutil.day_bounds(monday)
        _, end = timeutil.day_bounds(monday + timedelta(days=6))
        bookings = self.repository.live_between(start, end)
        whole = node_memory_gb()
        lanes = range(1, len(node_names()) + 1)
        spots = {n: place(bookings, n, whole) for n in lanes}
        t = timeutil.now()
        viewer_id = (
            viewer.id if viewer is not None and viewer.is_authenticated else None
        )
        boss = is_admin(viewer)

        def clock(moment, day):
            """Percent of ``day`` by the wall clock; 100 past its end."""
            local = timeutil.to_local(moment)
            if local.date() > day:
                return 100.0
            return (local.hour * 60 + local.minute) / 1440 * 100

        days = []
        for i in range(7):
            d = monday + timedelta(days=i)
            d0, d1 = timeutil.day_bounds(d)
            row = {n: [] for n in lanes}
            for r in bookings:
                if r.start >= d1 or r.end <= d0:
                    continue
                top = clock(max(r.start, d0), d)
                bottom = clock(min(r.end, d1), d) if r.end < d1 else 100.0
                for n in r.node_list:
                    if n not in row:
                        continue
                    offset, fits = spots[n].get(r.id, (0, False))
                    row[n].append(
                        {
                            "r": r,
                            "top": top,
                            "height": max(bottom - top, 1.0),
                            "left": offset / whole * 100,
                            "width": r.gb_per_node / whole * 100,
                            "gb": r.gb_per_node,
                            "fits": fits,
                            "mine": r.user_id == viewer_id,
                            "colour": r.user_id % COLOURS,
                            "cut_start": r.start < d0,
                            "cut_end": r.end > d1,
                            # What the calendar's script needs to drag it.
                            "edit": (r.user_id == viewer_id or boss) and r.end > t,
                            "started": r.start <= t,
                            "start_field": timeutil.field_value(r.start),
                            "end_field": timeutil.field_value(r.end),
                        }
                    )
            days.append(
                {
                    "date": d,
                    "name": timeutil.day_name(i),
                    "lanes": row,
                    "now": clock(t, d) if d0 <= t < d1 else None,
                    "past": d1 <= t,
                    "today": d0 <= t < d1,
                }
            )
        return days

    def week_load(self, monday: date) -> dict:
        """For the calendar's script: every half hour of the week, the
        memory each machine has free then, so choosing a slot can say
        whether it fits before the form is opened."""
        start, _end = timeutil.day_bounds(monday)
        _, end = timeutil.day_bounds(monday + timedelta(days=6))
        bookings = self.repository.live_between(start, end)
        whole = node_memory_gb()
        out = {}
        for i in range(7):
            d = monday + timedelta(days=i)
            free = {}
            for n in range(1, len(node_names()) + 1):
                slots = []
                for half in range(48):
                    a = timeutil.to_utc(
                        datetime(d.year, d.month, d.day) + timedelta(minutes=30 * half)
                    )
                    slots.append(
                        whole - peak_gb(bookings, n, a, a + timedelta(minutes=30))
                    )
                free[n] = slots
            out[d.isoformat()] = free
        return out

    # -- booking ---------------------------------------------------------

    def propose(self, user, model, memory_gb, mode, start, end):
        """Check a booking. Returns (an unsaved Reservation, []) or (None,
        [the reasons, in the reader's language, to show as they are])."""
        errors = []
        model = (model or "").strip()
        if not model:
            errors.append(_("Choose a model."))
        if mode not in MODES:
            errors.append(_("Choose whether you will use a model or code on the GPU."))
        if mode == MODE_MODEL and model:
            # A pasted link becomes the name the machines understand.
            name, why_not = normalize_model(model)
            if name is None:
                errors.append(why_not)
            else:
                model = name
        unnamed = bool(errors) and mode == MODE_MODEL and bool(model)
        if mode == MODE_MODEL and model and resolves_models():
            # The RAM comes from the model, never from the form.
            if not unnamed:
                memory_gb, why_not = resolve_model(model)
                if memory_gb is None:
                    errors.append(
                        why_not or _("We do not know how much RAM that model needs.")
                    )
        elif not unnamed and (not memory_gb or memory_gb < 1):
            errors.append(_("Say how much RAM it needs."))
        if start is None or end is None:
            errors.append(_("Say when it starts and when it ends."))
        if errors:
            return None, errors

        t = timeutil.now()
        admin = is_admin(user)
        errors = _time_errors(start, end, admin, t)

        names = node_names()
        whole = node_memory_gb()
        if mode == MODE_CODE:
            # A notebook runs on one machine.
            needed = 1 if memory_gb <= whole else None
            if needed is None:
                errors.append(
                    _("A notebook runs on one machine: %(gb)s GB at most.", gb=whole)
                )
            elif memory_gb < code_min_gb():
                errors.append(
                    _("A notebook needs at least %(gb)s GB.", gb=code_min_gb())
                )
        else:
            needed = nodes_needed(memory_gb)
            if needed is None:
                total = whole * len(names)
                errors.append(
                    _(
                        "%(gb)s GB do not fit even with every machine together (about %(total)s GB). "
                        "Try a quantized version (FP8, AWQ) or a smaller model.",
                        gb=memory_gb,
                        total=total,
                    )
                )
        if not admin:
            limit = _cfg("RESERVATIONS_MAX_ACTIVE", 2)
            active = self.repository.count_active_of(user.id, t)
            if active >= limit:
                errors.append(
                    _(
                        "You already have %(num)s bookings pending or running; "
                        "cancel one or wait for one to end.",
                        num=active,
                    )
                )
        if errors:
            return None, errors

        # Only where the model can be served (a runtime there knows it).
        allowed = None
        if mode == MODE_MODEL:
            allowed, why = model_nodes(model)
            if allowed is not None and len(allowed) < needed:
                return None, [
                    _("No machine can serve this model now: %(why)s", why=why)
                    if why
                    else _("Not enough machines can serve this model now.")
                ]
        # What it holds on each machine: a model split over two holds half
        # on each.
        share = math.ceil(memory_gb / needed)
        nodes, errors = _fit(
            share,
            needed,
            _only(self.free_gb(start, end), allowed),
            preferred_nodes(user),
        )
        if errors:
            slot = self.next_free(memory_gb, mode, start, end, nodes=allowed)
            if slot is not None:
                errors.append(
                    _(
                        "Next free slot: %(when)s (%(where)s).",
                        when=timeutil.pretty_range(slot[0], slot[1]),
                        where=nodes_label(slot[2]),
                    )
                )
            return None, errors
        r = Reservation(
            user_id=user.id,
            model=model[:200],
            memory_gb=memory_gb,
            mode=mode,
            nodes=",".join(str(n) for n in nodes),
            start=start,
            end=end,
        )
        r.status = PENDING if needs_approval(r, len(names)) and not admin else CONFIRMED
        return r, []

    def book(self, user, model, memory_gb, mode, start, end, note=""):
        """Take a slot. Returns (the Reservation, []) or (None, [reasons])."""
        asked = (user, model, memory_gb, mode, start, end)
        # Once before the lock: asking about a model can take seconds, and
        # nobody else has to wait for that. What it answers is remembered.
        errors = self.propose(*asked)[1]
        if errors:
            return None, errors
        with lock(SLOTS):
            r, errors = self.propose(*asked)
            if errors:
                return None, errors
            r.note = (note or "").strip()[:500]
            db.session.add(r)
            db.session.commit()
        if r.status == PENDING:
            _announce_pending(r)
        return r, []

    def cancel(self, reservation_id, user):
        """Cancel a booking, or end it now if it has started. Returns
        ("cancelled" | "ended" | "gone", reservation) or raises
        PermissionError for someone else's booking."""
        r = self.get(reservation_id)
        if r is None:
            return "missing", None
        if not may_change(r, user):
            raise PermissionError
        t = timeutil.now()
        if r.status not in LIVE or r.end <= t:
            return "gone", r
        if r.start <= t:
            r.end = t
            outcome = "ended"
        else:
            r.status = CANCELLED
            outcome = "cancelled"
        db.session.commit()
        return outcome, r

    # -- moving ----------------------------------------------------------

    def reschedule(self, reservation_id, user, start, end, memory_gb=None):
        """Move a booking or change how long it is, as the calendar does by
        dragging it, and, for a notebook, how much memory it holds. One that
        has started keeps its start and can only end sooner or later; it
        gets more memory only if its machine has it free until it ends, and
        less only down to what it is using (``memory_floor``). It stays on
        its machines while they have room; one that has not started goes
        where it fits when they do not. Returns ("moved" | "missing" |
        "gone" | "refused", reservation, [reasons]) or raises
        PermissionError for someone else's booking."""
        r = self.get(reservation_id)
        waited = r is not None and r.status == PENDING
        outcome, r, errors = self._move(reservation_id, user, start, end, memory_gb)
        if outcome == "moved" and r.status == PENDING and not waited:
            _announce_pending(r)
        return outcome, r, errors

    @lock(SLOTS)
    def _move(self, reservation_id, user, start, end, memory_gb):
        """``reschedule``, without telling anybody."""
        r = self.get(reservation_id)
        if r is None:
            return "missing", None, []
        if not may_change(r, user):
            raise PermissionError
        t = timeutil.now()
        if r.status not in LIVE or r.end <= t:
            return "gone", r, [_("That booking is no longer active.")]
        if start is None or end is None:
            return "refused", r, [_("Say when it starts and when it ends.")]
        admin = is_admin(user)
        started = r.start <= t
        if started:
            start = r.start
            errors = []
            if end <= t:
                errors.append(
                    _("The end has to be later than now; to stop it now, end it.")
                )
        else:
            errors = _time_errors(start, end, admin, t)
        gb = r.memory_gb if memory_gb is None else memory_gb
        if gb != r.memory_gb:
            errors += _memory_errors(r, gb, started)
        if errors:
            return "refused", r, errors
        if start == r.start and end == r.end and gb == r.memory_gb:
            return "moved", r, []

        names = node_names()
        share = math.ceil(gb / len(r.node_list))
        # What has passed is done: a running booking only needs room from
        # now on, with the memory it will have.
        free = self.free_gb(t if started else start, end, exclude_id=r.id)
        nodes = r.node_list
        if any(free.get(n, 0) < share for n in nodes):
            if started:
                if gb > r.memory_gb:
                    why = _(
                        "%(where)s has only %(free)s GB free for it until then, "
                        "not %(gb)s.",
                        where=nodes_label(nodes),
                        free=max(min(free.get(n, 0) for n in nodes), 0),
                        gb=share,
                    )
                else:
                    why = _(
                        "Someone has booked that memory after it: it cannot "
                        "last that long."
                    )
                return "refused", r, [why]
            allowed = model_nodes(r.model)[0] if r.mode == MODE_MODEL else None
            nodes, errors = _fit(
                share, len(r.node_list), _only(free, allowed), preferred_nodes(r.user)
            )
            if errors:
                return "refused", r, errors
        status = r.status
        if not admin:
            shape = Reservation(
                nodes=",".join(str(n) for n in nodes),
                memory_gb=gb,
                start=start,
                end=end,
                # An approved booking keeps its approval for its mode; one
                # still waiting goes on waiting wherever it moves.
                mode=None if started or r.decided_by_id else r.mode,
            )
            waits = needs_approval(shape, len(names))
            if waits and started:
                return (
                    "refused",
                    r,
                    [_("That long it needs an administrator's approval.")],
                )
            status = PENDING if waits else CONFIRMED
        r.start, r.end = start, end
        r.memory_gb = gb
        r.nodes = ",".join(str(n) for n in nodes)
        if status != r.status:
            r.status = status
            r.decided_at = None
            r.decided_by_id = None
        db.session.commit()
        return "moved", r, []

    def get(self, reservation_id):
        return self.repository.get_by_id(reservation_id)

    def room_for(self, r) -> int:
        """The most memory ``r`` can hold on each of its machines until it
        ends, from now if it has started: what they leave free besides it."""
        start = max(r.start, timeutil.now())
        if r.end <= start:
            return r.gb_per_node
        free = self.free_gb(start, r.end, exclude_id=r.id)
        return max(min(free.get(n, 0) for n in r.node_list), 0)

    def free_until(self, r):
        """How late ``r`` can end where it is: the start of the first
        booking after it that leaves no room for it on its machines, or
        None when nothing booked within the horizon gets in the way."""
        limit = max(r.end, timeutil.now()) + timedelta(
            days=_cfg("RESERVATIONS_HORIZON_DAYS", 30)
        )
        after = self.repository.live_between(r.end, limit, exclude_id=r.id)
        whole = node_memory_gb()
        share = r.gb_per_node
        moment = timedelta(seconds=1)
        for s in sorted({b.start for b in after if b.start >= r.end}):
            if any(
                peak_gb(after, n, r.end, s + moment) + share > whole
                for n in r.node_list
            ):
                return s
        return None

    def next_free(self, memory_gb, mode, start, end, exclude_id=None, nodes=None):
        """The first time from ``start`` on when something as long as
        [start, end) and holding ``memory_gb`` fits, within the horizon:
        (start, end, machines) or None; on the machines ``nodes`` only, when
        given. Room only grows when a booking ends, so those ends are the
        only starts worth trying."""
        whole = node_memory_gb()
        if not memory_gb or memory_gb < 1 or end <= start:
            return None
        if mode == MODE_CODE:
            needed = 1 if memory_gb <= whole else None
        else:
            needed = nodes_needed(memory_gb)
        if needed is None:
            return None
        share = math.ceil(memory_gb / needed)
        length = end - start
        limit = max(start, timeutil.now()) + timedelta(
            days=_cfg("RESERVATIONS_HORIZON_DAYS", 30)
        )
        bookings = self.repository.live_between(start, limit + length, exclude_id)
        count = len(node_names())
        for s in sorted({start} | {r.end for r in bookings if r.end > start}):
            if s > limit:
                break
            e = s + length
            free = {n: whole - peak_gb(bookings, n, s, e) for n in range(1, count + 1)}
            found, errors = _fit(share, needed, _only(free, nodes))
            if not errors:
                return s, e, found
        return None

    # -- extending -------------------------------------------------------

    def extension_options(self, r, user) -> list[int]:
        """The steps of EXTEND_STEPS that ``user`` can add to the end of
        ``r`` right now: it has to be theirs (or they an administrator),
        still holding its slot and not over, room for its memory on the
        same machines after it, and the longer booking must not be one that waits for an
        administrator when this one did not."""
        if (
            r is None
            or r.status not in LIVE
            or user is None
            or not user.is_authenticated
        ):
            return []
        admin = is_admin(user)
        if r.user_id != user.id and not admin:
            return []
        if r.end <= timeutil.now():
            return []
        horizon_end = r.end + timedelta(minutes=max(EXTEND_STEPS))
        after = self.repository.live_between(r.end, horizon_end, exclude_id=r.id)
        whole = node_memory_gb()
        share = r.gb_per_node
        options = []
        for step in EXTEND_STEPS:
            end = r.end + timedelta(minutes=step)
            if any(peak_gb(after, n, r.end, end) + share > whole for n in r.node_list):
                break
            if not admin and r.status == CONFIRMED:
                longer = Reservation(
                    nodes=r.nodes, memory_gb=r.memory_gb, start=r.start, end=end
                )
                if needs_approval(longer, len(node_names())):
                    break
            options.append(step)
        return options

    @lock(SLOTS)
    def extend(self, reservation_id, user, minutes):
        """Push the end of a booking ``minutes`` later. Returns ("extended" |
        "missing" | "gone" | "taken", reservation) or raises PermissionError
        for someone else's booking."""
        r = self.get(reservation_id)
        if r is None:
            return "missing", None
        if not may_change(r, user):
            raise PermissionError
        if r.status not in LIVE or r.end <= timeutil.now():
            return "gone", r
        if minutes not in self.extension_options(r, user):
            return "taken", r
        r.end = r.end + timedelta(minutes=minutes)
        db.session.commit()
        return "extended", r

    def ending_soon(self, user):
        """The booking of ``user`` that is running, ends within
        RESERVATIONS_EXTEND_WARN_MINUTES and can be extended, with its
        options; or (None, [])."""
        if user is None or not user.is_authenticated:
            return None, []
        t = timeutil.now()
        warn = timedelta(minutes=_cfg("RESERVATIONS_EXTEND_WARN_MINUTES", 15))
        running = sorted(
            (
                r
                for r in self.repository.running_at(t)
                if r.user_id == user.id and r.end - t <= warn
            ),
            key=lambda r: r.end,
        )
        for r in running:
            options = self.extension_options(r, user)
            if options:
                return r, options
        return None, []

    def approve(self, reservation_id, admin):
        r = self.get(reservation_id)
        if r is None or r.status != PENDING:
            return None
        r.status = CONFIRMED
        r.decided_at = timeutil.now()
        r.decided_by_id = admin.id
        db.session.commit()
        _announce_decided(r, True)
        return r

    def reject(self, reservation_id, admin):
        r = self.get(reservation_id)
        if r is None or r.status != PENDING:
            return None
        r.status = REJECTED
        r.decided_at = timeutil.now()
        r.decided_by_id = admin.id
        db.session.commit()
        _announce_decided(r, False)
        return r


def _announce_pending(r):
    """Tell whoever listens (a mail to the administrators) that ``r`` waits.
    A receiver that fails never undoes the booking."""
    from splent_io.splent_feature_reservations.signals import reservation_pending

    try:
        reservation_pending.send(
            current_app._get_current_object(),
            reservation=r,
            when=timeutil.pretty_range(r.start, r.end),
            where=nodes_label(r.node_list),
        )
    except Exception:
        current_app.logger.exception("reservation-pending receiver failed")


def _announce_decided(r, approved):
    """Tell whoever listens (a mail to its owner) how ``r`` was decided."""
    from splent_io.splent_feature_reservations.signals import reservation_decided

    try:
        reservation_decided.send(
            current_app._get_current_object(),
            reservation=r,
            approved=approved,
            when=timeutil.pretty_range(r.start, r.end),
            where=nodes_label(r.node_list),
        )
    except Exception:
        current_app.logger.exception("reservation-decided receiver failed")


def suggested_start() -> datetime:
    """The next half hour, local and naive, for the empty form."""
    return timeutil.next_half_hour()
