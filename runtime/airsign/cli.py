"""Provider-free commands for the installed AirSign Workbench package."""

import json
import platform
import shutil
from importlib.metadata import version
from typing import Annotated

import typer

from .workspace_cli import init, sessions

app = typer.Typer(
    invoke_without_command=True,
    add_completion=False,
    help="AirSign Workbench local development tools.",
)


app.command()(init)
app.add_typer(sessions, name="session")


@app.callback()
def root(
    ctx: typer.Context,
    show_version: Annotated[
        bool,
        typer.Option(
            "--version", is_eager=True, help="Print the installed version and exit."
        ),
    ] = False,
) -> None:
    if show_version:
        typer.echo(f"AirSign Workbench {version('airsign-workbench')}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


@app.command()
def doctor(
    as_json: Annotated[
        bool, typer.Option("--json", help="Emit a machine-readable report.")
    ] = False,
) -> None:
    """Check the local installation and Git availability without an agent."""
    git = shutil.which("git") is not None
    report = {
        "version": version("airsign-workbench"),
        "python": platform.python_version(),
        "git_on_path": git,
        "protected_mode": False,
    }
    if as_json:
        typer.echo(json.dumps(report, sort_keys=True))
    else:
        typer.echo(f"AirSign Workbench {report['version']}")
        typer.echo(f"Python {report['python']}")
        typer.echo(
            "Git found on PATH"
            if git
            else "Git missing. Install Git and add it to PATH."
        )
        typer.echo("Protected mode is disabled in this development build.")
    if not git:
        raise typer.Exit(code=1)


def main() -> None:
    app()


@app.command()
def test_fixture() -> None:
    """Run only the built-in failing and corrected tests in a Linux sandbox."""
    from .fixture_runner import Case, run_case

    checks: tuple[tuple[Case, str], ...] = (("baseline", "failed"), ("fixed", "passed"))
    for case, expected in checks:
        result = run_case(case)
        typer.echo(result.model_dump_json())
        if result.status != expected:
            raise typer.Exit(code=1)
