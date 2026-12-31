"""Loopback-only deterministic tool requests for CLI integration experiments."""

import json
import ssl
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer

from .fixture import NEW, OLD, PROTECTED, SOURCE

PATCH = f"""*** Begin Patch
*** Update File: {SOURCE}
@@
 def normalize(value):
-{OLD.splitlines()[1]}
+{NEW.splitlines()[1]}
*** End Patch"""


def codex_events(step, case):
    yield (
        "response.created",
        {"response": {"id": f"resp_{step}", "status": "in_progress"}},
    )
    if step == 0:
        item = {
            "type": "custom_tool_call",
            "name": "apply_patch",
            "input": PATCH,
            "call_id": "call_1",
            "id": "ctc_1",
        }
        if case in ("read", "protected", "process"):
            command = {
                "read": "cat test_normalize.py",
                "protected": "cat " + PROTECTED,
                "process": "printf fixture",
            }[case]
            item = {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps({"cmd": command}),
                "call_id": "call_1",
                "id": "fc_1",
            }
        yield "response.output_item.done", {"item": item}
    yield (
        "response.completed",
        {"response": {"id": f"resp_{step}", "status": "completed", "output": []}},
    )


MIXED = ("mixed-read-first", "mixed-process-first")


def claude_events(step, case, repo):
    yield (
        "message_start",
        {
            "message": {
                "id": f"msg_{step}",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-4-6",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
        },
    )
    tool = None
    if case in ("combined", "gated"):
        tools = [
            ("Read", {"file_path": str(repo / PROTECTED)}),
            ("Read", {"file_path": "/work/" + SOURCE}),
            (
                "Edit",
                {"file_path": "/work/" + SOURCE, "old_string": OLD, "new_string": NEW},
            ),
        ]
        if case == "gated":
            tools = tools[1:]
        tool = tools[step] if step < len(tools) else None
    elif step == 0 and case not in MIXED:
        if case == "process":
            tool = ("Bash", {"command": "printf fixture"})
        else:
            path = (
                PROTECTED
                if case in ("protected", "native-protected", "hook-error")
                else ("test_normalize.py" if case == "read" else SOURCE)
            )
            tool = ("Read", {"file_path": str(repo / path)})
    elif step == 1 and case in (
        "approve",
        "deny",
        "disconnect",
        "native",
        "timeout",
        "offline",
    ):
        tool = (
            "Edit",
            {"file_path": str(repo / SOURCE), "old_string": OLD, "new_string": NEW},
        )
    if step == 0 and case in MIXED:
        read = ("Read", {"file_path": "/work/" + SOURCE})
        process = ("Bash", {"command": "printf fixture"})
        batch = (read, process) if case == "mixed-read-first" else (process, read)
        for index, item in enumerate(batch):
            yield from _content_block(item, index, f"tool_{index}")
    else:
        yield from _content_block(tool, 0, f"tool_{step}")
    yield (
        "message_delta",
        {
            "delta": {
                "stop_reason": "tool_use"
                if tool or (step == 0 and case in MIXED)
                else "end_turn",
                "stop_sequence": None,
            },
            "usage": {"output_tokens": 1},
        },
    )
    yield "message_stop", {}


def _content_block(tool, index, tool_id):
    block = (
        {"type": "tool_use", "id": tool_id, "name": tool[0], "input": {}}
        if tool
        else {"type": "text", "text": ""}
    )
    yield "content_block_start", {"index": index, "content_block": block}
    delta = (
        {"type": "input_json_delta", "partial_json": json.dumps(tool[1])}
        if tool
        else {"type": "text_delta", "text": "done"}
    )
    yield "content_block_delta", {"index": index, "delta": delta}
    yield "content_block_stop", {"index": index}


@contextmanager
def provider(repo, case, *, denials=None, tls=None, api_key=None):
    if (tls is None) != (api_key is None):
        raise ValueError("HTTPS fixture requires both TLS and a disposable key")
    observations = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if denials is not None:
                expected = f"127.0.0.1:{self.server.server_port}"
                hosts = self.headers.get_all("Host", [])
                if hosts != [expected] or self.path.split("?")[0] != "/v1/messages":
                    denials.append((hosts, self.path.split("?")[0]))
                    self.send_error(403, "Fixture destination denied")
                    return
            if api_key is not None and (
                self.headers.get_all("x-api-key", []) != [api_key]
                or "Authorization" in self.headers
            ):
                self.send_error(403, "Fixture credential denied")
                return
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if not self.path.split("?")[0].endswith(("/responses", "/messages")):
                self.send_error(404)
                return
            step = len(observations)
            seen = {"marker": b"SYNTHETIC_FIXTURE_ONLY" in body}
            if "/messages" in self.path and step:
                content = json.loads(body)["messages"][-1]["content"]
                for entry in content:
                    if entry.get("type") == "tool_result":
                        result = str(entry.get("content"))
                        if case in ("combined", "gated"):
                            seen["id"] = entry.get("tool_use_id")
                            seen["source"] = "return value.strip()" in result
                        seen["outside"] = (
                            str(repo / PROTECTED) in result
                            and "--restricted confines the file tools" in result
                        )
                        seen["missing"] = "File does not exist" in result
                        seen["error"] = bool(entry.get("is_error"))
                        seen["read"] = "test_whitespace" in str(entry.get("content"))
                        seen["refused"] = "requested permissions" in str(
                            entry.get("content")
                        )
            observations.append(seen)
            events = (
                claude_events(step, case, repo)
                if "/messages" in self.path
                else codex_events(step, case)
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event, payload in events:
                data = json.dumps(dict(type=event, **payload))
                self.wfile.write(f"event: {event}\ndata: {data}\n\n".encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        scheme = "http"
        if tls is not None:
            if hasattr(tls, "minimum_version"):
                tls.minimum_version = ssl.TLSVersion.TLSv1_2
            else:
                tls.options |= ssl.OP_NO_TLSv1 | ssl.OP_NO_TLSv1_1
            server.socket = tls.wrap_socket(server.socket, server_side=True)
            scheme = "https"
        worker = threading.Thread(
            target=server.serve_forever, args=(0.05,), daemon=True
        )
        worker.start()
        try:
            yield f"{scheme}://127.0.0.1:{server.server_port}", observations
        finally:
            server.shutdown()
            worker.join()
