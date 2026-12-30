"""A decision needs a field that survives a change of wording."""

import json
import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# These are replies from other programs, product names or the protocol of an older helper.
EXTERNAL = {
    ("bitbucket.py", "issue tracker"), ("lmstudio.py", "no models"), ("night_power.py", "ac power"),
    ("rules_runner.py", "disk is full"), ("work_texts.py", "add test"), ("find.py", "hugging face"),
    ("alone.py", "login item"), ("library.py", "lm studio"), ("service.py", "lm studio"), ("mac.py", "not found"),
    ("Copy.swift", "not found"), ("APIClient.swift", "not found"), ("NightCalls.swift", "not found"),
    ("perigee_hip.py", "too long"),
}
LEGACY = {
    ("ModelsWork.swift", "not responding"), ("ModelsWork.swift", "try again"),
    ("ModelsWork.swift", "timed out"), ("Steps.swift", "command timed out"),
    ("words.py", "command timed out"), ("work.py", "left out in"), ("work.py", "discarded in"),
    ("work_details.py", ". it said:"),
}

_RULE = re.compile(
    r"""(?:==|!=|\bin\s+|\.(?:contains|hasPrefix|hasSuffix|startswith|endswith|removeprefix|removesuffix|partition|split|find)\()\s*"""
    r"""["']([A-Za-z.][ A-Za-z.,:’]+)["']|["']([A-Za-z.][ A-Za-z.,:’]+)["']\s+(?:(?:not )?in\b|==|!=)"""
)


def comparisons(source: str, copy: str) -> Iterator[str]:
    for match in _RULE.finditer(source):
        text = (match[1] or match[2]).strip().lower()
        if len(text) >= 6 and " " in text and text in copy:
            yield text


def test_code_never_uses_a_sentence_as_a_flag() -> None:
    helper = ROOT / "server/hypergravity_server"
    source = json.loads((helper / "locales/en.json").read_text())
    lines = [value for value in source.values() if isinstance(value, str) and value[:1].isupper()]
    lines.extend(re.findall(r'"([A-Z][^"\n]* [^"\n]*)"', (ROOT / "shared/Design/Copy.swift").read_text()))
    copy = "\n".join(lines).lower()
    assert list(comparisons('if "Nothing asked yet" in detail:', 'nothing asked yet')) == ["nothing asked yet"]
    found = []
    for base in (helper, ROOT / "shared", ROOT / "mac/Hypergravity", ROOT / "ios/Hypergravity"):
        for path in base.rglob("*.py" if base == helper else "*.swift"):
            if "mlx_worker" in path.parts:
                continue
            content = path.read_text()
            for decision in re.findall(r"(?:==|!=)\s*(?:app_)?words\.\w+", content):
                # This only avoids printing the same message twice.
                if (path.name, decision) != ("ProjectCheckpointsView.swift", "!= words.failureMessage"):
                    found.append((path.relative_to(ROOT), decision))
            for text in comparisons(content, copy):
                if (path.name, text) not in EXTERNAL | LEGACY:
                    found.append((path.relative_to(ROOT), text))
    assert not found, found
