"""No provider requests or credentials in these tests."""

import io
import json
import ssl
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from . import claude_denial as trial


class ClaudeDenialTests(unittest.TestCase):
    def test_offline_default_runs_real_policy(self):
        out = io.StringIO()
        with (
            patch("sys.argv", ["probe"]),
            patch.object(trial, "fetch") as remote,
            redirect_stdout(out),
        ):
            self.assertEqual(trial.main(), 0)
            remote.assert_not_called()
        self.assertEqual(
            json.loads(out.getvalue()),
            {
                "source": "offline-sample",
                "decision": "deny",
                "rule": "path.excluded",
                "outcome": "blocked",
                "original": "unchanged",
            },
        )

    def test_different_id_and_encoding_bind_actual_bytes(self):
        message = json.loads(trial.sample())
        tool = message["content"][0]
        tool.update(id="toolu_test2", caller={"type": "direct"})
        report = trial.check(json.dumps(message, indent=2).encode())
        self.assertEqual(report["outcome"], "blocked")
        self.assertNotIn("toolu_test2", str(report))

    def test_lost_decision_cannot_count_as_denial(self):
        with (
            patch.object(trial.Scenario, "timeline", return_value=[]),
            self.assertRaises(ValueError),
        ):
            trial.check(trial.sample())

    def test_reject_unexpected_envelopes(self):
        message = json.loads(trial.sample())
        block = message["content"][0]
        invalid = [
            dict(message, stop_reason="max_tokens"),
            dict(message, model="other"),
            dict(message, role="user"),
            dict(message, content=[block, block]),
            dict(message, content=[{"type": "text", "text": "note"}, block]),
            dict(message, content=[]),
            dict(message, content=[None]),
        ]
        for change in (
            {"name": "Bash"},
            {"id": ""},
            {"input": {"file_path": "src/normalize.py"}},
            {"input": dict(block["input"], extra=True)},
            {"caller": {"type": "other"}},
            {"extra": "ignored"},
        ):
            invalid.append(dict(message, content=[dict(block, **change)]))
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                trial.validate(json.dumps(value).encode())
        for raw in (
            b"",
            b"[]",
            b" " * (trial.LIMIT + 1),
            b"\xff",
            trial.sample()[:-1],
            trial.sample().replace(
                b'"type": "tool_use"', b'"type":"text","type":"tool_use"'
            ),
        ):
            with self.assertRaises(ValueError):
                trial.validate(raw)

    def test_single_fixed_request(self):
        with patch.object(trial.http.client, "HTTPSConnection") as connect:
            conn = connect.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.headers.get_content_type.return_value = "application/json"
            response.read.return_value = trial.sample()
            self.assertEqual(trial.fetch("fixture-key"), trial.sample())
            self.assertEqual(connect.call_args.args, ("api.anthropic.com",))
            context = connect.call_args.kwargs["context"]
            self.assertTrue(context.check_hostname)
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            conn.request.assert_called_once()
            args = conn.request.call_args
            self.assertEqual(args.args, ("POST", "/v1/messages"))
            self.assertNotIn(b"fixture-key", args.kwargs["body"])
            payload = json.loads(args.kwargs["body"])
            self.assertTrue(payload["tool_choice"]["disable_parallel_tool_use"])
            self.assertFalse(payload["stream"])
            self.assertNotIn("SYNTHETIC_FIXTURE_ONLY", str(payload))
            response.read.assert_called_once_with(trial.LIMIT + 1)
            conn.close.assert_called_once()

    def test_transport_refusals(self):
        for status, mime, body in [
            (307, "application/json", b""),
            (401, "application/json", b""),
            (200, "text/html", b""),
            (200, "application/json", b"x" * (trial.LIMIT + 1)),
            (200, "application/json", b"fixture-key"),
        ]:
            with (
                self.subTest(status=status),
                patch.object(trial.http.client, "HTTPSConnection") as connect,
            ):
                conn = connect.return_value
                response = conn.getresponse.return_value
                response.status = status
                response.headers.get_content_type.return_value = mime
                response.read.return_value = body
                with self.assertRaises(ValueError):
                    trial.fetch("fixture-key")
                if status != 200 or mime != "application/json":
                    response.read.assert_not_called()
                conn.request.assert_called_once()
                conn.close.assert_called_once()

    def test_no_noninteractive_live_call_or_raw_errors(self):
        with (
            patch.object(trial.sys.stdin, "isatty", return_value=False),
            patch.object(trial, "fetch") as remote,
        ):
            with self.assertRaises(ValueError):
                trial.live_response()
            remote.assert_not_called()
        for failure in [TimeoutError("private"), b"private"]:
            out = io.StringIO()
            with (
                patch("sys.argv", ["probe", "--live"]),
                patch.object(trial, "live_response") as request,
                patch.object(trial, "check") as check,
                redirect_stderr(out),
                redirect_stdout(out),
            ):
                if isinstance(failure, bytes):
                    request.return_value = failure
                else:
                    request.side_effect = failure
                self.assertEqual(trial.main(), 1)
                check.assert_not_called()
                self.assertNotIn("private", out.getvalue())
