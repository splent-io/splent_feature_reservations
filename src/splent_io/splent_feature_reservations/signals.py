"""Bookings go with the account they belong to."""

from splent_framework.signals.signal_utils import connect_signal

from splent_io.splent_feature_reservations.models import Reservation


@connect_signal("user-deleting", "splent_feature_reservations")
def on_user_deleting(sender, user, session, **kwargs):
    with session.no_autoflush:
        for r in session.query(Reservation).filter_by(user_id=user.id).all():
            session.delete(r)
        for r in session.query(Reservation).filter_by(decided_by_id=user.id).all():
            r.decided_by_id = None
