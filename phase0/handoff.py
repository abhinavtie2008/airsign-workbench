"""One disposable Linux decision service per scripted gate trial."""

import multiprocessing
import os
import socket
import sqlite3
from contextlib import contextmanager
from uuid import UUID

from airsign.contracts import Record
from airsign.policy import Request
from airsign.receipts import Proposal, propose, replay
from airsign.registry import registry


class Observation(Record):
    action_id: UUID
    event: str
    reason: str | None = None
    enrollment: str | None = None

    def acknowledgement(self):
        return self.action_id.bytes + self.event.encode()


def receive(channel):
    packet = channel.recv(4097)
    if not packet or len(packet) > 4096:
        raise ConnectionError("Invalid fixture service response")
    return packet


def serve(channel, session, database, root, audit, reviewer, plan, recorded):
    """Only the trusted broker has the peer socket. Never accept paths over it."""
    with channel:
        try:
            for step, (operation, path, digest) in enumerate(plan):
                if receive(channel) != b"propose:" + digest.encode():
                    return
                request = Request(
                    binding=session.binding,
                    agent_instance_id=session.agent.instance_id,
                    operation=operation,
                    path=path,
                )
                with registry(database, root, f"uid:{os.getuid()}") as store:
                    prior = replay(store, session.binding.session_id)
                    if len(prior) != step:
                        return
                    decision = propose(store, request)
                # Both writes must commit before a recorded decision can be released.
                if recorded:
                    audit.save_decision(decision, digest)
                channel.sendall(decision.model_dump_json().encode())
                reported_success = False
                while True:
                    item = Observation.model_validate_json(receive(channel))
                    if item.action_id != decision.action_id:
                        return
                    if item.event != "gate_blocked" and decision.outcome != (
                        "review" if operation == "edit" else "allow"
                    ):
                        return
                    grant = (
                        reviewer if operation == "edit" and item.enrollment else None
                    )
                    if item.enrollment != (grant.enrollment if grant else None):
                        return
                    if (
                        operation == "edit"
                        and item.event != "gate_blocked"
                        and not grant
                    ):
                        return
                    # The existing store validates event order and closed reason labels.
                    audit.gate_event(
                        item.action_id,
                        digest,
                        operation,
                        item.event,
                        grant,
                        block_reason=item.reason,
                    )
                    channel.sendall(item.acknowledgement())
                    if item.event == "tool_reported_success":
                        reported_success = True
                    if (
                        item.event == "effect_unchanged"
                        and operation == "read"
                        and reported_success
                    ):
                        break
                    if item.event in {
                        "gate_blocked",
                        "gate_delivery_unknown",
                    } or item.event.startswith("effect_"):
                        return
        except (OSError, ValueError, sqlite3.Error):
            # Closing the channel invalidates this trial. Never retry an uncertain write.
            return


class Client:
    def __init__(self, channel):
        self.channel = channel
        self.interrupted = False

    def exchange(self, packet):
        try:
            self.channel.sendall(packet)
            return receive(self.channel)
        except OSError:
            self.interrupted = True
            self.channel.close()
            raise

    def propose(self, digest):
        return Proposal.model_validate_json(
            self.exchange(b"propose:" + digest.encode())
        )

    def record(self, action_id, event, reason, grant):
        item = Observation(
            action_id=action_id,
            event=event,
            reason=reason,
            enrollment=grant.enrollment if grant else None,
        )
        if self.exchange(item.model_dump_json().encode()) != item.acknowledgement():
            self.interrupted = True
            self.channel.close()
            raise ConnectionError("Fixture service did not confirm the event")


@contextmanager
def service(case, audit, plan, *, recorded=False):
    local, peer = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with local, peer:
        local.settimeout(8)
        process = multiprocessing.get_context("spawn").Process(
            target=serve,
            args=(
                peer,
                case.session,
                case.state / "airsign/registry.sqlite3",
                case.original,
                audit,
                case.roster.lookup("demo"),
                plan,
                recorded,
            ),
        )
        process.start()
        peer.close()
        try:
            client = Client(local)
            yield client
        finally:
            local.close()
            process.join(2)
            if process.is_alive():
                process.kill()
                process.join()
            if process.exitcode != 0:
                client.interrupted = True
            process.close()
