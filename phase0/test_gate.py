"""Offline checks for withheld responses. No model or network credentials."""

import http.client
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from airsign import daemon

from . import gate, signed
from .fixture import NEW, SOURCE, fixture
from .reconcile import recorded_sessions
from .restricted import project


class GateTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(fixture())
        work = root.parent / "projection"
        project(root, work)
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.case = gate.Scenario(root, work, state)
        local, peer = socket.socketpair(type=socket.SOCK_SEQPACKET)
        self.peer = self.enterContext(peer)
        self.peer.settimeout(10)
        self.gate = gate.Gate(self.case, self.enterContext(local))
        self.read = gate.expected_frame(0, "gated", root)
        self.edit = gate.expected_frame(1, "gated", root)

    def release(self, data):
        with self.gate.release(data) as allowed:
            return allowed

    def test_incomplete_or_extra_bytes_close_gate(self):
        for data in (self.read[:-1], self.read + self.edit, self.edit):
            with self.subTest(length=len(data)):
                with gate.Gate(self.case, self.gate.channel).release(data) as allowed:
                    self.assertFalse(allowed)
        self.assertEqual(self.case.timeline(), [])

    def test_disconnected_before_first_read(self):
        self.peer.close()
        self.assertFalse(self.release(self.read))
        self.assertFalse(self.release(self.read))
        self.assertEqual(self.gate.step, 0)

    def test_policy_failure(self):
        with patch.object(self.case, "propose", side_effect=RuntimeError):
            self.assertFalse(self.release(self.read))
        self.assertFalse(self.release(self.read))

    def test_silent_peer(self):
        self.gate.timeout = 0.05
        self.assertFalse(self.release(self.read))
        self.assertEqual(self.gate.step, 0)

    def result(self, tool="tool_0", error=False):
        return json.dumps(
            {
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": tool,
                                "is_error": error,
                                "content": "PRIVATE_SAMPLE",
                            }
                        ],
                    }
                ]
            }
        ).encode()

    def review(self, mode):
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(self.release, self.read)
            self.peer.sendall(self.peer.recv(17))
            self.assertTrue(first.result())
            self.assertTrue(self.gate.observe(self.result()))
            if mode == "timeout":
                self.gate.timeout = 0.2
            pending = pool.submit(self.release, self.edit)
            message = self.peer.recv(8192)
            self.assertTrue(message)
            self.assertFalse(pending.done())
            self.assertEqual(self.gate.step, 1)
            if mode == "revoke":
                self.case.roster.revoke("demo")
            if mode == "alter":
                message += b" "
            if isinstance(mode, bytes):
                self.peer.sendall(mode)
            elif mode == "disconnect":
                self.peer.close()
            elif mode != "timeout":
                self.peer.sendall(signed.sign(self.case.key, message))
            self.assertEqual(pending.result(), mode == "approve")
            self.assertFalse(self.release(self.edit))

    def assert_block(self, reason):
        rows = self.gate.audit.history()
        self.assertEqual(rows[-1]["event"], "gate_blocked")
        self.assertEqual(rows[-1]["block_reason"], reason)
        self.assertTrue(all(row["block_reason"] is None for row in rows[:-1]))
        self.assertNotIn("PRIVATE_SAMPLE", json.dumps(rows))

    def test_rejected(self):
        self.review(b"reject")
        self.assert_block("rejected")

    def test_invalid_phrase(self):
        self.review(b"invalid")
        self.assert_block("invalid")

    def test_disconnected_during_review(self):
        self.review("disconnect")
        self.assert_block("disconnected")

    def test_unknown_reply_is_never_saved(self):
        self.review(b"PRIVATE_SAMPLE")
        self.assert_block("invalid_authorization")

    def test_reason_validation(self):
        audit = self.gate.audit
        for event, reason in (
            ("gate_blocked", "PRIVATE_SAMPLE"),
            ("gate_authorized", "rejected"),
            ("gate_blocked", None),
        ):
            with self.assertRaises(ValueError):
                audit.gate_event(
                    gate.uuid4(), "0" * 64, "edit", event, block_reason=reason
                )
        self.assertEqual(audit.history(), [])

    def test_older_history_remains_readable(self):
        audit = self.gate.audit
        audit.gate_event(
            gate.uuid4(), "0" * 64, "edit", "gate_blocked", block_reason="timeout"
        )
        old = audit.history()[0]
        with sqlite3.connect(audit.path) as db:
            db.execute("ALTER TABLE review_history DROP COLUMN block_reason")
        db.close()
        self.assertEqual(audit.history(), [dict(old, block_reason=None)])
        self.review(b"unavailable")
        self.assert_block("unavailable")

    def test_timeout_during_review(self):
        self.review("timeout")
        self.assert_block("timeout")

    def test_revoked_while_waiting(self):
        self.review("revoke")
        self.assert_block("enrollment_changed")

    def test_signature_for_changed_message(self):
        self.review("alter")
        self.assert_block("invalid_authorization")

    def test_wait_and_release_only_once(self):
        self.review("approve")

    def events(self):
        reopened = gate.Roster(self.gate.audit.root, self.gate.audit.directory)
        return [row["event"] for row in reopened.history()]

    def deliver_read(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.release, self.read)
            self.peer.sendall(self.peer.recv(17))
            return pending.result()

    def test_delivery_is_not_execution(self):
        self.assertTrue(self.deliver_read())
        self.assertEqual(self.events(), ["gate_authorized", "gate_delivered"])
        self.assertFalse(self.gate.observe(self.result("tool_1")))
        self.assertFalse(self.gate.observe(self.result()))
        self.assertEqual(self.events()[-1], "gate_delivered")
        self.assertFalse(self.release(self.edit))

    def test_reported_failure_closes_gate(self):
        self.assertTrue(self.deliver_read())
        self.assertFalse(self.gate.observe(self.result(error=True)))
        self.assertEqual(
            self.events()[-2:], ["tool_reported_error", "effect_unchanged"]
        )
        self.assertFalse(self.release(self.edit))

    def test_broken_write_remains_unknown(self):
        def broken_write():
            with self.gate.release(self.read) as allowed:
                self.assertTrue(allowed)
                raise BrokenPipeError("PRIVATE_SAMPLE")

        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(broken_write)
            self.peer.sendall(self.peer.recv(17))
            with self.assertRaises(BrokenPipeError):
                pending.result()
        self.assertEqual(self.events(), ["gate_authorized", "gate_delivery_unknown"])
        self.assertFalse(self.gate.observe(self.result()))

    def test_audit_unavailable_blocks_delivery(self):
        with patch.object(self.gate.audit, "gate_event", side_effect=OSError):
            self.assertFalse(self.deliver_read())
        self.assertFalse(self.release(self.read))
        self.assertEqual(self.events(), [])

    def test_signed_history_is_linked_and_redacted(self):
        self.review("approve")
        (self.case.work / SOURCE).write_text(NEW)
        self.assertTrue(self.gate.observe(self.result("tool_1")))
        rows = self.gate.audit.history()
        self.assertEqual(
            [row["request_id"] for row in rows],
            [
                decision["action_id"]
                for decision in self.case.timeline()
                for _ in range(4)
            ],
        )
        self.assertEqual(
            rows[-1]["fingerprint"], self.case.roster.lookup("demo").fingerprint
        )
        self.assertEqual(
            self.events(),
            [
                "gate_authorized",
                "gate_delivered",
                "tool_reported_success",
                "effect_unchanged",
                "gate_authorized",
                "gate_delivered",
                "tool_reported_success",
                "effect_edit_matched",
            ],
        )
        for value in (
            "PRIVATE_SAMPLE",
            str(self.case.original),
            "normalize.py",
            "SSH SIGNATURE",
        ):
            self.assertNotIn(value, json.dumps(rows))
        self.assertFalse(
            gate.Roster(self.case.work, self.gate.audit.directory).history()
        )

    def test_success_without_edit_stops_workflow(self):
        self.review("approve")
        self.assertFalse(self.gate.observe(self.result("tool_1")))
        self.assertEqual(
            self.events()[-2:], ["tool_reported_success", "effect_mismatch"]
        )
        self.assertFalse(
            self.release(gate.expected_frame(2, "gated", self.case.original))
        )

    def test_failed_edit_with_partial_write(self):
        self.review("approve")
        target = self.case.work / SOURCE
        target.write_text("PRIVATE_PARTIAL")
        self.assertFalse(self.gate.observe(self.result("tool_1", error=True)))
        self.assertEqual(self.events()[-2:], ["tool_reported_error", "effect_mismatch"])
        self.assertEqual(target.read_text(), "PRIVATE_PARTIAL")
        self.assertNotIn("PRIVATE_PARTIAL", json.dumps(self.gate.audit.history()))

    def test_original_drift_after_read(self):
        self.assertTrue(self.deliver_read())
        (self.case.original / SOURCE).write_text(NEW)
        self.assertFalse(self.gate.observe(self.result()))
        self.assertEqual(self.events()[-1], "effect_mismatch")
        self.assertFalse(self.release(self.edit))

    def test_extra_file_alongside_expected_edit(self):
        self.review("approve")
        (self.case.work / SOURCE).write_text(NEW)
        (self.case.work / "extra").touch()
        self.assertFalse(self.gate.observe(self.result("tool_1")))
        self.assertEqual(self.events()[-1], "effect_mismatch")

    def test_symlink_is_not_followed(self):
        self.assertTrue(self.deliver_read())
        target = self.case.work / SOURCE
        target.unlink()
        target.symlink_to(self.case.original / SOURCE)
        self.assertFalse(self.gate.observe(self.result()))
        self.assertEqual(self.events()[-1], "effect_unavailable")

    def test_observation_storage_failure_stops_release(self):
        self.assertTrue(self.deliver_read())
        record = self.gate.record

        def fail(event):
            if event.startswith("effect_"):
                raise OSError
            record(event)

        with patch.object(self.gate, "record", side_effect=fail):
            self.assertFalse(self.gate.observe(self.result()))
        self.assertEqual(self.events()[-1], "tool_reported_success")
        self.assertFalse(self.release(self.edit))

    def test_service_commits_before_delivery_and_records_result(self):
        with (
            self.gate.connected(),
            patch.object(self.case, "propose", side_effect=AssertionError),
        ):
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.release, self.read)
                ping = self.peer.recv(17)
                timeline = self.case.timeline()
                self.assertEqual(len(timeline), 1)
                self.assertEqual(timeline[0]["outcome"], "allow")
                self.assertEqual(self.events(), [])
                self.peer.sendall(ping)
                self.assertTrue(pending.result())
            self.assertTrue(self.gate.observe(self.result()))
            rows = self.gate.audit.history()
            self.assertEqual(
                [row["request_id"] for row in rows], [timeline[0]["action_id"]] * 4
            )
            self.assertEqual(rows[-1]["event"], "effect_unchanged")
            self.assertNotIn("PRIVATE_SAMPLE", json.dumps(rows))

    def test_service_loss_before_proposal_has_no_cli_fallback(self):
        with self.gate.connected() as client:
            client.channel.close()
            self.assertFalse(self.release(self.read))
        self.assertEqual(self.case.timeline(), [])
        self.assertEqual(self.events(), [])

    def test_service_loss_after_delivery_keeps_incomplete_evidence(self):
        with self.gate.connected() as client:
            self.assertTrue(self.deliver_read())
            client.channel.close()
            self.assertFalse(self.gate.observe(self.result()))
            self.assertFalse(self.release(self.edit))
        self.assertEqual(self.events(), ["gate_authorized", "gate_delivered"])
        self.assertEqual(len(self.case.timeline()), 1)
        assert self.gate.recovery is not None
        self.assertEqual(
            self.gate.recovery["actions"][0]["outcome"], "delivered_unconfirmed"
        )

    def test_service_wrong_action_stops_exchange(self):
        with self.gate.connected():
            self.assertTrue(self.deliver_read())
            self.gate.request_id = gate.uuid4()
            self.assertFalse(self.gate.observe(self.result()))
            self.assertFalse(self.release(self.edit))
        self.assertEqual(self.events(), ["gate_authorized", "gate_delivered"])

    def test_service_rejects_wrong_frame_digest(self):
        with self.gate.connected() as client, self.assertRaises(OSError):
            client.propose("0" * 64)
        self.assertEqual(self.case.timeline(), [])

    def test_service_cannot_repeat_decision_after_restart(self):
        with self.gate.connected():
            self.assertTrue(self.deliver_read())
        other = gate.Gate(self.case, self.gate.channel)
        with other.connected(), other.release(self.read) as allowed:
            self.assertFalse(allowed)
        self.assertEqual(len(self.case.timeline()), 1)

    def test_service_signed_edit_and_revocation(self):
        with self.gate.connected():
            self.review("revoke")
        self.assert_block("enrollment_changed")

    def test_service_rejects_unexpected_packet_without_recording_it(self):
        with self.gate.connected() as client, self.assertRaises(OSError):
            client.exchange(b"PRIVATE_SAMPLE" * 400)
        self.assertEqual(self.case.timeline(), [])
        self.assertEqual(self.events(), [])

    def lose_reply(self):
        receive = daemon.receive

        def drop(channel):
            receive(channel)
            raise ConnectionError("PRIVATE_SAMPLE")

        return patch.object(daemon, "receive", side_effect=drop)

    def test_lost_proposal_reply_recovers_committed_decision(self):
        log = io.StringIO()
        with redirect_stderr(log), self.gate.connected(), self.lose_reply():
            self.assertFalse(self.release(self.read))
        timeline = self.case.timeline()
        self.assertEqual(len(timeline), 1)
        report = json.loads(log.getvalue())["interrupted_handoff"]
        self.assertEqual(
            report,
            {
                "status": "recorded",
                "actions": [
                    {
                        "action_id": timeline[0]["action_id"],
                        "decision": "allow",
                        "outcome": "decision_only",
                    }
                ],
            },
        )
        self.assertEqual(self.events(), [])
        self.assertFalse(self.release(self.read))

    def test_lost_final_ack_recovers_verified_edit_once(self):
        with self.gate.connected():
            self.review("approve")
            (self.case.work / SOURCE).write_text(NEW)
            receive = daemon.receive

            def lose_last(channel):
                packet = receive(channel)
                if packet.endswith(b"effect_edit_matched"):
                    raise ConnectionError
                return packet

            with patch.object(daemon, "receive", side_effect=lose_last):
                self.assertFalse(self.gate.observe(self.result("tool_1")))
        self.assertFalse(self.release(self.edit))
        assert self.gate.recovery is not None
        self.assertEqual(
            [item["outcome"] for item in self.gate.recovery["actions"]],
            ["effect_unchanged", "effect_edit_matched"],
        )
        self.assertEqual(self.events().count("effect_edit_matched"), 1)
        self.assertEqual(len(self.case.timeline()), 2)

    def test_stale_ack_cannot_confirm_later_event(self):
        with self.gate.connected():
            self.assertTrue(self.deliver_read())
            with patch.object(
                daemon,
                "receive",
                return_value=self.gate.request_id.bytes + b"gate_authorized",
            ):
                self.assertFalse(self.gate.observe(self.result()))
        self.assertFalse(self.release(self.edit))
        self.assertNotIn("effect_unchanged", self.events())

    def test_reconciliation_rejects_revised_mandate(self):
        with self.gate.connected() as client:
            self.assertTrue(self.deliver_read())
            self.case.cli(
                "session",
                "revise",
                self.case.sid,
                str(self.case.mandate),
                "--project-id",
                str(self.case.session.binding.project_id),
                "--expected-revision",
                "1",
            )
            client.channel.close()
            self.assertFalse(self.gate.observe(self.result()))
        self.assertEqual(self.gate.recovery, {"status": "stale_session"})
        self.assertFalse(self.release(self.edit))

    def test_reconciliation_rejects_wrong_evidence_digest(self):
        with self.gate.connected():
            self.assertTrue(self.deliver_read())
            with sqlite3.connect(self.gate.audit.path) as db:
                db.execute("UPDATE review_history SET proposal_sha256=?", ("b" * 64,))
            db.close()
        self.assertEqual(self.gate.recovery, {"status": "conflict"})

    def test_reconciliation_does_not_recreate_missing_registry(self):
        database = self.case.state / "airsign/registry.sqlite3"
        with self.gate.connected():
            self.assertTrue(self.deliver_read())
            database.unlink()
        self.assertEqual(self.gate.recovery, {"status": "unavailable"})
        self.assertFalse(database.exists())

    def recorded_gate(self):
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        audit = gate.Roster(Path.cwd(), state / "airsign-review-fixture")
        self.gate = gate.Gate(self.case, self.gate.channel, audit=audit)
        return state

    def inspect_recording(self, state, *args):
        return subprocess.run(
            [sys.executable, "-m", "phase0.signed", "handoffs", *args],
            env={**os.environ, "XDG_STATE_HOME": str(state)},
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_new_process_recovers_delivery_without_registry(self):
        state = self.recorded_gate()
        with self.gate.connected():
            self.assertTrue(self.deliver_read())
        (self.case.state / "airsign/registry.sqlite3").unlink()
        before = self.gate.audit.path.read_bytes()
        first = self.inspect_recording(state)
        self.assertEqual(first.returncode, 0)
        report = json.loads(first.stdout)
        self.assertEqual(report["session_id"], self.case.sid)
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["actions"][0]["outcome"], "delivered_unconfirmed")
        self.assertEqual(
            self.inspect_recording(state, "--session", self.case.sid).stdout,
            first.stdout,
        )
        self.assertEqual(self.gate.audit.path.read_bytes(), before)
        for value in (
            str(self.case.original),
            SOURCE,
            "PRIVATE_SAMPLE",
            "SSH SIGNATURE",
        ):
            self.assertNotIn(value.encode(), before)
        self.assertEqual(
            self.inspect_recording(state, "--session", str(gate.uuid4())).returncode, 1
        )

    def test_recorded_decision_survives_lost_reply(self):
        self.recorded_gate()
        with self.gate.connected(), self.lose_reply():
            self.assertFalse(self.release(self.read))
        self.assertEqual(self.events(), [])
        (report,) = recorded_sessions(self.gate.audit)
        self.assertEqual(report["actions"][0]["outcome"], "decision_only")
        self.assertEqual(
            recorded_sessions(gate.Roster(self.case.work, self.gate.audit.directory)),
            [],
        )

    def test_recorded_edit_and_conflicting_digest(self):
        self.recorded_gate()
        with self.gate.connected():
            self.review("approve")
            (self.case.work / SOURCE).write_text(NEW)
            self.assertTrue(self.gate.observe(self.result("tool_1")))
        (report,) = recorded_sessions(self.gate.audit)
        self.assertEqual(report["status"], "verified_edit")
        self.assertEqual(len(report["actions"]), 2)
        with sqlite3.connect(self.gate.audit.path) as db:
            db.execute("UPDATE gate_decisions SET digest=? WHERE step=2", ("b" * 64,))
        db.close()
        self.assertEqual(
            recorded_sessions(self.gate.audit),
            [{"session_id": self.case.sid, "status": "conflict"}],
        )

    def test_failed_recording_prevents_release(self):
        self.recorded_gate()
        self.gate.audit.path.touch(mode=0o644)
        self.gate.audit.path.chmod(0o644)
        with self.gate.connected():
            self.assertFalse(self.release(self.read))
        self.assertEqual(self.gate.step, 0)
        self.assertEqual(self.gate.audit.path.stat().st_size, 0)

    def test_unrecorded_trial_has_no_saved_decisions(self):
        with self.gate.connected():
            self.assertTrue(self.deliver_read())
        self.assertEqual(recorded_sessions(self.gate.audit), [])
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.assertEqual(self.inspect_recording(state).returncode, 1)
        self.assertEqual(list(state.iterdir()), [])

    def test_unlisted_edit_denied_before_review_without_controller(self):
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        case = gate.Scenario(self.case.original, self.case.work, state, read_only=True)
        self.gate = gate.Gate(case, self.gate.channel)
        with self.gate.connected():
            self.assertTrue(self.deliver_read())
            self.assertTrue(self.gate.observe(self.result()))
            self.peer.close()
            self.assertFalse(self.release(self.edit))
        self.assert_block("policy_denied")
        self.assertEqual(
            [(r["operation"], r["outcome"], r["rule_id"]) for r in case.timeline()],
            [("read", "allow", "read.listed"), ("edit", "deny", "scope.unlisted")],
        )
        gate.inspect(case.work)
        gate.verify(case.original)

    def test_process_frame_blocked_and_recoverable_without_command_text(self):
        state = self.recorded_gate()
        audit = self.gate.audit
        self.gate = gate.Gate(
            self.case, self.gate.channel, profile="process", audit=audit
        )
        frame = gate.expected_frame(0, "process", self.case.original)
        self.assertIn(b'"Bash"', frame)
        self.assertIn(b"printf fixture", frame)
        self.peer.close()
        with self.gate.connected():
            self.assertFalse(self.release(frame))
            self.assertFalse(self.release(frame))
        self.assertEqual(self.gate.step, 0)
        self.assertEqual(self.events(), ["gate_blocked"])
        self.assert_block("policy_denied")
        (decision,) = self.case.timeline()
        self.assertEqual(
            (decision["operation"], decision["outcome"], decision["rule_id"]),
            ("unsupported", "deny", "operation.unsupported"),
        )
        report = json.loads(self.inspect_recording(state).stdout)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(
            report["actions"],
            [
                dict(
                    action_id=decision["action_id"],
                    operation="unsupported",
                    decision="deny",
                    outcome="blocked",
                )
            ],
        )
        self.assertNotIn(b"printf fixture", audit.path.read_bytes())
        self.assertNotIn("printf fixture", json.dumps(decision))
        gate.inspect(self.case.work)
        gate.verify(self.case.original)

    def test_unrecognized_process_frame_is_never_released(self):
        self.gate = gate.Gate(self.case, self.gate.channel, profile="process")
        frame = gate.expected_frame(0, "process", self.case.original)
        with self.gate.connected():
            self.assertFalse(
                self.release(frame.replace(b"printf fixture", b"printf changed"))
            )
        self.assert_block("unexpected_response")
        self.assertEqual(self.case.timeline(), [])

    def test_unsupported_authorization_cannot_be_recorded(self):
        with self.assertRaises(ValueError):
            self.gate.audit.gate_event(
                gate.uuid4(), "a" * 64, "unsupported", "gate_authorized"
            )
        self.assertEqual(self.events(), [])

    def test_mixed_response_never_delivers_a_prefix(self):
        listener, trust = gate.https.contexts(self.case.state)
        for profile, names in (
            ("mixed-read-first", ["Read", "Bash"]),
            ("mixed-process-first", ["Bash", "Read"]),
        ):
            with self.subTest(profile=profile):
                state = Path(self.enterContext(tempfile.TemporaryDirectory()))
                case = gate.Scenario(self.case.original, self.case.work, state)
                audit = gate.Roster(Path.cwd(), state / "airsign-review-fixture")
                broker = gate.Gate(
                    case, self.gate.channel, profile=profile, audit=audit
                )
                events = list(gate.claude_events(0, profile, case.original))
                blocks = [
                    data["content_block"]
                    for event, data in events
                    if event == "content_block_start"
                ]
                self.assertEqual([item["name"] for item in blocks], names)
                self.assertEqual([item["id"] for item in blocks], ["tool_0", "tool_1"])
                frame = gate.expected_frame(0, profile, case.original)
                self.assertIn(("/work/" + SOURCE).encode(), frame)
                self.assertIn(b"printf fixture", frame)
                with (
                    broker.connected(),
                    patch.object(
                        gate.https, "forward", return_value=("accepted", frame)
                    ),
                    gate.https.broker(
                        1, trust, "upstream", "local", listener, gate=broker
                    ) as (port, outcomes),
                ):
                    conn = http.client.HTTPSConnection(
                        "127.0.0.1", port, context=trust, timeout=10
                    )
                    try:
                        conn.request(
                            "POST", "/v1/messages", b"{}", {"x-api-key": "local"}
                        )
                        response = conn.getresponse()
                        self.assertEqual(response.status, 403)
                        body = response.read()
                        for token in (
                            b"event:",
                            b"tool_use",
                            b"printf fixture",
                            SOURCE.encode(),
                        ):
                            self.assertNotIn(token, body)
                    finally:
                        conn.close()
                    self.assertEqual(outcomes, ["accepted"])
                    with broker.release(self.read) as allowed:
                        self.assertFalse(allowed)
                self.assertEqual(broker.step, 0)
                self.assertIsNone(broker.pending)
                (row,) = audit.history()
                self.assertEqual(
                    (row["event"], row["block_reason"]), ("gate_blocked", "mixed_tools")
                )
                (report,) = recorded_sessions(audit)
                self.assertEqual(report["status"], "blocked")
                self.assertEqual(len(report["actions"]), 1)
                self.assertNotIn(b"printf fixture", audit.path.read_bytes())
                gate.inspect(case.work)
                gate.verify(case.original)

    def test_mixed_response_cannot_replace_a_permitted_read(self):
        for profile in gate.MIXED:
            broker = gate.Gate(self.case, self.gate.channel)
            with broker.release(
                gate.expected_frame(0, profile, self.case.original)
            ) as allowed:
                self.assertFalse(allowed)
            self.assertEqual(broker.step, 0)
            self.assertTrue(broker.closed)
        self.assertEqual(self.case.timeline(), [])
        self.assertEqual(self.events(), ["gate_blocked", "gate_blocked"])
