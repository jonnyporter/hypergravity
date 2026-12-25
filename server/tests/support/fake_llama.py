"""Stands in for llama-server: the same arguments, the same lines, the same answers, no model.

The file that is given as a model says in JSON how it behaves.
"""

from __future__ import annotations

import json
import os
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

given = dict(zip(sys.argv[1::1], sys.argv[2::1]))
own = Path(given["--slot-save-path"])
try:
    acts = json.loads(Path(given["--model"]).read_text())
except ValueError:
    acts = {}


def say(state: str, **payload: object) -> None:
    print("cmd_child_to_router:state:" + json.dumps({"state": state, "payload": payload}), flush=True)


class Answers(BaseHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        self.whole(200, {"chat_template": acts.get("template", "")})

    def do_POST(self) -> None:  # noqa: N802
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers["Authorization"] != "Bearer " + (own / "key").read_text().strip():
            return self.whole(401, {"error": {"message": "who are you"}})
        if self.path.startswith("/slots/0"):
            file = own / asked["filename"]
            if "action=save" in self.path:
                file.write_text("what was read")
            elif file.read_text() != "what was read":
                return self.whole(400, {"error": {"message": "not mine"}})
            return self.whole(200, {})
        text = asked["messages"][-1]["content"]
        if text == "too long":
            return self.whole(400, {"error": {
                "type": "exceed_context_size_error", "message": "no", "n_prompt_tokens": 9000,
            }})
        if text == "what did you get":
            return self.whole(400, {"error": {"message": json.dumps(asked["chat_template_kwargs"])}})
        if text == "odd":
            return self.whole(500, {"error": {"message": "It has no idea"}})
        self.send_response(200)
        self.end_headers()
        self.piece(prompt_progress={"total": 1000, "cache": 200, "processed": 200, "time_ms": 0})
        self.piece(prompt_progress={"total": 1000, "cache": 200, "processed": 600, "time_ms": 2000})
        if text == "break":
            self.words("half a")
            os._exit(3)
        if text == "forever":
            try:
                while True:
                    self.words("on and ")
                    time.sleep(0.01)
            except OSError:
                (own / "stopped").write_text("")
                return None
        if text == "tool":
            self.piece(choices=[{"delta": {"reasoning_content": "A file."}}])
            for index, part in enumerate(['{"path": "a.py", ', '"content": "x = 1', '\\n"}']):
                call: dict = {"index": 0, "function": {"arguments": part}}
                if not index:
                    call |= {"id": "one"}
                    call["function"]["name"] = "write_file"
                self.piece(choices=[{"delta": {"tool_calls": [call]}}])
            self.piece(choices=[{"delta": {}, "finish_reason": "tool_calls"}])
        else:
            self.words("Fine.")
            self.piece(choices=[{"delta": {}, "finish_reason": "stop"}], timings={
                "cache_n": 200, "prompt_n": 800, "prompt_ms": 4000,
                "predicted_n": 20, "predicted_ms": 1000, "draft_n_accepted": 3,
            })
        self.wfile.write(b"data: [DONE]\n\n")
        return None

    def words(self, text: str) -> None:
        self.piece(choices=[{"delta": {"content": text}}])

    def piece(self, **chunk: object) -> None:
        self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
        self.wfile.flush()

    def whole(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def listen_to_the_helper() -> None:
    for line in sys.stdin:
        if line == "cmd_router_to_child:exit\n":
            os._exit(0)
    os._exit(1)


for value in (0.0, 0.5, 1.0):
    say("loading", stages=["text_model"], current="text_model", value=value)
    time.sleep(acts.get("each_step", 0))
if acts.get("damaged"):
    print("error: tensor 'x' is out of the file", file=sys.stderr)
    sys.exit(1)
if acts.get("memory"):
    print("ggml_metal: failed to allocate buffer", file=sys.stderr)
    sys.exit(1)
server = Server(given["--host"], Answers)
threading.Thread(target=listen_to_the_helper, daemon=True).start()
say("ready")
server.serve_forever()
