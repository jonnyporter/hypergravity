import DeckelCore
import Foundation
import Testing

/// Two pieces of work changed the same lines, and somebody wrote what stands there now.
@Suite("After a clash was sorted out")
struct LandedDecisionTests {
    struct Case: Sendable, CustomTestStringConvertible {
        var name: String
        /// What the merge has in place of the two lines, or of the two functions.
        var result: String
        /// Lines of the first piece that count as lost, and how many count as changed later. One that got something added
        /// at its end is still there.
        var missing: [String]
        var changed: Int
        var state = Arrival.State.arrived
        var testDescription: String { name }
    }

    private static let head = #"def total(items, country="us"):"#, end = #"    return round(result * rate(country), 2)"#

    static let edits = [
        Case(name: "both wishes in one version", result: "def total(items, country=\"us\", discount=0):|    return round(result * rate(country), 2) - discount", missing: [], changed: 2),
        Case(name: "only the other side", result: "def total(items, discount=0):|    return result - discount", missing: [head, end], changed: 0, state: .lost),
        Case(name: "the other side with a remark", result: "def total(items, discount=0):  # in cents|    return result - discount", missing: [head, end], changed: 0, state: .lost),
        Case(name: "one of two lines forgotten", result: "def total(items, country=\"us\", discount=0):|    return result - discount", missing: [end], changed: 1, state: .lost),
        Case(name: "names of its own", result: "def total(items, region=\"us\", rebate=0):|    return round(result * rate(region), 2) - rebate", missing: [], changed: 2),
        Case(name: "something new for both", result: "def total(items, options):|    return options.apply(result)", missing: [], changed: 1, state: .unclear),
        Case(name: "neither of them", result: "def total(items):|    return result", missing: [head, end], changed: 0, state: .lost),
    ]

    @Test("Lines that were written anew are not lost, and those that were forgotten are", arguments: edits)
    func edited(_ item: Case) async throws {
        let parts = item.result.split(separator: "|").map(String.init)
        try await check(item, """
        change() { python3 - "$1" "$2" <<'X'
        import re, sys
        text = open("src/cart.py").read()
        text = re.sub(r"<<<<<<< .*?\\n(.*?)=======\\n.*?>>>>>>> .*?\\n", lambda found: found[1], text, flags=re.S)
        text = re.sub(r"def total\\(.*", lambda found: sys.argv[1], text)
        text = re.sub(r"(    for item in items:\\n.*\\n).*", lambda found: found[1] + sys.argv[2], text)
        open("src/cart.py", "w").write(text)
        X
        }
        first() { change '\(Self.head)' '\(Self.end)'; }
        second() { change 'def total(items, discount=0):' '    return result - discount'; }
        both() { change '\(parts[0])' '\(parts[1])'; }
        """)
    }

    private static let feet = ["def feet(height):", "    return round(height * 3.28084, 2)", ""]

    static let additions = [
        Case(name: "both functions", result: "def feet(height):|    return round(height * 3.28084, 2)||def comma(text):|    return text.replace('.', ',')", missing: [], changed: 0),
        Case(name: "both functions, one line written anew", result: "def comma(text):|    return text.replace('.', ',')||def feet(height):|    return comma(round(height * 3.28084, 2))", missing: [], changed: 1),
        Case(name: "the other function, and that one changed", result: "def comma(text, sign=','):|    return text.replace('.', sign)", missing: feet, changed: 0, state: .lost),
        Case(name: "a remark and the other function", result: "# How things are written.|def comma(text):|    return text.replace('.', ',')", missing: feet, changed: 0, state: .lost),
        Case(name: "nothing", result: "", missing: feet, changed: 0, state: .lost),
    ]

    @Test("Of two new functions in the same place none is forgotten in silence", arguments: additions)
    func added(_ item: Case) async throws {
        func put(_ text: String) -> String { "print -r -- $'\(text.replacingOccurrences(of: "'", with: "\\'").replacingOccurrences(of: "|", with: "\\n"))\\n' | cat start.py - > src/format.py" }
        try await check(item, """
        first() { \(put(Self.feet.prefix(2).joined(separator: "|"))); }
        second() { \(put("def comma(text):|    return text.replace('.', ',')")); }
        both() { \(put(item.result)); }
        """, before: "print -r -- 'import os' > start.py; cp start.py src/format.py; commit 'A place for formats'")
    }

    /// Once the second piece takes main in and sorts it out, and once the merge into main itself does.
    private func check(_ item: Case, _ functions: String, before: String = "") async throws {
        let setup = try FolderFactsTests.Setup("""
        \(functions)
        \(before)
        agent agent-a; first; commit 'First'; agent agent-b; second; commit 'Second'
        main; merge agent-a
        at agent-b; git merge -q main > /dev/null || true; both; commit "Merge branch 'main' into agent-b"
        main; merge agent-b
        """)
        defer { setup.fixture.cleanup() }
        try await compare(item, setup, "agent-a", "main~1..main^2")

        let direct = try FolderFactsTests.Setup("""
        \(functions)
        \(before)
        agent agent-b; second; commit 'Second'; agent agent-a; first; commit 'First'
        main; merge agent-b; git merge -q agent-a > /dev/null || true; both; commit "Merge branch 'agent-a'"
        """)
        defer { direct.fixture.cleanup() }
        try await compare(item, direct, "agent-a", "in main itself")
        // What comes later changes nothing about it.
        try direct.run("print -r -- '# later' >> src/cart.py; commit 'Later'")
        try await compare(item, direct, "agent-a", "in main itself, and later")
    }

    private func compare(_ item: Case, _ setup: FolderFactsTests.Setup, _ branch: String, _ place: String) async throws {
        let arrival = try await setup.facts(branch).arrival
        let missing = arrival.findings.filter { $0.status == .missing }.flatMap(\.lines).filter(\.isMissing).map(\.text)
        #expect(arrival.state == item.state && missing == item.missing && arrival.changed == item.changed && arrival.missing == item.missing.count,
                "\(place): \(arrival.state), missing \(missing), changed \(arrival.changed): \(arrival.findings.map(\.reason))")
    }
}
