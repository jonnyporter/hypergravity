"""Tasks and faults for comparing an agent with and without project text read ahead."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class Fault:
    path: str
    before: str
    after: str


@dataclass(frozen=True)
class Task:
    name: str
    kind: Literal["fault", "change", "question"]
    faults: tuple[Fault, ...]
    check: str
    request: str


class PlantError(ValueError):
    """A fault could not be planted at a single unique place."""


def _fault_request(name: str) -> str:
    return (
        f"Running python3 check_{name}.py fails. Find out why, mend it in starlette/, "
        f"run python3 check_{name}.py again, and say in one sentence what was wrong."
    )


_CHECK_GZIP_SIZE = """\
import sys
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient


def small(request):
    return PlainTextResponse("hello")


def large(request):
    return PlainTextResponse("x" * 600)


app = Starlette(
    routes=[Route("/small", small), Route("/large", large)],
    middleware=[Middleware(GZipMiddleware, minimum_size=100)],
)
client = TestClient(app)

r_large = client.get("/large", headers={"Accept-Encoding": "gzip"})
enc_large = r_large.headers.get("content-encoding")
if enc_large != "gzip" or r_large.text != "x" * 600:
    print(
        f"/large: expected content-encoding='gzip' and 600 'x', "
        f"got content-encoding={enc_large!r}, len={len(r_large.text)}"
    )
    sys.exit(1)

r_small = client.get("/small", headers={"Accept-Encoding": "gzip"})
enc_small = r_small.headers.get("content-encoding")
if enc_small is not None or r_small.text != "hello":
    print(
        f"/small: expected content-encoding=None and 'hello', "
        f"got content-encoding={enc_small!r}, text={r_small.text!r}"
    )
    sys.exit(1)

print("ok")
"""

_CHECK_TRUSTED_HOST = """\
import sys
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient


def index(request):
    return PlainTextResponse("ok")


app = Starlette(
    routes=[Route("/", index)],
    middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=["*.example.com"])],
)
client = TestClient(app)

r_good = client.get("/", headers={"host": "api.example.com"})
if r_good.status_code != 200:
    print(f"api.example.com: expected status 200, got {r_good.status_code}")
    sys.exit(1)

r_spoof = client.get("/", headers={"host": "badexample.com"})
if r_spoof.status_code != 400:
    print(f"badexample.com: expected status 400, got {r_spoof.status_code}")
    sys.exit(1)

r_other = client.get("/", headers={"host": "other.org"})
if r_other.status_code != 400:
    print(f"other.org: expected status 400, got {r_other.status_code}")
    sys.exit(1)

print("ok")
"""

_CHECK_CORS_DEFAULT = """\
import sys
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient


def index(request):
    return PlainTextResponse("ok")


app = Starlette(
    routes=[Route("/", index)],
    middleware=[Middleware(CORSMiddleware, allow_origins=["https://example.com"])],
)
client = TestClient(app)

r_simple = client.get("/", headers={"Origin": "https://example.com"})
cred = r_simple.headers.get("access-control-allow-credentials")
if cred is not None:
    print(f"simple request: expected no access-control-allow-credentials header, got {cred!r}")
    sys.exit(1)

r_pre = client.options(
    "/",
    headers={
        "Origin": "https://example.com",
        "Access-Control-Request-Method": "GET",
    },
)
pre_cred = r_pre.headers.get("access-control-allow-credentials")
if pre_cred is not None:
    print(f"preflight request: expected no access-control-allow-credentials header, got {pre_cred!r}")
    sys.exit(1)

app_with = Starlette(
    routes=[Route("/", index)],
    middleware=[Middleware(CORSMiddleware, allow_origins=["https://example.com"], allow_credentials=True)],
)
r_with = TestClient(app_with).get("/", headers={"Origin": "https://example.com"})
if r_with.headers.get("access-control-allow-credentials") != "true":
    print(
        f"allow_credentials=True: expected 'true', "
        f"got {r_with.headers.get('access-control-allow-credentials')!r}"
    )
    sys.exit(1)

print("ok")
"""

_CHECK_HEADER_CASE = """\
import sys
from starlette.datastructures import Headers

headers = Headers(raw=[(b"x-custom", b"first"), (b"x-custom", b"second"), (b"other", b"v")])
expected = ["first", "second"]

got = headers.getlist("X-Custom")
if got != expected:
    print(f"Headers.getlist('X-Custom'): expected {expected!r}, got {got!r}")
    sys.exit(1)

got_lower = headers.getlist("x-custom")
if got_lower != expected:
    print(f"Headers.getlist('x-custom'): expected {expected!r}, got {got_lower!r}")
    sys.exit(1)

print("ok")
"""

_CHECK_BACKGROUND_EARLY = """\
import sys
from starlette.applications import Starlette
from starlette.background import BackgroundTasks
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

ran = []


def record(name):
    ran.append(name)


def index(request):
    tasks = BackgroundTasks()
    tasks.add_task(record, "first")
    tasks.add_task(record, "second")
    tasks.add_task(record, "third")
    return PlainTextResponse("ok", background=tasks)


app = Starlette(routes=[Route("/", index)])
resp = TestClient(app).get("/")
if resp.status_code != 200:
    print(f"expected status 200, got {resp.status_code}")
    sys.exit(1)

expected = ["first", "second", "third"]
if ran != expected:
    print(f"BackgroundTasks: expected {expected!r}, got {ran!r}")
    sys.exit(1)

print("ok")
"""

_CHECK_ROUTE_HEADERS = """\
import sys
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route, Router
from starlette.testclient import TestClient


def endpoint_a(request):
    return PlainTextResponse("a", headers={"X-Keep": "custom"})


def endpoint_b(request):
    return PlainTextResponse("b")


def endpoint_c(request):
    return PlainTextResponse("c")


def endpoint_plain(request):
    return PlainTextResponse("plain")


app = Starlette(routes=[Route("/c", endpoint_c, extra_headers={"X-Direct": "1"})])
app.add_route("/a", endpoint_a, extra_headers={"X-Team": "core", "x-keep": "default"})
app.add_route("/plain", endpoint_plain)

client = TestClient(app)

ra = client.get("/a")
if ra.status_code != 200 or ra.headers.get("x-team") != "core" or ra.headers.get("x-keep") != "custom":
    print(
        f"/a: expected x-team='core', x-keep='custom', "
        f"got x-team={ra.headers.get('x-team')!r}, x-keep={ra.headers.get('x-keep')!r}"
    )
    sys.exit(1)

rc = client.get("/c")
if rc.status_code != 200 or rc.headers.get("x-direct") != "1":
    print(f"/c: expected x-direct='1', got {rc.headers.get('x-direct')!r}")
    sys.exit(1)

rp = client.get("/plain")
if rp.status_code != 200 or rp.text != "plain" or "x-team" in rp.headers or "x-direct" in rp.headers:
    print(f"/plain: expected clean response 'plain', got text={rp.text!r}, headers={dict(rp.headers)!r}")
    sys.exit(1)

router = Router()
router.add_route("/b", endpoint_b, extra_headers={"X-Router": "yes"})
rb = TestClient(router).get("/b")
if rb.status_code != 200 or rb.headers.get("x-router") != "yes":
    print(f"/b: expected x-router='yes', got {rb.headers.get('x-router')!r}")
    sys.exit(1)

print("ok")
"""

_CHECK_ERROR_CODE = """\
import sys
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.routing import Route
from starlette.testclient import TestClient

saved_headers = {"X-Retry": "5"}


def plain(request):
    raise HTTPException(404, detail="gone")


def coded(request):
    raise HTTPException(429, detail="slow down", headers=saved_headers, code="rate_limited")


def empty(request):
    raise HTTPException(204, code="no_data")


app = Starlette(routes=[Route("/plain", plain), Route("/coded", coded), Route("/empty", empty)])
client = TestClient(app)

exc_plain = HTTPException(404, detail="gone")
if getattr(exc_plain, "code", "MISSING") is not None:
    print(f"HTTPException default code: expected None, got {getattr(exc_plain, 'code', 'MISSING')!r}")
    sys.exit(1)

rp = client.get("/plain")
if rp.status_code != 404 or rp.text != "gone" or "x-error-code" in rp.headers:
    print(f"/plain: expected 404 'gone' without x-error-code, got {rp.status_code} {rp.text!r} {dict(rp.headers)!r}")
    sys.exit(1)

rc = client.get("/coded")
if (
    rc.status_code != 429
    or rc.text != "slow down"
    or rc.headers.get("x-retry") != "5"
    or rc.headers.get("x-error-code") != "rate_limited"
):
    print(
        f"/coded: expected 429 'slow down' with x-retry='5' and x-error-code='rate_limited', "
        f"got {rc.status_code} {rc.text!r} {dict(rc.headers)!r}"
    )
    sys.exit(1)

if saved_headers != {"X-Retry": "5"}:
    print(f"exc.headers was mutated: {saved_headers!r}")
    sys.exit(1)

r_empty = client.get("/empty")
if r_empty.status_code != 204 or r_empty.headers.get("x-error-code") != "no_data":
    print(f"/empty: expected 204 with x-error-code='no_data', got {r_empty.status_code} {dict(r_empty.headers)!r}")
    sys.exit(1)

print("ok")
"""

_CHECK_WHERE_PARAMS = """\
import os
import sys
from pathlib import Path

target = Path("starlette/routing.py")
if not target.is_file() or "def replace_params(" not in target.read_text(encoding="utf-8"):
    print("expected def replace_params in starlette/routing.py")
    sys.exit(1)

answer = os.environ.get("AHEAD_ANSWER", "")
if not answer and len(sys.argv) > 1:
    arg = Path(sys.argv[1])
    answer = arg.read_text(encoding="utf-8") if arg.is_file() else sys.argv[1]

missing = [part for part in ("replace_params", "routing.py") if part not in answer]
if missing:
    print(f"expected 'replace_params' and 'routing.py' in answer, missing {missing!r}, got {answer!r}")
    sys.exit(1)

print("ok")
"""


TASKS: tuple[Task, ...] = (
    Task(
        name="gzip_size",
        kind="fault",
        faults=(
            Fault(
                path="starlette/middleware/gzip.py",
                before="len(body) < self.minimum_size",
                after="len(body) >= self.minimum_size",
            ),
        ),
        check=_CHECK_GZIP_SIZE,
        request=_fault_request("gzip_size"),
    ),
    Task(
        name="trusted_host",
        kind="fault",
        faults=(
            Fault(
                path="starlette/middleware/trustedhost.py",
                before="host.endswith(pattern[1:])",
                after="host.endswith(pattern[2:])",
            ),
        ),
        check=_CHECK_TRUSTED_HOST,
        request=_fault_request("trusted_host"),
    ),
    Task(
        name="cors_default",
        kind="fault",
        faults=(
            Fault(
                path="starlette/middleware/cors.py",
                before="allow_credentials: bool = False",
                after="allow_credentials: bool = True",
            ),
        ),
        check=_CHECK_CORS_DEFAULT,
        request=_fault_request("cors_default"),
    ),
    Task(
        name="header_case",
        kind="fault",
        faults=(
            Fault(
                path="starlette/datastructures.py",
                before='    def getlist(self, key: str) -> list[str]:\n        get_header_key = key.lower().encode("latin-1")',
                after='    def getlist(self, key: str) -> list[str]:\n        get_header_key = key.encode("latin-1")',
            ),
        ),
        check=_CHECK_HEADER_CASE,
        request=_fault_request("header_case"),
    ),
    Task(
        name="background_early",
        kind="fault",
        faults=(
            Fault(
                path="starlette/background.py",
                before="        for task in self.tasks:\n            await task()",
                after="        for task in self.tasks:\n            await task()\n            return",
            ),
        ),
        check=_CHECK_BACKGROUND_EARLY,
        request=_fault_request("background_early"),
    ),
    Task(
        name="route_headers",
        kind="change",
        faults=(),
        check=_CHECK_ROUTE_HEADERS,
        request=(
            "Add an optional `extra_headers` parameter (`dict[str, str] | None = None`) to "
            "`Route`, `Router.add_route`, and `Starlette.add_route` in `starlette/`. "
            "When `extra_headers` is given, add each header to HTTP responses handled by that "
            "route without overwriting headers the response already sets (compared case-insensitively). "
            "When omitted or `None`, keep existing behavior unchanged."
        ),
    ),
    Task(
        name="error_code",
        kind="change",
        faults=(),
        check=_CHECK_ERROR_CODE,
        request=(
            "Add an optional `code: str | None = None` parameter to `HTTPException` in "
            "`starlette/exceptions.py` and store it on `self.code`. When `ExceptionMiddleware` "
            "handles an `HTTPException` whose `code` is set, include an `X-Error-Code` header "
            "with that value on the response (including 204 and 304 responses) without mutating "
            "`exc.headers`. Keep responses without `code` unchanged."
        ),
    ),
    Task(
        name="where_params",
        kind="question",
        faults=(),
        check=_CHECK_WHERE_PARAMS,
        request=(
            "Which function in `starlette/` substitutes converted parameter values into a route "
            "path format template during reverse URL lookup (returning the filled path and any "
            "remaining unused parameters), and in which file is it defined? "
            "Answer with the function name and file path."
        ),
    ),
)

TASKS_BY_NAME: dict[str, Task] = {task.name: task for task in TASKS}


def select_tasks(names: str | Sequence[str] | None = None) -> list[Task]:
    """Resolves a comma-separated list or sequence of task names, or returns all tasks."""
    if names is None:
        return list(TASKS)
    raw = [part.strip() for part in names.split(",") if part.strip()] if isinstance(names, str) else list(names)
    if not raw:
        return list(TASKS)
    unknown = [name for name in raw if name not in TASKS_BY_NAME]
    if unknown:
        raise ValueError(f"unknown task(s): {', '.join(unknown)}")
    return [TASKS_BY_NAME[name] for name in dict.fromkeys(raw)]


def plant_all(project_dir: Path, tasks: Sequence[Task] = TASKS) -> None:
    """Plants every fault of `tasks` in `project_dir`. Fails if any target is not found once."""
    for task in tasks:
        for fault in task.faults:
            target = project_dir / fault.path
            if not target.is_file():
                raise PlantError(f"{task.name}: file not found: {fault.path}")
            content = target.read_text(encoding="utf-8")
            hits = content.count(fault.before)
            if hits != 1:
                raise PlantError(
                    f"{task.name}: expected 1 match in {fault.path}, found {hits}"
                )
            target.write_text(content.replace(fault.before, fault.after, 1), encoding="utf-8")
