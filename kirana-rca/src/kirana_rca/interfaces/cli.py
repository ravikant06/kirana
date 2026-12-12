"""The `rca` command line.

R0: `rca --version`, `rca check`. From R1: `rca ask "<question>"` starts an investigation through
the service layer (the CLI never calls the agent directly).

Output for people goes to stdout (typer.echo); logs go to stderr, so the two don't mix.
"""

import logging

import typer

from kirana_rca import __version__
from kirana_rca.core.logging import setup_logging
from kirana_rca.core.settings import get_settings
from kirana_rca.core.telemetry import setup_telemetry, shutdown_telemetry
from kirana_rca.health import run_all

log = logging.getLogger(__name__)

app = typer.Typer(help="Kirana root-cause analysis agent.", no_args_is_help=True, add_completion=False)


def _version(value: bool) -> None:
    """Print the version and stop (the --version flag).

    Input:  value (True when --version was given).
    Output: none; exits the program after printing.
    """
    if value:
        typer.echo(f"kirana-rca {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False, "--version", callback=_version, is_eager=True, help="Show the version."
    ),
) -> None:
    """Runs before every command: set up logging and tracing once.

    Input:  the --version flag (handled by _version).
    Output: none.
    """
    settings = get_settings()
    setup_logging(settings)
    setup_telemetry(settings)


@app.command()
def check() -> None:
    """Check every dependency, and that Kubernetes access is read-only.

    Input:  none (settings come from the environment / .env).
    Output: one line per dependency on stdout; exit code 1 if any check fails.
    """
    settings = get_settings()
    log.info("rca check started", extra={"env": settings.rca_env})

    # What is configured (no secrets: summary() leaves them out).
    typer.echo("settings     ok   " + "  ".join(f"{k}={v}" for k, v in settings.summary().items()))

    # Run every check and print one line each.
    results = run_all(settings)
    for r in results:
        typer.echo(f"{r.name:<12} {'ok  ' if r.ok else 'FAIL'} {r.detail}")

    # Send the last spans before the process ends.
    shutdown_telemetry()

    failed = [r.name for r in results if not r.ok]
    log.info("rca check finished", extra={"ok": not failed, "failed": failed})
    if failed:
        raise typer.Exit(code=1)
