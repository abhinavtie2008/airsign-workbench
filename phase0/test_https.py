"""Offline checks for the loopback HTTPS trial."""

import http.client
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import combined, https
from .provider import provider


class HttpsTests(unittest.TestCase):
    def test_local_ticket_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            listener, trust = https.contexts(Path(tmp))
            with (
                patch.object(https, "forward") as send,
                https.broker(1, trust, "upstream", "local", listener) as (
                    port,
                    outcomes,
                ),
            ):
                for path, tickets, extra, body in (
                    ("/v1/messages", [], {}, b"{}"),
                    ("/v1/messages", ["wrong"], {}, b"{}"),
                    ("/v1/messages", ["local", "local"], {}, b"{}"),
                    ("/other", ["local"], {}, b"{}"),
                    ("/v1/messages", ["local"], {"Authorization": "other"}, b"{}"),
                    ("/v1/messages", ["local"], {}, b"local"),
                    ("/v1/messages", ["local"], {"Content-Length": "1"}, b"{}"),
                ):
                    conn = http.client.HTTPSConnection(
                        "127.0.0.1", port, context=trust, timeout=3
                    )
                    try:
                        conn.putrequest("POST", path)
                        for ticket in tickets:
                            conn.putheader("x-api-key", ticket)
                        for name, value in extra.items():
                            conn.putheader(name, value)
                        conn.putheader("Content-Length", str(len(body)))
                        conn.endheaders(body)
                        self.assertEqual(conn.getresponse().status, 403)
                    finally:
                        conn.close()
                self.assertEqual(outcomes, [])
                send.assert_not_called()

    def test_certificate_required_for_ticket(self):
        with self.assertRaises(ValueError):
            combined.command(
                Path("/original"),
                Path("/work"),
                "http://127.0.0.1:1234",
                False,
                ticket="local",
            )
        with self.assertRaises(ValueError):
            with provider(Path("/original"), "combined", api_key="upstream"):
                self.fail("Credential accepted without TLS")

    def test_no_redirect_retry_or_error_body(self):
        trust = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with patch.object(http.client, "HTTPSConnection") as connect:
            conn = connect.return_value
            response = conn.getresponse.return_value
            response.status = 307
            self.assertEqual(
                https.forward(1234, trust, "upstream", b"{}"), ("upstream refused", b"")
            )
            conn.request.assert_called_once()
            response.read.assert_not_called()
            conn.close.assert_called_once()

    def test_no_key_echo_or_oversize_response(self):
        trust = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with patch.object(http.client, "HTTPSConnection") as connect:
            response = connect.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "text/event-stream"
            for data in [b"output: upstream", b"x" * (https.LIMIT + 1)]:
                response.read.return_value = data
                self.assertEqual(
                    https.forward(1234, trust, "upstream", b"{}"),
                    ("invalid response", b""),
                )
