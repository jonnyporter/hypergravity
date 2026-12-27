"""A loopback page for builders that cannot enumerate the Mac's listeners."""

import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from hypergravity_server import cli
from hypergravity_server.work_projects import Program, WorkProjects

PROJECT = Path.home() / "project"


class Page(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        page = b"<button id='save'>Save now</button>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)


async def running(self: WorkProjects, projects: list[str] | None = None) -> list[Program]:
    if projects is not None and str(PROJECT) not in projects:
        return []
    return [Program(pid=os.getpid(), started_at="2026-01-01T00:00:00Z", seconds=1, name="Sample", command="Sample",
                    folder=str(PROJECT), project=str(PROJECT), ports=[server.server_port],
                    cpu=0, memory=0, is_agent=False, is_left_over=False, runs_away=False)]


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 0), Page) as server:
        WorkProjects.running = running
        (Path.home() / "web-port").write_text(str(server.server_port))
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            sys.exit(cli.main())
        finally:
            server.shutdown()
