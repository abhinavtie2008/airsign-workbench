"""Bind the scripted broker's private audit store to the installed daemon."""

from dataclasses import dataclass

from airsign import daemon

from .reviewers import Grant, Roster


@dataclass
class FixtureJournal:
    audit: Roster
    reviewer: Grant
    recorded: bool

    def decision(self, proposal, digest):
        if self.recorded:
            self.audit.save_decision(proposal, digest)

    def observe(self, proposal, digest, item):
        self.audit.gate_event(
            item.action_id,
            digest,
            proposal.operation,
            item.event,
            self.reviewer if item.enrollment else None,
            block_reason=item.reason,
        )


def service(case, audit, plan, *, recorded=False):
    reviewer = case.roster.lookup("demo")
    return daemon.service(
        case.session,
        case.state / "airsign/registry.sqlite3",
        case.original,
        tuple(
            daemon.Step(operation=op, path=path, digest=digest)
            for op, path, digest in plan
        ),
        FixtureJournal(audit, reviewer, recorded),
        enrollment=reviewer.enrollment,
    )
