import Foundation
import Testing
@testable import Shared

/// What a conversation without a project has made, as it is shown at its end.
@Suite struct MadeFilesTests {
    private func file(_ name: String, at time: Double? = 100, size: Int64? = 2_000, folder: Bool = false, ignored: Bool = false) -> FolderFile {
        FolderFile(name: name, path: name, isFolder: folder, isIgnored: ignored, size: folder ? nil : size, changedAt: time)
    }

    @Test func theNewestStandsFirstAndWhatWasWantedBeforeWhatHelped() {
        let made = MadeFiles([
            file("build.py", at: 900), file("Budget.xlsx", at: 300), file("Letter.docx", at: 500), file("Photos", at: 400, folder: true),
        ])
        #expect(made.shown.map(\.name) == ["Letter.docx", "Photos", "Budget.xlsx"] && made.others == 1)
        // Somebody who only wanted a script sees it.
        #expect(MadeFiles([file("rename.py")]).shown.map(\.name) == ["rename.py"])
        // Made in the same second they stand by name.
        #expect(MadeFiles([file("b.txt"), file("a.txt")]).shown.map(\.name) == ["a.txt", "b.txt"])
    }

    @Test func moreThanAFewAreOnlyCounted() {
        let made = MadeFiles((1 ... 9).map { file("Page \($0).pdf", at: Double($0)) })
        #expect(made.shown.map(\.name) == ["Page 9.pdf", "Page 8.pdf", "Page 7.pdf", "Page 6.pdf"] && made.others == 5)
    }

    @Test func whatProgramsKeepForThemselvesIsNotCounted() {
        let made = MadeFiles([
            file(".DS_Store"), file(".venv", folder: true), file("node_modules", folder: true), file("__pycache__", folder: true),
            file("cache", folder: true, ignored: true), file("Plan.md"),
        ])
        #expect(made.shown.map(\.name) == ["Plan.md"] && made.others == 0)
        #expect(MadeFiles([file(".DS_Store")]).shown.isEmpty)
    }

    @Test func afterItBecameAProjectOnlyFilesSinceThenCount() {
        let entries = [file("Old.pdf", at: 99), file("Same second.pdf", at: 100.2), file("New.pdf", at: 200), file("No time.pdf", at: nil)]
        let made = MadeFiles(entries, since: Date(timeIntervalSince1970: 100.6))
        #expect(Set(made.shown.map(\.name)) == ["Same second.pdf", "New.pdf", "No time.pdf"])
    }

    @Test func onlyAFolderOfItsOwnIsLookedInto() throws {
        func has(_ path: String, _ more: [String: Any] = [:]) throws -> Bool {
            MadeFiles.has(try Made.session("s1", with: ["workspace_path": path].merging(more) { $1 }))
        }
        let own = "/Users/sam/Hypergravity/2026-12-27 Letter to my landlord"
        #expect(try has(own, ["without_project": true]))
        // It became a project, and the conversation has kept its place.
        #expect(try has(own))
        #expect(try has("/Users/sam/Hypergravity Files/2026-12-27"))
        for other in ["/Users/sam/Harbor", "/Users/sam/Hypergravity/Garden", "/Users/sam/Hypergravity/2026-12-27x", "/Users/sam/Hypergravity", ""] {
            #expect(try !has(other), "\(other)")
        }
        #expect(try !has(ConversationDisplay.questionFolder))
    }

    @Test func eachCarriesTheSignOfItsKind() {
        #expect(MadeFiles.kind(of: file("Budget.xlsx")).icon == .table)
        #expect(MadeFiles.kind(of: file("Talk.pptx")).icon == .slides)
        #expect(MadeFiles.kind(of: file("make_letter.py")).icon == .file)
        // A PDF is a document to anybody who looks at it. Everything else is told apart.
        #expect(Set(MadeFiles.Kind.allCases.map(\.icon)).count == MadeFiles.Kind.allCases.count - 1)
    }

    @Test func eachSaysWhatItIsInPlainWords() {
        #expect(MadeFiles.note(file("Budget.XLSX", size: 24_000)) == "Table, 24 KB")
        #expect(MadeFiles.note(file("notes.md", size: nil)) == "Document")
        #expect(MadeFiles.note(file("Photos", folder: true)) == "Folder")
        #expect(MadeFiles.note(file("tool.rs", size: 1_000)) == "File, 1 KB")
    }

    @Test func anOlderMacSaysNeitherSizeNorTime() throws {
        let old = try JSONDecoder().decode(FolderFile.self, from: Data(#"{"name": "a.pdf", "path": "a.pdf", "is_folder": false, "is_ignored": false, "state": null}"#.utf8))
        #expect(old.size == nil && old.changedAt == nil)
        #expect(MadeFiles([old]).shown == [old] && MadeFiles.note(old) == "PDF")
    }
}
