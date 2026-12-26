import XCTest
@testable import Phone

extension ContractTests {
    func testPreviews() async throws {
        let files = FilesCalls(api)
        let place = FilePlace.session(try await make())
        let table = FileKey(place: place, path: "numbers.csv")
        let page = try await files.table(table, sheet: nil, offset: 0, limit: 20)
        XCTAssertEqual(page.rows, [["pear", "17"]])
        XCTAssertEqual(page.headers, ["fruit", "count"])
        let book = FileKey(place: place, path: "book.zip")
        let listing = try await files.archive(book, offset: 0, limit: 20)
        let chapter = try XCTUnwrap(listing.entries.first { $0.path == "part/one.txt" })
        XCTAssertTrue(chapter.isSafe)
        let entry = try await files.archiveEntry(book, member: chapter.path)
        XCTAssertEqual(entry.content, "The first chapter.\n")
        XCTAssertEqual(entry.member, chapter.path)
        XCTAssertEqual(entry.path, book.path)
        let masked = try await files.archiveEntry(book, member: ".env")
        XCTAssertTrue(masked.isSecretMasked)
        XCTAssertFalse(masked.content.contains("supersecret"))
    }

    func testEditing() async throws {
        let files = FilesCalls(api)
        let place = FilePlace.session(try await make())
        let file = FileKey(place: place, path: "draft.txt")
        let made = try await files.make(file, text: "Start", isFolder: false)
        XCTAssertEqual(made, file.path)
        let opened = try await files.open(file, asText: true)
        XCTAssertEqual(opened.text, "Start")
        let saved = try await files.save(file, "Apricot", basedOn: opened.version, base: opened.text)
        guard case let .saved(version, _) = saved else { return XCTFail("Save failed") }
        XCTAssertNotEqual(version, opened.version)
        let name = try await files.rename(file, to: "fresh.txt")
        let renamed = FileKey(place: place, path: name)
        let names = try await files.names("fresh", in: place, limit: 20)
        XCTAssertEqual(names.items.first?.path, "fresh.txt")
        let words = try await files.words(.init(words: "Apricot"), in: place, limit: 10)
        XCTAssertEqual(words.items.first?.path, "fresh.txt")
        let folder = try await files.folder(.init(place: place, path: ""))
        XCTAssertTrue(folder.contains { $0.path == name })
        let undo = try await files.delete(renamed)
        let restored = try await files.undo(undo, in: place)
        XCTAssertEqual(restored, name)
        let content = try await files.open(renamed, asText: false)
        XCTAssertEqual(content.text, "Apricot")
    }
}
