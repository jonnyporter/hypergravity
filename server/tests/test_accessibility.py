"""Check the label of each picture button, including trailing SwiftUI closures."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_CONTROL = re.compile(r"\b(?:Button|Menu)\s*(?:\((?:[^(){}]|\([^()]*\)|\{[^{}]*\})*\)\s*)?\{")
_LABEL = re.compile(r"\s*label\s*:\s*\{")
_MODIFIER = re.compile(r"\s*\.\w+\s*[(\{]")
_PICTURE = re.compile(r"\b(?:Image|Path|Canvas|Circle|Sign|Mark|Chevron|SmallCross|[A-Z]\w*(?:Mark|Sign|Icon|Glyph|Symbol|Shape))\s*\(")


def _end(source: str, start: int) -> int:
    opening = source[start]
    closing = {"(": ")", "{": "}"}[opening]
    depth = 1
    for index in range(start + 1, len(source)):
        if source[index] == opening:
            depth += 1
        elif source[index] == closing:
            depth -= 1
            if not depth:
                return index + 1
    raise AssertionError(source[start:start + 100])


def _missing(source: str) -> list[int]:
    source = re.sub(r"(?m)^\s*#(?:if|else|endif)\b[^\n]*", lambda m: "\n" * m[0].count("\n"), source)
    source = re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*', lambda m: "\n" * m[0].count("\n"), source)
    missing = []
    for control in _CONTROL.finditer(source):
        start = control.end() - 1
        end = _end(source, start)
        if label := _LABEL.match(source, end):
            start = label.end() - 1
            end = _end(source, start)
        elif "action:" not in control[0]:
            continue
        label_body = source[start:end]
        if not _PICTURE.search(label_body):
            continue
        if re.search(r"\b(?:configuration\.label|separatorText|(?:Label|Text|MacRowText|RowText|StepSentence|SectionLabel)\s*\()", label_body):
            continue
        while modifier := _MODIFIER.match(source, end):
            end = _end(source, modifier.end() - 1)
        if ".accessibilityLabel(" not in source[start:end]:
            missing.append(source.count("\n", 0, start) + 1)
    return missing


def test_labels_belong_to_the_picture_button() -> None:
    assert _missing('Button { go() } label: { Image("go") }.help("Go")\nText("x").accessibilityLabel("Other")') == [1]
    assert _missing('Button(action: go) { BackMark() }') == [1]
    assert _missing('Menu { Text("Go") } label: { MoreSign() }') == [1]
    assert not _missing('Button { go() } label: { Image("go") }.padding(2).accessibilityLabel(title)')
    assert not _missing('Button(action: go) { HStack { BackMark(); Text("Back") } }')


def test_picture_buttons_have_spoken_labels() -> None:
    failures = []
    for directory in ("shared", "ios/Hypergravity", "mac/Hypergravity"):
        for path in sorted((ROOT / directory).rglob("*.swift")):
            for line in _missing(path.read_text()):
                failures.append(f"{path.relative_to(ROOT)}:{line}")
    assert not failures, "\n".join(failures)


def test_phone_settings_reach_custom_controls() -> None:
    buttons = (ROOT / "shared/Design/Buttons.swift").read_text()
    segments = (ROOT / "shared/Design/Rows.swift").read_text().split("struct SegmentRow", 1)[1].split("\n}", 1)[0]
    for control in (buttons, segments):
        assert "accessibilityShowBorders" in control
        assert "colorSchemeContrast" in control
        assert ".lineLimit(typeSize.isAccessibilitySize ? nil" in control
    scanner = (ROOT / "ios/Hypergravity/Views/ScanScreen.swift").read_text()
    assert "accessibilityReduceTransparency" in scanner
    assert "opaque ? 1 : " in scanner


def test_file_jump_and_proof_label_follow_display_settings() -> None:
    changes = (ROOT / "ios/Hypergravity/Views/ChangesScreens.swift").read_text()
    jump = changes.split("private func openFile(", 1)[1].split("\n}", 1)[0]
    assert "accessibilityReduceMotion" in changes
    assert "withAnimation {" not in jump
    proof = (ROOT / "shared/Transcript/ProofView.swift").read_text()
    label = proof.split("struct ProofCornerLabel", 1)[1].split("\n}", 1)[0]
    assert "HG.background.opacity" not in label


def test_resize_handles_can_be_adjusted_without_dragging() -> None:
    for path, keys in [
        ("mac/Hypergravity/Views/MainWindow.swift", ("leftArrow", "rightArrow")),
        ("shared/Terminal/TerminalDrawer.swift", ("upArrow", "downArrow")),
    ]:
        source = (ROOT / path).read_text().split("DragGesture(minimumDistance: 1", 1)[1]
        assert ".accessibilityAdjustableAction" in source, path
        for key in keys:
            assert f".onKeyPress(.{key})" in source, path


def test_phone_file_and_simulator_actions() -> None:
    changes = (ROOT / "ios/Hypergravity/Views/ChangesScreens.swift").read_text()
    row = changes.split("struct FileRow:", 1)[1].split("\n}", 1)[0]
    assert ".lineLimit(1)" not in row
    assert ".accessibilityValue(isOpen" in row
    preview = (ROOT / "ios/Hypergravity/Views/PreviewScreen.swift").read_text()
    assert ".accessibilityRepresentation" in preview
    assert "model.activate(target)" in preview
