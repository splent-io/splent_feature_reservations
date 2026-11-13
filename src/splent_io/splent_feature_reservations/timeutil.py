"""Times are stored in UTC without a zone and shown in the local zone
(RESERVATIONS_TIMEZONE), where days, weeks and DST changes are counted."""

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app
from flask_babel import gettext


def N_(message: str) -> str:
    """Mark a name for the catalog; it is translated where it is shown."""
    return message


DAYS = [
    N_("Monday"),
    N_("Tuesday"),
    N_("Wednesday"),
    N_("Thursday"),
    N_("Friday"),
    N_("Saturday"),
    N_("Sunday"),
]
DAYS_SHORT = [
    N_("Mon"),
    N_("Tue"),
    N_("Wed"),
    N_("Thu"),
    N_("Fri"),
    N_("Sat"),
    N_("Sun"),
]
MONTHS = [
    N_("Jan"),
    N_("Feb"),
    N_("Mar"),
    N_("Apr"),
    N_("May"),
    N_("Jun"),
    N_("Jul"),
    N_("Aug"),
    N_("Sep"),
    N_("Oct"),
    N_("Nov"),
    N_("Dec"),
]


def day_name(weekday: int) -> str:
    return gettext(DAYS[weekday])


def month_names() -> list[str]:
    """The short month names in the reader's language."""
    return [gettext(m) for m in MONTHS]


FIELD_FORMAT = "%Y-%m-%dT%H:%M"


def zone() -> ZoneInfo:
    return ZoneInfo(current_app.config.get("RESERVATIONS_TIMEZONE", "Europe/Madrid"))


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_utc(local: datetime) -> datetime:
    """A naive local time to naive UTC."""
    return local.replace(tzinfo=zone()).astimezone(timezone.utc).replace(tzinfo=None)


def to_local(utc: datetime) -> datetime:
    """A naive UTC time to naive local time."""
    return utc.replace(tzinfo=timezone.utc).astimezone(zone()).replace(tzinfo=None)


#: Years a booking can fall in; anything else is a typo or a probe, and
#: near the ends of the calendar the date arithmetic would overflow.
FIRST_YEAR, LAST_YEAR = 2000, 2100


def parse_field(value) -> datetime | None:
    """What a datetime-local input posts (local time) to naive UTC, or None."""
    try:
        local = (
            value
            if isinstance(value, datetime)
            else datetime.strptime((value or "").strip(), FIELD_FORMAT)
        )
        if not FIRST_YEAR <= local.year <= LAST_YEAR:
            return None
        return to_utc(local)
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None


def sane_day(d: date) -> bool:
    return FIRST_YEAR <= d.year <= LAST_YEAR


def field_value(utc: datetime) -> str:
    return to_local(utc).strftime(FIELD_FORMAT)


def pretty(utc: datetime, with_day=True) -> str:
    """'Mon 14 Nov 10:00' ('lun 14 nov 10:00' in Spanish), in local time."""
    t = to_local(utc)
    if not with_day:
        return t.strftime("%H:%M")
    return f"{gettext(DAYS_SHORT[t.weekday()])} {t.day} {gettext(MONTHS[t.month - 1])} {t:%H:%M}"


def pretty_day(utc: datetime) -> str:
    """'Today', 'Tomorrow', 'Yesterday' or 'Mon 14 Nov', in local time."""
    d = to_local(utc).date()
    delta = (d - today_local()).days
    if delta == 0:
        return gettext("Today")
    if delta == 1:
        return gettext("Tomorrow")
    if delta == -1:
        return gettext("Yesterday")
    return f"{gettext(DAYS_SHORT[d.weekday()])} {d.day} {gettext(MONTHS[d.month - 1])}"


def pretty_range(start: datetime, end: datetime) -> str:
    """A span read at a glance: 'Today · 10:00–14:00' when it fits in a day
    (ending at midnight counts), 'Sat 14 Nov 22:00 → Sun 15 Nov 02:00'
    otherwise."""
    s, e = to_local(start), to_local(end)
    same_day = s.date() == e.date() or (
        e.date() == s.date() + timedelta(days=1) and e.time() == datetime.min.time()
    )
    if same_day:
        return f"{pretty_day(start)} · {s:%H:%M}–{e:%H:%M}"
    return f"{pretty_day(start)} {s:%H:%M} → {pretty_day(end)} {e:%H:%M}"


def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def today_local() -> date:
    return to_local(now()).date()


def day_bounds(d: date) -> tuple[datetime, datetime]:
    """Start and end of a local day, in UTC (23 or 25 h on DST changes)."""
    start = to_utc(datetime.combine(d, datetime.min.time()))
    end = to_utc(datetime.combine(d + timedelta(days=1), datetime.min.time()))
    return start, end


def next_half_hour() -> datetime:
    """The next :00 or :30, local, naive."""
    t = to_local(now()).replace(second=0, microsecond=0)
    return t + timedelta(minutes=30 - t.minute % 30)
