"""The reader of shell commands against the real zsh and bash. Random programs start a harmless `probe` in many ways, and each
start that really happened has to be one that the judge saw, with the same words."""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from support.programs import SHELL
from hypergravity_server.stakes.walk import of_command

IS_WINDOWS = sys.platform == "win32"
# On Windows it is the one of Git, as for the agents.
BASH = str(Path(SHELL).with_name("bash.exe")) if IS_WINDOWS else "/bin/bash"
_COUNT = int(os.environ.get("STAKES_PROGRAMS", "300"))
_PROBE = """#!/bin/sh
{ printf '%s' probe; for word in "$@"; do printf '\\037%s' "$word"; done; printf '\\036'; } >> "$PROBE_LOG"
echo "w$1"
test $(( $1 % 3 )) != 0
"""


class _Writer:
    def __init__(self, seed: int, shell: str) -> None:
        self.random, self.shell, self.count = random.Random(seed), shell, 0

    def pick(self, *of: str) -> str:
        return self.random.choice(of)

    def probe(self, depth: int = 0) -> str:
        self.count += 1
        name = self.pick("probe", "probe", "probe", "\\probe", "'probe'", 'pro"be"', "p${none}robe", "$p", "${p}", "pr\\obe", "command probe", "env probe", "env A=1 probe", "time probe", "eval probe",
                         "A=1 probe", "$'pro\\x62e'", "$(echo probe)", '"$p"', "xargs probe", "nice probe", "exec probe" if depth > 90 else "probe")  # fmt: skip
        return f"{name} {self.count}" + "".join(" " + self.word(depth) for _ in range(self.random.randrange(3)))

    def word(self, depth: int = 0) -> str:
        if depth < 3 and self.random.random() < 0.2:
            inner = self.probe(depth + 2)
            return self.pick(f'"$({inner})"', f"$({inner})", f'"a$({inner})b"', f"`{inner}`" if "`" not in inner and "\\" not in inner else f"$({inner})")
        return self.pick("a", "'b c'", '"c d"', "$v", '"$v"', "${v}x", "e\\ f", "$'g\\th'", "$((v2 + 1))", "''", '"x${v:-y}"', "${none:-z}", "k=v", "--long=1", "-s", "'$v'", "\"it's\"", "a'b'\"c\"")

    def test(self, depth: int) -> str:
        return self.pick("true", "false", "[ a = a ]", "[[ a == b ]]", f"[ -n \"$({self.probe(depth + 1)})\" ]", self.probe(depth + 1), f"! {self.probe(depth + 1)}", f"{{ {self.probe(depth + 1)}; }}")

    def program(self, depth: int = 0) -> str:
        if depth > 3:
            return self.probe(depth)
        make = lambda: self.program(depth + 1)  # noqa: E731
        kind = self.random.randrange(24)
        if kind < 5:
            return self.probe(depth)
        if kind < 9:
            return f"{make()}{self.pick('; ', ' && ', ' || ', chr(10))}{make()}"
        self.count += 1
        n = self.count
        made = {
            9: lambda: f"( {make()} )", 10: lambda: f"{{ {make()}; }}", 11: lambda: f"if {self.test(depth)}; then {make()}; else {make()}; fi",
            12: lambda: f"for i in 1 'x y' $v; do {make()}; probe {n} \"$i\"; done", 13: lambda: f"while {self.test(depth)}; do {make()}; break; done",
            14: lambda: f"case {self.word()} in a) {make()};; b*|c) {make()};; *) {make()};; esac", 15: lambda: f"f{n}() {{ {make()}; probe {n} \"$1\" $#; }}; f{n} {self.word()}",
            16: lambda: f"eval '{make()}'" if "'" not in (inner := make()) else f"eval {json.dumps(inner)}" if not set("$`\\\n!") & set(inner) else inner,
            17: lambda: f"cat <<E{n} >/dev/null\nline $({self.probe(depth + 1)})\nE{n}\n", 18: lambda: f"cat <<< \"$({self.probe(depth + 1)})\" >/dev/null", 19: lambda: f"cat <({self.probe(depth + 1)}) >/dev/null",
            20: lambda: f"v={self.word(depth)}; {make()}", 21: lambda: f"{self.probe(depth)} | {self.pick('cat', 'xargs probe ' + str(n), 'while read -r l; do probe ' + str(n) + ' \"$l\"; done')}",
            22: lambda: f"echo 'probe {n} q' | {self.pick('sh', 'cat', 'bash')}", 23: lambda: f"{self.pick('sh', 'bash', 'zsh')} -c {self.pick(chr(39), chr(34))}".replace('"', "'") + f"probe {n} r; probe {n} \"$0\"' {self.word()}",
        }  # fmt: skip
        return made[kind]()


def _really(programs: list[str], shell: str, folder: Path) -> list[list[list[str]]]:
    """What each program really starts. Each one runs in a shell of its own, with a few of them at once."""
    (folder / "bin").mkdir()
    probe = folder / "bin" / "probe"
    probe.write_text(_PROBE)
    probe.chmod(0o755)
    (folder / "empty").mkdir()
    for n, text in enumerate(programs):
        (folder / f"{n}.program").write_text(text + "\n")
    place = folder.as_posix()
    start = f'''cd {place}/empty; for n in $(seq {{0}} 4 {len(programs) - 1}); do PROBE_LOG={place}/$n.log /bin/{shell} {"-f" if shell == "zsh" else "--norc"} {place}/$n.program </dev/null >/dev/null 2>&1; done; true'''
    env = {"PATH": f"{folder}/bin:/usr/bin:/bin", "p": "probe", "v": "val", "v2": "3", "HOME": str(folder / "empty")}
    if IS_WINDOWS:
        env = {**os.environ, **env, "USERPROFILE": str(folder / "empty"), "PATH": f"{folder / 'bin'};{Path(SHELL).parents[1] / 'usr' / 'bin'}"}
    running = [subprocess.Popen([BASH, "-c", start.format(first)], env=env, stdin=subprocess.DEVNULL) for first in range(4)]
    for one in running:
        assert one.wait(120) == 0
    logs = [folder / f"{n}.log" for n in range(len(programs))]
    texts = [log.read_text(errors="replace").replace(log.with_suffix(".program").as_posix(), f"/bin/{shell}") if log.exists() else "" for log in logs]  # $0
    return [[call.split("\x1f") for call in text.split("\x1e") if call] for text in texts]


@pytest.mark.parametrize("shell", ["bash"] if IS_WINDOWS else ["zsh", "bash"])
def test_every_program_that_starts_was_seen(tmp_path: Path, shell: str) -> None:
    first = int(os.environ.get("STAKES_SEED", "1"))
    programs = [_Writer(seed, shell).program() for seed in range(first, first + _COUNT)]
    seen_all = surely = 0
    missed = []
    for text, started in zip(programs, _really(programs, shell, tmp_path), strict=True):
        effects = of_command("p=probe; v=val; v2=3; " + text, tmp_path / "empty", tmp_path / "empty", shell)
        if any(fact.kind == "unclear" and fact.more != "unknown_program" for fact in effects.why):
            continue
        surely += 1
        for call in started:
            if not any(
                len(seen) >= len(call) and all(one is None or one == real for one, real in zip(seen, call, strict=False)) or None in seen and call[1] in (seen[1] if len(seen) > 1 else None, None)
                for seen in effects.commands
            ):  # fmt: skip
                missed.append((text, call, effects.commands))
            seen_all += 1
    assert not missed, len(missed)
    assert surely > _COUNT * 0.6 and seen_all > _COUNT * 0.6, (surely, seen_all)  # It has to know most of them for this to say something.
