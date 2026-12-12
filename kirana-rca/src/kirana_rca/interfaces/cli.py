"""The `rca` command line.

R0: `rca --version`, `rca check`. From R1: `rca "<question>"` starts an investigation through the
service layer (the CLI never calls the agent directly).
"""

import typer

from kirana_rca import __version__
from kirana_rca.core.logging import setup_logging
from kirana_rca.core.settings import get_settings
from kirana_rca.core.telemetry import setup_telemetry, shutdown_telemetry
from kirana_rca.health import run_all

app = typer.Typer(help="Kirana root-cause analysis agent.", no_args_is_help=True, add_completion=False)


def _version(value: bool) -> None:
    if value:
        typer.echo(f"kirana-rca {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False, "--version", callback=_version, is_eager=True, help="Show the version."
    ),
) -> None:
    """Set up logging and tracing once for every command."""
    settings = get_settings()
    setup_logging(settings)
    setup_telemetry(settings)


@app.command()
def check() -> None:
    """Check every dependency, and that Kubernetes access is read-only. Exit 1 if anything fails."""
    settings = get_settings()
    typer.echo("settings     ok   " + "  ".join(f"{k}={v}" for k, v in settings.summary().items()))
    results = run_all(settings)
    for r in results:
        typer.echo(f"{r.name:<12} {'ok  ' if r.ok else 'FAIL'} {r.detail}")
    shutdown_telemetry()
    if not all(r.ok for r in results):
        raise typer.Exit(code=1)
