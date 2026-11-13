"""reservations offers the slot ``reservations.form.model`` on the booking
form, draws into ``layout.scripts`` the pop-up that offers more time when a
booking is about to end and the next slot is free, and fills the home page's
``home.hero`` with what the machines are doing now."""

from flask import render_template
from flask_login import current_user


def extend_prompt():
    if not current_user.is_authenticated:
        return ""
    from splent_io.splent_feature_reservations.forms import ActionForm

    return render_template("reservations/_extend_prompt.html", action_form=ActionForm())


def home_hero():
    """The landing page: the site's name, each machine free or busy right now
    and one way in. Who holds a machine is not said here; the page is public."""
    from splent_io.splent_feature_reservations import timeutil
    from splent_io.splent_feature_reservations.services import (
        ReservationService,
        node_names,
    )

    now = ReservationService().now_by_node()
    nodes = [(name, now.get(i)) for i, name in enumerate(node_names(), start=1)]
    return render_template(
        "reservations/_home_hero.html", nodes=nodes, pretty=timeutil.pretty
    )
