import Foundation
import SwiftUI
import Testing
@testable import Shared

/// Names of files in answers, in output and in the names of tests lead to those files.
@Suite struct FileSpotTests {
    @Test(arguments: [
        ("src/dates.py", FileSpot(path: "src/dates.py")), ("src/dates.py:23", FileSpot(path: "src/dates.py", line: 23)), ("dates.py:23:5", FileSpot(path: "dates.py", line: 23)),
        ("tests/test_dates.py::test_old", FileSpot(path: "tests/test_dates.py", word: "test_old")),
        ("tests/test_dates.py::TestDates::test_old[25.12.2026]", FileSpot(path: "tests/test_dates.py", word: "test_old")),
        ("src/app.ts#L12-L20", FileSpot(path: "src/app.ts", line: 12)), ("/Users/sam/orders/src/dates.py", FileSpot(path: "/Users/sam/orders/src/dates.py")),
        ("app/[id]/page.tsx", FileSpot(path: "app/[id]/page.tsx")), (".env", FileSpot(path: ".env")), (".env.local:3", FileSpot(path: ".env.local", line: 3)),
        ("Makefile", FileSpot(path: "Makefile")), ("../lib/a-b.c:4", FileSpot(path: "../lib/a-b.c", line: 4)), ("logs/build.log", FileSpot(path: "logs/build.log")),
    ]) func aFile(text: String, spot: FileSpot) {
        #expect(FileSpot(text) == spot)
        #expect(FileSpot(text)?.url.flatMap(FileSpot.init) == spot)
    }

    @Test(arguments: [
        "week", "day.isocalendar()", "process.env", "console.log", "Node.js", "npm run dev", "1.5", "e.g", "v1.2.3", "https://example.com/a.py", "a = b.py", "", "*.py", "os.path", "12:30",
        "sam@example.com", "x.y", "STRIPE_KEY", "--help", "p.x:3",
    ]) func noFile(text: String) { #expect(FileSpot(text) == nil) }

    @Test func placesInOutput() {
        let text = "tests/test_dates.py:19: AssertionError\n  File \"/Users/sam/orders/src/dates.py\", line 23, in week\nat 12:30:15, see http://localhost:3000/a.js:4 and dates.py\nFAILED tests/test_dates.py::test_old - no"
        let linked = FileSpot.linked(text)
        #expect(String(linked.characters) == text)
        let spots = linked.runs.compactMap { $0.link.flatMap(FileSpot.init) }
        #expect(spots == [
            FileSpot(path: "tests/test_dates.py", line: 19), FileSpot(path: "/Users/sam/orders/src/dates.py", line: 23), FileSpot(path: "tests/test_dates.py", word: "test_old"),
        ])
    }

    /// Colours change no letter, whatever the code looks like.
    @Test @MainActor func coloursKeepEveryLetter() {
        for text in ["", "\n", "a\n\n", "let a = \"👩‍👩‍👧 \\(b)\" // c\n/* open\nx = 1 */ y", "\u{202E}abc", String(repeating: "x", count: 5000)] {
            for name in ["swift", "python", "json", "html", "", "unknown"] { #expect(String(CodeText.colored(text, .named(name)).characters) == text) }
        }
        #expect(CodeText.colored("let a = 1", .named("swift")).runs.count > 1)
    }

    @Test @MainActor func whatWasFoundStandsInFullLight() {
        let file = FoundFile(path: "src/dates.py", at: [4, 5, 6])
        #expect(String(file.name.characters) == "dates.py" && String(file.folder.characters) == "src" && String(file.words.characters) == "src/dates.py")
        #expect(file.name.runs.map { String(file.name[$0.range].characters) } == ["dat", "es.py"])
        let line = FoundLine(path: "a", line: 3, text: "    for form in FORMATS:", at: [16, 7])
        #expect(line.match == "FORMATS" && String(line.shown.characters) == "for form in FORMATS:")
        let long = FoundLine(path: "a", line: 1, text: String(repeating: "a", count: 200) + "key" + "b", at: [200, 3])
        #expect(long.match == "key" && String(long.shown.characters) == "…" + String(repeating: "a", count: 30) + "keyb")
        // Whatever comes, it can't go past the end.
        #expect(FoundLine(path: "a", line: 1, text: "ab", at: [9, 9]).match.isEmpty)
    }
}
