from splent_framework.repositories.BaseRepository import BaseRepository

from splent_io.splent_feature_reservations.models import (
    CONFIRMED,
    LIVE,
    PENDING,
    Reservation,
)


class ReservationRepository(BaseRepository):
    def __init__(self):
        super().__init__(Reservation)

    def _q(self):
        return self.model.query

    def live_between(self, start, end, exclude_id=None):
        """Bookings holding a slot at some moment of [start, end)."""
        q = self._q().filter(
            Reservation.status.in_(LIVE),
            Reservation.start < end,
            Reservation.end > start,
        )
        if exclude_id is not None:
            q = q.filter(Reservation.id != exclude_id)
        return q.order_by(Reservation.start).all()

    def running_at(self, moment):
        return (
            self._q()
            .filter(
                Reservation.status == CONFIRMED,
                Reservation.start <= moment,
                Reservation.end > moment,
            )
            .all()
        )

    def count_active_of(self, user_id, moment):
        return (
            self._q()
            .filter(
                Reservation.user_id == user_id,
                Reservation.status.in_(LIVE),
                Reservation.end > moment,
            )
            .count()
        )

    def upcoming_of(self, user_id, moment):
        return (
            self._q()
            .filter(
                Reservation.user_id == user_id,
                Reservation.status.in_(LIVE),
                Reservation.end > moment,
            )
            .order_by(Reservation.start)
            .all()
        )

    def past_of(self, user_id, moment, limit=20):
        return (
            self._q()
            .filter(
                Reservation.user_id == user_id,
                (Reservation.end <= moment) | ~Reservation.status.in_(LIVE),
            )
            .order_by(Reservation.start.desc())
            .limit(limit)
            .all()
        )

    def pending(self, moment):
        return (
            self._q()
            .filter(Reservation.status == PENDING, Reservation.end > moment)
            .order_by(Reservation.start)
            .all()
        )

    def count_pending(self, moment):
        return (
            self._q()
            .filter(Reservation.status == PENDING, Reservation.end > moment)
            .count()
        )

    def upcoming(self, moment, limit=50):
        return (
            self._q()
            .filter(Reservation.status == CONFIRMED, Reservation.end > moment)
            .order_by(Reservation.start)
            .limit(limit)
            .all()
        )
