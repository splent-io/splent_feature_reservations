"""
reservations feature configuration.

RESERVATIONS_NODES
    Comma-separated names of the machines that can be booked, in order of
    preference for a one-machine booking. Default ``Spark 1,Spark 2``.
RESERVATIONS_NODE_MEMORY_GB
    Memory that can be booked on one machine, in GB. Default 110 (a DGX
    Spark has 128 GB shared by the CPU and the GPU; the rest is for the
    system). Several bookings share a machine while what they hold at once
    fits in it.
RESERVATIONS_CODE_SIZES
    Comma-separated GB a notebook booking can ask for besides the whole
    machine. Default ``16,32,64``.
RESERVATIONS_CODE_MIN_GB
    The least a notebook booking can ask for when the GB are typed by hand.
    Default 8.
RESERVATIONS_APPROVAL
    Which bookings wait for an administrator:
    ``never`` (default): every booking is confirmed at once;
    ``long``: those longer than RESERVATIONS_MAX_AUTO_HOURS, and those that
    need every machine;
    ``always``: every booking.
    Any other value is read as ``never``.
RESERVATIONS_APPROVAL_MODES
    Comma-separated booking modes (``model``, ``code``) that always wait for
    an administrator, whatever RESERVATIONS_APPROVAL says. Default empty.
RESERVATIONS_MAX_AUTO_HOURS
    With RESERVATIONS_APPROVAL=long, the longest booking confirmed at once.
    Default 72.
RESERVATIONS_HORIZON_DAYS
    How far ahead a booking may start. Default 30.
RESERVATIONS_MAX_ACTIVE
    Pending or running bookings a person may hold at once. Default 2.
RESERVATIONS_EXTEND_WARN_MINUTES
    Minutes before the end of a running booking at which its owner is asked
    whether they want more time, if the next slot is free. Default 15.
RESERVATIONS_TIMEZONE
    The zone times are shown and typed in. Default ``Europe/Madrid``.
"""

import os


def _int(name, default):
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


APPROVAL_MODES = ("never", "long", "always")


def _approval():
    value = os.getenv("RESERVATIONS_APPROVAL", "never").strip().lower()
    return value if value in APPROVAL_MODES else "never"


def inject_config(app):
    app.config.update(
        {
            "RESERVATIONS_NODES": os.getenv("RESERVATIONS_NODES", "Spark 1,Spark 2"),
            "RESERVATIONS_NODE_MEMORY_GB": _int("RESERVATIONS_NODE_MEMORY_GB", 110),
            "RESERVATIONS_CODE_SIZES": os.getenv("RESERVATIONS_CODE_SIZES", "16,32,64"),
            "RESERVATIONS_CODE_MIN_GB": _int("RESERVATIONS_CODE_MIN_GB", 8),
            "RESERVATIONS_APPROVAL": _approval(),
            "RESERVATIONS_APPROVAL_MODES": os.getenv("RESERVATIONS_APPROVAL_MODES", ""),
            "RESERVATIONS_MAX_AUTO_HOURS": _int("RESERVATIONS_MAX_AUTO_HOURS", 72),
            "RESERVATIONS_HORIZON_DAYS": _int("RESERVATIONS_HORIZON_DAYS", 30),
            "RESERVATIONS_MAX_ACTIVE": _int("RESERVATIONS_MAX_ACTIVE", 2),
            "RESERVATIONS_EXTEND_WARN_MINUTES": _int(
                "RESERVATIONS_EXTEND_WARN_MINUTES", 15
            ),
            "RESERVATIONS_TIMEZONE": os.getenv(
                "RESERVATIONS_TIMEZONE", "Europe/Madrid"
            ),
        }
    )
