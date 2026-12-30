"""Scan names, link targets and bytes, including binary resources. Never echo a match."""

import hashlib
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
# Hash individual words so this list does not itself identify anyone.
PRIVATE = {
    "628612b803c647a7de70f0306c6bbc489d8b75e6ffef150b70a1553a5a7abbeb",
    "79277f3c94ec8cbce058b714c0da743560d7a6cd2ec2bcfb71b274b87c252248",
    "40f4a5e7ca058bf630e1fff4dbed5e0e9892c107015cfd48c12ab9c3fa019617",
    "0fae56d5786cade88b348cf55a9e4a217406ff5359e517cddf9fea2bb686ea6f",
    "6de66c13b659c942fbf09614c52a9b592c9e2e4eb8f78812ec151d572df023e0",
    "f78b1bbdaafa735f1912927e79c9e160bcf40c8a86c9c1507bb4427fdfd9f452",
}
# Sample homes in translated examples and path tests, including escaped accents.
HOMES = set(b"""Example Ren Rene account alex ana bram camille carlos claire dev giulia jane kenji linuxbrew lukas
marco marek mateo me nora pieter private sam somebody someone x""".split())
WORDS = re.compile(rb"jo[a-z]{3,12}|ma[a-z]{7}|po[a-z]{4}")
PATTERNS = {
    "home": re.compile(rb"/(?:users|home)/([a-zA-Z0-9_.-]+)"),
    "windows_home": re.compile(rb"(?<![a-z])[a-z]:\\+users\\+([a-z0-9_.-]+)"),
    "account": re.compile(rb"(?<![a-f0-9])[a-f0-9]{32}(?![a-f0-9])"),
    "email": re.compile(rb"@[a-z0-9.-]+\.[a-z]{2,}\b"),
    "address": re.compile(rb"\b(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[789]\d|1[01]\d|12[0-7]))\.\d+\.\d+\b"),
    "key": re.compile(rb"-----begin (?:[a-z]+ )?private key-----\s+[a-z0-9+/]{12}|(?:sk-|ghp_|github_pat_|akia|xox[baprs]-)[\w-]{16,}"),
    "device": re.compile(rb"\b00008[a-f0-9]{3}-[a-f0-9]{16}\b|\b[a-z0-9]+-mac(?:book(?:-pro|-air)?|-mini|-studio|-pro)\b"),
    "network": re.compile(rb"[a-z0-9.-]+\.ts\.net\b|\bssid[\\\"']*\s*[:=]\s*[\\\"'][^\r\n\"']+"),
    "team": re.compile(rb"(?:development_team|team_id)\W+[a-z0-9]{10}\b"),
}


PREFIXES = {
    "home": (b"/users/", b"/home/"),
    "windows_home": (b"\\users\\",),
    "email": (b"@",),
    "address": (b"192.", b"10.", b"172.", b"100."),
    "key": (b"-----begin", b"sk-", b"ghp_", b"github_pat_", b"akia", b"xox"),
    "team": (b"development_team", b"team_id"),
    "network": (b".ts.net", b"ssid"),
    "device": (b"-mac", b"00008"),
}


# Only reviewed literals from routing tests, fake identities in document and
# URL tests, redaction bait, mock signing teams and protocol vectors. Store
# fingerprints so no secret-like string needs to appear here as an exception.
FIXTURES = set("""
0546412d61ba 1b2ba1aa2394 232337896e54 26702f5a55cf 2a39f1eedcd9 2f3777ee1aca 552354592821 63456bdaeb6d
6ea13d7ee697 784c66258c66 805ebf201c52 84b4812195ed 851b82ef28b8 8b51baea68b1 8e099943f737 9b4510131517
9fee1dbd126b a5e34e3ebc3f bb466c99efaf c3023d72d534 c5eb5a4cc76a cb5f37b47628 d2a4c7100116 d72676dfa714
d8380a69ef25 e1a9f1161456 e40ad9347080 e41d6b2fda65 ebb856cacf3b f4021a5e7475 f5047344122f f9863b6fa829
002ae9916923 08287102210b 0b56c63a4bb9 0be6cbd3c4a2 0c5f4267748a 0c8117a5df0e 1286f2078e7b 170dbc4b70f3
183d59a55d5f 1bc14a4b5f6e 1d14aeae5e68 1f65d0974b9f 218e1243f440 26c2d56d56a9 26e80505c23e 28dd5795682c
2f4ee294c32c 355ea8d4644a 36e8133d4be6 3755bd4ede5d 398d18fbb3c6 3de132cd98be 46650f5453eb 4a2d56cec36e
4e6eadcad392 5153b60d224a 5246e45ce1eb 52ceaf43dccd 5427cea9e384 553a6288cee6 595c06aad4a2 5ccbddfb8e1c
5cefac4d6633 5db577dd24bd 5ee7f232e24b 6bead517d644 78a4a5c13410 7a6bf0cad0c0 7bb9e3028318 7ddda0eafd28
80305c9bb1bb 81867055d935 83215e4eff4f 835bc502ed20 860b2dccacc2 8aad31c193b6 8e4e2c5def06 8f3284556adc
8f94b1da6c69 90724afd1ced 971c75196b3a 972601db5d33 a72990d8420b ac70ec91b30f b05af94ecb73 b38d2f5399f2
c4e615da3aec c7287db612fa cd29c5ac348a d0a43f6f4219 def69b6d0a4d e595ebe4d15a efeb21ce0904 f07e819315df
f4d446f51f78 f840b7c19920 ff5838ced1b3
009eb6a4ac41 056e877a5801 066a0c349c98 090804adb5c9 0c22538a62c6 0ef0260169f5 1944fd1cd9a3 1bd2268e43ce
1f8643e88e77 2078540d5052 221df437bc4f 255132802e95 27a51ead99d9 280b5434cc6c 2ad58143c2c8 2bf4f4037676
2eb6c6020c22 30ca95d868a1 31b3f6aa4be3 35b71abe1e8a 3654456d42a7 3a53d112644e 3be3ae510422 3e0360f9e7a5
476e505e153e 4e0989f71e4a 5415a45be3fb 56788c588dd0 57b014d7b481 5c78e382fd30 5db4e9ee00af 5e5760cf959e
600bad913d3a 638c12606034 671051c0bcfd 7049659399fd 71e53d3fe208 784ca93f9100 7a4093e33578 7a7062ee9207
80f4204671db 814cc890b770 81ce41b0a08a 84d6f338c764 853d60a8b054 8841c2397d5a 892c58b27365 8c9cf1fa247c
99f2bf24c2f5 9ad205b8083d 9b21de11b07d 9c7c0715e0ba 9ca870ebe12a 9e6e4f325ab5 a7307d934ea7 adba522277b8
b0ab27ecb6f4 b1ab300e2965 b315f8878913 b335ea286cd4 b343855258e3 b5552fef6849 bdc36bdcccc6 bdfc69bcb3b9
be44b0caca41 bf5a9a36ece9 bfa1e18ade69 c1e44b9c0625 c65c5e57cd6f c667a4bb6d64 c84f50304a6c cda935b720e4
d71efd592021 d7291006709e dcbd45ae523d dd680f1dc565 e15f33c0e43f e3014423e679 e4e7ff8fe9fa e9f23325254b
ede5f9c8f105 ee70464b4bd9 ef13157919f7 efcb21946e55 f0ad5e7b175e f1b89e5df9d3 f21d1de58005 f28797b67efb
38b950c09249 e89a81ebf792
3094dc215a3f 403dd45c5e49 ff25d2389ab7
725b4c892984 77412bfe4a73 96ad4cc42109 ae519627e0cc b561751746c6 ea3b51fc1de2
""".split())

# Public BANKING77 links contain a key-like substring. The other matches are
# deliberate redaction bait, invalid URLs, sample homes and the fictional
# Harbor project. Check the entire line, including case, in the named file.
# Editing even one byte or copying a line to a new file requires fresh review.
REVIEWED_LINES = {
    "engines/perigee-hip/bench/PERIGEE-BENCH.md": {"06733f6221b16103", "0869354b32255b0a", "e67957b2a097163a"},
    "engines/perigee-hip/bench/PERIGEE-RESULTS.md": {"55d4c4e4ba658345"},
    "hands/rust/examples/test_window.rs": {"9bfb50d8a360893c"},
    "mac/Tests/OfflineDictationTests.swift": {"71fb3d64bb3aef25"},
    "server/tests/test_agent_programs.py": {"103aa1fdf02c22d6"},
    "server/tests/test_on_linux.py": {"1c40fbfe72596dd3", "d560a3eb9dfaef32"},
    "tests/Tests/SharedTests/GetModelTests.swift": {"522fbb822fbaec81"},
    "windows/dev/scenes/project.js": {"244e64a0e54f423d", "4af35adc0a48d995"},
    "windows/dev/scenes/settings.js": {"7ef0917da2d49c56"},
    "windows/src-tauri/src/desktop/mod.rs": {"8dff0b3f3033fa77"},
    "windows/src-tauri/src/desktop/preview_rules.rs": {"600289d65bdf344c", "933fd00cc3cede38"},
    "windows/tests/links.test.ts": {"b10e6ea5b238065a"},
    "windows/tests/quoted-paths.test.ts": {"87cf6ed47557ca0c"},
    "windows/tests/sandbox.test.ts": {"f42476eb73543182"},
}

NEWLINE = b"\n"
HEX = bytes.maketrans(b"abcdef0123456789", b"0" * 16)


def findings(name: str, data: bytes) -> list[str]:
    lower = data.lower()
    errors = []
    for word in set(WORDS.findall(lower)):
        if hashlib.sha256(word).hexdigest() in PRIVATE and (hit := re.search(rb"(?<![a-z])" + word + rb"(?![a-z])", lower)):
            errors.append(f"{name}:{lower.count(NEWLINE, 0, hit.start()) + 1} private name")
    for kind, pattern in PATTERNS.items():
        if kind == "account":
            if b"0" * 32 not in lower.translate(HEX):
                continue
        elif not any(prefix in lower for prefix in PREFIXES[kind]):
            continue
        for match in pattern.finditer(lower):
            value = match[0]
            if name.startswith("relay/src/") and name.endswith(".test.ts") and value == b"0123456789abcdef" * 2:
                continue  # Fixed proof suffix shared by the mock rooms.
            if name == "server/tests/support/stakes/steps.jsonl" and value == b"acme." + b"ts.net":
                continue  # Fictional organization in multilingual permission prompts.
            if kind == "device" and value == b"sams-macbook-pro":
                continue  # Fictional hostname used throughout the API examples.
            if kind == "home" and (data.startswith(b"/users/", match.start()) or data[match.start(1):match.end(1)] in HOMES):
                continue
            if kind == "windows_home" and match[1] in HOMES | {b"ada", b"alice", b"jo", b"nobody", b"robin", b"sam"}:
                continue  # Windows process and path fixtures use case-insensitive home names.
            if kind == "email" and (re.search(rb"[@.]example(?:\.(?:com|net|org|invalid|jp|fr|com.br))?$", value) or value.endswith((b".test", b".png", b".md"))):
                continue
            if kind == "email":
                local = re.search(rb"[a-z0-9._+-]+\Z", lower[max(0, match.start()-64):match.start()])
                # Source control identity and random compressed icon bytes.
                if not local or value == b"@oovra.local" or (name.endswith(".png") and len(local[0]) <= 2):
                    continue
                value = local[0] + value
            if kind == "address" and value in (b"192.168.1.24", b"100.64.0.0", b"192.168.0.0", b"10.0.0.0", b"172.16.0.0"):
                continue  # Pairing prompt sample, carrier NAT range, and the ranges of home networks.
            if kind == "address" and any(int(part) > 255 for part in value.split(b".")):
                continue  # A version of Windows.
            if "test" in name.lower() and hashlib.sha256(value).hexdigest()[:12] in FIXTURES:
                continue
            if name in REVIEWED_LINES:
                start = data.rfind(NEWLINE, 0, match.start()) + 1
                end = data.find(NEWLINE, match.end())
                line = data[start:end if end >= 0 else None].rstrip(b"\r")
                if hashlib.sha256(line).hexdigest()[:16] in REVIEWED_LINES[name]:
                    continue
            errors.append(f"{name}:{lower.count(NEWLINE, 0, match.start()) + 1} {kind}")
    return errors


def files() -> list[bytes]:
    result = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True)
    if result.returncode == 0:
        return result.stdout.split(b"\0")[:-1]
    # A build snapshot may have a dangling worktree pointer. Check the entire
    # snapshot in that case, including files that Git would normally ignore.
    if (ROOT / ".git").is_dir():
        result.check_returncode()
    entries = []
    for folder, dirs, names in os.walk(ROOT, onerror=raise_error):
        base = Path(folder)
        for name in dirs.copy():
            if (base / name).is_symlink():
                names.append(name)
                dirs.remove(name)
            elif name in {".git", ".build", ".venv", "__pycache__", "node_modules"}:
                dirs.remove(name)
        entries.extend(os.fsencode((base / n).relative_to(ROOT)) for n in names if n != ".git")
    return entries


def raise_error(error: OSError) -> None:
    raise error


def scan() -> list[str]:
    errors = []
    for entry in files():
        name = os.fsdecode(entry)
        path = ROOT / name
        if not os.path.lexists(path):
            continue  # Taken away, and Git hears of it with the next commit.
        data = os.readlink(path).encode() if path.is_symlink() else path.read_bytes()
        errors.extend(findings(name, entry + b" " + data))
    return errors


if __name__ == "__main__":
    problems = scan()
    print("\n".join(problems))
    raise SystemExit(bool(problems))
