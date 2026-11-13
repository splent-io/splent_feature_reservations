"""Bookings of the lab's machines. Times are UTC without the zone."""

from flask_babel import lazy_gettext as _l
from splent_framework.db import db

from splent_io.splent_feature_auth.models import utcnow

PENDING = "pending"
CONFIRMED = "confirmed"
REJECTED = "rejected"
CANCELLED = "cancelled"
#: Bookings that hold their slot.
LIVE = (PENDING, CONFIRMED)
STATUS_LABELS = {
    PENDING: _l("Awaiting approval"),
    CONFIRMED: _l("Confirmed"),
    REJECTED: _l("Rejected"),
    CANCELLED: _l("Cancelled"),
}

MODE_MODEL = "model"
MODE_CODE = "code"
MODES = {
    MODE_MODEL: _l("Use a model"),
    MODE_CODE: _l("Code on the GPU"),
}
#: What a notebook booking shows where a model would go.
CODE_LABEL = "JupyterLab"
#: One line under each option of the form, so nobody has to guess.
MODE_HINTS = {
    MODE_MODEL: _l(
        "We start it for you: talk to it in a chat or call it from your code."
    ),
    MODE_CODE: _l(
        "A JupyterLab with a terminal and the memory you choose: train or run your own code."
    ),
}


class Reservation(db.Model):
    __tablename__ = "reservation"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    model = db.Column(db.String(200), nullable=False)
    memory_gb = db.Column(db.Integer, nullable=False)
    mode = db.Column(db.String(10), nullable=False, default=MODE_MODEL)
    #: Machines it holds, by number from 1: "1", "2" or "1,2".
    nodes = db.Column(db.String(40), nullable=False)
    start = db.Column(db.DateTime, nullable=False, index=True)
    end = db.Column(db.DateTime, nullable=False, index=True)
    status = db.Column(db.String(12), nullable=False, default=CONFIRMED, index=True)
    note = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    decided_at = db.Column(db.DateTime)
    decided_by_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))

    user = db.relationship("User", foreign_keys=[user_id])
    decided_by = db.relationship("User", foreign_keys=[decided_by_id])

    @property
    def node_list(self) -> list[int]:
        return [int(n) for n in self.nodes.split(",") if n]

    @property
    def gb_per_node(self) -> int:
        """Memory it holds on each of its machines: a model split over two
        holds half on each."""
        count = len(self.node_list) or 1
        return -(-int(self.memory_gb or 0) // count)

    @property
    def hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600

    @property
    def status_label(self) -> str:
        return str(STATUS_LABELS.get(self.status, self.status))

    @property
    def mode_label(self) -> str:
        return str(MODES.get(self.mode, self.mode))

    @property
    def is_live(self) -> bool:
        return self.status in LIVE

    @property
    def owner_name(self) -> str:
        """What the calendar shows: the part of the address before the @."""
        return (self.user.email or "").split("@")[0] if self.user else "?"

    def __repr__(self):
        return f"Reservation<{self.id} {self.nodes} {self.start}->{self.end} {self.status}>"
