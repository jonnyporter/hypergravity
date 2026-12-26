import XCTest
@testable import Phone

extension ContractTests {
    func testModelLibrary() async throws {
        let change = try await api.changeModelSettings(.init(idleMinutes: 23))
        XCTAssertEqual(change.idleMinutes, 23)
        let settings = try await api.fetchModelSettings()
        XCTAssertEqual(settings.idleMinutes, 23)
        XCTAssertTrue(settings.folderForNew.hasPrefix(helper.folder.path))
        try await api.addModelPlace(path: path)
        let suggestions = try await api.fetchSuggestedModels()
        XCTAssertFalse(suggestions.models.isEmpty)
        let search = try await api.searchModels(query: "small")
        let model = try XCTUnwrap(search.models.first { $0.repo == "maker/small" })
        XCTAssertEqual(model.repo, "maker/small")
        let download = try await api.startDownload(repo: model.repo)
        XCTAssertEqual(download.repo, model.repo)
        try await wait("first part of the file") {
            let rows = try await self.api.fetchDownloads()
            return rows.contains { $0.id == download.id && $0.doneBytes > 0 }
        }
        let paused = try await api.changeDownload(id: download.id, action: .pause)
        XCTAssertEqual(paused.state, .paused)
        _ = try await api.changeDownload(id: download.id, action: .resume)
        try await wait("local download") {
            let rows = try await self.api.fetchDownloads()
            return rows.first { $0.id == download.id }?.state == .done
        }
        let rows = try await api.fetchDownloads()
        let finished = try XCTUnwrap(rows.first { $0.id == download.id })
        XCTAssertGreaterThan(finished.doneBytes, 300000)
        XCTAssertEqual(finished.totalBytes, finished.doneBytes)
        let id = try XCTUnwrap(finished.modelID)
        try await api.revealModel(modelID: id)
        let trash = try await api.trashModel(modelID: id, confirmed: true)
        XCTAssertEqual(trash, .inTrash)
        let local = try await api.fetchModels()
        let installed = try XCTUnwrap(local.first { $0.id == "one" })
        let extra = try await api.downloadHelper(modelID: installed.id)
        XCTAssertEqual(extra.helperOf, installed.id)
        try await wait("helper model") {
            let rows = try await self.api.fetchDownloads()
            return rows.contains { $0.id == extra.id && $0.state == .done }
        }
        try await api.forgetModelPlace(path: path)
    }

    func testSkills() async throws {
        let folder = helper.folder.appendingPathComponent("skills")
        let skill = folder.appendingPathComponent("fruit")
        try FileManager.default.createDirectory(at: skill, withIntermediateDirectories: true)
        let text = "---\nname: fruit\ndescription: Count pears\n---\n\nUse a scale.\n"
        try text.write(to: skill.appendingPathComponent("SKILL.md"), atomically: true, encoding: .utf8)
        let long = folder.appendingPathComponent("orchard")
        try FileManager.default.createDirectory(at: long, withIntermediateDirectories: true)
        let instructions = text.replacingOccurrences(of: "name: fruit", with: "name: orchard")
            + String(repeating: "Apples\n", count: 10000)
        try instructions.write(to: long.appendingPathComponent("SKILL.md"), atomically: true, encoding: .utf8)
        let added = try await api.addSkillFolder(path: folder.path)
        XCTAssertTrue(added.looking)
        let tools = try await api.fetchTools()
        let fruit = try XCTUnwrap(tools.skills.first { $0.name == "fruit" })
        let detail = try await api.fetchToolSkill(id: fruit.id)
        XCTAssertEqual(detail.description, "Count pears")
        XCTAssertEqual(detail.sizeBytes, Int64(text.utf8.count))
        XCTAssertFalse(detail.bodyTruncated)
        let orchard = try XCTUnwrap(tools.skills.first { $0.name == "orchard" })
        let preview = try await api.fetchToolSkill(id: orchard.id)
        XCTAssertTrue(preview.bodyTruncated)
        XCTAssertTrue(try XCTUnwrap(preview.body).contains("Apples"))
        try await api.revealToolSkill(id: fruit.id)
        let changed = try await api.updateToolSkill(id: fruit.id, .init(enabled: false))
        XCTAssertFalse(changed.enabled)
        let removed = try await api.removeSkillFolder(path: folder.path)
        XCTAssertTrue(removed.looking)
    }

    func testRangesAndDroppedLines() async throws {
        let files = FilesCalls(api)
        let place = FilePlace.session(try await make())
        let file = FileKey(place: place, path: "book.zip")
        let part = try await files.rawRange(file, start: 1, length: 10)
        let original = try Data(contentsOf: helper.project.appendingPathComponent(file.path))
        XCTAssertEqual(part.data, original.subdata(in: 1..<11))
        XCTAssertEqual(part.totalSize, Int64(original.count))
        let lines = try await files.dropped(in: place)
        XCTAssertTrue(lines.isEmpty)
    }
}
