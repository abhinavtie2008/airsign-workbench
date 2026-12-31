"""Exercise the wheel's session daemon on one disposable, fixed file."""

import os
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from airsign.contracts import Limits, Mandate, Scope
from airsign.daemon import Observation, Step, delivery_guard, service
from airsign.receipts import Completion, Proposal, complete, replay
from airsign.registry import registry

OWNER = f"uid:{os.getuid()}"


@dataclass
class ReadJournal:
    database: Path
    root: Path

    def decision(self, proposal: Proposal, digest: str) -> None:
        with registry(self.database, self.root, OWNER) as store:
            if replay(store, proposal.binding.session_id) != [proposal]:
                raise ValueError("Missing committed decision")

    def observe(self, proposal: Proposal, digest: str, item: Observation) -> None:
        if item.event == "effect_unchanged":
            with registry(self.database, self.root, OWNER) as store:
                complete(
                    store, proposal.binding.session_id, item.action_id, "succeeded"
                )


def check(root: Path) -> None:
    database = root / "registry.sqlite3"
    target = root / "example.txt"
    target.write_bytes(b"disposable")
    step = Step(
        operation="read",
        path=target.name,
        digest=sha256(b"read:example.txt").hexdigest(),
    )
    mandate = Mandate(
        objective="Read the sample once",
        scope=Scope(read=(target.name,)),
        limits=Limits(max_actions=1, max_seconds=60),
        success_criteria=("Sample unchanged",),
    )
    with registry(database, root, OWNER, register=True) as store:
        session = store.start("local", "wheel", mandate)
    with service(
        session, database, root, (step,), ReadJournal(database, root)
    ) as client:
        decision = client.propose(step.digest)
        with delivery_guard(session, database, root, decision):
            client.record(
                Observation(action_id=decision.action_id, event="gate_authorized")
            )
            data = target.read_bytes()
            client.record(
                Observation(action_id=decision.action_id, event="gate_delivered")
            )
        if data != b"disposable" or target.read_bytes() != data:
            raise ValueError("Unexpected sample")
        client.record(
            Observation(action_id=decision.action_id, event="tool_reported_success")
        )
        client.record(
            Observation(action_id=decision.action_id, event="effect_unchanged")
        )
    with registry(database, root, OWNER) as store:
        first, last = replay(store, session.binding.session_id)
    if (
        first != decision
        or not isinstance(last, Completion)
        or last.result != "succeeded"
    ):
        raise ValueError("Missing result after shutdown")
    print(
        "Adapter check passed with a decision before the sample read and a matching result after shutdown"
    )


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        check(Path(directory))
