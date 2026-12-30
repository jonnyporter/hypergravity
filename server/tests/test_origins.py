"""Line history with real files and local repositories."""

from __future__ import annotations

import subprocess
import sys
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from statistics import median
from time import perf_counter, process_time

import pytest

from histories import Notes, limited, many, told
from support.rights import has_rights
from hypergravity_server.origins import Origins
from hypergravity_server.origins.history import Reader
from hypergravity_server.origins.lines import match, telling


def test_steps_keep_their_own_checks_and_the_edits_in_between(repo: Path, tmp_path: Path) -> None:
    db, dates = tmp_path / "history.sqlite", repo / "dates"
    start = "class Importer:\n"
    first = start + "    limit = 1970\n"
    hand = first + "    allow_negative = True\n"
    last = hand.replace("1970", "1900")
    dates.write_text(start)
    begin = save(repo, "Begin")
    with Notes(db) as notes:
        notes.wrote("a", "Use the epoch", "one", "A", "dates", start, first)
        dates.write_text(first)
        old = save(repo, "Dates")
        notes.landed("a", old, {"passed": 34})
        notes.wrote("a", "Accept older records", "two", "B", "dates", hand, last)
        assert notes.why(repo, "dates", 1, last)[0].commit == begin
        # It is not in a commit yet, so nothing was checked.
        assert [(origin.commit, origin.checks) for origin in notes.why(repo, "dates", 2, last)] == [(None, None), (old, {"passed": 34})]
        dates.write_text(last)
        new = save(repo, "Older dates")
        notes.landed("a", new, 12)
        git(repo, "reset", "--soft", begin)
        squashed = save(repo, "Dates, also older ones")
        notes.followed(old, new)
        notes.followed(new, squashed)
    assert b"allow_negative" not in db.read_bytes()
    with Notes(db) as notes:
        now, prior = notes.why(repo, "dates", 2, last)
        assert (now.message, now.worker, now.step, now.checks) == ("Accept older records", "B", "two", 12)
        assert (prior.message, prior.worker, prior.step, prior.checks) == ("Use the epoch", "A", "one", {"passed": 34})
        assert now.date and prior.date and now.commit == prior.commit == squashed
        assert notes.why(repo, "dates", 3, last)[0].kind == "hand"
        assert notes.why(repo, "dates", 2, last.replace("1900", "1800"))[0].kind == "hand"
        for line in (0, -1, 4):
            assert not notes.why(repo, "dates", line, last)
    notes.forget()
    assert not db.exists()


def test_command_moves_copies_formats_and_wraps(tmp_path: Path) -> None:
    original = "date = load(day, month)\nreturn date\n"
    other = "return zone\n"
    wrapped = "  date=load(day,\n      month)\n  return date\n"
    with Notes(tmp_path / "db") as notes:
        notes.wrote("a", "Load the date", "write", "A", "src", None, original)
        notes.wrote("b", "Use the zone", "write", "B", "dest", None, other)
        notes.wrote("c", "Move", "command", "C", "src", original, None)
        notes.wrote("c", "Move", "command", "C", "dest", other, other + original)
        notes.wrote("d", "Wrap", "format", "D", "dest", other + original, other + wrapped)
        notes.wrote("d", "Copy", "copy", "D", "copy", "", wrapped)
        notes.wrote("d", "Join", "join", "D", "dest", other + wrapped, other + original)
        assert [notes.why(tmp_path, "dest", n, other + original)[0].worker for n in (1, 2, 3)] == ["B", "A", "A"]
        # Who copied it is why it is there.
        assert [notes.why(tmp_path, "copy", n, wrapped)[0].worker for n in (1, 2, 3)] == ["D"] * 3


def test_do_not_guess_between_two_writers(tmp_path: Path) -> None:
    one = "first()\nreturn value\n"
    two = "second()\nreturn value\n"
    with Notes(tmp_path / "db") as notes:
        notes.wrote("a", "First", "one", "A", "a", None, one)
        notes.wrote("b", "Second", "two", "B", "b", None, two)
        notes.wrote("c", "Another", "three", "C", "c", None, one + two)
        assert [notes.why(tmp_path, "c", n, one + two)[0].worker for n in (1, 2, 3, 4)] == ["C"] * 4
        assert not notes.why(tmp_path, "absent", 1, "return value\n")
        # What was there before the first step is not known, but the line below it is.
        notes.wrote("d", "Below", "four", "D", "d", one, one + two)
        assert [(origin.message, origin.confidence) for origin in notes.why(tmp_path, "d", 1, one + two)] == [("Below", "around")]
        assert not notes.why(tmp_path, "c", 1, b"a\0b")


def git(repo: Path, *args: str, fail: bool = False, data: bytes | None = None) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=Harper", "-c", "user.email=h@example.org", "-c", "commit.gpgsign=false",
         "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "gc.auto=0", *args],
        cwd=repo, capture_output=True, input=data,
    )
    assert bool(result.returncode) == fail, (args, result.stderr, result.stdout)
    return result.stdout.decode().strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    return root


def save(repo: Path, subject: str, *, tracked: bool = False) -> str:
    if not tracked:
        git(repo, "add", "-A")
    git(repo, "commit", "-qam", subject)
    # All test branches are local. The latest loose ref saves a process per commit.
    head = repo / ".git" / "HEAD"
    ref = head.read_text().strip()
    return (head.parent / ref[5:]).read_text().strip() if ref.startswith("ref: ") else ref


def test_git_before_work_and_after_a_rename(repo: Path, tmp_path: Path) -> None:
    old = repo / "early.txt"
    old.write_text("def early():\n    return epoch(1969, earliest)\n")
    first = save(repo, "Handle old records (#43)\n\nThe epoch is too late.")
    with Notes(tmp_path / "db") as notes:
        start = old.read_text()
        added = start + "def load(date):\n    return read(date)\n"
        notes.wrote("a", "Load each day", "w", "A", old.name, start, added)
        old.write_text(added)
        second = save(repo, "Read dates")
        notes.landed("a", second, ["ok"])
        # No file of Windows can have a tab in its name.
        new = old.rename(repo / ("renamed with a déjà vu" if sys.platform == "win32" else "renamed with a\ttab"))
        new.write_text(added.replace("date", "day").replace("    ", "  "))
        save(repo, "Rename it")
        notes.prepare(repo)
        why = notes.why(repo, new.name, 2, new.read_bytes())[0]
        assert why.commit == first and why.author == "Harper" and why.worker is None
        assert why.pull_request == 43 and why.message and why.message.endswith("The epoch is too late.")
        for line in (3, 4):
            who = notes.why(repo, new.name, line, new.read_bytes())[0]
            assert (who.commit, who.worker, who.checks) == (second, "A", ["ok"])


def test_conflict_and_both_parents(repo: Path, tmp_path: Path) -> None:
    path = repo / "fee.txt"
    start = "fee = 0\n"
    path.write_text(start)
    save(repo, "Free")
    with Notes(tmp_path / "db") as notes:
        for branch, value in (("branch", 1), ("main", 2)):
            git(repo, "switch", *(["-c"] if value == 1 else []), branch)
            new = f"fee = {value}\nfrom_{branch}()\n"
            path.write_text(new)
            notes.wrote(branch, "Set a fee", "w", branch, path.name, start, new)
            notes.landed(branch, save(repo, "Set the fee"), 1)
        git(repo, "merge", "--no-edit", "branch", fail=True)
        assert "<<<<<<<" in path.read_text()
        path.write_text("fee = 3\nfrom_main()\nfrom_branch()\n")
        merge = save(repo, "Combine both fees")
        actual = [notes.why(repo, path.name, i, path.read_text())[0] for i in range(1, 4)]
        assert actual[0].commit == merge and actual[0].kind == "git" and actual[0].author == "Harper"
        assert [item.worker for item in actual] == [None, "main", "branch"]


def test_plain_cherry_pick_and_both_reverts(repo: Path, tmp_path: Path) -> None:
    path = repo / "cost"
    base = "rate = 1\n"
    path.write_text(base)
    initial = save(repo, "Initial rate")
    git(repo, "switch", "-c", "rates")
    final = "rate = 6\n"
    path.write_text(final)
    with Notes(tmp_path / "db") as notes:
        notes.wrote("a", "Charge more", "w", "A", "cost", base, final)
        original = save(repo, "Raise the rate")
        notes.landed("a", original, 2)
        git(repo, "switch", "main")
        (repo / "other").write_text("other file\n")
        save(repo, "Unrelated")
        git(repo, "cherry-pick", original)
        picked = git(repo, "rev-parse", "HEAD")
        assert picked != original
        assert notes.why(repo, "cost", 1, final)[0].worker == "A"
        git(repo, "revert", "--no-edit", "HEAD")
        notes.prepare(repo)
        assert notes.why(repo, "cost", 1, base)[0].commit == initial
        git(repo, "revert", "--no-edit", "HEAD")
        notes.prepare(repo)
        who = notes.why(repo, "cost", 1, final)[0]
        assert (who.worker, who.commit, who.checks) == ("A", picked, 2)


def test_what_a_person_did_before_the_step_that_found_it(tmp_path: Path) -> None:
    """The step only renames the file. It did not move the line that somebody changed by hand in there."""
    before = "def total(orders):\n    return sum(orders, tax)\n"
    after = before.replace("sum(orders, tax)", "sum(orders, tax, rounding)")
    with Notes(tmp_path / "db") as notes:
        notes.wrote("a", "Sum the orders", "1", "A", "x", None, before)
        notes.wrote("a", "Rename the file", "2", "A", "x", after, None)
        notes.wrote("a", "Rename the file", "2", "A", "y", None, after)
        assert notes.why(tmp_path, "y", 1, after)[0].message == "Sum the orders"
        assert notes.why(tmp_path, "y", 2, after)[0].kind == "hand"


def test_a_new_name_is_not_another_function(tmp_path: Path) -> None:
    named = "def load(day):\n    return day\n\n\nfirst = load(1)\nlast = load(31)\n"
    renamed = named.replace("load", "read_day")
    used = renamed.replace("= read_day", "= read_month")
    with Notes(tmp_path / "db") as notes:
        notes.wrote("a", "Load the days", "1", "A", "x", None, named)
        notes.wrote("b", "Better names", "1", "B", "x", named, renamed)
        assert [notes.why(tmp_path, "x", n, renamed)[0].worker for n in (1, 5, 6)] == ["A"] * 3
        notes.wrote("b", "Whole months", "2", "C", "x", renamed, used)
        assert [notes.why(tmp_path, "x", n, used)[0].worker for n in (1, 5, 6)] == ["A", "C", "C"]
        # A value or a type that is replaced everywhere is not a new name, but a word that is a keyword elsewhere can be one.
        for text, was, is_now, worker in [
            ("def run(func):\n    func = wrap(func)\n    return func(1)\n", "func", "task", "A"),
            ("def load(day=None):\n    if day is None:\n        return None\n", "None", "MISSING", "B"),
            ("let name: string = first\nlet other: string = last\n", "string", "String", "B"),
        ]:
            changed = text.replace(was, is_now)
            notes.wrote("a", "Write it", "1", "A", was, None, text)
            notes.wrote("b", "Change it", "1", "B", was, text, changed)
            assert notes.why(tmp_path, was, 1, changed)[0].worker == notes.why(tmp_path, was, 2, changed)[0].worker == worker


_HASH = "from hashlib import md5\n\n\ndef name(text):\n    return md5(text).hexdigest()\n"
_HTTP = "def start():\n    port = 80\n    return port\n\n\ndef check():\n    return ok\n"
_PRICE = "def total(price):\n    tax = price * 0.08\n    return price + tax\n"
_SHIPPING = _PRICE.replace("    return", "    shipping = 5\n    return")
_TRACE = "    client.trace_mode()\n"
_USERS = "def test_users(client):\n    start = open_session()\n    client.accept(json)\n" + _TRACE + "    assert client.get(users)\n"
_ORDERS = "def test_orders(client):\n    start = open_session()\n    client.accept(json)\n    assert client.get(orders)\n    assert currency(start)\n"
_TRACED = _ORDERS.replace("    assert client", _TRACE + "    assert client")
_CHECKS = "def user(user):\n    if not user.active:\n        audit(denied)\n        return 1\n\n\ndef order(order):\n    if not order.paid:\n        audit(denied)\n        return 2\n"
_AUDIT = "        audit(denied)\n"
_SERVERS = "".join(f'[[servers]]\nport = 8080\nname = "{name}"\n' for name in ("staging", "production"))
_READ = "func read(path) {\n\tdata, err := load(path)\n\tif err != nil {\n\t\treturn nil, err\n\t}\n}\n"
_WRITE = "func write(path, text) {\n\terr := save(path, text)\n\tif err != nil {\n\t\treturn err\n\t}\n}\n"


@pytest.mark.parametrize(
    "story, path, line, reasons",
    [
        # The space between two words counts, and all others don't.
        ([("", "Begin", {"x": 'button(title, "Login", wide)\n'}), ("A", "Two words", {"x": 'button(title, "Log in", wide)\n'}), ("A", "lands", {}),
          ("", "Spaces", {"x": '  button( title,"Log  in",wide ) \n'})], "x", 1, ["Two words", "Begin"]),
        # Another function is no new name for the old one.
        ([("", "Hash", {"x": _HASH}), ("A", "Safer", {"x": _HASH.replace("md5", "sha256")}), ("", "Go on", {})], "x", 5, ["Safer", "Hash"]),
        # Squashed when the branch below had moved on, and one short line is all of it.
        ([("", "Begin", {"x": _HTTP}), ("A", "Use HTTPS", {"x": _HTTP.replace("80", "443")}), ("", "Check", {"x": _HTTP.replace("ok", "well")}),
          ("read", "", {}), ("", "Squashed (#12)", {"x": _HTTP.replace("80", "443").replace("ok", "well")})], "x", 2, ["Use HTTPS", "Begin"]),
        # Somebody changed another line between the steps of two sessions.
        ([("", "Begin", {"x": _PRICE}), ("A", "Shipping", {"x": _SHIPPING}), ("put", "", {"x": _SHIPPING.replace("0.08", "0.1")}),
          ("B", "Discount", {"x": _SHIPPING.replace("0.08", "0.1") + "discount = 2\n"}), ("A", "lands", {})], "x", 3, ["Shipping"]),
        # Two wrote the same, and the work of the first one was taken.
        ([("", "Begin", {"x": _HTTP}), ("A", "Use HTTPS", {"x": _HTTP.replace("80", "443")}), ("put", "", {"x": _HTTP}),
          ("B", "Try it", {"x": _HTTP.replace("80", "443")}), ("A", "lands", {})], "x", 2, ["Use HTTPS", "Begin"]),
        # Short lines that changed places are not each other.
        ([("", "Begin", {"x": "import app.io\n"}), ("", "See", {"x": "import app.ui\nimport app.io\n"}),
          ("", "Keep", {"x": "import app.ui\nimport app.io\nimport app.db\n"}), ("A", "Sort", {"x": "import app.db\nimport app.io\nimport app.ui\n"}),
          ("", "Sorted", {})], "x", 1, ["Keep"]),
        # A file that says the same as another one, which came long before.
        ([("A", "Users", {"x": _USERS}), ("A", "lands", {}), ("", "Orders", {"y": _USERS})], "y", 1, ["Orders", "Users"]),
        # The first three lines of the copy stand in both tests.
        ([("", "Users", {"x": _USERS}), ("", "Orders", {"x": _USERS + _ORDERS}), ("", "Trace", {"x": _USERS + _TRACED}),
          ("", "Refunds", {"y": _TRACED.replace("test_orders", "test_refunds")})], "y", 2, ["Refunds", "Orders"]),
        # Only the second of two equal lines came back.
        ([("", "Users", {"x": _CHECKS[:_CHECKS.index("def order")]}), ("", "Orders", {"x": _CHECKS}), ("", "Quiet", {"x": _CHECKS.replace(_AUDIT, "")}),
          ("", "Again\n\nThis reverts commit {}.", {"x": "return 1".join([_CHECKS.split("return 1")[0].replace(_AUDIT, ""), _CHECKS.split("return 1")[1]])})],
         "x", 8, ["Orders"]),
        # The last entry got a comma because another one followed.
        ([("", "Begin", {"x": '{\n  "staging": 30\n}\n'}), ("A", "Production", {"x": '{\n  "staging": 30,\n  "production": 60\n}\n'}), ("A", "lands", {})],
         "x", 2, ["Begin"]),
        # The new entry is a whole one, and not the end of one and the beginning of the next.
        ([("", "Begin", {"x": _SERVERS}), ("A", "Backup", {"x": _SERVERS.replace("[[", "[[servers]]\nport = 8080\nname = \"backup\"\n[[", 2)[40:]}),
          ("A", "lands", {})], "x", 5, ["Begin"]),
        # Every function has such a line, so it is not the one that went.
        ([("", "Read", {"x": _READ + _PRICE}), ("A", "Write", {"x": _PRICE + _WRITE}), ("A", "lands", {})], "x", 6, ["Write"]),
        # What one session wrote came to the other one with a merge.
        ([("", "Begin", {"x": _PRICE}), ("A", "Shipping", {"x": _SHIPPING}), ("put", "", {"x": _PRICE}), ("B", "Discount", {"x": _PRICE + "discount = 2\n"}),
          ("put", "", {"x": _SHIPPING + "discount = 2\n"}), ("B", "More", {"x": _SHIPPING + "discount = 3\n"}), ("", "All", {})], "x", 3, ["Shipping"]),
        # Squashed, with a commit by hand between the work of two sessions.
        ([("", "Begin", {"x": _PRICE}), ("A", "Shipping", {"x": _SHIPPING}), ("A", "lands", {}), ("", "Tax", {"x": _SHIPPING.replace("0.08", "0.1")}),
          ("B", "Discount", {"x": _SHIPPING.replace("0.08", "0.1") + "discount = 2\n"}), ("B", "lands", {}), ("back", "3", {}),
          ("", "Squashed (#12)", {"x": _SHIPPING.replace("0.08", "0.1") + "discount = 2\n"})], "x", 3, ["Shipping"]),
        # The file has another name when the change is taken back.
        ([("", "Begin", {"x": _PRICE}), ("", "Shipping", {"x": _SHIPPING}), ("", "No shipping", {"x": _PRICE}), ("name", "y", {"x": _PRICE}),
          ("", "Again\n\nThis reverts commit {1}.", {"y": _SHIPPING})], "y", 3, ["Shipping"]),
        # A person puts a line somewhere else before it is committed.
        ([("", "Begin", {"x": _PRICE + "done = True\n"}), ("A", "Limit", {"x": "limit = highest(price)\n" + _PRICE + "done = True\n"}),
          ("put", "", {"x": _PRICE + "done = True\nlimit = highest(price)\n"}), ("A", "lands", {})], "x", 5, ["Limit"]),
    ],
)  # fmt: skip
def test_stories(repo: Path, tmp_path: Path, story: list[tuple[str, str, dict[str, str]]], path: str, line: int, reasons: list[str]) -> None:
    """Without a name in front it is a commit. `A` and `B` are sessions, and their work can land. `put` changes files, and nobody notes it."""
    done: list[str] = []
    with Notes(tmp_path / "db") as notes:
        for who, message, files in story:
            for name, text in files.items():
                file = repo / name
                if who in ("A", "B"):
                    notes.wrote(who, message, "1", who, name, file.read_text() if file.exists() else None, text)
                file.write_text(text)
            if who == "back":
                git(repo, "reset", "-q", "--hard", f"HEAD~{message}")
            elif who == "name":
                git(repo, "mv", *files, message)
                done.append(save(repo, "Another name"))
            elif not who or message == "lands":
                done.append(save(repo, message.format(*reversed(done))))
                if who:
                    notes.landed(who, done[-1])
            elif who == "read":
                assert notes.prepare(repo)
        found = notes.why(repo, path, line, (repo / path).read_text())
        assert [(origin.message or "").split("\n")[0] for origin in found or []] == reasons


def test_what_a_formatter_does_and_what_it_never_does() -> None:
    def is_same(old: str, new: str) -> bool:
        before, after = old.encode().split(b"\n"), new.encode().split(b"\n")
        [links] = match([(0, (0, before, 0, after))], lambda _: (before, after))
        return all(link and link[1] for link, line in zip(links, after) if telling(line))

    for old, new in [
        ("found = first_value or other_value", "found = (\n    first_value\n    or other_value\n)"), ("load(first_value)", "load(\n    first_value,\n)"),
        ("from orders import first_value, other_value", "from orders import (\n    first_value,\n    other_value,\n)"),
        ("found = (first_value)\nother = second_value", "found = first_value\n\nother = second_value"),
        ("found = load<Order>(first_value)", "found = load<Order>(\n  first_value,\n);"), ("title = 'Ada Lovelace'", 'title = "Ada Lovelace"'),
        ("names.map(name => name.first_letter)", "names.map((name) => name.first_letter)"),
        ("found = is_open ? first_value : other_value", "found = is_open ? (\n  first_value\n) : (\n  other_value\n)"),
        ("def load(first_value):\n    return first_value + 1", "def load(other_value):\n    return other_value + 1"),
    ]:  # fmt: skip
        assert is_same(old, new) and is_same(new, old)
    for old, new in [
        ("execute(query, (user_id))", "execute(query, (user_id,))"), ("text = pattern % (user_id)", "text = pattern % (user_id,)"),
        ("return (member or coupon) and not expired", "return member or (\n    coupon and not expired\n)"),
        ("load((first_value, other_value))", "load(\n    first_value, other_value\n)"),
        ("found = price * (amount + shipping)", "found = (\n    price * amount + shipping\n)"),
        ("found = '/users/${user_id}'", "found = `/users/${user_id}`"), ("echo '$HOME_FOLDER'", 'echo "$HOME_FOLDER"'),
        ("MODE=production; start_server", "MODE=production start_server"), (".card .is_active {", ".card.is_active {"),
        # None of these is a new name for something.
        ("const width = Math.floor(raw_width)\nconst height = Math.floor(raw_height)", "const width = Math.ceil(raw_width)\nconst height = Math.ceil(raw_height)"),
        ('<a href="http://docs.org">\n<a href="http://help.org">', '<a href="https://docs.org">\n<a href="https://help.org">'),
        ("for (var first = 0; first < size; first++) {\nfor (var other = 0; other < size; other++) {",
         "for (let first = 0; first < size; first++) {\nfor (let other = 0; other < size; other++) {"),
        ("user.on_trial = False\nother.on_trial = False", "user.is_active = False\nother.is_active = False"),
    ]:  # fmt: skip
        assert not is_same(old, new) and not is_same(new, old)


def test_after_a_restart_and_a_change_by_hand(repo: Path, tmp_path: Path) -> None:
    """All that is known then is that the file is another one. What did not change keeps its reason."""
    first = "total = 0\nfor order in orders:\n    total += order.price\n"
    second = first + "print(total)\n"
    third = "import orders\n" + second
    (repo / "x").write_text(first)
    start = save(repo, "Count")
    with Notes(tmp_path / "db") as notes:
        notes.wrote("a", "Print it", "1", "A", "x", first, second)
    with Notes(tmp_path / "db") as notes:
        notes.wrote("a", "And the end", "2", "A", "x", third, third + "exit(0)\n")
        found = [notes.why(repo, "x", n, third + "exit(0)\n")[0] for n in range(1, 7)]
        assert [(origin.kind, origin.message) for origin in found] == [
            ("hand", None), ("git", "Count"), ("git", "Count"), ("git", "Count"), ("step", "Print it"), ("step", "And the end")]  # fmt: skip
        assert found[1].commit == start


def test_nothing_that_may_be_secret_is_kept(tmp_path: Path) -> None:
    db = tmp_path / "db"
    hidden = ["Use the password hunter2 for it", "The key is sk-proj-abcdefghij0123456789", "Log in at https://sam:s3cret@example.org/x",
              "a" * 1990 + " AKIAIOSFODNN7EXAMPLE", "TOKEN=8f14e45fceea167a5a36dedd4bea2543 and go"]  # fmt: skip
    with Notes(db) as notes:
        text = ""
        for number, message in enumerate(hidden):
            before, text = text, text + f"line_{number} = {number}\n"
            notes.wrote("a", message, message, "A", "x", before, text)
            found = notes.why(tmp_path, "x", number + 1, text)[0]
            assert found.is_held_back and found.message is None and found.worker == "A" and found.date and not found.step
        notes.landed("a", "0" * 40, {"told": hidden[1]})
        notes.wrote("a", "Set it up", "1", "A", "config/.env", None, "NAME=value\n")
        assert notes.why(tmp_path, "config/.env", 1, "NAME=value\n") == []
        notes.wrote("b", "Add the password field to the login page", "1", "B", "y", None, "field = Password()\n")
        assert notes.why(tmp_path, "y", 1, "field = Password()\n")[0].message == "Add the password field to the login page"
        kept = db.read_bytes()
        assert not any(word in kept for word in (b"hunter2", b"sk-proj", b"s3cret", b"AKIA", b"8f14e45f", b".env"))
        assert has_rights(db, 0o600)
        notes.forget("b")
        assert b"login page" not in db.read_bytes()
        found = notes.why(tmp_path, "y", 1, "field = Password()\n")[0]
        assert found.message is None and found.worker == "B" and not found.is_held_back


def test_nobody_waits_for_a_long_history(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / "x").write_text("one = 1\n")
    first = save(repo, "One")
    monkeypatch.setattr("hypergravity_server.origins._PATIENCE", 0)
    with Origins(tmp_path / "db") as notes:
        assert notes.why(repo, "x", 1, "one = 1\n") is None
        assert notes.prepare(repo)
        assert notes.why(repo, "x", 1, "one = 1\n")[0].commit == first


def test_a_commit_that_takes_too_long(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What is new in it is there because of it, and all others are read as always."""
    line = "total = sum(order.price for order in orders)\n"
    (repo / "x").write_text(line)
    first = save(repo, "One")
    (repo / "x").write_text(line + "print(total)\n")
    second = save(repo, "Two")

    def never_ends(*_: object) -> None:
        while True:
            pass

    monkeypatch.setattr(Reader, "_follow_copies", never_ends)
    with Origins(tmp_path / "db") as notes, limited(5):
        notes._reader(repo).read(0.1)
        assert [notes.why(repo, "x", n, line + "print(total)\n")[0].commit for n in (1, 2)] == [first, second]


def test_only_the_work_is_stopped_that_takes_too_long() -> None:
    from hypergravity_server.origins.patience import _watched

    here = contextmanager(_watched)
    with pytest.raises(TimeoutError), here(0.05):
        while True:
            pass
    # Waiting isn't work, and an error that comes too late is for nobody.
    with here(0.2):
        time.sleep(0.4)
    for _ in range(50):
        with suppress(TimeoutError), here(0.001):
            sum(range(20_000))
    assert sum(range(200_000)) == 19_999_900_000


def test_random_work() -> None:
    """The truth travels with each line, and nothing that is tested ever sees it."""
    bits, whole, broken = many(1, 12)
    assert not broken, broken
    for score in (bits, whole):
        counts = score.counts
        lines = sum(counts[verdict] for verdict in ("right", "vague", "around", "unknown", "wrong", "wrong worker", "wrong commit", "wrong around"))
        assert not counts["wrong worker"]
        assert counts["wrong"] + counts["wrong commit"] + counts["wrong around"] < lines / 200, told(score)
        assert counts["unknown"] + counts["around"] < lines / 20, told(score)


def test_a_file_that_gets_its_old_name_back(repo: Path, tmp_path: Path) -> None:
    """The names led in a circle, and the search for the source of a copy never ended."""
    block = "".join(f"    total_{name} = count(orders, {name})\n" for name in ("paid", "open", "late", "lost"))
    (repo / "orders").write_text(block)
    first = save(repo, "Count the orders")
    git(repo, "mv", "orders", "sales")
    save(repo, "Call them sales")
    git(repo, "mv", "sales", "orders")
    save(repo, "Call them orders again")
    (repo / "copy").write_text("def report(orders):\n" + block)
    last = save(repo, "Report on them")
    with Notes(tmp_path / "db") as notes, limited(3):
        assert [origin.commit for origin in notes.why(repo, "copy", 2, "def report(orders):\n" + block)] == [last, first]
        assert [origin.commit for origin in notes.why(repo, "orders", 2, block)] == [first]


def test_blocks_that_change_places(tmp_path: Path) -> None:
    """Both are put there before they are taken away, so each one leads to the other."""
    one, two = ("".join(f"{name}_{word} = load({word}, {name})\n" for word in ("day", "month", "year")) for name in ("start", "end"))
    head, tail = "import dates\n", "import times\n"
    with Notes(tmp_path / "db") as notes, limited(3):
        notes.wrote("a", "Load the start", "1", "A", "x", None, head + one)
        notes.wrote("b", "Load the end", "1", "B", "y", None, tail + two)
        for before, after in ((one, two), (two, one)) * 20:
            other, now = tail + after, tail + before
            notes.wrote("c", "Swap them", "1", "C", "y", other, other + before)
            notes.wrote("c", "Swap them", "1", "C", "x", head + before, head + before + after)
            notes.wrote("c", "Swap them", "1", "C", "x", head + before + after, head + after)
            notes.wrote("c", "Swap them", "1", "C", "y", other + before, now)
        assert [notes.why(tmp_path, "x", n, head + one)[0].worker for n in (1, 2, 3, 4)] == ["A"] * 4
        assert [notes.why(tmp_path, "y", n, tail + two)[0].worker for n in (1, 2, 3, 4)] == ["B"] * 4


@pytest.mark.parametrize("shape", ["equal lines", "a table", "one long line", "spaces", "a copy with changes", "brackets"])
def test_large_shapes_end_soon(repo: Path, tmp_path: Path, shape: str) -> None:
    """Files that nobody reads line by line. Nothing in here may take time that grows with the square."""
    size = 20_000
    old, new = {
        "equal lines": ("0,\n" * size, "1,\n" + "0,\n" * (size - 5) + "2,\n"),
        "a table": tuple("".join(f"{i * i * by % 7}, {i * by % 11}, {i % 13},\n" for i in range(size)) for by in (3, 5)),
        "one long line": tuple("".join(f"a{i}=b{i * by};" for i in range(100_000)) for by in (3, 5)),
        "spaces": (" " * 200_000 + "x\n", " " * 200_000 + "y\n" + "}" * 50_000 + "z\n"),
        "a copy with changes": tuple("".join(f"name_{i} = value({i}, {i % by})\n" for i in range(size)) for by in (1, 5)),
        "brackets": ("name = {\n" + "{\n},\n" * size, "other = {\n" + "},\n{\n" * size),
    }[shape]
    (repo / "a").write_text(old)
    save(repo, "Old")
    (repo / "a").write_text(new)
    (repo / "b").write_text(old)
    save(repo, "New")
    with Notes(tmp_path / "db") as notes, limited(6):
        notes.prepare(repo)
        found = notes.why(repo, "b", 2, old)
        if shape == "a copy with changes":
            assert [origin.message for origin in found] == ["Old"]
        notes.wrote("a", "Step", "1", "A", "a", new, old)
        notes.wrote("a", "Step", "2", "A", "b", old, None)
        for line in (1, 3, old.count("\n")):
            notes.why(repo, "a", line, old)


def test_large_file(repo: Path, tmp_path: Path) -> None:
    """Each of 2,000 commits really changes this file. Keep only one version in the generator."""
    db = tmp_path / "origins.sqlite"
    rows = [f"price_{i} = 100\n".encode() for i in range(5000)]
    initial = b"".join(rows)
    with subprocess.Popen(
        ["git", "-c", "pack.threads=1", "-c", "gc.auto=0", "fast-import", "--quiet", "--done"],
        cwd=repo, stdin=subprocess.PIPE,
    ) as proc:
        assert proc.stdin
        for i in range(2000):
            if i:
                rows[i] = rows[i].replace(b"100\n", b"200\n")
            content = b"".join(rows)
            proc.stdin.write(
                f"commit refs/heads/main\ncommitter Harper <h@example.org> {1700000000 + i} +0000\n"
                f"data <<END\nChange rate {i}\nEND\nM 100644 inline rates\ndata {len(content)}\n".encode()
            )
            proc.stdin.write(content)
            proc.stdin.write(b"\n")
        proc.stdin.write(b"done\n")
    assert proc.returncode == 0
    assert git(repo, "rev-list", "--count", "HEAD") == "2000"
    assert git(repo, "show", "HEAD:rates") == content.decode().strip()
    start = git(repo, "rev-list", "--max-parents=0", "HEAD")
    with Notes(db) as notes:
        notes.wrote("a", "Set default rates", "write", "A", "rates", None, initial)
        notes.landed("a", start, 34)
    with Notes(db) as notes:
        began = perf_counter()
        notes.prepare(repo)
        elapsed = perf_counter() - began
        times, used = [], process_time()
        for line in [5000, 2000, 1, *range(1, 5001, 97)]:
            began = perf_counter()
            found = notes.why(repo, "rates", line, content)
            times.append(1000 * (perf_counter() - began))
            if 2 <= line <= 2000:
                assert found[0].message == f"Change rate {line - 1}"
            assert found[-1].worker == "A" and found[-1].checks == 34
        used, size = 1000 * (process_time() - used) / len(times), db.stat().st_size
        print(f"read in {elapsed:.1f} s, first answer {times[0]:.0f} ms, middle {median(times):.0f}, longest {max(times):.0f}, own time {used:.1f}, {size} bytes")
        # Time of its own, because others may keep the Mac busy.
        assert used < 40
        assert size <= 60 * len(rows)
