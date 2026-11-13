"""
CLI commands contributed by splent_feature_reservations.

These commands are auto-discovered by the framework and exposed in the
SPLENT CLI under the ``feature:reservations`` group.

Usage::

    splent feature:reservations hello
"""

import click


@click.command("hello")
def hello():
    """An example command. Replace it with your own."""
    click.echo("  Hello from splent_feature_reservations!")


cli_commands = [hello]
