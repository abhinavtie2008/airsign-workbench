"""Offline checks for withheld responses. No model or network credentials."""

import socket
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from . import gate, signed
from .fixture import fixture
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

    def review(self, mode):
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(self.release, self.read)
            self.peer.sendall(self.peer.recv(17))
            self.assertTrue(first.result())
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
            if mode != "timeout":
                self.peer.sendall(signed.sign(self.case.key, message))
            self.assertEqual(pending.result(), mode == "approve")
            self.assertFalse(self.release(self.edit))

    def test_timeout_during_review(self):
        self.review("timeout")

    def test_revoked_while_waiting(self):
        self.review("revoke")

    def test_signature_for_changed_message(self):
        self.review("alter")

    def test_wait_and_release_only_once(self):
        self.review("approve")
