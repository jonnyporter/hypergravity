"""`.env`: every byte stays that nobody has changed, and what is written is read as the same by others."""

from __future__ import annotations

import io
import random

import pytest

from hypergravity_server.files import env
from hypergravity_server.files import text as texts

PEM = "-----BEGIN PRIVATE KEY-----\nMIIabc+/=\n-----END PRIVATE KEY-----"


def _lines(chance: random.Random) -> str:
    inside = "".join(chance.choice("ab1 #'\"\\$`=:/@\nü&?{};!~漢😀\t") for _ in range(chance.randrange(12)))
    quoted = {quote: quote + inside.replace(quote, "") + quote for quote in "'`"}
    bodies = ["", "3000", *quoted.values(), '"' + inside.replace('"', '\\"') + '"', inside.replace("\n", ""), '"a\\nb"']
    bodies += ["http://localhost:3000", "sk_live_51Habc"]
    whole = ["", "  ", "# Get it", "# it's \"quoted\" `x`", "broken", 'A="open', "<<<<<<< HEAD", "export X", "=x"]
    if chance.random() < 0.3:
        return chance.choice([*whole, 'C="a" b'])
    head = chance.choice(["", "", "export ", "  "]) + chance.choice(["PORT", "API_KEY", "x.y", "B_2", "Long"])
    ends = chance.choice(["", "", " # port", "  "])
    return head + chance.choice(["=", "=", " = ", ": ", "= "]) + chance.choice(bodies) + ends


def test_three_hundred_files_come_back_byte_for_byte() -> None:
    chance = random.Random(7)
    files = changed = 0
    while files < 300:
        ends = [chance.choice(["\n", "\n", "\r\n"])] if chance.random() < 0.9 else ["\n", "\r\n"]
        text = "".join(_lines(chance) + chance.choice(ends) for _ in range(chance.randrange(1, 15)))
        text = text.rstrip("\r\n") if chance.random() < 0.3 else text
        data = (b"\xef\xbb\xbf" if chance.random() < 0.2 else b"") + text.encode()
        plain, shape = texts.read(data)
        files += 1
        in_shell = chance.random() < 0.2
        before = env.read(plain, in_shell=in_shell)
        assert texts.write(env.change(plain, {}, in_shell=in_shell), shape, plain) == data
        # One value is another one now, and nothing else.
        name = chance.choice([*before.names, "NEW_ONE"])
        new = chance.choice(["other", "with space", "it's", 'say "hi"', "a#b", "$HOME", PEM, "", "ü漢"])
        try:
            after = env.change(plain, {name: new}, in_shell=in_shell)
        except env.CannotWrite:
            assert before.odd_lines or in_shell
            continue
        changed += 1
        now = env.read(after, in_shell=in_shell)
        assert now.value(name) == new
        others = [other for other in before.names if other != name]
        assert [now.value(other) for other in others] == [before.value(other) for other in others]
        old = next((entry for entry in reversed(before.entries) if entry.name == name), None)
        assert after.startswith(plain[: old.start] if old else plain)
        assert after.endswith(plain[old.end :] if old else "\n" if plain.endswith("\n") or not plain else after)
    assert changed > 250


@pytest.mark.parametrize(
    ("text", "name", "value"),
    [
        ("A=1", "A", "1"),
        ("export A = 'x y'  # why", "A", "x y"),
        ('A="x#y" # why', "A", "x#y"),
        ("A=x#y # why", "A", "x#y"),
        ("A=  # why", "A", ""),
        ('A="one\\ntwo"', "A", "one\ntwo"),
        ("A='one\\ntwo'", "A", "one\\ntwo"),
        ('A="one\ntwo"\nB=2', "A", "one\ntwo"),
        ('A="one\ntwo"\nB=2', "B", "2"),
        ("A=1\nA=2", "A", "2"),
        ("A: yes", "A", "yes"),
        ('A="say \\"hi\\""', "A", 'say "hi"'),
        ('A="open\nB=2', "B", "2"),
        ("A='C:\\dir\\'\nB='2'", "B", "2"),
        ('GOOGLE={"a": "b # c"}', "GOOGLE", '{"a": "b'),
        ("GOOGLE='{\"a\": \"b # c\"}'", "GOOGLE", '{"a": "b # c"}'),
        ("a b\nB=2", "B", "2"),
    ],
)
def test_reading(text: str, name: str, value: str) -> None:
    assert env.read(text).value(name) == value


@pytest.mark.parametrize(
    ("before", "value", "after"),
    [
        ("A=1 # why\n", "2", "A=2 # why\n"),
        ("A=1 # why\n", "two words", "A='two words' # why\n"),
        ("A= # why\n", "2", "A=2 # why\n"),
        ("A: 1\n", "", 'A: ""\n'),
        ('A="1"\n', "2", 'A="2"\n'),
        ('A="1"\n', "$x", "A='$x'\n"),
        ("A='1'\n", "it's", 'A="it\'s"\n'),
        ("A=1\r\nB=2\r\n", "3", "A=3\r\nB=2\r\n"),
        ("B=2", "1", "B=2\nA=1"),
        ("B=2\n", "1", "B=2\nA=1\n"),
        ("export B=2\n", "1", "export B=2\nexport A=1\n"),
        ("A=1\nA=2\n", "3", "A=1\nA=3\n"),
        # The line ends of a key are written as signs, or as they were written before.
        ("", PEM, 'A="' + PEM.replace("\n", "\\n") + '"\n'),
        ('A="x\ny"\n', PEM, f'A="{PEM}"\n'),
        # Another name of the file is meant as such.
        ("HOST=x\nA=1\n", "http://${HOST}/", 'HOST=x\nA="http://${HOST}/"\n'),
        ("A=1\n", "http://${HOST}/", "A='http://${HOST}/'\n"),
        # A file with values that no shell would read gets no quotes that it had not.
        ("A=1\nB=x?a&b\n", "y?c&d", "A=y?c&d\nB=x?a&b\n"),
        ("A=1\nB=2\n", "y?c&d", "A='y?c&d'\nB=2\n"),
    ],
)
def test_writing(before: str, value: str, after: str) -> None:
    plain, shape = texts.read(before.encode())
    assert texts.write(env.change(plain, {"A": value}), shape, plain).decode() == after


def test_taking_out() -> None:
    assert env.change("# one\nA=1\nB='x\ny'\nA=3\nC=4\n", {}, ["A", "B"]) == "# one\nC=4\n"
    assert env.change("B=2\nA=1", {}, ["A"]) == "B=2"
    assert env.change("A=1", {}, ["A"]) == ""


def test_what_we_write_is_read_as_the_same_by_python() -> None:
    dotenv = pytest.importorskip("dotenv")
    values = [
        "a", "a b", "it's", 'say "hi"', "a#b", "$HOME", "a\\b", "C:\\dir\\", "{'a': 1}", '{"a": "b\\nc"}', PEM, "ü 漢 😀",
        "postgres://me:p%40ss@db.example.com:5432/app?sslmode=require&x=1", "it's $5", "a\\\\b", "x=y=z", "'", '"', "100%",
    ]  # fmt: skip
    text = env.change("", {f"V{n}": value for n, value in enumerate(values)})
    read = dotenv.dotenv_values(stream=io.StringIO(text), interpolate=False)
    assert [read[f"V{n}"] for n in range(len(values))] == values


def test_what_came_along_when_it_was_copied() -> None:
    assert env.as_given("KEY", " sk_live_1\u200b\r\n") == "sk_live_1"
    assert env.as_given("KEY", 'KEY="sk_live_1"\n') == "sk_live_1"
    assert env.as_given("KEY", "OTHER=sk_live_1") == "OTHER=sk_live_1"
    assert env.as_given("KEY", PEM.replace("\n", "\\n") + "\\n") == f"{PEM}\n"
    assert env.as_given("KEY", f"\n{PEM}\n\n") == f"{PEM}\n"


def test_signs_that_no_text_has() -> None:
    for value in ("zq\0zq", "zq\x1b[31mzq", "zq\x7f"):
        with pytest.raises(env.CannotWrite) as problem:
            env.change("A=1\n", {"A": value})
        assert "zq" not in repr(problem.value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PORT", "3000"), ("DEBUG", "true"), ("AUTH_ENABLED", "false"), ("NODE_ENV", "development"),
        ("logLevel", "debug"), ("API_URL", "http://localhost:3000"), ("HOST", "0.0.0.0"), ("TIMEOUT", "2.5"),
        ("DATABASE_URL", "postgres://localhost:5432/shop"), ("REDIS_URL", "redis://127.0.0.1:6379/0"),
    ],
)  # fmt: skip
def test_harmless(name: str, value: str) -> None:
    assert env.is_harmless(name, value)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PIN", "4711"), ("DB_PASSWORD", "123456"), ("DBPASS", "1234"), ("apiKey", "12345"), ("PASSWORD", "true"),
        ("ACCOUNT", "1234"), ("PHONE", "555123"), ("userId", "12"), ("PORTAL_PWD", "production"),
        ("DATABASE_URL", "postgres://me@localhost/shop"), ("DATABASE_URL", "postgres://me:x@localhost/shop"),
        ("API_URL", "http://localhost:3000?token=x"), ("API_URL", "http://localhost.evil.com"),
        ("API_URL", "https://api.example.com"), ("API_URL", "http://localhost/hooks/a8f93kd02ls9"),
        ("NAME", "production"), ("STRIPE", "sk_live_51Habc"), ("NUMBER", "12345678"), ("X", "abc"),
        ("X", "http://localhost" + "/a" * 5000 + "!"),
    ],
)  # fmt: skip
def test_not_surely_harmless(name: str, value: str) -> None:
    assert not env.is_harmless(name, value)


def test_a_comment_shows_no_old_value() -> None:
    text = (
        "# Stripe: from https://dashboard.stripe.com/apikeys\n# STRIPE_KEY=sk_live_old1\n# password: hunter2\n"
        "# was sk_live_51HabcDEF before\n# postgres://me:x@db/a\nSTRIPE_KEY=1\n\n# far away\n\nB=2 # the second\n"
    )
    one, two = env.read(text).entries
    assert one.note == "Stripe: from https://dashboard.stripe.com/apikeys"
    assert two.note == "the second"
    assert "sk_live" not in repr(env.read("A=sk_live_1"))


def test_names_that_change_how_programs_start() -> None:
    risky = "PATH node_options PYTHONPATH BASH_ENV GIT_SSH_COMMAND DYLD_INSERT_LIBRARIES LD_PRELOAD UV_INDEX_URL"
    assert [name for name in risky.split() if not env.is_risky(name)] == []
    keys = "GIT_TOKEN SSH_PRIVATE_KEY NPM_TOKEN UV_PUBLISH_TOKEN PYTHON_VERSION STRIPE_KEY ENV PORT"
    assert [name for name in keys.split() if env.is_risky(name)] == []
    given_away = {
        "NEXT_PUBLIC_STRIPE_SECRET_KEY": "x", "VITE_DB_PASSWORD": "", "EXPO_PUBLIC_KEY": "sk_live_51H",
        "PUBLIC_API_KEY": "sk-proj-1", "REACT_APP_SUPABASE_SERVICE_ROLE_KEY": "x",
    }  # fmt: skip
    assert [name for name, value in given_away.items() if not env.is_public(name, value)] == []
    fine = {
        "NEXT_PUBLIC_STRIPE_KEY": "pk_live_51H", "VITE_API_KEY": "AIza123", "STRIPE_SECRET_KEY": "sk_live_51H",
        "VITE_PASSWORD_LOGIN": "true", "VITE_PASSWORD_LENGTH": "12", "PUBLIC_URL": "/shop",
    }  # fmt: skip
    assert [name for name, value in fine.items() if env.is_public(name, value)] == []
    assert env.may_be_new("_A1")
    assert [name for name in ("1A", "a-b", "", "A B", "A\n", "É", "A" * 300) if env.may_be_new(name)] == []


def test_a_shell_file_is_a_program() -> None:
    text = "use nix\nexport A='x'\nPATH_add bin\nexport B=$(op read x)\n[[ -f y ]] && C=1\nexport D=`cmd`\n"
    text += 'export E="$HOME/x"\n'
    known = env.read(text, in_shell=True)
    assert (known.names, known.odd_lines) == (["A", "E"], [])
    after = env.change(text, {"A": "it's `$x`", "F": "1 2"}, in_shell=True)
    assert "export A=\"it's \\`\\$x\\`\"\n" in after and after.endswith("export F='1 2'\n")
    assert env.read(after, in_shell=True).value("A") == "it's `$x`"
