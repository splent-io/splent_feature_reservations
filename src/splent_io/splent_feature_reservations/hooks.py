"""reservations offers the slot ``reservations.form.model`` on the booking
form, draws into ``layout.scripts`` the pop-up that offers more time when a
booking is about to end and the next slot is free, fills the home page's
``home.hero`` with what the machines are doing now, and ``outside.aside``,
the column beside the login and sign-up forms, with what the site is for."""

from flask import current_app, render_template
from flask_login import current_user


def extend_prompt():
    if not current_user.is_authenticated:
        return ""
    from splent_io.splent_feature_reservations.forms import ActionForm

    return render_template("reservations/_extend_prompt.html", action_form=ActionForm())


def _nodes():
    """(name, what it is doing now) for each machine, in order."""
    from splent_io.splent_feature_reservations.services import (
        ReservationService,
        node_names,
    )

    now = ReservationService().now_by_node()
    return [(name, now.get(i)) for i, name in enumerate(node_names(), start=1)]


def _signup_url():
    """Where to ask for an account, when the product has a sign-up."""
    if "signup.show_signup_form" not in current_app.view_functions:
        return None
    from flask import url_for

    return url_for("signup.show_signup_form")


def home_hero():
    """The landing page: the site's name, what it is for, each machine free
    or busy right now and the ways in. Who holds a machine is not said here;
    the page is public."""
    from splent_io.splent_feature_reservations import timeutil

    return render_template(
        "reservations/_home_hero.html",
        nodes=_nodes(),
        pretty=timeutil.pretty,
        signup_url=_signup_url(),
    )


def outside_aside():
    """What the site is for, beside the login and sign-up forms."""
    from splent_io.splent_feature_reservations import timeutil

    return render_template(
        "reservations/_pitch.html", nodes=_nodes(), pretty=timeutil.pretty
    )
