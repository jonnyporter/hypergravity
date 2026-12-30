"""Stands in for llama-server: the same arguments, the same lines, the same answers, no model.

The file that is given as a model says in JSON how it behaves, or the file beside it does. A token
is four letters long. What a place has read it knows, as the real one does.
"""

from __future__ import annotations

import json
import os
import re
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

given = dict(zip(sys.argv[1:], sys.argv[2:], strict=False))
own = Path(given["--slot-save-path"])
acts: dict = {}
for told in (given["--model"], given["--model"] + ".json"):
    try:
        acts |= json.loads(Path(told).read_text())
    except (OSError, ValueError):
        pass
read: dict[int, str] = {}
READS, WRITES = acts.get("reads", 200), 20
if (why := acts.get("no_helper")) and "--spec-draft-model" in given:
    sys.exit(why)
if control := acts.get("control"):
    with (Path(control) / "pids").open("a") as pids:
        print(os.getpid(), file=pids)


def say(state: str, **payload: object) -> None:
    print("cmd_child_to_router:state:" + json.dumps({"state": state, "payload": payload}), flush=True)


def note(what: str, asked: dict) -> None:
    with open(given["--model"] + ".asked", "a") as file:
        file.write(json.dumps({"what": what, **asked}) + "\n")


def fault(stage: str) -> None:
    how = acts.get("faults", {}).get(stage)
    if control := acts.get("control"):
        trigger = Path(control) / stage
        if trigger.exists():
            how = trigger.read_text()
            trigger.unlink()
    if how == "crash":
        os._exit(3)
    if how == "hang":
        threading.Event().wait()


class Answers(BaseHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        self.whole(200, {"chat_template": acts.get("template", "")})

    def do_POST(self) -> None:  # noqa: N802
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers["Authorization"] != "Bearer " + (own / "key").read_text().strip():
            return self.whole(401, {"error": {"message": "who are you"}})
        if place := re.match(r"/slots/(\d+)\?action=(\w+)", self.path):
            return self.place(int(place[1]), place[2], asked)
        return self.chat(asked)

    def place(self, number: int, action: str, asked: dict) -> None:
        note(action, {"id_slot": number})
        fault(action)
        assert number < int(given["--parallel"])
        file = own / asked.get("filename", "")
        if action == "erase":
            read.pop(number, None)
        elif action == "save":
            file.write_text("read:" + read.get(number, ""))
        elif acts.get("bad_restore"):
            return self.whole(200, {"n_restored": "?"})
        elif not file.read_text().startswith("read:"):
            read.pop(number, None)
            return self.whole(400, {"error": {"message": "not mine"}})
        else:
            read[number] = file.read_text().removeprefix("read:")
        self.whole(200, {"n_restored": len(read.get(number, "")) // 4})

    def chat(self, asked: dict) -> None:
        number, messages = asked["id_slot"], asked["messages"]
        note("chat" if asked.get("max_tokens") != 0 else "ahead", asked)
        whole = json.dumps([asked.get("tools"), messages])[:-2]
        total = len(whole) // 4
        if total > acts.get("room", 10**9):
            return self.whole(400, {"error": {
                "type": "exceed_context_size_error", "message": "no", "n_prompt_tokens": total,
            }})
        text = messages[-1]["content"]
        text = text.rpartition("</session>\n\n")[2] if isinstance(text, str) else ""
        if text == "bad count":
            return self.whole(400, {"error": {"type": "exceed_context_size_error", "n_prompt_tokens": "?"}})
        if text == "what did you get":
            return self.whole(400, {"error": {"message": json.dumps(asked["chat_template_kwargs"])}})
        if text == "odd":
            return self.whole(500, {"error": {"message": "It has no idea"}})
        kept = len(os.path.commonprefix([read.get(number, ""), whole])) // 4
        read[number] = whole
        speed = {
            "cache_n": kept, "prompt_n": total - kept, "prompt_ms": (total - kept) * 1000 / READS,
            "predicted_n": 0, "predicted_ms": 0, "draft_n_accepted": 0,
        }
        if asked.get("max_tokens") == 0:
            fault("ahead")
            time.sleep(acts.get("ahead", 0))
        self.send_response(200)
        self.end_headers()
        if text == "rubbish":
            self.wfile.write(b"data: {broken\n\n")
            return None
        if text == "bad speed":
            self.piece(timings={"predicted_n": ["twenty"]})
            return None
        if text == "empty stream":
            self.wfile.write(b"data: [DONE]\n\n")
            return None
        half = kept + (total - kept) // 2
        slow = acts.get("each_batch", 0)
        for done in (range(kept, total, max(1, (total - kept) // 7)) if slow else (kept, half)):
            time.sleep(slow)
            self.piece(prompt_progress={
                "total": total, "cache": kept, "processed": done, "time_ms": (done - kept) * 1000 / READS,
            })
        if asked.get("max_tokens") == 0:
            self.piece(choices=[{"delta": {}, "finish_reason": "length"}], timings=speed)
            self.wfile.write(b"data: [DONE]\n\n")
            return None
        fault("read")
        if text == "break" or (text == "break once" and not (once := Path(given["--model"] + ".once")).exists()):
            if text == "break":
                self.words("half a")
            else:
                once.write_text("")
            os._exit(3)
        if text == "forever":
            try:
                while True:
                    self.words("on and ")
                    time.sleep(0.01)
            except OSError:
                (own / "stopped").write_text("")
                return None
        if text.startswith("echo "):
            for part in (Path(given["--model"]).stem, given["--ctx-size"], text[5:]):
                self.words(part)
        elif text == "tool":
            self.piece(choices=[{"delta": {"reasoning_content": "A file."}}])
            for index, part in enumerate(['{"path": "a.py", ', '"content": "x = 1', '\\n"}']):
                call: dict = {"index": 0, "function": {"arguments": part}}
                if not index:
                    call |= {"id": "one"}
                    call["function"]["name"] = "write_file"
                self.piece(choices=[{"delta": {"tool_calls": [call]}}])
        else:
            self.words("Fine.")
        fault("write")
        self.piece(choices=[{"delta": {}, "finish_reason": "tool_calls" if text == "tool" else "stop"}],
                   timings=speed | {"predicted_n": 20, "predicted_ms": 20_000 / WRITES, "draft_n_accepted": 3})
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


# Windows has no sockets in the file system for Python, so there the helper asks for a port of this computer.
class Server(getattr(socketserver, "ThreadingUnixStreamServer", socketserver.ThreadingTCPServer)):  # type: ignore[misc]
    daemon_threads = True


def listen_to_the_helper() -> None:
    for line in sys.stdin:
        if line == "cmd_router_to_child:exit\n":
            os._exit(0)
    os._exit(1)


threading.Thread(target=listen_to_the_helper, daemon=True).start()
fault("load")
for value in (0.0, 0.5, 1.0):
    say("loading", stages=["text_model"], current="text_model", value=value)
    time.sleep(acts.get("each_step", 0))
if acts.get("damaged"):
    print("error: tensor 'x' is out of the file", file=sys.stderr)
    sys.exit(1)
if acts.get("memory"):
    print("ggml_metal: failed to allocate buffer", file=sys.stderr)
    sys.exit(1)
server = Server((given["--host"], int(given["--port"])) if "--port" in given else given["--host"], Answers)
say("ready")
server.serve_forever()
