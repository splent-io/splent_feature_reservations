"""``splent feature:reservations upcoming``: the bookings ahead, in the terminal."""

import click
from flask.cli import with_appcontext


@click.command("upcoming")
@with_appcontext
def upcoming():
    """List pending and confirmed bookings that have not ended."""
    from splent_io.splent_feature_reservations import timeutil
    from splent_io.splent_feature_reservations.services import (
        ReservationService,
        nodes_label,
    )

    service = ReservationService()
    rows = service.pending() + service.upcoming()
    if not rows:
        click.echo("  No bookings ahead.")
        return
    for r in sorted(rows, key=lambda r: r.start):
        click.echo(
            f"  #{r.id:<4} {timeutil.pretty(r.start)} → {timeutil.pretty(r.end)}  "
            f"{nodes_label(r.node_list):<16} {r.status:<10} {r.owner_name}: {r.model}"
        )


cli_commands = [upcoming]
