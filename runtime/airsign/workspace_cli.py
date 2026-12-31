"""Local session commands."""

import getpass
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated
from uuid import UUID

import typer
from pydantic import ValidationError

from .contracts import Binding, Mandate
from .registry import Registry, registry

sessions = typer.Typer(
    help="Record and inspect agent sessions without running tools.",
    no_args_is_help=True,
)
Root = Annotated[
    Path, typer.Option("--root", help="Exact registered workspace directory.")
]


def database_path() -> Path:
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    if not state.is_absolute():
        raise ValueError("XDG_STATE_HOME must be absolute")
    return state / "airsign" / "registry.sqlite3"


@contextmanager
def local(root: Path, *, register: bool = False) -> Iterator[Registry]:
    try:
        owner = f"uid:{os.getuid()}" if hasattr(os, "getuid") else getpass.getuser()
        with registry(database_path(), root, owner, register=register) as store:
            yield store
    except ValidationError as exc:
        issues = [
            ".".join(map(str, e["loc"])) + " " + e["msg"]
            for e in exc.errors(include_input=False)
        ]
        raise typer.BadParameter(" / ".join(issues)) from None
    except (ValueError, OSError, sqlite3.Error, OverflowError) as exc:
        raise typer.BadParameter(str(exc)) from None


def init(root: Root = Path(".")) -> None:
    """Register a workspace for the local user and print its project ID."""
    with local(root, register=True) as store:
        result = store.workspace
    typer.echo(result.model_dump_json(indent=2))


@sessions.command()
def start(
    mandate: Path,
    provider: Annotated[str, typer.Option()],
    agent: Annotated[str, typer.Option()],
    root: Root = Path("."),
) -> None:
    """Create a session from a JSON mandate."""
    with local(root) as store:
        result = store.start(
            provider, agent, Mandate.model_validate_json(mandate.read_bytes())
        )
    typer.echo(result.model_dump_json(indent=2))


@sessions.command()
def show(
    session_id: UUID,
    revision: Annotated[int | None, typer.Option(min=1, max=2147483647)] = None,
    root: Root = Path("."),
) -> None:
    """Read a specific revision or the latest one."""
    with local(root) as store:
        result = store.get(session_id, revision)
    typer.echo(result.model_dump_json(indent=2))


@sessions.command()
def revise(
    session_id: UUID,
    mandate: Path,
    project_id: Annotated[UUID, typer.Option()],
    expected_revision: Annotated[int, typer.Option(min=1, max=2147483647)],
    root: Root = Path("."),
) -> None:
    """Append a mandate revision if the project and current revision match."""
    with local(root) as store:
        expected = Binding(
            project_id=project_id, session_id=session_id, revision=expected_revision
        )
        result = store.revise(
            session_id, expected, Mandate.model_validate_json(mandate.read_bytes())
        )
    typer.echo(result.model_dump_json(indent=2))


@sessions.command()
def preview(
    session_id: UUID,
    operation: str,
    path: str,
    actions_used: Annotated[int, typer.Option(min=0)],
    elapsed_seconds: Annotated[int, typer.Option(min=0)],
    root: Root = Path("."),
) -> None:
    """Preview one action using the latest session and hypothetical usage."""
    from .policy import VERSION, Request, Usage, evaluate

    with local(root) as store:
        session = store.get(session_id)
        request = Request(
            binding=session.binding,
            agent_instance_id=session.agent.instance_id,
            operation=operation,
            path=path,
        )
        usage = Usage(actions_used=actions_used, elapsed_seconds=elapsed_seconds)
        decision = evaluate(session, request, usage, policy_version=VERSION)
    typer.echo(decision.model_dump_json(indent=2))


@sessions.command()
def propose(
    session_id: UUID,
    operation: str,
    path: str,
    expected_revision: Annotated[int, typer.Option(min=1)],
    root: Root = Path("."),
) -> None:
    """Record a simulated decision without reading or changing the target."""
    from .policy import Request
    from .receipts import propose as record

    with local(root) as store:
        session = store.get(session_id, expected_revision)
        event = record(
            store,
            Request(
                binding=session.binding,
                agent_instance_id=session.agent.instance_id,
                operation=operation,
                path=path,
            ),
        )
    typer.echo(event.model_dump_json(indent=2))


@sessions.command()
def finish(
    session_id: UUID, action_id: UUID, result: str, root: Root = Path(".")
) -> None:
    """Report a simulated outcome (succeeded, failed or skipped)."""
    from pydantic import TypeAdapter

    from .receipts import Result, complete

    with local(root) as store:
        event = complete(
            store, session_id, action_id, TypeAdapter(Result).validate_python(result)
        )
    typer.echo(event.model_dump_json(indent=2))


@sessions.command()
def replay(session_id: UUID, root: Root = Path(".")) -> None:
    """Print recorded simulation events in order as JSON Lines."""
    from .receipts import replay as history

    with local(root) as store:
        events = history(store, session_id)
    for event in events:
        typer.echo(event.model_dump_json())


def _terminal(message: str) -> str:
    # Candidate bytes come from stdin. Only the controlling terminal can decide.
    with (
        open("/dev/tty", "w", encoding="utf-8") as output,
        open("/dev/tty", encoding="utf-8") as keyboard,
    ):
        print(message, end="", file=output, flush=True)
        return keyboard.readline(128).removesuffix("\n")


@sessions.command()
def review(
    session_id: UUID,
    path: str,
    expected_revision: Annotated[int, typer.Option(min=1)],
    decide: Annotated[
        bool,
        typer.Option(
            "--decide", help="Ask for a simulated decision on the controlling terminal."
        ),
    ] = False,
    apply_scratch: Annotated[
        bool,
        typer.Option(
            "--apply-scratch",
            help="Ask before editing and verifying only the disposable copy.",
        ),
    ] = False,
    root: Root = Path("."),
) -> None:
    """Preview a full replacement from standard input in a fresh Linux session."""
    import sys

    from .review import LIMIT, review_patch

    if apply_scratch and decide:
        raise typer.BadParameter("Choose either --decide or --apply-scratch.")
    if not sys.platform.startswith("linux") or sys.stdin.isatty():
        raise typer.BadParameter("Pipe a replacement file on Linux.")
    with local(root) as store:
        session = store.get(session_id, expected_revision)
        workspace = store.workspace.root
    try:
        result = review_patch(
            session,
            database_path(),
            workspace,
            path,
            sys.stdin.buffer.read(LIMIT + 1),
            typer.echo,
            _terminal if decide or apply_scratch else None,
            apply_scratch=apply_scratch,
        )
    except (ValueError, OSError, sqlite3.Error) as exc:
        raise typer.BadParameter(
            "Review unavailable. Check scope, session, input and terminal. No workspace edit applied."
        ) from exc
    if result and result.scratch == "verified":
        typer.echo("Disposable edit verified and discarded. Workspace unchanged.")
    elif result:
        label = "Scratch edit" if apply_scratch else "Simulation"
        typer.echo(f"{label} {result.choice}. No edit applied.")
        if result.choice == "rejected":
            raise typer.Exit(code=1)
