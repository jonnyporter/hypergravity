"""Keep the Swift display strings and the source catalogues together."""
from __future__ import annotations

import json
import re
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = runpy.run_path(str(ROOT / "tools/catalogues.py"))
UI = re.compile(
    r'\b(?:Text|Button|Label|Menu|Picker|Toggle|Stepper|Link|TextField|SecureField|GroupBox|'
    r'SectionLabel|MacLabel|SheetText|Section|ContentUnavailableView|ProgressView|'
    r'confirmationDialog|alert|accessibilityLabel|accessibilityHint|help|navigationTitle)'
    r'\(\s*(?:verbatim:\s*)?"([^\n"]*)'
)
LITERAL = r'"((?:[^"\\]|\\.)*)"'
CALL = re.compile(r'\btr(Plural)?\("([^"]+)", (?:[\w.]+, )?' + LITERAL + r'(?:, ' + LITERAL + ')?')
# These are typed examples, filenames, commands and instructions sent to agents.
FIXED = re.compile(
    r'\b(?:starter\w+Prompt|issuePrompt|acpArgsPlaceholder|endpoint(?:Name|URL|Model)Placeholder|'
    r'server(?:Name|URL|Args|Command|Header|Project)Placeholder|customURLPlaceholder|'
    r'allowedDomainsPlaceholder|envKeyPlaceholder|previewURLPlaceholder|filterKeyHint|'
    r'trackers(?:Server|PR)URLPlaceholder|slashCommand|branchExample|keyboardFileLabel|aboutChanges|aboutLost)\b'
)


def visible(text: str) -> bool:
    if text.startswith("https://") or text in {"docs.rs, swift.org", "example.com", "make test", "Tailscale", "Authorization",
                                                    "/opt/homebrew/bin/agent", "/path/to/project"}:
        return False
    # A single interpolation often displays a filename, a number or an existing label.
    return bool(re.search(r"[^\W\d_]", re.sub(r"\\\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)", "", text)))


def unwrapped(source: str, copy: bool, *, view: bool = False) -> list[int]:
    errors = []
    inside = False
    prompt = False
    for index, raw in enumerate(source.splitlines(), 1):
        line = raw.strip()
        if line.startswith("//"):
            continue
        if copy:
            if re.match(r"^(?:enum|extension) (?:Copy|GlanceCopy|NotificationCopy) \{$", raw):
                inside = True
            if raw == "}":
                inside = False
            if re.search(r'static let \w+.*(?:\btr(?:Plural)?\(|\b\w*Copy\.)', line):
                errors.append(index)
            if line.startswith("static func "):
                prompt = bool(re.search(r"func (starterUncommittedPrompt|issuePrompt)\(", line))
            if line == "}":
                prompt = False
            if not inside or prompt or FIXED.search(line):
                continue
            if 'Fact(id: "' in line:
                line = re.sub(r'Fact\(id: "\w+",', "Fact(", line)
            if re.search(r'\btr(?:Plural)?\(', line):
                continue
            if re.search(r'(?:static (?:let|var) \w+.*|return |-> String\?? \{ |^\s*|[?:] )"[A-Za-z]', line):
                errors.append(index)
        elif any(visible(m[1]) for m in UI.finditer(line)) or re.search(
            r'\b(?:Text|Button|Label|accessibilityLabel|help)\([^()"]*?(?<!\?)\?\s*"[A-Za-z]', line
        ):
            errors.append(index)
    if not copy:
        for match in UI.finditer(source):
            if "\n" in match[0] and visible(match[1]):
                errors.append(source.count("\n", 0, match.start()) + 1)
        if view:
            for index, line in enumerate(source.splitlines(), 1):
                if line.strip().startswith("//"):
                    continue
                for match in re.finditer(r'\b(?:title|note|heading|prompt|placeholder|withTitle):\s*"([^"]*)', line):
                    if visible(match[1]):
                        errors.append(index)
    return errors


def test_new_labels_must_go_through_copy() -> None:
    assert unwrapped('Button("Try again") {}\nText("明日")', False) == [1, 2]
    assert unwrapped('Button(\n    "New") {}', False) == [1]
    assert unwrapped('Text(open ? "Hide" : "Show")', False) == [1]
    assert unwrapped('ChoiceRow(title: "New")', False, view=True) == [1]
    assert unwrapped('extension Copy {\n static var more: String { "More" }\n}', True) == [2]
    errors = []
    for folder in ("shared", "mac/Hypergravity", "ios/Hypergravity", "ios/HypergravityWidgets"):
        for path in (ROOT / folder).rglob("*.swift"):
            copy = path.name in {"Copy.swift", "NotificationCopy.swift", "GlanceCopy.swift", "Words.swift"}
            message = "use computed tr or trPlural and add the catalogue entry" if copy else "move display text into Copy"
            for line in unwrapped(path.read_text(), copy, view="Views" in path.parts):
                errors.append(f"{path.relative_to(ROOT)}:{line} {message}")
    assert not errors, "\n".join(errors)


def test_catalogues_match_calls() -> None:
    entries = {}
    for path in TOOL["catalogues"]():
        data = json.loads(path.read_text())["strings"]
        if path.parent.name == "Resources":
            entries.update(data)
        for tag in set().union(*(entry["localizations"] for entry in data.values())) - {"en"}:
            problems = TOOL["check"](data, tag)
            assert not problems, "\n".join(problems)
    errors = []
    for folder in ("shared", "mac/Hypergravity", "ios/Hypergravity"):
        for file in (ROOT / folder).rglob("*.swift"):
            for line, text in enumerate(file.read_text().splitlines(), 1):
                for plural, key, first, second in CALL.findall(text):
                    for form in (".one", ".few", ".many", ".other") if plural else ("",):
                        en = json.loads('"' + (first if form in ("", ".one") else second) + '"')
                        unit = TOOL["unit"](entries.get(key + form, {}), "en")
                        if en != unit.get("value") or not en or key == en:
                            errors.append(f"{file.relative_to(ROOT)}:{line} update English for {key}{form}")
    assert not errors, "\n".join(errors)


def test_translator_diagnostics() -> None:
    def entry(en: str, de: str) -> dict:
        return {"comment": "button", "localizations": {
            tag: {"stringUnit": {"value": text, "state": "translated"}} for tag, text in [("en", en), ("de", de)]
        }}
    old = entry("Go {1}", "a b c d e")
    current = entry("Open {1}", "a b c d e")
    issues = TOOL["check"]({"go": current, "missing": entry("Other", "")}, "de", {"go": old})
    for reason in ["placeholders", "German button", "changed English", "missing de"]:
        assert any(reason in issue for issue in issues)


# Also inspect model, networking and speech code that supplies display text.
# These are diagnostics, model instructions, parser inputs and sample data.
NON_DISPLAY = {
    "PreviewController.swift": r"Unsupported browser command|function\(\)",
    "PreviewWebView.swift": r"WKContentWorld\.world",
    "PreviewPointerScript.swift": r"Script error|Unhandled rejection|Network error|Check the element|Unsupported preview command",
    "Copy.swift": r"starter\w+Prompt|Review my |Work on issue #",
    "Words.swift": r"aboutChanges|aboutLost|macmini",
    "Asked.swift": r"These checks failed|Go on with|has changed the same lines",
    "RunState.swift": r"static let goOn",
    "ChatScreen.swift": r"ForEach\(\[\(Copy.Transcript.labelExplore",
    "AppleModelRunner.swift": r"Give brief|Write a short",
    "CodeColors.swift": r"actor any as|as async await",
    "MadeUpFiles.swift": r"# Notes",
    "SpeechScript.swift": r'hasPrefix\("Binary files ',
    "Steps.swift": r"Command timed out",
}
DIAGNOSTIC = re.compile(
    r"APIError\.(networkError|decodingError)\(|\.untrustedServer\(|DispatchQueue\(label:|"
    r"debugDescription:|fatalError\(|precondition\(|assert\(|print\(|log\.|#selector"
)
SENTENCE = re.compile(r"[A-Z][a-z’']+ [a-z’']+")


def test_display_sentences_outside_views() -> None:
    system = set()
    for path in TOOL["catalogues"]():
        system.update(json.loads(path.read_text())["strings"])
    errors = []
    for folder in ("shared", "mac/Hypergravity", "ios/Hypergravity", "ios/HypergravityWidgets", "ios/HypergravityNotify"):
        for path in (ROOT / folder).rglob("*.swift"):
            if path.name == "Driver.swift":
                continue
            allowed = NON_DISPLAY.get(path.name)
            for number, raw in enumerate(path.read_text().splitlines(), 1):
                line = raw.strip()
                if '"' not in line or line.startswith(("//", "*")) or DIAGNOSTIC.search(line):
                    continue
                if allowed and re.search(allowed, line):
                    continue
                if re.search(r"\btr(?:Plural)?\(", line):
                    continue
                for value in re.findall(LITERAL, line.split(" // ")[0]):
                    plain = re.sub(r"\\\([^)]*\)", "X", value)
                    if not SENTENCE.search(plain) or not re.search("[A-Za-z]{3,} [a-z]{2,}", plain):
                        continue
                    if ("Intents" in path.parts or "HypergravityWidgets" in path.parts) and (
                        value.replace(r"\(.applicationName)", "$"+"{applicationName}") in system
                    ):
                        continue
                    errors.append(f"{path.relative_to(ROOT)}:{number} move display text into Copy: {value[:50]}")
    assert not errors, "\n".join(errors)
