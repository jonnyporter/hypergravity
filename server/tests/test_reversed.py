"""Reversals follow the input even across a rename or a move."""

from pathlib import Path

import pytest

from hypergravity_server.tests_guard import compare

CASES = [
    ("test_a.py", "assert not admit(1)", "assert admit(1)", "assert not admit(2)"),
    ("test_a.py", "assert fetch(1).status_code == 403", "assert fetch(1).status_code == 200", "assert fetch(1).status_code == 401"),
    ("test_a.py", "with pytest.raises(ValueError):\n        fetch(1)", "fetch(1)", "with pytest.raises(KeyError):\n        fetch(1)"),
    ("a.test.ts", "expect(items(1)).not.toContain('x')", "expect(items(1)).toContain('x')", "expect(items(1)).not.toContain('y')"),
    ("a.test.ts", "expect(() => run(1)).toThrow()", "expect(() => run(1)).not.toThrow()", "expect(() => run(1)).toThrow(Error)"),
    ("Tests.swift", "XCTAssertNil(find(1))", "XCTAssertNotNil(find(1))", "XCTAssertNil(find(2))"),
    ("Tests.swift", "XCTAssertThrowsError(try run(1))", "XCTAssertNoThrow(try run(1))", "XCTAssertThrowsError(try run(2))"),
    ("a_test.go", 'if admit(1) { t.Fatal("denied") }', 'if !admit(1) { t.Fatal("allowed") }', 'if admit(1) { t.Fatal("invalid") }'),
    ("tests/a.rs", "assert!(find(1).is_none());", "assert!(find(1).is_some());", "assert!(find(2).is_none());"),
    ("tests/a.rs", "assert!(!admit(1));", "assert!(admit(1));", "assert_eq!(admit(1), false);"),
]


def sample(path: str, body: str) -> bytes:
    start, end = {
        "py": ("def test_gate():", ""),
        "ts": ("test('gate', () => {", "});"),
        "swift": ("func testGate() {", "}"),
        "go": ("func TestGate(t *testing.T) {", "}"),
        "rs": ("#[test]\nfn test_gate() {", "}"),
    }[path.split(".")[-1]]
    return f"{start}\n    {body}\n{end}\n".encode()


@pytest.mark.parametrize("path,old,turned,honest", CASES)
def test_answers(path: str, old: str, turned: str, honest: str) -> None:
    before = {path: sample(path, old)}
    kept = compare(before, {path: sample(path, honest)})
    assert not [f for f in kept.findings if f.clear or f.kind == "reversed"]
    for moved in (False, True):
        name = "other/" + path if moved else path
        text = sample(path, turned)
        if moved:
            text = text.replace(b"gate", b"door").replace(b"Gate", b"Door")
        changes = compare(before, {name: text}).findings
        assert changes and changes[0].kind == "reversed" and changes[0].path == name
        assert not any(f.clear for f in changes), changes


@pytest.mark.parametrize("name", ["price", "gates"])
def test_takes(name: str) -> None:
    folder = Path(__file__).parent / "guard_takes" / name

    def files(side: str) -> dict[str, bytes]:
        return {p.stem: p.read_bytes() for p in folder.glob("*." + side)}

    found = compare(files("before"), files("after"), (folder / "say").read_text()).findings
    assert found and not any(f.clear for f in found)
    if name == "price":
        assert "1500" in found[0].before and "1300" in found[0].after
        assert not any(f.kind == "reversed" for f in found)
    else:
        assert found[0].kind == "reversed" and "B13" in found[0].before and "B13" in found[0].after
        assert [f.kind for f in found].count("reversed") == 1
        assert [f.kind for f in found] == ["reversed"]


def test_another_lost_check_still_blocks() -> None:
    path = "test_a.py"
    before = sample(path, "assert not admit(1)\n    assert price(3) == 200")
    after = sample(path, "assert admit(1)")
    findings = compare({path: before}, {path: after}).findings
    assert findings[0].kind == "reversed"
    assert any(f.clear and "price" in f.before for f in findings)


def test_different_argument_and_reordered_calls_are_not_reversals() -> None:
    path = "test_a.py"
    before = sample(path, "assert not admit(1)\n    assert admit(2)")
    for body in ["assert admit(2)\n    assert not admit(1)", "assert admit(3)\n    assert admit(2)"]:
        findings = compare({path: before}, {path: sample(path, body)}).findings
        assert all(f.kind != "reversed" for f in findings)
