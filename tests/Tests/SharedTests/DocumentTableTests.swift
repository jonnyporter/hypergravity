import Foundation
import Testing
@testable import Shared

/// In-memory fake for table, archive, and raw preview endpoints.
private actor FakePreviewFiles: FilesService {
    struct Call: Equatable, Sendable {
        let method: String
        let detail: String
    }

    var tableHandler: @Sendable (FileKey, String?, Int, Int) async throws -> TablePage
    var archiveHandler: @Sendable (FileKey, Int, Int) async throws -> ArchivePage
    var archiveEntryHandler: @Sendable (FileKey, String) async throws -> ArchiveEntryContent
    var rawRangeHandler: @Sendable (FileKey, Int64, Int) async throws -> RawByteRange
    var downloadRawHandler: @Sendable (FileKey, Int64?, (@Sendable (Int64, Int64?) -> Void)?) async throws -> URL
    private(set) var calls: [Call] = []

    init(
        table: @escaping @Sendable (FileKey, String?, Int, Int) async throws -> TablePage = { _, _, _, _ in
            throw APIError.serverError(statusCode: 404, message: "Not Found")
        },
        archive: @escaping @Sendable (FileKey, Int, Int) async throws -> ArchivePage = { _, _, _ in
            throw APIError.serverError(statusCode: 404, message: "Not Found")
        },
        archiveEntry: @escaping @Sendable (FileKey, String) async throws -> ArchiveEntryContent = { _, _ in
            throw APIError.serverError(statusCode: 404, message: "Not Found")
        },
        rawRange: @escaping @Sendable (FileKey, Int64, Int) async throws -> RawByteRange = { _, _, _ in
            throw APIError.serverError(statusCode: 404, message: "Not Found")
        },
        downloadRaw: @escaping @Sendable (FileKey, Int64?, (@Sendable (Int64, Int64?) -> Void)?) async throws -> URL = { _, _, _ in
            throw APIError.serverError(statusCode: 404, message: "Not Found")
        }
    ) {
        self.tableHandler = table
        self.archiveHandler = archive
        self.archiveEntryHandler = archiveEntry
        self.rawRangeHandler = rawRange
        self.downloadRawHandler = downloadRaw
    }

    func table(_ file: FileKey, sheet: String?, offset: Int, limit: Int) async throws -> TablePage {
        calls.append(Call(method: "table", detail: "\(sheet ?? ""):\(offset):\(limit)"))
        return try await tableHandler(file, sheet, offset, limit)
    }

    func archive(_ file: FileKey, offset: Int, limit: Int) async throws -> ArchivePage {
        calls.append(Call(method: "archive", detail: "\(offset):\(limit)"))
        return try await archiveHandler(file, offset, limit)
    }

    func archiveEntry(_ file: FileKey, member: String) async throws -> ArchiveEntryContent {
        calls.append(Call(method: "archiveEntry", detail: member))
        return try await archiveEntryHandler(file, member)
    }

    func rawRange(_ file: FileKey, start: Int64, length: Int) async throws -> RawByteRange {
        calls.append(Call(method: "rawRange", detail: "\(start):\(length)"))
        return try await rawRangeHandler(file, start, length)
    }

    func downloadRaw(_ file: FileKey, expectedSize: Int64?, onProgress: (@Sendable (Int64, Int64?) -> Void)?) async throws -> URL {
        calls.append(Call(method: "downloadRaw", detail: "\(expectedSize ?? -1)"))
        return try await downloadRawHandler(file, expectedSize, onProgress)
    }

    // Unused FilesService methods.
    func open(_ file: FileKey, asText: Bool) async throws -> OpenedFile { throw APIError.serverError(statusCode: 404, message: "") }
    func save(_ file: FileKey, _ text: String, basedOn version: String, base: String?) async throws -> SaveAnswer { throw APIError.serverError(statusCode: 404, message: "") }
    func make(_ file: FileKey, text: String, isFolder: Bool) async throws -> String { "" }
    func rename(_ file: FileKey, to path: String) async throws -> String { "" }
    func undo(_ id: String, in place: FilePlace) async throws -> String { "" }
    func delete(_ file: FileKey) async throws -> String { "" }
    func dropped(in place: FilePlace) async throws -> [DroppedLines] { [] }
    func putBack(_ lines: DroppedLines, _ file: FileKey) async throws -> PutBackAnswer { .back }
    func letGo(_ lines: DroppedLines, _ file: FileKey) async throws {}
    func names(_ query: String, in place: FilePlace, limit: Int) async throws -> Found<FoundFile> { Found(items: [], hasMore: false) }
    func words(_ search: WordSearch, in place: FilePlace, limit: Int) async throws -> Found<FoundLine> { Found(items: [], hasMore: false) }
    func folder(_ file: FileKey) async throws -> [FolderFile] { [] }
    func watch(_ files: [FileKey: String]) async {}
    func news() async -> AsyncStream<FilesNews> { AsyncStream { $0.finish() } }
}

private actor CounterBox {
    var values: [String] = []
    var count = 0
    var progress: [(Int64, Int64?)] = []

    func addValue(_ value: String) { values.append(value) }
    func increment() { count += 1 }
    func addProgress(_ done: Int64, _ total: Int64?) { progress.append((done, total)) }
}

private final class SyncLog: @unchecked Sendable {
    private let lock = NSLock()
    private var items: [String] = []

    func append(_ value: String) {
        lock.lock()
        items.append(value)
        lock.unlock()
    }

    var values: [String] {
        lock.lock()
        defer { lock.unlock() }
        return items
    }
}

@Suite(.serialized) struct DocumentTableTests {
    @Test func onlyFilesThatAreNotTypedInGetAViewer() {
        #expect(FilePreview(.pdf) == .document)
        #expect(FilePreview(.document) == .document)
        #expect(FilePreview(.table) == .table)
        #expect(FilePreview(.archive) == .archive)
        #expect(FilePreview(.audio) == .media(isVideo: false))
        #expect(FilePreview(.video) == .media(isVideo: true))
        for kind in [OpenedFile.Kind.text, .env, .secret, .picture, .binary, .large] { #expect(FilePreview(kind) == nil) }
    }

    @Test func aPictureOfTheFolderIsReadWholeOrNotAtAll() async throws {
        let whole = FakePreviewFiles(rawRange: { _, _, _ in RawByteRange(data: Data([1, 2, 3]), start: 0, totalSize: 3, contentType: nil) })
        #expect(try await WorkspaceImages.loader(whole, sessionID: "s")("a.png") == Data([1, 2, 3]))
        let part = FakePreviewFiles(rawRange: { _, _, _ in RawByteRange(data: Data([1]), start: 0, totalSize: 50_000_000, contentType: nil) })
        await #expect(throws: WorkspaceImages.TooLarge.self) { try await WorkspaceImages.loader(part, sessionID: "s")("a.png") }
    }

    private let sampleKey = FileKey(place: .session("s1"), path: "pricing.xlsx")

    // MARK: - OpenedFile.Kind and doc_meta

    @Test func decodesNewOpenedFileKindsAndFallsBackToBinary() throws {
        let cases: [(String, OpenedFile.Kind)] = [
            ("pdf", .pdf),
            ("table", .table),
            ("document", .document),
            ("audio", .audio),
            ("video", .video),
            ("archive", .archive),
            ("unknown_future_kind", .binary),
        ]
        for (raw, expected) in cases {
            let json: [String: Any] = ["path": "file.bin", "kind": raw, "version": "v1", "can_write": false, "why_not": "binary"]
            let decoded = try JSONDecoder().decode(OpenedFile.self, from: JSONSerialization.data(withJSONObject: json))
            #expect(decoded.kind == expected)
            #expect(decoded.kind.isDocumentPreview == (expected != .binary))
        }

        let withMeta: [String: Any] = [
            "path": "pricing.xlsx",
            "kind": "table",
            "version": "v2",
            "can_write": false,
            "why_not": "binary",
            "doc_meta": [
                "rows": 200_000,
                "cols": 4,
                "sheets": ["Sheet1", "Prices"],
                "can_preview_table": true,
                "can_edit_as_text": false,
            ],
        ]
        let file = try JSONDecoder().decode(OpenedFile.self, from: JSONSerialization.data(withJSONObject: withMeta))
        #expect(file.kind == .table)
        #expect(file.docMeta?.rows == 200_000)
        #expect(file.docMeta?.sheets == ["Sheet1", "Prices"])
        #expect(file.docMeta?.canPreviewTable == true)
        #expect(file.docMeta?.canEditAsText == false)

        // Older helper omits doc_meta; malformed doc_meta stays nil without throwing.
        let older = try JSONDecoder().decode(OpenedFile.self, from: Data(#"{"path":"old.pdf","kind":"pdf"}"#.utf8))
        #expect(older.kind == .pdf)
        #expect(older.docMeta == nil)

        let malformed = try JSONDecoder().decode(OpenedFile.self, from: Data(#"{"path":"bad.pdf","kind":"pdf","doc_meta":"oops"}"#.utf8))
        #expect(malformed.kind == .pdf)
        #expect(malformed.docMeta == nil)
    }

    // MARK: - TablePreviewModel

    @MainActor
    @Test func tablePreviewKeepsAtMostThreePagesInRAMAcrossTwoHundredThousandRows() async {
        let total = 200_000
        let fake = FakePreviewFiles(table: { _, sheet, offset, limit in
            let end = min(total, offset + limit)
            let rows = (offset..<end).map { idx in ["\(idx + 1)", "SKU-\(idx)", "EU", "10.00"] }
            return TablePage(
                sheet: sheet ?? "Prices",
                sheets: ["Sheet1", "Prices", "Notes"],
                headers: ["Row", "SKU", "Region", "Price"],
                rows: rows,
                totalRows: total,
                totalCols: 4,
                offset: offset,
                isComplete: true,
                truncatedCells: 0
            )
        })

        let model = TablePreviewModel(file: sampleKey, service: fake)
        await model.loadInitial()
        #expect(model.totalRows == 200_000)
        #expect(model.pageCount == 1000)
        #expect(model.showsSheetSwitcher)
        #expect(model.row(at: 0)?.first == "1")
        #expect(model.cachedPageIndices == [0])
        #expect(model.footerText == "Rows 1 to 200 of 200,000")

        // Scroll through pages 0, 1, 2, 3, and jump straight to the last row.
        for page in [1, 2, 3, 999] {
            await model.loadPage(page)
            #expect(model.cachedPageIndices.count <= TablePreviewModel.maxCachedPages)
        }
        #expect(model.cachedPageIndices == [2, 3, 999])
        #expect(model.row(at: 0) == nil)
        #expect(model.row(at: 199_999)?.first == "200000")

        // Touching page 2 keeps it ahead of page 3 when page 500 loads.
        model.rowAppeared(450)
        await model.loadPage(500)
        #expect(model.cachedPageIndices == [999, 2, 500])
        #expect(model.row(at: 600) == nil)
    }

    @MainActor
    @Test func tablePreviewPrefetchesAdjacentPagesAndHandlesSingleAndEmptySheets() async {
        let fake = FakePreviewFiles(table: { _, sheet, offset, limit in
            let rows = (offset..<min(600, offset + limit)).map { ["\($0 + 1)"] }
            return TablePage(sheet: sheet ?? "Only", sheets: ["Only"], headers: ["Row"], rows: rows, totalRows: 600, totalCols: 1, offset: offset)
        })
        let model = TablePreviewModel(file: sampleKey, service: fake)
        await model.loadInitial()
        #expect(!model.showsSheetSwitcher)
        #expect(model.cachedPageIndices == [0])

        model.rowAppeared(150)
        for _ in 0..<50 where model.pages[1] == nil {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(model.pages[1] != nil)

        await model.loadPage(2)
        model.rowAppeared(410)
        #expect(model.cachedPageIndices.count <= 3)

        let emptyFake = FakePreviewFiles(table: { _, _, _, _ in
            TablePage(sheet: "Empty", sheets: ["Empty"], headers: ["A"], rows: [], totalRows: 0, totalCols: 1, offset: 0)
        })
        let emptyModel = TablePreviewModel(file: sampleKey, service: emptyFake)
        await emptyModel.loadInitial()
        #expect(emptyModel.isEmpty)
        #expect(emptyModel.footerText == nil)
    }

    @MainActor
    @Test func tablePreviewClampsCellsGuardsEditAsTextAndHandlesMissingRoute() async {
        let longCell = String(repeating: "x", count: 2500)
        let fake = FakePreviewFiles(table: { _, sheet, offset, _ in
            if sheet == "Broken" {
                throw APIError.serverError(statusCode: 500, message: "Sheet corrupted.")
            }
            return TablePage(sheet: sheet ?? "Prices", sheets: ["Prices", "Broken"], headers: ["Val"], rows: [[longCell]], totalRows: 1, totalCols: 1, offset: offset)
        })

        let smallMeta = DocumentMeta(canEditAsText: true, canPreviewTable: true)
        let model = TablePreviewModel(file: sampleKey, service: fake, docMeta: smallMeta, fileSize: 1024)
        await model.loadInitial()
        #expect(model.row(at: 0)?.first?.count == TablePreviewModel.maxCellChars + 1)

        var edited = false
        model.requestEditAsText { edited = true }
        #expect(edited)
        #expect(model.editRefusal == nil)

        let largeModel = TablePreviewModel(
            file: sampleKey,
            service: fake,
            docMeta: smallMeta,
            fileSize: TablePreviewModel.maxEditableTextBytes + 1
        )
        var largeEdited = false
        largeModel.requestEditAsText { largeEdited = true }
        #expect(!largeEdited)
        #expect(largeModel.editRefusal == Copy.Docs.tooLargeToEditAsText)

        // Failed sheet switch keeps previous rows visible.
        await model.selectSheet("Broken")
        #expect(model.errorMessage == "Sheet corrupted.")
        #expect(model.row(at: 0)?.first?.count == TablePreviewModel.maxCellChars + 1)

        // Missing d6-2a route (404 "Not Found") shows the update-Mac guidance.
        let olderFake = FakePreviewFiles()
        let olderModel = TablePreviewModel(file: sampleKey, service: olderFake)
        await olderModel.loadInitial()
        #expect(olderModel.isOlderHelper)
        #expect(olderModel.errorMessage == Copy.Docs.updateMacForPreviews)
    }

    // MARK: - ArchivePreviewModel

    @MainActor
    @Test func archivePreviewPaginatesBlocksUnsafeAndOversizedEntriesAndHandlesErrors() async {
        let key = FileKey(place: .session("s1"), path: "bundle.zip")
        let fake = FakePreviewFiles(
            archive: { _, offset, limit in
                let total = 205
                let items = (offset..<min(total, offset + limit)).map { idx in
                    ArchiveEntry(
                        path: idx == 0 ? "../escape" : (idx == 1 ? "bomb.txt" : "file-\(idx).txt"),
                        size: idx == 1 ? 1024 : 50,
                        compressedSize: idx == 1 ? 1 : 25,
                        isDir: false,
                        isSafe: idx != 0,
                        unsafeReason: idx == 0 ? "path" : nil,
                        rowIndex: idx
                    )
                }
                return ArchivePage(format: "zip", entries: items, totalEntries: total, offset: offset, isComplete: true)
            },
            archiveEntry: { _, member in
                ArchiveEntryContent(path: "bundle.zip", member: member, content: "Safe content", size: 12)
            }
        )

        let model = ArchivePreviewModel(file: key, service: fake)
        await model.loadInitial()
        #expect(model.visibleEntries.count == 200)
        #expect(model.totalEntries == 205)
        #expect(model.hasMore)
        #expect(model.footerText == "200 of 205 items")

        await model.showMore()
        #expect(model.visibleEntries.count == 205)
        #expect(model.canShowFewer)
        #expect(model.footerText == "205 of 205 items")
        model.showFewer()
        #expect(model.visibleEntries.count == 200)

        // Unsafe traversal and 1024:1 ratio bomb are blocked before reaching the helper.
        await model.openEntry(model.entries[0])
        #expect(model.entryError == Copy.Docs.unsafeEntry)
        await model.openEntry(model.entries[1])
        #expect(model.entryError == Copy.Docs.entryTooLarge)
        let bigEntry = ArchiveEntry(path: "huge.log", size: ArchivePreviewModel.maxPreviewEntryBytes + 1, isSafe: true)
        await model.openEntry(bigEntry)
        #expect(model.entryError == Copy.Docs.entryTooLarge)
        #expect(!(await fake.calls.contains { $0.method == "archiveEntry" }))

        // Safe member opens and closes cleanly.
        await model.openEntry(model.entries[2])
        #expect(model.openedEntry?.content == "Safe content")
        model.closeEntry()
        #expect(model.selectedEntry == nil)

        // Single-entry, empty, unsupported (415), and missing route (404) states.
        let oneFake = FakePreviewFiles(archive: { _, _, _ in
            ArchivePage(format: "tar", entries: [ArchiveEntry(path: "only.txt", size: 4, isSafe: true)], totalEntries: 1, offset: 0)
        })
        let oneModel = ArchivePreviewModel(file: key, service: oneFake)
        await oneModel.loadInitial()
        #expect(oneModel.footerText == "1 of 1 item")

        let emptyFake = FakePreviewFiles(archive: { _, _, _ in
            ArchivePage(format: "zip", entries: [], totalEntries: 0, offset: 0)
        })
        let emptyModel = ArchivePreviewModel(file: key, service: emptyFake)
        await emptyModel.loadInitial()
        #expect(emptyModel.isEmpty)

        let unsupportedFake = FakePreviewFiles(archive: { _, _, _ in
            throw APIError.serverError(statusCode: 415, message: "Unsupported")
        })
        let unsupportedModel = ArchivePreviewModel(file: key, service: unsupportedFake)
        await unsupportedModel.loadInitial()
        #expect(unsupportedModel.isUnsupported)
        #expect(unsupportedModel.errorMessage == Copy.Docs.unsupportedArchive)

        let olderModel = ArchivePreviewModel(file: key, service: FakePreviewFiles())
        await olderModel.loadInitial()
        #expect(olderModel.isOlderHelper)
        #expect(olderModel.errorMessage == Copy.Docs.updateMacForPreviews)
    }

    // MARK: - PreviewDownloadPolicy and DocumentPreviewModel

    @MainActor
    @Test func documentPreviewPolicyAndLifecycle() async throws {
        let mb: Int64 = 1024 * 1024
        #expect(PreviewDownloadPolicy.decide(hasLocalFile: true, sizeBytes: 500 * mb) == .useLocalFile)
        #expect(PreviewDownloadPolicy.decide(hasLocalFile: false, sizeBytes: 0) == .autoDownload)
        #expect(PreviewDownloadPolicy.decide(hasLocalFile: false, sizeBytes: 50 * mb) == .autoDownload)
        #expect(PreviewDownloadPolicy.decide(hasLocalFile: false, sizeBytes: 50 * mb + 1) == .confirmDownload(sizeBytes: 50 * mb + 1))
        #expect(PreviewDownloadPolicy.decide(hasLocalFile: false, sizeBytes: 84 * mb) == .confirmDownload(sizeBytes: 84 * mb))
        #expect(PreviewDownloadPolicy.decide(hasLocalFile: false, sizeBytes: 250 * mb) == .confirmDownload(sizeBytes: 250 * mb))
        #expect(PreviewDownloadPolicy.decide(hasLocalFile: false, sizeBytes: 250 * mb + 1) == .tooLarge(sizeBytes: 250 * mb + 1))

        // 84 MB waits for user confirmation before downloading, and cleanup deletes the temp file.
        let (tempURL, handle) = try PreviewTempFile.create(fileExtension: "pdf")
        try handle.write(contentsOf: Data("PDF".utf8))
        try handle.close()

        let fake = FakePreviewFiles(downloadRaw: { _, _, _ in tempURL })
        let key = FileKey(place: .session("s1"), path: "deck.pdf")
        let confirmModel = DocumentPreviewModel(file: key, kind: .pdf, service: fake, fileSize: 84 * mb)
        confirmModel.prepare()
        #expect(confirmModel.needsConfirmationBytes == 84 * mb)
        #expect(confirmModel.confirmationButtonTitle != nil)
        #expect(await fake.calls.isEmpty)

        confirmModel.confirmDownload()
        for _ in 0..<50 where confirmModel.resolvedURL == nil {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(confirmModel.resolvedURL == tempURL)
        #expect(FileManager.default.fileExists(atPath: tempURL.path))
        confirmModel.cleanup()
        #expect(!FileManager.default.fileExists(atPath: tempURL.path))

        // > 250 MB refuses without calling downloadRaw.
        let tooLargeModel = DocumentPreviewModel(file: key, kind: .pdf, service: fake, fileSize: 251 * mb)
        tooLargeModel.prepare()
        #expect(tooLargeModel.isTooLarge)
        #expect(tooLargeModel.errorMessage == Copy.Docs.previewTooLarge)

        // Missing d6-2a route (404) shows update guidance.
        let olderModel = DocumentPreviewModel(file: key, kind: .pdf, service: FakePreviewFiles(), fileSize: 2 * mb)
        olderModel.prepare()
        for _ in 0..<50 where olderModel.errorMessage == nil {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(olderModel.isOlderHelper)
        #expect(olderModel.errorMessage == Copy.Docs.updateMacForPreviews)
    }

    // MARK: - ContentRange, RawStreamDownloader, and 64 MB bypass

    @Test func parsesContentRangeStrictly() {
        #expect(ContentRange.parse("bytes 0-1023/2048") == ContentRange(start: 0, end: 1023, total: 2048))
        #expect(ContentRange.parse("bytes 1024-2047/*") == ContentRange(start: 1024, end: 2047, total: nil))
        #expect(ContentRange.parse("bytes */0") == ContentRange(start: nil, end: nil, total: 0))
        #expect(ContentRange.parse("bytes */512") == ContentRange(start: nil, end: nil, total: 512))
        #expect(ContentRange.parse("items 0-5/10") == nil)
        #expect(ContentRange.parse("bytes 10-5/20") == nil)
        #expect(ContentRange.parse("bytes 0-20/20") == nil)
        #expect(ContentRange.parse("bytes -1-5/20") == nil)
        #expect(ContentRange.parse(nil) == nil)
    }

    @Test func streamsSeventyMegabytesViaChunkedRangeBypassingMaxReply() async throws {
        let total: Int64 = 70 * 1024 * 1024
        let chunkSize = 4 * 1024 * 1024
        let pattern = Data(repeating: 0x5A, count: chunkSize)
        let seen = CounterBox()

        let url = try await RawStreamDownloader.download(
            fileExtension: "mp4",
            chunkSize: chunkSize,
            maxBytes: RawDownloadPolicy.hardCapBytes,
            onProgress: { done, exp in
                Task { await seen.addProgress(done, exp) }
            }
        ) { rangeHeader, onHead, onChunk in
            let header = rangeHeader ?? ""
            await seen.addValue(header)
            let raw = header.replacingOccurrences(of: "bytes=", with: "").split(separator: "-")
            let start = Int64(raw[0])!
            let end = min(Int64(raw[1])!, total - 1)
            let len = Int(end - start + 1)
            let head = RawStreamHead(
                status: 206,
                headers: [
                    "content-range": "bytes \(start)-\(end)/\(total)",
                    "etag": "\"abc-70mb\"",
                ]
            )
            try onHead(head)
            if len == pattern.count {
                try onChunk(pattern)
            } else {
                try onChunk(pattern.prefix(len))
            }
            return head
        }
        defer { PreviewTempFile.remove(url) }

        let attrs = try FileManager.default.attributesOfItem(atPath: url.path)
        let size = (attrs[.size] as? NSNumber)?.int64Value ?? -1
        #expect(size == total)
        let ranges = await seen.values
        #expect(ranges.count == 18)
        #expect(ranges.first == "bytes=0-\(chunkSize - 1)")
        #expect(ranges.last == "bytes=\(17 * chunkSize)-\(total - 1)")
    }

    @Test func streamsSeventyMegabytesOnFull200ResponseAndEnforcesGuards() async throws {
        let total: Int64 = 70 * 1024 * 1024
        let piece = Data(repeating: 0x3C, count: 5 * 1024 * 1024)

        let url = try await RawStreamDownloader.download(
            fileExtension: "pdf",
            maxBytes: RawDownloadPolicy.hardCapBytes
        ) { _, onHead, onChunk in
            let head = RawStreamHead(status: 200, headers: ["content-length": "\(total)"])
            try onHead(head)
            for _ in 0..<14 {
                try onChunk(piece)
            }
            return head
        }
        defer { PreviewTempFile.remove(url) }
        let size = (try FileManager.default.attributesOfItem(atPath: url.path)[.size] as? NSNumber)?.int64Value ?? -1
        #expect(size == total)

        // Rejects > cap from Content-Length and leaves no temp file.
        let beforeFiles = Set((try? FileManager.default.contentsOfDirectory(atPath: FileManager.default.temporaryDirectory.path)) ?? [])
        await #expect(throws: APIError.self) {
            _ = try await RawStreamDownloader.download(maxBytes: 100) { _, onHead, _ in
                let head = RawStreamHead(status: 200, headers: ["content-length": "101"])
                try onHead(head)
                return head
            }
        }

        // Rejects mid-download ETag change.
        let counter = CounterBox()
        await #expect(throws: APIError.self) {
            _ = try await RawStreamDownloader.download(chunkSize: 4, maxBytes: 100) { _, onHead, onChunk in
                await counter.increment()
                let n = await counter.count
                let start: Int64 = n == 1 ? 0 : 4
                let end: Int64 = start + 3
                let head = RawStreamHead(
                    status: 206,
                    headers: [
                        "content-range": "bytes \(start)-\(end)/8",
                        "etag": n == 1 ? "\"v1\"" : "\"v2\"",
                    ]
                )
                try onHead(head)
                try onChunk(Data([1, 2, 3, 4]))
                return head
            }
        }

        // Handles empty 0-byte file via 416 bytes */0.
        let emptyURL = try await RawStreamDownloader.download(maxBytes: 100) { _, onHead, _ in
            let head = RawStreamHead(status: 416, headers: ["content-range": "bytes */0"])
            try onHead(head)
            return head
        }
        defer { PreviewTempFile.remove(emptyURL) }
        let emptySize = (try FileManager.default.attributesOfItem(atPath: emptyURL.path)[.size] as? NSNumber)?.int64Value ?? -1
        #expect(emptySize == 0)

        // Handles missing d6-2a 404 route cleanly.
        do {
            _ = try await RawStreamDownloader.download(
                maxBytes: 100,
                errorFactory: { status, data in APIClient.statusError(status, data) }
            ) { _, onHead, onChunk in
                let head = RawStreamHead(status: 404, headers: ["content-type": "application/json"])
                try onHead(head)
                try onChunk(Data(#"{"detail":"Not Found"}"#.utf8))
                return head
            }
            Issue.record("Expected 404 error")
        } catch {
            #expect(PreviewError.isRouteMissing(error))
            #expect(PreviewError.message(for: error) == Copy.Docs.updateMacForPreviews)
        }

        let afterFiles = Set((try? FileManager.default.contentsOfDirectory(atPath: FileManager.default.temporaryDirectory.path)) ?? [])
        let leftover = afterFiles.subtracting(beforeFiles).filter { $0.hasPrefix("hg-preview-") && $0 != emptyURL.lastPathComponent }
        #expect(leftover.isEmpty)
    }

    @Test func sanitizesTempExtensions() {
        #expect(PreviewTempFile.sanitizedExtension(".PDF") == ".pdf")
        #expect(PreviewTempFile.sanitizedExtension("../mp4") == ".mp4")
        #expect(PreviewTempFile.sanitizedExtension("a/b") == ".ab")
        #expect(PreviewTempFile.sanitizedExtension("waytoolongextensionname") == "")
        #expect(PreviewTempFile.sanitizedExtension("") == "")
    }

    // MARK: - Media range planning and cancellation

    @Test func plansMediaChunksUnderTwoMegabytesAndMapsContentTypes() {
        #expect(MediaRangePlanner.customURL(for: "clips/demo.mp4").scheme == "hg-media")
        #expect(MediaRangePlanner.customURL(for: "clips/demo.mp4").lastPathComponent == "media.mp4")
        #expect(MediaRangePlanner.contentTypeIdentifier(fileExtension: "mp4", mimeType: nil) == "public.mpeg-4")
        #expect(MediaRangePlanner.contentTypeIdentifier(fileExtension: nil, mimeType: "audio/mpeg; charset=utf-8") == "public.mp3")

        let twoMB = MediaRangePlanner.maxChunkBytes
        let c1 = MediaRangePlanner.nextChunk(cursor: 0, requestedEnd: Int64(twoMB * 2 + 100), knownTotal: nil)
        let c2 = MediaRangePlanner.nextChunk(cursor: Int64(twoMB), requestedEnd: Int64(twoMB * 2 + 100), knownTotal: nil)
        let c3 = MediaRangePlanner.nextChunk(cursor: Int64(twoMB * 2), requestedEnd: Int64(twoMB * 2 + 100), knownTotal: nil)
        let c4 = MediaRangePlanner.nextChunk(cursor: Int64(twoMB * 2 + 100), requestedEnd: Int64(twoMB * 2 + 100), knownTotal: nil)
        #expect(c1 == MediaChunkRequest(start: 0, length: twoMB))
        #expect(c2 == MediaChunkRequest(start: Int64(twoMB), length: twoMB))
        #expect(c3 == MediaChunkRequest(start: Int64(twoMB * 2), length: 100))
        #expect(c4 == nil)
    }

    @Test func relayMediaCoordinatorSplitsRangesAndCancelsOnSeek() async {
        let recorded = CounterBox()
        let total: Int64 = 5 * 1024 * 1024
        let coordinator = RelayMediaFetchCoordinator(knownTotal: total, fileExtension: "mp4") { start, length in
            await recorded.addValue("\(start):\(length)")
            return RawByteRange(data: Data(repeating: 1, count: length), start: start, totalSize: total, contentType: "video/mp4")
        }

        let gotBytes = CounterBox()
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            coordinator.start(
                offset: 0,
                requestedLength: Int(total),
                requestsAllToEnd: false,
                onMetadata: { _, _ in },
                onData: { data in Task { await gotBytes.addProgress(Int64(data.count), nil) } },
                onFinish: { _ in done.resume() }
            )
        }
        let requested = await recorded.values
        #expect(requested.count == 3)
        #expect(requested == ["0:2097152", "2097152:2097152", "4194304:1048576"])

        // Cancelling stops slow requests right away.
        let slowCoordinator = RelayMediaFetchCoordinator(knownTotal: total, fileExtension: "mp4") { _, _ in
            try await Task.sleep(for: .seconds(10))
            return RawByteRange(data: Data(), start: 0, totalSize: total, contentType: "video/mp4")
        }
        let finished = CounterBox()
        let reqID = slowCoordinator.start(
            offset: 0,
            requestedLength: 1024,
            requestsAllToEnd: false,
            onMetadata: { _, _ in },
            onData: { _ in },
            onFinish: { err in Task { await finished.addValue(err == nil ? "ok" : "cancelled") } }
        )
        #expect(slowCoordinator.activeCount == 1)
        slowCoordinator.cancel(reqID)
        for _ in 0..<50 where await finished.values.isEmpty {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(slowCoordinator.activeCount == 0)
        #expect(await finished.values == ["cancelled"])
    }

    @MainActor
    @Test func mediaPreviewNeverAutoPlaysAndFlagsOversizedRemoteFiles() {
        let key = FileKey(place: .session("s1"), path: "demo.mp4")
        let model = MediaPreviewModel(file: key, isVideo: true, service: FakePreviewFiles(), fileSize: 12 * 1024 * 1024, durationSeconds: 95)
        #expect(!model.isPlaying)
        #expect(!model.hasUserStarted)
        #expect(model.metadataText.contains("1:35"))

        // Oversized remote media shows the error immediately before pressing play.
        let tooLarge = MediaPreviewModel(file: key, isVideo: true, service: FakePreviewFiles(), fileSize: 260 * 1024 * 1024)
        #expect(tooLarge.isTooLargeRemote)
        #expect(tooLarge.errorMessage == Copy.Docs.previewTooLarge)
        tooLarge.startPlayback()
        #expect(tooLarge.errorMessage == Copy.Docs.previewTooLarge)
        #expect(!tooLarge.isPlaying)
    }

    @MainActor
    @Test func archiveEntryHandlesInt64MaxCompressedSizeWithoutOverflow() {
        let entry = ArchiveEntry(
            path: "small.txt",
            size: 100,
            compressedSize: Int64.max,
            isDir: false,
            isSafe: true
        )
        #expect(ArchivePreviewModel.canPreview(entry))
        #expect(ArchivePreviewModel.refusalMessage(for: entry) == nil)

        let zeroCompressed = ArchiveEntry(path: "bomb.txt", size: 100, compressedSize: 0, isDir: false, isSafe: true)
        #expect(!ArchivePreviewModel.canPreview(zeroCompressed))
        #expect(ArchivePreviewModel.refusalMessage(for: zeroCompressed) == Copy.Docs.entryTooLarge)

        let highRatio = ArchiveEntry(path: "bomb2.txt", size: 101, compressedSize: 1, isDir: false, isSafe: true)
        #expect(!ArchivePreviewModel.canPreview(highRatio))
        #expect(ArchivePreviewModel.refusalMessage(for: highRatio) == Copy.Docs.entryTooLarge)
    }

    @Test func rawStreamDownloaderRejectsHugeContentRangeEndAndShrinking416() async throws {
        // Content-Range end = Int64.max at offset 0 must return 413 instead of trapping on overflow.
        do {
            _ = try await RawStreamDownloader.download(maxBytes: RawDownloadPolicy.hardCapBytes) { _, onHead, _ in
                let head = RawStreamHead(status: 206, headers: ["content-range": "bytes 0-\(Int64.max)/*"])
                try onHead(head)
                return head
            }
            Issue.record("Expected 413 for start 0")
        } catch let error as APIError {
            #expect(error.statusCode == 413)
            #expect(error.localizedDescription == Copy.Docs.previewTooLarge)
        }

        // Content-Range end = Int64.max at a non-zero offset (after chunk 0) must also return 413.
        let nonZeroStep = CounterBox()
        do {
            _ = try await RawStreamDownloader.download(chunkSize: 10, maxBytes: RawDownloadPolicy.hardCapBytes) { _, onHead, onChunk in
                await nonZeroStep.increment()
                let step = await nonZeroStep.count
                if step == 1 {
                    let head = RawStreamHead(status: 206, headers: ["content-range": "bytes 0-9/*"])
                    try onHead(head)
                    try onChunk(Data(repeating: 0x22, count: 10))
                    return head
                }
                let head = RawStreamHead(status: 206, headers: ["content-range": "bytes 10-\(Int64.max)/*"])
                try onHead(head)
                return head
            }
            Issue.record("Expected 413 for start 10")
        } catch let error as APIError {
            #expect(error.statusCode == 413)
            #expect(error.localizedDescription == Copy.Docs.previewTooLarge)
        }

        // Unknown-total download shrinking before the 416 must throw 409 instead of truncating.
        let fourMB = 4 * 1024 * 1024
        let chunk = Data(repeating: 0x41, count: fourMB)
        let shrinkStep = CounterBox()
        do {
            _ = try await RawStreamDownloader.download(chunkSize: fourMB, maxBytes: RawDownloadPolicy.hardCapBytes) { _, onHead, onChunk in
                await shrinkStep.increment()
                let step = await shrinkStep.count
                if step <= 2 {
                    let start = Int64((step - 1) * fourMB)
                    let end = start + Int64(fourMB) - 1
                    let head = RawStreamHead(status: 206, headers: ["content-range": "bytes \(start)-\(end)/*"])
                    try onHead(head)
                    try onChunk(chunk)
                    return head
                }
                let head = RawStreamHead(status: 416, headers: ["content-range": "bytes */5242880"])
                try onHead(head)
                return head
            }
            Issue.record("Expected 409 on shrunk 416")
        } catch let error as APIError {
            #expect(error.statusCode == 409)
            #expect(error.localizedDescription == Copy.Docs.previewChanged)
        }

        // Unknown-total download with 416 matching offset succeeds.
        let okStep = CounterBox()
        let okURL = try await RawStreamDownloader.download(chunkSize: fourMB, maxBytes: RawDownloadPolicy.hardCapBytes) { _, onHead, onChunk in
            await okStep.increment()
            let step = await okStep.count
            if step <= 2 {
                let start = Int64((step - 1) * fourMB)
                let end = start + Int64(fourMB) - 1
                let head = RawStreamHead(status: 206, headers: ["content-range": "bytes \(start)-\(end)/*"])
                try onHead(head)
                try onChunk(chunk)
                return head
            }
            let head = RawStreamHead(status: 416, headers: ["content-range": "bytes */\(2 * fourMB)"])
            try onHead(head)
            return head
        }
        defer { PreviewTempFile.remove(okURL) }
        let okSize = (try FileManager.default.attributesOfItem(atPath: okURL.path)[.size] as? NSNumber)?.int64Value ?? -1
        #expect(okSize == Int64(2 * fourMB))
    }

    @MainActor
    @Test func mediaPreviewRetryTearsDownDeadPlayerAndIgnoresStaleLoaderErrors() {
        let key = FileKey(place: .session("s1"), path: "clip.mp4")
        let slowFake = FakePreviewFiles(rawRange: { _, _, _ in
            try await Task.sleep(for: .seconds(10))
            return RawByteRange(data: Data(), start: 0, totalSize: 1024 * 1024, contentType: "video/mp4")
        })
        let model = MediaPreviewModel(file: key, isVideo: true, service: slowFake, fileSize: 1024 * 1024)
        model.startPlayback()
        let firstPlayer = model.player
        let firstLoader = model.loader
        #expect(firstPlayer != nil)
        #expect(firstLoader != nil)

        // Error from an unrelated loader is ignored.
        let staleLoader = RelayMediaResourceLoader(
            file: key,
            service: FakePreviewFiles(),
            knownSize: 1024 * 1024,
            fileExtension: "mp4"
        ) { _, _ in }
        model.handleError(APIError.serverError(statusCode: 500, message: "stale"), from: staleLoader)
        #expect(model.player === firstPlayer)
        #expect(model.errorMessage == nil)

        // Error from the active loader tears down player and loader so retry builds fresh ones.
        model.handleError(APIError.serverError(statusCode: 500, message: "Boom"), from: firstLoader!)
        #expect(model.player == nil)
        #expect(model.loader == nil)
        #expect(!model.isPlaying)
        #expect(model.errorMessage == "Boom")

        model.startPlayback()
        #expect(model.player != nil)
        #expect(model.player !== firstPlayer)
        #expect(model.loader !== firstLoader)
        model.stop()

        // Late error after stop is ignored.
        model.handleError(APIError.serverError(statusCode: 500, message: "late"), from: firstLoader!)
        #expect(model.errorMessage == nil)
    }

    @Test func relayMediaCoordinatorSendsMetadataOnceAndAvoidsTaskRegistrationLeaks() async {
        let total: Int64 = 5 * 1024 * 1024
        let events = SyncLog()
        let coordinator = RelayMediaFetchCoordinator(knownTotal: nil, fileExtension: "mp4") { start, length in
            return RawByteRange(data: Data(repeating: 2, count: length), start: start, totalSize: total, contentType: "video/mp4")
        }

        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            coordinator.start(
                offset: 0,
                requestedLength: Int(total),
                requestsAllToEnd: false,
                needsMetadata: true,
                onMetadata: { _, _ in events.append("meta") },
                onData: { _ in events.append("data") },
                onFinish: { _ in done.resume() }
            )
        }
        let seen = events.values
        #expect(seen.filter { $0 == "meta" }.count == 1)
        #expect(seen.first == "meta")
        #expect(seen.filter { $0 == "data" }.count == 3)
        #expect(coordinator.activeCount == 0)

        // Rapid start and immediate cancel leaves no leaked entries.
        let fast = RelayMediaFetchCoordinator(knownTotal: 4, fileExtension: "mp4") { start, _ in
            return RawByteRange(data: Data([1, 2, 3, 4]), start: start, totalSize: 4, contentType: "video/mp4")
        }
        for i in 0..<100 {
            let id = fast.start(
                offset: 0,
                requestedLength: 4,
                requestsAllToEnd: false,
                onMetadata: { _, _ in },
                onData: { _ in },
                onFinish: { _ in }
            )
            if i % 2 == 0 { fast.cancel(id) }
        }
        for _ in 0..<100 where fast.activeCount > 0 {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(fast.activeCount == 0)
    }

    @MainActor
    @Test func tablePreviewKeepsDisplayedSheetCleanWhenSwitchFails() async {
        let requested = CounterBox()
        let shouldFail = CounterBox()
        let fake = FakePreviewFiles(table: { _, sheet, offset, _ in
            await requested.addValue("\(sheet ?? ""):offset=\(offset)")
            if sheet == "Sheet2" {
                if await shouldFail.count == 0 {
                    throw APIError.serverError(statusCode: 500, message: "Sheet2 offline")
                }
                return TablePage(
                    sheet: "Sheet2",
                    sheets: ["Sheet1", "Sheet2"],
                    headers: ["B"],
                    rows: [["s2-r0"]],
                    totalRows: 10,
                    totalCols: 1,
                    offset: offset
                )
            }
            return TablePage(
                sheet: "Sheet1",
                sheets: ["Sheet1", "Sheet2"],
                headers: ["A"],
                rows: [["s1-r0"]],
                totalRows: 1000,
                totalCols: 1,
                offset: offset
            )
        })

        let model = TablePreviewModel(file: sampleKey, service: fake)
        await model.loadInitial()
        #expect(model.sheet == "Sheet1")
        #expect(model.headers == ["A"])

        await model.selectSheet("Sheet2")
        #expect(model.sheet == "Sheet1")
        #expect(model.pendingSheet == "Sheet2")
        #expect(model.errorMessage == "Sheet2 offline")
        #expect(model.row(at: 0) == ["s1-r0"])

        // Scrolling or paging must not fetch Sheet2 page 1 into Sheet1's view.
        let callsBeforeScroll = await requested.values.count
        model.rowAppeared(250)
        await model.loadPage(1)
        try? await Task.sleep(for: .milliseconds(20))
        #expect(await requested.values.count == callsBeforeScroll)
        #expect(model.headers == ["A"])
        #expect(model.row(at: 0) == ["s1-r0"])

        // Retrying finishes the Sheet2 switch cleanly.
        await shouldFail.increment()
        await model.retry()
        #expect(model.sheet == "Sheet2")
        #expect(model.pendingSheet == nil)
        #expect(model.errorMessage == nil)
        #expect(model.headers == ["B"])
        #expect(model.row(at: 0) == ["s2-r0"])
        #expect(model.totalRows == 10)

        // Switching back to the displayed sheet cancels a pending switch cleanly.
        let nextModel = TablePreviewModel(file: sampleKey, service: FakePreviewFiles(table: { _, sheet, offset, _ in
            if sheet == "Sheet2" { throw APIError.serverError(statusCode: 500, message: "fail") }
            return TablePage(sheet: "Sheet1", sheets: ["Sheet1", "Sheet2"], headers: ["A"], rows: [["ok"]], totalRows: 1, totalCols: 1, offset: offset)
        }))
        await nextModel.loadInitial()
        await nextModel.selectSheet("Sheet2")
        #expect(nextModel.pendingSheet == "Sheet2")
        await nextModel.selectSheet("Sheet1")
        #expect(nextModel.pendingSheet == nil)
        #expect(nextModel.errorMessage == nil)
        #expect(nextModel.sheet == "Sheet1")
    }

    @MainActor
    @Test func documentPreviewShowsRestartStateAfterCancel() async throws {
        let (tempURL, handle) = try PreviewTempFile.create(fileExtension: "pdf")
        try handle.write(contentsOf: Data("PDF".utf8))
        try handle.close()
        let attempt = CounterBox()
        let fake = FakePreviewFiles(downloadRaw: { _, _, _ in
            await attempt.increment()
            if await attempt.count == 1 {
                try await Task.sleep(for: .seconds(10))
            }
            return tempURL
        })

        let key = FileKey(place: .session("s1"), path: "small.pdf")
        let model = DocumentPreviewModel(file: key, kind: .pdf, service: fake, fileSize: 10 * 1024 * 1024)
        model.prepare()
        #expect(model.isDownloading)
        model.cancelDownload()
        #expect(!model.isDownloading)
        #expect(model.isCancelled)
        #expect(!model.restartButtonTitle.isEmpty)

        model.startDownload()
        #expect(!model.isCancelled)
        for _ in 0..<50 where model.resolvedURL == nil {
            try? await Task.sleep(for: .milliseconds(5))
        }
        #expect(model.resolvedURL == tempURL)
        model.cleanup()
        #expect(!model.isCancelled)
    }

    @MainActor
    @Test func archivePreviewKeepsListingOnShowMoreErrorAndBlocksStaleEntryRace() async {
        let key = FileKey(place: .session("s1"), path: "bundle.zip")
        let page2Fail = CounterBox()
        let fake = FakePreviewFiles(
            archive: { _, offset, limit in
                if offset >= 200, await page2Fail.count == 0 {
                    throw APIError.serverError(statusCode: 500, message: "Page 2 failed")
                }
                let total = 205
                let items = (offset..<min(total, offset + limit)).map { idx in
                    ArchiveEntry(
                        path: idx == 0 ? "../escape" : "file-\(idx).txt",
                        size: 20,
                        compressedSize: 10,
                        isDir: false,
                        isSafe: idx != 0,
                        unsafeReason: idx == 0 ? "path" : nil,
                        rowIndex: idx
                    )
                }
                return ArchivePage(format: "zip", entries: items, totalEntries: total, offset: offset, isComplete: true)
            },
            archiveEntry: { _, member in
                try await Task.sleep(for: .milliseconds(80))
                return ArchiveEntryContent(path: "bundle.zip", member: member, content: "Safe A contents", size: 15)
            }
        )

        let model = ArchivePreviewModel(file: key, service: fake)
        await model.loadInitial()
        #expect(model.visibleEntries.count == 200)

        await model.showMore()
        #expect(model.errorMessage == nil)
        #expect(model.loadMoreError == "Page 2 failed")
        #expect(model.visibleEntries.count == 200)

        await page2Fail.increment()
        await model.showMore()
        #expect(model.loadMoreError == nil)
        #expect(model.visibleEntries.count == 205)

        // Tapping an unsafe entry while a safe entry loads cancels the stale result cleanly.
        let safeTask = Task { await model.openEntry(model.entries[1]) }
        for _ in 0..<50 where !model.isOpeningEntry {
            try? await Task.sleep(for: .milliseconds(2))
        }
        await model.openEntry(model.entries[0])
        #expect(!model.isOpeningEntry)
        #expect(model.selectedEntry?.path == "../escape")
        #expect(model.entryError == Copy.Docs.unsafeEntry)
        await safeTask.value
        #expect(model.openedEntry == nil)
        #expect(model.selectedEntry?.path == "../escape")
        #expect(model.entryError == Copy.Docs.unsafeEntry)
    }

    @Test func previewErrorDistinguishesMissingRouteFromFileNotFound() {
        let missingRoute = APIError.serverError(statusCode: 404, message: "Not Found")
        let emptyRoute = APIError.serverError(statusCode: 404, message: "")
        let missingSheet = APIError.serverError(statusCode: 404, message: "Sheet not found")
        #expect(PreviewError.isRouteMissing(missingRoute))
        #expect(PreviewError.isRouteMissing(emptyRoute))
        #expect(!PreviewError.isRouteMissing(missingSheet))
        #expect(PreviewError.message(for: missingRoute) == Copy.Docs.updateMacForPreviews)
        #expect(PreviewError.message(for: missingSheet) == "Sheet not found")
        #expect(PreviewError.message(for: APIError.networkError("reset")) == Copy.Docs.lostConnection)
        #expect(PreviewError.message(for: APIError.relay(.replyTooLarge)) == Copy.Docs.previewTooLarge)
    }
}
