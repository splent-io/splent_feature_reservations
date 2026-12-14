"""reservations: book the lab's machines by the hour.

Someone says which model, how much memory it needs and from when to when;
the feature picks the machines, keeps two bookings off the same machine,
confirms at once what is short and fits on one machine, and leaves longer
ones, and those that need every machine, to an administrator.

Other features plug into the booking form through ``registry`` (models to
pick from, the RAM each needs, which are cached) and the slot
``reservations.form.model``. Near the end of a running booking, if the next
slot is free, a pop-up offers its owner more time (``layout.scripts``).
"""

from flask_babel import lazy_gettext as _l
from splent_framework.blueprints.base_blueprint import create_blueprint
from splent_framework.hooks.template_hooks import register_template_hook
from splent_framework.nav.menu_registry import register_menu_item, register_menu_section
from splent_framework.services.service_locator import register_service

from splent_io.splent_feature_reservations.registry import (  # noqa: F401  (the API other features use)
    cached_models,
    cached_spelling,
    cached_where,
    memory_floor,
    model_nodes,
    model_suggestions,
    normalize_model,
    register_cached_models,
    register_memory_floor,
    register_model_nodes,
    register_model_normalizer,
    register_model_resolver,
    register_model_suggestions,
    register_start_estimator,
    register_start_times,
    resolve_model,
    resolves_models,
    start_estimate,
    start_estimates,
    start_minutes,
    start_times,
)
from splent_io.splent_feature_reservations.services import ReservationService

# The product shell's skip link has no catalog of its own; it is kept in
# this one, which every lab product carries.
_l("Skip to content")

reservations_bp = create_blueprint(__name__)


def init_feature(app):
    register_service(app, "ReservationService", ReservationService)
    _register_menu()
    from splent_io.splent_feature_reservations.hooks import (
        extend_prompt,
        home_hero,
        outside_aside,
    )

    register_template_hook("layout.scripts", extend_prompt, order=500)
    register_template_hook("home.hero", home_hero, order=100)
    register_template_hook("outside.aside", outside_aside, order=100)


def inject_context_vars(app):
    return {}


def _pending_count():
    return ReservationService().count_pending()


def _register_menu():
    # What is the person's own (their bookings, sessions, storage) goes
    # apart from what is the lab's, right under it. lab_sessions and
    # lab_storage register the same section, so it is there with any of them.
    register_menu_section("mine", _l("My space"), 150)
    register_menu_item(
        "reservations_calendar",
        _l("Calendar"),
        endpoint="reservations.calendar",
        icon="calendar",
        section="main",
        order=10,
        match="reservations.calendar",
    )
    register_menu_item(
        "reservations_new",
        _l("Book"),
        endpoint="reservations.new",
        icon="plus-circle",
        section="main",
        order=20,
        match="reservations.new",
    )
    register_menu_item(
        "reservations_mine",
        _l("My bookings"),
        endpoint="reservations.mine",
        icon="list",
        section="mine",
        order=10,
        match="reservations.mine",
    )
    register_menu_item(
        "reservations_everyone",
        _l("Everyone's bookings"),
        endpoint="reservations.everyone",
        icon="users",
        section="main",
        order=35,
        match="reservations.everyone",
    )
    register_menu_item(
        "reservations_admin",
        _l("Bookings"),
        endpoint="reservations.admin_pending",
        icon="clock",
        section="admin",
        order=16,
        badge=_pending_count,
        match="reservations.admin_",
    )
