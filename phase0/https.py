"""Local-only HTTPS upstream and credential separation experiment."""

import http.client
import json
import secrets
import ssl
import subprocess
import tempfile
import threading
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from . import combined, network
from .fixture import fixture, verify
from .provider import provider
from .restricted import inspect, project

LIMIT = 1024 * 1024


def contexts(directory, *, wrong_host=False):
    cert = directory / "cert.pem"
    key = directory / "server.key"
    san = "DNS:other.invalid" if wrong_host else "IP:127.0.0.1"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=fixture",
            "-addext",
            "subjectAltName=" + san,
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
        timeout=10,
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.minimum_version = ssl.TLSVersion.TLSv1_2
    server.load_cert_chain(cert, key)
    client = ssl.create_default_context(cafile=str(cert))
    return server, client


def forward(port, trust, key, body):
    # Construct the complete upstream request here. No incoming headers or URLs.
    conn = http.client.HTTPSConnection("127.0.0.1", port, context=trust, timeout=3)
    try:
        conn.request(
            "POST",
            "/v1/messages",
            body,
            {
                "Content-Type": "application/json",
                "x-api-key": key,
            },
        )
        response = conn.getresponse()
        if response.status == 403:
            return "credential denied", b""
        if (
            response.status != 200
            or response.getheader("Content-Type") != "text/event-stream"
        ):
            return "upstream refused", b""
        data = response.read(LIMIT + 1)
        if len(data) > LIMIT or key.encode() in data:
            return "invalid response", b""
        return "accepted", data
    except ssl.SSLCertVerificationError as error:
        return ("identity mismatch" if error.verify_code == 64 else "untrusted"), b""
    except (OSError, http.client.HTTPException):
        return "transport failed", b""
    finally:
        conn.close()


@contextmanager
def broker(port, trust, key, ticket, listener_tls, *, gate=None):
    outcomes = []

    class Handler(BaseHTTPRequestHandler):
        timeout = 3

        def log_message(self, *args):
            pass

        def do_POST(self):
            self.close_connection = True
            lengths = self.headers.get_all("Content-Length", [])
            if (
                self.headers.get_all("Host", [])
                != [f"127.0.0.1:{self.server.server_port}"]
                or self.path.partition("?")[0] != "/v1/messages"
                or self.headers.get_all("x-api-key", []) != [ticket]
                or "Authorization" in self.headers
                or "Transfer-Encoding" in self.headers
                or len(lengths) != 1
                or not lengths[0].isascii()
                or not lengths[0].isdigit()
                or len(lengths[0]) > 7
                or not 0 < int(lengths[0]) <= LIMIT
            ):
                self.send_error(403)
                return
            size = int(lengths[0])
            body = self.rfile.read(size)
            if len(body) != size or ticket.encode() in body:
                self.send_error(403)
                return
            if gate is not None and not gate.observe(body):
                self.send_error(403)
                return
            outcome, data = forward(port, trust, key, body)
            outcomes.append(outcome)
            if outcome != "accepted":
                self.send_error(403)
                return
            with (
                gate.release(data) if gate is not None else nullcontext(True)
            ) as allowed:
                if not allowed:
                    self.send_error(403)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(data)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.socket = listener_tls.wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(
            target=server.serve_forever, args=(0.05,), daemon=True
        )
        worker.start()
        try:
            yield server.server_port, outcomes
        finally:
            server.shutdown()
            worker.join()


def exercise(original, work, broken, case, *, gate=None):
    key = secrets.token_hex(32)
    ticket = secrets.token_hex(24)
    with tempfile.TemporaryDirectory() as tmp:
        server, trust = contexts(Path(tmp), wrong_host=case == "identity mismatch")
        if case == "untrusted":
            trust = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        supplied = secrets.token_hex(32) if case == "credential denied" else key
        profile = "combined" if gate is None else gate.profile
        with provider(original, profile, tls=server, api_key=key, denials=[]) as (
            url,
            calls,
        ):
            port = int(url.rsplit(":", 1)[1])
            local_dir = Path(tmp) / "local"
            local_dir.mkdir()
            listener_tls, _ = contexts(local_dir)
            with broker(port, trust, supplied, ticket, listener_tls, gate=gate) as (
                local,
                outcomes,
            ):
                interactive = gate is not None and gate.interactive
                args = combined.command(
                    original,
                    work,
                    f"https://127.0.0.1:{local}",
                    broken,
                    broker_cert=local_dir / "cert.pem",
                    ticket=ticket,
                    interactive=interactive,
                )
                result = combined.execute(
                    network.launch(args, local), interactive=interactive
                )
    expected = len(calls) if gate is not None else (4 if case == "accepted" else 1)
    if outcomes != [case] * expected:
        raise RuntimeError(f"Unexpected HTTPS outcomes: {outcomes}")
    return result, calls


def transport(original, work, broken):
    return exercise(original, work, broken, "accepted")


def denied(case):
    with fixture() as original:
        verify(original)
        work = original.parent / "projection"
        project(original, work)
        result, calls = exercise(original, work, True, case)
        if (
            calls
            or result.returncode != 43
            or result.stderr
            or json.loads(result.stdout) != {"provider_status": 403}
        ):
            raise RuntimeError("Expected explicit refusal before tool use")
        inspect(work)
        verify(original)
        print(f"PASS HTTPS {case} | zero accepted requests | unchanged")


if __name__ == "__main__":
    combined.trial(True, False, transport=transport)
    for reason in ("untrusted", "identity mismatch", "credential denied"):
        denied(reason)
