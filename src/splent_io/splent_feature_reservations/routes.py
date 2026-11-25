"""Calendar, booking form, my bookings, help and the administrators' queue."""

from datetime import date, timedelta

from flask import (
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_babel import gettext as _
from flask_login import current_user, login_required
from splent_framework.decorators.decorators import role_required
from splent_framework.roles import ADMIN_ROLES
from splent_framework.services.service_locator import service_proxy

from splent_io.splent_feature_reservations import (
    cached_models,
    memory_floor,
    model_suggestions,
    reservations_bp,
    resolves_models,
    start_estimates,
    timeutil,
)
from splent_io.splent_feature_reservations.forms import (
    CODE_OTHER,
    OTHER,
    ActionForm,
    ReservationForm,
    posted_code_gb,
)
from splent_io.splent_feature_reservations.models import (
    CODE_LABEL,
    MODE_CODE,
    MODE_HINTS,
    MODES,
    PENDING,
)
from splent_io.splent_feature_reservations.services import (
    EXTEND_STEPS,
    QUICK_STEPS,
    approval_mode,
    code_min_gb,
    code_sizes,
    is_admin,
    node_memory_gb,
    node_names,
    nodes_label,
)

reservations = service_proxy("ReservationService")


def _common():
    return {
        "nodes": node_names(),
        "node_memory": node_memory_gb(),
        "pretty": timeutil.pretty,
        "pretty_range": timeutil.pretty_range,
        "field_value": timeutil.field_value,
        "nodes_label": nodes_label,
        "action_form": ActionForm(),
        "approval": approval_mode(),
        "max_auto": current_app.config["RESERVATIONS_MAX_AUTO_HOURS"],
    }


def _monday_asked() -> date:
    try:
        d = date.fromisoformat(request.args.get("week", ""))
    except ValueError:
        d = None
    if d is None or not timeutil.sane_day(d):
        d = timeutil.today_local()
    return timeutil.monday_of(d)


def _safe_path(target, default):
    """Only a path on this site, never somewhere else."""
    target = target or ""
    # Browsers read "/\\host" as "//host", and drop tabs and newlines.
    if (
        target.startswith("/")
        and not target.startswith("//")
        and "\\" not in target
        and not any(ord(c) < 32 or ord(c) == 127 for c in target)
    ):
        return target
    return default


def _safe_back(default):
    return _safe_path(request.form.get("back"), default)


def _wants_json() -> bool:
    """The calendar sends its forms with fetch and asks for JSON."""
    accept = request.accept_mimetypes
    return accept.accept_json and not accept.accept_html


def _booking_json(r) -> dict:
    return {
        "id": r.id,
        "status": r.status,
        "where": nodes_label(r.node_list),
        "nodes": r.node_list,
        "start": timeutil.field_value(r.start),
        "end": timeutil.field_value(r.end),
    }


def _confirmation(r, moved=False, hint="", memory=False) -> tuple[str, str]:
    """What to tell someone whose booking was made or moved, and its tone;
    ``hint`` says, after it, how to change it; ``memory``, that its memory
    changed too."""
    where = nodes_label(r.node_list)
    if r.status == PENDING:
        text = _("Booking on %(where)s awaiting approval.", where=where)
        return f"{text} {hint}".strip(), "warning"
    start, end = timeutil.pretty(r.start), timeutil.pretty(r.end)
    if memory:
        text = _(
            "Booking changed to %(gb)s GB on %(where)s, %(start)s → %(end)s.",
            gb=r.memory_gb,
            where=where,
            start=start,
            end=end,
        )
    elif moved:
        text = _(
            "Booking changed: %(where)s, %(start)s → %(end)s.",
            where=where,
            start=start,
            end=end,
        )
    else:
        text = _(
            "Booking confirmed: %(where)s, %(start)s → %(end)s.",
            where=where,
            start=start,
            end=end,
        )
    return f"{text} {hint}".strip(), "success"


@reservations_bp.route("/calendar", methods=["GET"])
@login_required
def calendar():
    monday = _monday_asked()
    form = ReservationForm()
    form.code_gb.data = str(code_sizes()[0])
    return render_template(
        "reservations/calendar.html",
        **_form_context(form),
        days=reservations.week(monday, current_user),
        monday=monday,
        previous=monday - timedelta(days=7),
        following=monday + timedelta(days=7),
        this_monday=timeutil.monday_of(timeutil.today_local()),
        now_by_node=reservations.now_by_node(),
        load=reservations.week_load(monday),
        now_field=timeutil.to_local(timeutil.now()).strftime(timeutil.FIELD_FORMAT),
        months=timeutil.month_names(),
        **_common(),
    )


@reservations_bp.route("/book", methods=["GET", "POST"])
@login_required
def new():
    form = ReservationForm()
    if request.method == "POST":
        if not form.validate_on_submit():
            if _wants_json():
                return jsonify(
                    ok=False, errors=[_("The form has expired: reload the page.")]
                ), 400
            abort(400)
        if form.mode.data == MODE_CODE:
            model, memory = CODE_LABEL, form.code_memory()
        else:
            model, memory = form.chosen_model(), form.memory()
        r, errors = reservations.book(
            current_user,
            model,
            memory,
            form.mode.data,
            timeutil.parse_field(form.start.data),
            timeutil.parse_field(form.end.data),
            form.note.data,
        )
        if errors:
            if _wants_json():
                return jsonify(ok=False, errors=errors), 409
            for e in errors:
                flash(e, "danger")
            return _form_page(form), 400
        if _wants_json():
            message, tone = _confirmation(r, hint=_("Click it to change it."))
            return jsonify(
                ok=True, message=message, tone=tone, booking=_booking_json(r)
            )
        message, tone = _confirmation(
            r, hint=_("Got the time wrong? «Change time» fixes it.")
        )
        flash(message, tone)
        return redirect(url_for("reservations.mine"))

    start = timeutil.next_half_hour()
    asked = timeutil.parse_field(request.args.get("start", ""))
    if asked and asked > timeutil.now():
        start = timeutil.to_local(asked)
    end = start + timedelta(hours=4)
    # «Book again» from an earlier booking: as long as that one was.
    minutes = request.args.get("minutes", type=int)
    if minutes and 30 <= minutes <= 60 * 24 * 31:
        end = start + timedelta(minutes=minutes)
    asked_end = timeutil.parse_field(request.args.get("end", ""))
    if asked_end and timeutil.to_local(asked_end) > start:
        end = timeutil.to_local(asked_end)
    form.start.data = start.strftime(timeutil.FIELD_FORMAT)
    form.end.data = end.strftime(timeutil.FIELD_FORMAT)
    if request.args.get("mode") == MODE_CODE:
        form.mode.data = MODE_CODE
    sizes = [str(gb) for gb in code_sizes()]
    asked_gb = request.args.get("code_gb", "").strip()
    if asked_gb in sizes or not asked_gb:
        form.code_gb.data = asked_gb or sizes[0]
    else:
        form.code_gb.data, form.code_gb_other.data = CODE_OTHER, asked_gb
    asked_model = request.args.get("model", "").strip()
    if asked_model:
        known = {name.lower(): name for name, _gb in model_suggestions()}
        form.model_pick.data = known.get(asked_model.lower(), OTHER)
        form.model.data = "" if asked_model.lower() in known else asked_model
    form.memory_gb.data = request.args.get("gb", "")
    form.note.data = request.args.get("note", "")[:500]
    return _form_page(form)


@reservations_bp.route("/book/room", methods=["GET"])
@login_required
def room():
    """The memory each machine has free between ``start`` and ``end``, so
    the form can say, while the times are chosen, what fits and where."""
    start = timeutil.parse_field(request.args.get("start", ""))
    end = timeutil.parse_field(request.args.get("end", ""))
    return jsonify(reservations.room(current_user, start, end))


@reservations_bp.route("/book/next-free", methods=["GET"])
@login_required
def next_free():
    """When what is chosen does not fit then: the first slot as long as
    the one asked for where it does, so the form can offer it."""
    start = timeutil.parse_field(request.args.get("start", ""))
    end = timeutil.parse_field(request.args.get("end", ""))
    gb = request.args.get("gb", type=int)
    mode = request.args.get("mode", "")
    if start is None or end is None or not gb or mode not in MODES:
        return jsonify(slot=None)
    slot = reservations.next_free(gb, mode, start, end)
    if slot is None:
        return jsonify(slot=None)
    s, e, nodes = slot
    return jsonify(
        slot={
            "start": timeutil.field_value(s),
            "end": timeutil.field_value(e),
            "text": _(
                "Free %(when)s (%(where)s).",
                when=timeutil.pretty_range(s, e),
                where=nodes_label(nodes),
            ),
        }
    )


def _form_context(form) -> dict:
    """What the booking fields need, on the form page and in the calendar."""
    suggestions = model_suggestions()
    cached = cached_models()
    return {
        "form": form,
        "suggestions": suggestions,
        "cached": cached,
        "starts": start_estimates(
            [(name, gb, name.lower() in cached) for name, gb in suggestions]
        ),
        "resolves": resolves_models(),
        "other": OTHER,
        "mode_hints": MODE_HINTS,
        "code_sizes": code_sizes(),
        "code_other": CODE_OTHER,
        "code_min": code_min_gb(),
        "code_max": node_memory_gb(),
    }


def _form_page(form):
    # The wall clock with its seconds, so the «starting now» buttons can count
    # from the server's time and not the visitor's.
    return render_template(
        "reservations/new.html",
        **_form_context(form),
        quick_steps=QUICK_STEPS,
        clock_now=timeutil.to_local(timeutil.now()).strftime("%Y-%m-%dT%H:%M:%S"),
        **_common(),
    )


@reservations_bp.route("/bookings/<int:reservation_id>/reschedule", methods=["POST"])
@login_required
def reschedule(reservation_id):
    """Move a booking or change its length, from the calendar. JSON in
    ({"start", "end"} as the form's fields, and "memory_gb" to change a
    notebook's memory) and out."""
    body = request.get_json(silent=True) or {}
    gb = body.get("memory_gb")
    try:
        outcome, r, errors = reservations.reschedule(
            reservation_id,
            current_user,
            timeutil.parse_field(str(body.get("start") or "")),
            timeutil.parse_field(str(body.get("end") or "")),
            memory_gb=None if gb is None else posted_code_gb({"code_gb": str(gb)}),
        )
    except PermissionError:
        return jsonify(ok=False, errors=[_("That booking is not yours.")]), 403
    if outcome == "missing":
        return jsonify(ok=False, errors=[_("That booking does not exist.")]), 404
    if errors:
        return jsonify(ok=False, errors=errors), 409
    message, tone = _confirmation(r, moved=True)
    return jsonify(ok=True, message=message, tone=tone, booking=_booking_json(r))


@reservations_bp.route("/bookings/<int:reservation_id>/change", methods=["GET", "POST"])
@login_required
def change(reservation_id):
    """Change when a booking starts or ends on a page of its own: what the
    calendar does by dragging, for a phone or for whoever comes from My
    bookings, a session or the pop-up. A notebook's memory changes here
    too, even while it runs."""
    r = reservations.get(reservation_id)
    if r is None:
        abort(404)
    if r.user_id != current_user.id and not is_admin(current_user):
        abort(403)
    back = _safe_path(
        request.form.get("back") or request.args.get("back"),
        url_for("reservations.mine"),
    )
    if not r.is_live or r.end <= timeutil.now():
        flash(_("That booking is no longer active."), "warning")
        return redirect(back)
    started = r.start <= timeutil.now()
    code = r.mode == MODE_CODE
    start_value = timeutil.field_value(r.start)
    end_value = timeutil.field_value(r.end)
    gb_value = r.memory_gb
    errors = []
    if request.method == "POST":
        if not ActionForm().validate_on_submit():
            abort(400)
        if not started:
            start_value = str(request.form.get("start", ""))[:20]
        end_value = str(request.form.get("end", ""))[:20]
        asked_gb = posted_code_gb(request.form) if code else None
        if asked_gb is not None:
            gb_value = asked_gb
        before = (r.start, r.end, r.memory_gb)
        outcome, r, errors = reservations.reschedule(
            reservation_id,
            current_user,
            r.start if started else timeutil.parse_field(start_value),
            timeutil.parse_field(end_value),
            memory_gb=asked_gb,
        )
        if outcome == "missing":
            abort(404)
        if outcome == "gone":
            flash(_("That booking is no longer active."), "warning")
            return redirect(back)
        if not errors:
            if (r.start, r.end, r.memory_gb) != before:
                message, tone = _confirmation(
                    r, moved=True, memory=r.memory_gb != before[2]
                )
                flash(message, tone)
            return redirect(back)
    free_until = reservations.free_until(r)
    return render_template(
        "reservations/change.html",
        r=r,
        back=back,
        started=started,
        start_value=start_value,
        end_value=end_value,
        errors=errors,
        free_until=free_until,
        code=code,
        gb_value=gb_value,
        code_sizes=code_sizes(),
        code_other=CODE_OTHER,
        code_min=code_min_gb(),
        code_max=node_memory_gb(),
        room_gb=reservations.room_for(r) if code else None,
        floor_gb=memory_floor(r)[0] if code and started else None,
        **_common(),
    ), (409 if errors else 200)


@reservations_bp.app_template_global("reservations_change_url")
def _change_url_global(r, back=None):
    """Where to change ``r``, for other features' pages (a session, its
    list): None once it is over or for someone it does not belong to."""
    if (
        r is None
        or not current_user.is_authenticated
        or (r.user_id != current_user.id and not is_admin(current_user))
        or not r.is_live
        or r.end <= timeutil.now()
    ):
        return None
    return url_for(
        "reservations.change", reservation_id=r.id, back=back or request.path
    )


@reservations_bp.route("/my-bookings", methods=["GET"])
@login_required
def mine():
    upcoming = reservations.upcoming_of(current_user)
    return render_template(
        "reservations/mine.html",
        upcoming=upcoming,
        past=reservations.past_of(current_user),
        now=timeutil.now(),
        extend_options={
            r.id: reservations.extension_options(r, current_user) for r in upcoming
        },
        # How late each can end where it is (None: nothing in the way), for
        # «Alargar»'s «all that is free».
        free_until={r.id: reservations.free_until(r) for r in upcoming},
        **_common(),
    )


def step_label(minutes) -> str:
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h"


@reservations_bp.app_template_global("reservations_step_label")
def _step_label_global(minutes):
    return step_label(minutes)


@reservations_bp.app_template_global("reservations_minutes")
def _minutes_global(minutes):
    return timedelta(minutes=minutes)


@reservations_bp.route("/bookings/ending-soon", methods=["GET"])
@login_required
def ending_soon():
    """For the pop-up: the booking of yours that is about to end and can
    be extended, or nothing."""
    r, options = reservations.ending_soon(current_user)
    if r is None:
        return jsonify(reservation=None)
    left = max(0, round((r.end - timeutil.now()).total_seconds() / 60))
    where = nodes_label(r.node_list)
    ends = timeutil.pretty(r.end, with_day=False)
    if left > 0:
        text = _(
            "You have %(left)s min left on %(where)s (until %(ends)s). "
            "The next slot is free: do you want more time?",
            left=left,
            where=where,
            ends=ends,
        )
    else:
        text = _(
            "Your booking on %(where)s ends now (until %(ends)s). "
            "The next slot is free: do you want more time?",
            where=where,
            ends=ends,
        )
    return jsonify(
        reservation={
            "id": r.id,
            "key": f"{r.id}@{r.end.isoformat()}",
            "where": where,
            "ends": ends,
            "left": left,
            "text": text,
            "action": url_for("reservations.extend", reservation_id=r.id),
            "change": url_for("reservations.change", reservation_id=r.id),
            "options": [
                {
                    "minutes": m,
                    "label": step_label(m),
                    "until": timeutil.pretty(
                        r.end + timedelta(minutes=m), with_day=False
                    ),
                    "text": _(
                        "+%(step)s · until %(time)s",
                        step=step_label(m),
                        time=timeutil.pretty(
                            r.end + timedelta(minutes=m), with_day=False
                        ),
                    ),
                }
                for m in options
            ],
        }
    )


@reservations_bp.route("/bookings/<int:reservation_id>/extend", methods=["POST"])
@login_required
def extend(reservation_id):
    if not ActionForm().validate_on_submit():
        abort(400)
    try:
        minutes = int(request.form.get("minutes", ""))
    except ValueError:
        abort(400)
    if minutes not in EXTEND_STEPS:
        abort(400)
    try:
        outcome, r = reservations.extend(reservation_id, current_user, minutes)
    except PermissionError:
        abort(403)
    if outcome == "missing":
        abort(404)
    if outcome == "gone":
        flash(_("That booking is no longer active."), "warning")
    elif outcome == "taken":
        flash(
            _("It cannot be extended that much: someone has booked after it."),
            "warning",
        )
    else:
        flash(
            _("Extended until %(time)s.", time=timeutil.pretty(r.end, with_day=False)),
            "success",
        )
    return redirect(_safe_back(url_for("reservations.mine")))


@reservations_bp.route("/bookings/<int:reservation_id>/cancel", methods=["POST"])
@login_required
def cancel(reservation_id):
    if not ActionForm().validate_on_submit():
        abort(400)
    try:
        outcome, _r = reservations.cancel(reservation_id, current_user)
    except PermissionError:
        abort(403)
    if outcome == "missing":
        abort(404)
    if outcome == "gone":
        flash(_("That booking is no longer active."), "warning")
    elif outcome == "ended":
        flash(_("Booking ended."), "success")
    else:
        flash(_("Booking cancelled."), "success")
    return redirect(_safe_back(url_for("reservations.mine")))


@reservations_bp.route("/rules", methods=["GET"])
def help():
    cfg = current_app.config
    return render_template(
        "reservations/help.html",
        max_active=cfg["RESERVATIONS_MAX_ACTIVE"],
        horizon=cfg["RESERVATIONS_HORIZON_DAYS"],
        suggestions=model_suggestions(),
        **_common(),
    )


@reservations_bp.route("/bookings", methods=["GET"])
@login_required
def everyone():
    """Everyone's bookings that are on or still to come, and whose they are:
    the lab shares the machines, so everybody sees who has them."""
    return render_template(
        "reservations/everyone.html",
        upcoming=reservations.upcoming(),
        now=timeutil.now(),
        **_common(),
    )


@reservations_bp.route("/admin/bookings", methods=["GET"])
@role_required(*ADMIN_ROLES)
def admin_pending():
    return render_template(
        "reservations/admin_pending.html",
        pending=reservations.pending(),
        upcoming=reservations.upcoming(),
        **_common(),
    )


def _decide(action, reservation_id, done, verb):
    if not ActionForm().validate_on_submit():
        abort(400)
    r = action(reservation_id, current_user)
    if r is None:
        flash(_("That booking is no longer pending."), "warning")
    else:
        flash(done % {"email": r.user.email, "model": r.model}, verb)
    return redirect(url_for("reservations.admin_pending"))


@reservations_bp.route("/admin/bookings/<int:reservation_id>/approve", methods=["POST"])
@role_required(*ADMIN_ROLES)
def admin_approve(reservation_id):
    return _decide(
        reservations.approve,
        reservation_id,
        _("Booking by %(email)s (%(model)s) approved."),
        "success",
    )


@reservations_bp.route("/admin/bookings/<int:reservation_id>/reject", methods=["POST"])
@role_required(*ADMIN_ROLES)
def admin_reject(reservation_id):
    return _decide(
        reservations.reject,
        reservation_id,
        _("Booking by %(email)s (%(model)s) rejected."),
        "info",
    )


@reservations_bp.app_template_global("reservations_is_admin")
def _is_admin_global():
    return is_admin(current_user)
