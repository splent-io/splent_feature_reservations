"""Bookings go with the account they belong to.

``reservation-pending``
    Sent after a booking is committed waiting for an administrator (made
    that way, or moved into it), with ``reservation``, ``when`` (its start
    and end as the calendar writes them) and ``where`` (its machines' names).
    Nothing to write: a
    receiver tells someone (the alerts feature mails the administrators).

``reservation-decided``
    Sent after an administrator approves or rejects a waiting booking, with
    ``reservation``, ``approved`` (True or False), ``when`` and ``where`` as
    above. A receiver tells its owner (the alerts feature mails them).
"""

from splent_framework.signals.signal_utils import connect_signal, define_signal

from splent_io.splent_feature_reservations.models import Reservation

reservation_pending = define_signal(
    "reservation-pending", "splent_feature_reservations"
)
reservation_decided = define_signal(
    "reservation-decided", "splent_feature_reservations"
)


@connect_signal("user-deleting", "splent_feature_reservations")
def on_user_deleting(sender, user, session, **kwargs):
    with session.no_autoflush:
        for r in session.query(Reservation).filter_by(user_id=user.id).all():
            session.delete(r)
        for r in session.query(Reservation).filter_by(decided_by_id=user.id).all():
            r.decided_by_id = None
