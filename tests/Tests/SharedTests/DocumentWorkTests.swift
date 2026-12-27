import Foundation
import Testing
@testable import Shared

struct DocumentWorkTests {
    @Test func sideQuestionPreservesCaseAndBreaks() {
        #expect(SideQuestion.command("/side Why B?\nWhy A?")?.text == "Why B?\nWhy A?")
        #expect(SideQuestion.command("/side")?.text == "")
        #expect(SideQuestion.command("/sideways") == nil)
        #expect(SideQuestion.keyName(in: "Check " + "AKIA" + "IOSFODNN7EXAMPLE") == "AWS_ACCESS_KEY_ID")
        #expect(SideQuestion.keyName(in: "Why B?") == nil)
    }

    @Test func pasteReturnsToItsPlace() throws {
        var draft = PastedDraft("before after")
        let text = "~~~/~~~\n" + String(repeating: "文\n", count: 200)
        draft.change("before " + text + "after")
        var file = PastedDraft(draft.message)
        let first = try #require(file.files.first)
        let malformed = draft.message.replacingOccurrences(of: ".txt:7\n", with: ".txt:-1\n")
        #expect(PastedDraft(malformed).prompt == malformed)
        #expect(file.prompt == "before after")
        #expect(first.text == text)
        file.inline(first.id)
        #expect(file.message == "before " + text + "after")
        draft.change("why?")
        #expect(PastedDraft(draft.message).prompt == "why?")
        var plain = PastedDraft("")
        plain.change(text)
        #expect(PastedDraft(plain.message.trimmingCharacters(in: .whitespacesAndNewlines)).files.first?.text == text)
        var inline = PastedDraft(text)
        inline.change(text + "a")
        #expect(inline.message == text + "a")
    }

    @Test func countBlankLinesInPaste() {
        var draft = PastedDraft("")
        draft.change(String(repeating: "\r\n", count: 199))
        #expect(draft.files.isEmpty)
        var blank = PastedDraft("")
        blank.change(String(repeating: "\n", count: 200))
        #expect(blank.files.count == 1)
    }

    @Test func largePasteRoundTripsAndCanBecomeTextAgain() {
        var draft = PastedDraft("Before after")
        let lines = String(repeating: "one\r\n", count: 200) + "~~~"
        draft.change("Before " + lines + "after")
        #expect(draft.prompt == "Before after")
        draft.change("Before after" + String(repeating: "é", count: 10241))
        var read = PastedDraft(draft.message)
        #expect(read.files.map(\.text) == [lines, String(repeating: "é", count: 10241)])
        guard let first = read.files.first else { return }
        read.files[0].text += " edited"
        read.inline(first.id)
        #expect(PastedDraft(read.message).prompt == "Before after\n" + lines + " edited")
        #expect(read.files.count == 1)
    }

    @Test func oversizedFilesStayOnMac() {
        #expect(PastedDraft.useInPlace(bytes: 2_000_000_000))
        #expect(PastedDraft.useInPlace(bytes: nil))
        #expect(!PastedDraft.useInPlace(bytes: 200))
    }

    @Test func pasteAtLimitsStaysInline() {
        for input in [String(repeating: "a", count: 20480), String(repeating: "x\n", count: 199) + "x"] {
            var draft = PastedDraft("")
            draft.change(input)
            #expect(draft.files.isEmpty && draft.message == input)
        }
    }

    @Test func theSentencesOfADocumentSayHowManyMoreThereAre() {
        var file = ChangedFileItem(path: "report.pdf", status: "modified")
        #expect(file.docLines.isEmpty)
        file.docDiff = ["Page 3: changed"]
        #expect(file.docLines == ["Page 3: changed"])
        file.docDiffMore = 4
        #expect(file.docLines == ["Page 3: changed", Copy.Docs.moreDiffLines(4)])
    }

    // MARK: - DocumentMeta

    @Test func decodesDocumentMetaAndRoundTrips() throws {
        let meta = try Made.decode(DocumentMeta.self, [
            "pages": 42,
            "rows": 200_000,
            "cols": 4,
            "sheets": ["Sheet1", "Prices", "Notes"],
            "duration_seconds": 125.5,
            "entry_count": 1420,
            "format": "xlsx",
            "can_edit_as_text": false,
            "can_preview_table": true,
            "can_extract_text": true,
        ])

        #expect(meta.pages == 42)
        #expect(meta.rows == 200_000)
        #expect(meta.cols == 4)
        #expect(meta.sheets == ["Sheet1", "Prices", "Notes"])
        #expect(meta.durationSeconds == 125.5)
        #expect(meta.entryCount == 1420)
        #expect(meta.format == "xlsx")
        #expect(!meta.canEditAsText)
        #expect(meta.canPreviewTable)
        #expect(meta.canExtractText)
        #expect(try JSONDecoder().decode(DocumentMeta.self, from: JSONEncoder().encode(meta)) == meta)
    }

    @Test func decodesEmptyAndMalformedDocumentMetaKindly() throws {
        let empty = try Made.decode(DocumentMeta.self, [:])
        #expect(empty == DocumentMeta())

        let noisy = try Made.decode(DocumentMeta.self, [
            "pages": -3,
            "rows": "lots",
            "cols": NSNull(),
            "sheets": ["Prices", "", 42, NSNull()],
            "duration_seconds": -1.5,
            "entry_count": -10,
            "format": "",
            "can_edit_as_text": "yes",
        ])
        #expect(noisy.pages == nil)
        #expect(noisy.rows == nil)
        #expect(noisy.cols == nil)
        #expect(noisy.sheets == ["Prices"])
        #expect(noisy.durationSeconds == nil)
        #expect(noisy.entryCount == nil)
        #expect(noisy.format == nil)
        #expect(!noisy.canEditAsText)
    }

    // MARK: - TablePage

    @Test func decodesTablePageFromContractExampleAndRoundTrips() throws {
        let page = try Made.decode(TablePage.self, [
            "sheet": "Prices",
            "sheets": ["Sheet1", "Prices", "Notes"],
            "headers": ["Row", "SKU", "Region", "Price"],
            "rows": [
                ["14", "A-104", "EU", "145.00"],
                ["15", "A-105", "US", "89.50"],
            ],
            "total_rows": 200_000,
            "total_cols": 4,
            "offset": 13,
            "is_complete": true,
            "truncated_cells": 0,
        ])

        #expect(page.sheet == "Prices")
        #expect(page.showsSheetSwitcher)
        #expect(!page.isEmpty)
        #expect(page.headers == ["Row", "SKU", "Region", "Price"])
        #expect(page.rows.count == 2)
        #expect(page.rows[0] == ["14", "A-104", "EU", "145.00"])
        #expect(page.totalRows == 200_000)
        #expect(page.totalCols == 4)
        #expect(page.offset == 13)
        #expect(page.isComplete)
        #expect(page.truncatedCells == 0)
        #expect(try JSONDecoder().decode(TablePage.self, from: JSONEncoder().encode(page)) == page)
    }

    @Test func tablePageKeepsColumnAlignmentAndHandlesEmpty() throws {
        let empty = try Made.decode(TablePage.self, [:])
        #expect(empty.isEmpty)
        #expect(!empty.showsSheetSwitcher)
        #expect(empty.isComplete)

        let noisy = try Made.decode(TablePage.self, [
            "sheets": ["Only", ""],
            "headers": ["A", NSNull(), "C"],
            "rows": [
                ["1", NSNull(), "x"],
                "broken row",
                ["2", 99, "y"],
            ],
            "total_rows": -5,
            "offset": -2,
            "truncated_cells": -1,
        ])
        #expect(!noisy.showsSheetSwitcher)
        #expect(noisy.headers == ["A", "", "C"])
        #expect(noisy.rows == [["1", "", "x"], ["2", "", "y"]])
        #expect(noisy.offset == 0)
        #expect(noisy.totalRows == 2)
        #expect(noisy.totalCols == 3)
        #expect(noisy.truncatedCells == 0)

        let omittedTotals = try Made.decode(TablePage.self, [
            "offset": 10,
            "headers": ["Row", "SKU"],
            "rows": [["11", "A-104"], ["12", "A-105"]],
        ])
        #expect(omittedTotals.totalRows == 12)
        #expect(omittedTotals.totalCols == 2)

        let maxOffset = try Made.decode(TablePage.self, [
            "offset": Int.max,
            "rows": [["a"]],
        ])
        #expect(maxOffset.offset == Int.max)
        #expect(maxOffset.totalRows == Int.max)
    }

    // MARK: - ArchivePage & ArchiveEntryContent

    @Test func decodesArchivePageWithSafetyDefaultsAndRoundTrips() throws {
        let page = try Made.decode(ArchivePage.self, [
            "format": "zip",
            "entries": [
                [
                    "path": "docs/readme.md",
                    "size": 1024,
                    "compressed_size": 512,
                    "modified_at": "2026-12-20T09:00:00Z",
                    "is_dir": false,
                    "is_safe": true,
                ],
                [
                    "path": "../escape",
                    "size": 10,
                    "is_safe": false,
                    "unsafe_reason": "traversal",
                ],
                [
                    "path": "mystery.txt",
                    "size": 20,
                ],
                [
                    "path": "",
                    "size": 5,
                ],
                42,
            ],
            "total_entries": 1420,
            "offset": 0,
            "is_complete": false,
        ])

        #expect(page.format == "zip")
        #expect(page.entries.count == 3)
        #expect(page.entries[0].isSafe)
        #expect(page.entries[0].compressedSize == 512)
        #expect(!page.entries[1].isSafe)
        #expect(page.entries[1].unsafeReason == "traversal")
        #expect(page.entries[1].compressedSize == nil)
        // Missing is_safe fails closed.
        #expect(!page.entries[2].isSafe)
        #expect(page.totalEntries == 1420)
        #expect(!page.isComplete)
        #expect(try JSONDecoder().decode(ArchivePage.self, from: JSONEncoder().encode(page)) == page)

        let empty = try Made.decode(ArchivePage.self, [:])
        #expect(empty.isEmpty)
        #expect(empty.isComplete)

        let duplicates = try Made.decode(ArchivePage.self, [
            "format": "tar",
            "offset": 200,
            "entries": [
                ["path": "notes.txt", "size": 10, "is_safe": true],
                ["path": "notes.txt", "size": 25, "is_safe": true],
            ],
        ])
        #expect(duplicates.entries.count == 2)
        #expect(duplicates.totalEntries == 202)
        #expect(duplicates.entries[0].id != duplicates.entries[1].id)
        #expect(duplicates.entries[0].id == "200:notes.txt")
        #expect(duplicates.entries[1].id == "201:notes.txt")
        let encodedDup = try #require(
            JSONSerialization.jsonObject(with: JSONEncoder().encode(duplicates)) as? [String: Any]
        )
        let encodedEntries = try #require(encodedDup["entries"] as? [[String: Any]])
        #expect(encodedEntries[0]["rowIndex"] == nil)
        #expect(try JSONDecoder().decode(ArchivePage.self, from: JSONEncoder().encode(duplicates)) == duplicates)

        let maxOffset = try Made.decode(ArchivePage.self, [
            "offset": Int.max,
            "entries": [
                ["path": "a.txt", "is_safe": true],
                ["path": "b.txt", "is_safe": true],
            ],
        ])
        #expect(maxOffset.offset == Int.max)
        #expect(maxOffset.totalEntries == Int.max)
        #expect(maxOffset.entries[0].rowIndex == Int.max)
        #expect(maxOffset.entries[1].rowIndex == Int.max)
        let directMax = ArchivePage(
            entries: [ArchiveEntry(path: "a.txt", isSafe: true), ArchiveEntry(path: "b.txt", isSafe: true)],
            offset: Int.max
        )
        #expect(directMax.entries[0].rowIndex == Int.max)
        #expect(directMax.entries[1].rowIndex == Int.max)
    }

    @Test func decodesArchiveEntryContentKindly() throws {
        let entry = try Made.decode(ArchiveEntryContent.self, [
            "path": "bundle.zip",
            "member": "docs/readme.md",
            "content": "Hello",
            "size": 5,
            "is_truncated": true,
            "is_secret_masked": true,
        ])
        #expect(entry.path == "bundle.zip")
        #expect(entry.member == "docs/readme.md")
        #expect(entry.content == "Hello")
        #expect(entry.size == 5)
        #expect(entry.isTruncated)
        #expect(entry.isSecretMasked)
        #expect(try JSONDecoder().decode(ArchiveEntryContent.self, from: JSONEncoder().encode(entry)) == entry)

        let empty = try Made.decode(ArchiveEntryContent.self, [:])
        #expect(empty == ArchiveEntryContent())
    }

    // MARK: - ChangedFileItem doc_diff

    @Test func decodesDocDiffKindlyAndSupportsOlderHelpers() throws {
        let older = try Made.decode(ChangedFileItem.self, [
            "path": "report.pdf",
            "status": "M",
        ])
        #expect(older.docDiff.isEmpty)
        #expect(older.docDiffMore == 0)

        let updated = try Made.decode(ChangedFileItem.self, [
            "path": "report.pdf",
            "status": "M",
            "doc_diff": ["Page 3: changed “$120” to “$145”", "", 42, NSNull()],
            "doc_diff_more": 4,
        ])
        #expect(updated.docDiff == ["Page 3: changed “$120” to “$145”"])
        #expect(updated.docDiffMore == 4)
        #expect(try JSONDecoder().decode(ChangedFileItem.self, from: JSONEncoder().encode(updated)) == updated)

        let negative = try Made.decode(ChangedFileItem.self, [
            "path": "deck.pptx",
            "doc_diff_more": -2,
        ])
        #expect(negative.docDiffMore == 0)
    }

    // MARK: - MCPAppDescriptor

    @Test func decodesMCPAppDescriptorAndValidatesAllowedTools() throws {
        let app = try Made.decode(MCPAppDescriptor.self, [
            "html": "<!doctype html><p>Hi</p>",
            "csp": "default-src 'none'",
            "title": "Linear board",
            "server_id": "srv_linear",
            "allowed_tools": ["list_issues", "", "  ", 12],
        ])
        #expect(app.html == "<!doctype html><p>Hi</p>")
        #expect(app.csp == "default-src 'none'")
        #expect(app.title == "Linear board")
        #expect(app.serverID == "srv_linear")
        #expect(app.allowedTools == ["list_issues"])
        #expect(app.allows(serverID: "srv_linear", toolName: "list_issues"))
        #expect(!app.allows(serverID: " srv_linear ", toolName: "list_issues"))
        #expect(!app.allows(serverID: "srv_linear", toolName: "list_issues\n"))
        #expect(!app.allows(serverID: "srv_linear", toolName: " list_issues"))
        #expect(!app.allows(serverID: "srv_other", toolName: "list_issues"))
        #expect(!app.allows(serverID: "srv_linear", toolName: "delete_issue"))
        #expect(!app.allows(serverID: "", toolName: "list_issues"))
        #expect(try JSONDecoder().decode(MCPAppDescriptor.self, from: JSONEncoder().encode(app)) == app)

        let blankCSP = try Made.decode(MCPAppDescriptor.self, ["csp": ""])
        #expect(blankCSP.csp == nil)

        let empty = try Made.decode(MCPAppDescriptor.self, [:])
        #expect(!empty.allows(serverID: "", toolName: ""))
    }

    // MARK: - Attachments & ClientEvent

    @Test func decodesAttachmentsOnMessagesAndSteersKindly() throws {
        let olderMessage = try Made.decode(ChatMessage.self, [
            "id": "m1",
            "role": "user",
            "content": "Hi",
        ])
        #expect(olderMessage.attachments.isEmpty)

        let olderSteer = try Made.decode(QueuedSteer.self, [
            "id": "st1",
            "content": "Wait",
        ])
        #expect(olderSteer.attachments.isEmpty)

        let rawAttachments: [Any] = (1...6).map { index in
            [
                "kind": index == 2 ? "future_kind" : "window",
                "title": "App \(index)",
                "source": "window:App\(index)",
                "text": "Text \(index)",
            ]
        } + ["bad", NSNull()]

        let msg = try Made.decode(ChatMessage.self, [
            "id": "m2",
            "session_id": "s1",
            "role": "user",
            "content": "Look at this",
            "attachments": rawAttachments,
        ])
        #expect(msg.attachments.count == MessageAttachment.maxCount)
        #expect(msg.attachments[0].knownKind == .window)
        #expect(msg.attachments[0].kind == "window")
        #expect(msg.attachments[1].knownKind == nil)
        #expect(msg.attachments[1].kind == "future_kind")
        #expect(msg.attachments[3].title == "App 4")
        let reencodedMsgData = try JSONEncoder().encode(msg)
        let reencodedMsg = try #require(JSONSerialization.jsonObject(with: reencodedMsgData) as? [String: Any])
        let reencodedAttachments = try #require(reencodedMsg["attachments"] as? [[String: Any]])
        #expect(reencodedAttachments[1]["kind"] as? String == "future_kind")
        #expect(try JSONDecoder().decode(ChatMessage.self, from: reencodedMsgData) == msg)

        let steer = try Made.decode(QueuedSteer.self, [
            "id": "st2",
            "content": "Also check",
            "mode": "queue",
            "attachments": rawAttachments,
        ])
        #expect(steer.attachments.count == MessageAttachment.maxCount)
        #expect(steer.attachments[0].source == "window:App1")
        #expect(steer.attachments[1].kind == "future_kind")
        #expect(try JSONDecoder().decode(QueuedSteer.self, from: JSONEncoder().encode(steer)) == steer)

        let blankKinds: [Any] = [
            [:] as [String: Any],
            ["kind": "   "],
            ["kind": ""],
            ["kind": 42],
            ["kind": "window", "title": "Safari", "source": "window:Safari", "text": "Page text"],
            ["kind": "future_kind", "title": "Future", "source": "future:1", "text": "Data"],
        ]
        let filteredMsg = try Made.decode(ChatMessage.self, [
            "id": "m3",
            "role": "user",
            "content": "Check",
            "attachments": blankKinds,
        ])
        #expect(filteredMsg.attachments.map(\.kind) == ["window", "future_kind"])
        #expect(filteredMsg.attachments[0].title == "Safari")
        let filteredSteer = try Made.decode(QueuedSteer.self, [
            "id": "st3",
            "content": "Check",
            "attachments": blankKinds,
        ])
        #expect(filteredSteer.attachments.map(\.kind) == ["window", "future_kind"])
        #expect(filteredSteer.attachments[0].title == "Safari")
    }

    @Test func encodesClientEventPayloadsWithAndWithoutAttachments() throws {
        func jsonObject(_ event: ClientEvent) throws -> [String: Any] {
            let data = try JSONEncoder().encode(event)
            return try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
        }

        let plainSend = try jsonObject(.sendMessage(content: "Hello", images: []))
        #expect(plainSend["type"] as? String == "send_message")
        #expect(plainSend["attachments"] == nil)

        let plainSteer = try jsonObject(.steer(content: "Hold", mode: .queue, images: []))
        #expect(plainSteer["type"] as? String == "steer")
        #expect(plainSteer["attachments"] == nil)

        let att = MessageAttachment(kind: .window, title: "Safari", source: "window:Safari", text: "Page text")
        let attachedSend = try jsonObject(.sendMessage(content: "Check", images: [], attachments: [att]))
        let sendItems = try #require(attachedSend["attachments"] as? [[String: Any]])
        #expect(sendItems.count == 1)
        #expect(sendItems[0]["kind"] as? String == "window")
        #expect(sendItems[0]["title"] as? String == "Safari")
        #expect(sendItems[0]["source"] as? String == "window:Safari")
        #expect(sendItems[0]["text"] as? String == "Page text")

        let attachedSteer = try jsonObject(.steer(content: "Now", mode: .interrupt, images: [], attachments: [att]))
        #expect(attachedSteer["mode"] as? String == "interrupt")
        let steerItems = try #require(attachedSteer["attachments"] as? [[String: Any]])
        #expect(steerItems.count == 1)
        #expect(steerItems[0]["title"] as? String == "Safari")

        let oversizedText = String(repeating: "a", count: MessageAttachment.maxTextBytes - 1) + "\u{00E9}"
        let clamped = MessageAttachment(kind: .window, title: "Big", source: "window:Big", text: oversizedText)
        #expect(clamped.text.utf8.count == MessageAttachment.maxTextBytes - 1)
        let many = (1...6).map { index in
            MessageAttachment(kind: .window, title: "W\(index)", source: "window:W\(index)", text: oversizedText)
        }
        let cappedSend = try jsonObject(.sendMessage(content: "Check", images: [], attachments: many))
        let cappedItems = try #require(cappedSend["attachments"] as? [[String: Any]])
        #expect(cappedItems.count == MessageAttachment.maxCount)
        #expect((cappedItems[0]["text"] as? String)?.utf8.count == MessageAttachment.maxTextBytes - 1)
    }

    // MARK: - MathParser

    @Test func splitsDisplayAndInlineMathDelimiters() {
        #expect(MathParser.split("").isEmpty)
        #expect(MathParser.split("Plain text").elementsEqual([.text("Plain text")]))

        #expect(
            MathParser.split("Before $$E = mc^2$$ after") == [
                .text("Before "),
                .displayMath("E = mc^2"),
                .text(" after"),
            ]
        )
        #expect(
            MathParser.split("$$\n  \\int_0^1 x\\,dx \n$$") == [
                .displayMath(#"\int_0^1 x\,dx"#),
            ]
        )
        #expect(
            MathParser.split(#"Show \[a^2 + b^2 = c^2\] here."#) == [
                .text("Show "),
                .displayMath("a^2 + b^2 = c^2"),
                .text(" here."),
            ]
        )
        #expect(
            MathParser.split("If $x = 1$, then $y = 2$.") == [
                .text("If "),
                .inlineMath("x = 1"),
                .text(", then "),
                .inlineMath("y = 2"),
                .text("."),
            ]
        )
        #expect(
            MathParser.split(#"Inline \(f(x) = x^2\) works."#) == [
                .text("Inline "),
                .inlineMath("f(x) = x^2"),
                .text(" works."),
            ]
        )
        #expect(
            MathParser.split("($a$)") == [
                .text("("),
                .inlineMath("a"),
                .text(")"),
            ]
        )
    }

    @Test func keepsCurrencyPlainAndExtractsNearbyMath() {
        let plainCases = [
            "It costs $5.",
            "Changed from $120 to $145.",
            "Changed “$120” to “$145”.",
            "Range is $120-$145.",
            "Ratio $100/$200.",
            "Budget: $5,000 ($100 off).",
            "US$5 and CA$10.",
            "Prices: $10, $20, $30.",
        ]
        for sample in plainCases {
            #expect(MathParser.split(sample) == [.text(sample)])
        }

        #expect(
            MathParser.split("It rose from $5 to $10, and $P(n) = a + bn^2$ holds.") == [
                .text("It rose from $5 to $10, and "),
                .inlineMath("P(n) = a + bn^2"),
                .text(" holds."),
            ]
        )
        #expect(
            MathParser.split("Cost $5 ($x$)") == [
                .text("Cost $5 ("),
                .inlineMath("x"),
                .text(")"),
            ]
        )
        #expect(
            MathParser.split("Price $5:$$E = mc^2$$") == [
                .text("Price $5:"),
                .displayMath("E = mc^2"),
            ]
        )
        #expect(
            MathParser.split("Cost $5 (\"$x$\")") == [
                .text("Cost $5 (\""),
                .inlineMath("x"),
                .text("\")"),
            ]
        )
        #expect(
            MathParser.split("Cost $5, “$x$”.") == [
                .text("Cost $5, “"),
                .inlineMath("x"),
                .text("”."),
            ]
        )
        #expect(
            MathParser.split("Cost $5, ‘$x$’.") == [
                .text("Cost $5, ‘"),
                .inlineMath("x"),
                .text("’."),
            ]
        )
        for sep in ["-", "–", "\u{2014}", "/", ",", ":", ";"] {
            #expect(
                MathParser.split("Range $5\(sep)$x$") == [
                    .text("Range $5\(sep)"),
                    .inlineMath("x"),
                ]
            )
        }
        let emphasizedCurrencyCases: [(String, [MathSegment])] = [
            (
                "Total cost is $5 when **$x = 1$**.",
                [.text("Total cost is $5 when **"), .inlineMath("x = 1"), .text("**.")]
            ),
            (
                "Cost **$5** and **$x$**",
                [.text("Cost **$5** and **"), .inlineMath("x"), .text("**")]
            ),
            (
                "Cost *$5* and *$x$*",
                [.text("Cost *$5* and *"), .inlineMath("x"), .text("*")]
            ),
            (
                "Cost _$5_ and _$x$_",
                [.text("Cost _$5_ and _"), .inlineMath("x"), .text("_")]
            ),
            (
                "Cost ~~$5~~ and ~~$x$~~",
                [.text("Cost ~~$5~~ and ~~"), .inlineMath("x"), .text("~~")]
            ),
            (
                "Cost $5**$x$**",
                [.text("Cost $5**"), .inlineMath("x"), .text("**")]
            ),
            (
                "Cost $5, '$x$'",
                [.text("Cost $5, '"), .inlineMath("x"), .text("'")]
            ),
        ]
        for (sample, expected) in emphasizedCurrencyCases {
            #expect(MathParser.split(sample) == expected)
        }
        #expect(
            MathParser.split("$L^*$ and $f'$ and $K^+$ and $5-1$ and $5:x$") == [
                .inlineMath("L^*"),
                .text(" and "),
                .inlineMath("f'"),
                .text(" and "),
                .inlineMath("K^+"),
                .text(" and "),
                .inlineMath("5-1"),
                .text(" and "),
                .inlineMath("5:x"),
            ]
        )
        #expect(MathParser.split("$x:$y$") == [.inlineMath("x:"), .text("y$")])
    }

    @Test func respectsEscapesCodeAndStreamingPartialDelimiters() {
        // Code spans and fences stay plain.
        let inlineCode = "Run `$x$` and ``$y$` `` now."
        #expect(MathParser.split(inlineCode) == [.text(inlineCode)])

        let currencyBeforeCode = "Costs $5; check `$HOME` in your shell."
        #expect(MathParser.split(currencyBeforeCode) == [.text(currencyBeforeCode)])
        let currencyBeforeMathCode = "Price is $5, not `$x$`."
        #expect(MathParser.split(currencyBeforeMathCode) == [.text(currencyBeforeMathCode)])

        let unclosedDisplayBeforeCode = "Typing $$ works like `echo $$`."
        #expect(MathParser.split(unclosedDisplayBeforeCode) == [.text(unclosedDisplayBeforeCode)])
        let unclosedDisplayBeforeFence = "Unclosed $$\n```sh\necho $$\n```"
        #expect(MathParser.split(unclosedDisplayBeforeFence) == [.text(unclosedDisplayBeforeFence)])
        let unclosedBracketBeforeCode = #"Start with \[ then see `arr\[0\]`."#
        #expect(MathParser.split(unclosedBracketBeforeCode) == [.text(unclosedBracketBeforeCode)])
        let unclosedParenBeforeCode = #"Start with \( then see `fn\(x\)`."#
        #expect(MathParser.split(unclosedParenBeforeCode) == [.text(unclosedParenBeforeCode)])

        let fenced = "```sh\necho $HOME\n```\nAnd $x$."
        #expect(MathParser.split(fenced) == [
            .text("```sh\necho $HOME\n```\nAnd "),
            .inlineMath("x"),
            .text("."),
        ])

        let unclosedTick = "Note `code and $x$."
        #expect(MathParser.split(unclosedTick) == [
            .text("Note `code and "),
            .inlineMath("x"),
            .text("."),
        ])
        #expect(
            MathParser.split("Look at `foo\n\nAnd $x$ with `bar`.") == [
                .text("Look at `foo\n\nAnd "),
                .inlineMath("x"),
                .text(" with `bar`."),
            ]
        )

        // Escaped delimiters and line breaks (`\\`).
        #expect(MathParser.split(#"Price \$x$ stays plain."#) == [.text(#"Price \$x$ stays plain."#)])
        #expect(MathParser.split(#"Keep \\(x\\) plain."#) == [.text(#"Keep \\(x\\) plain."#)])
        #expect(MathParser.split(#"Keep \\[x\\] plain."#) == [.text(#"Keep \\[x\\] plain."#)])
        #expect(MathParser.split(#"Slash \\$x$"#) == [.text(#"Slash \\"#), .inlineMath("x")])
        #expect(MathParser.split(#"$x = \$5$"#) == [.inlineMath(#"x = \$5"#)])
        #expect(MathParser.split(#"$$a \\$$"#) == [.displayMath(#"a \\"#)])
        #expect(MathParser.split(#"\[a \\\]"#) == [.displayMath(#"a \\"#)])
        #expect(MathParser.split(#"\(a \\\)"#) == [.inlineMath(#"a \\"#)])

        // Streaming partial, empty, whitespace-padded, and cross-paragraph delimiters stay plain.
        let partialCases = [
            "$$E = mc^2",
            #"\[a + b"#,
            #"\(x + y"#,
            "$x + y",
            "$$$$",
            "$$   $$",
            #"\(\)"#,
            #"\[\]"#,
            "$ x $",
            "$x $",
        ]
        for sample in partialCases {
            #expect(MathParser.split(sample) == [.text(sample)])
        }

        #expect(
            MathParser.split("$a + b\n\n$c$") == [
                .text("$a + b\n\n"),
                .inlineMath("c"),
            ]
        )
        #expect(
            MathParser.split("Incomplete $$a + b\n\nLater: $$c + d$$") == [
                .text("Incomplete $$a + b\n\nLater: "),
                .displayMath("c + d"),
            ]
        )
        #expect(
            MathParser.split(#"Incomplete \[a + b"# + "\n\n" + #"Later: \[c + d\]"#) == [
                .text(#"Incomplete \[a + b"# + "\n\nLater: "),
                .displayMath("c + d"),
            ]
        )
        #expect(
            MathParser.split("$$a\\\n\n$$b$$") == [
                .text("$$a\\\n\n"),
                .displayMath("b"),
            ]
        )
        #expect(MathParser.split("$a\\\n\nb$") == [.text("$a\\\n\nb$")])
        #expect(
            MathParser.split("\\[a\\\n\n\\[b\\]") == [
                .text("\\[a\\\n\n"),
                .displayMath("b"),
            ]
        )
        #expect(
            MathParser.split("\\(a\\\n\n\\(b\\)") == [
                .text("\\(a\\\n\n"),
                .inlineMath("b"),
            ]
        )
        #expect(MathParser.split("$a\\\r\n\r\nb$") == [.text("$a\\\r\n\r\nb$")])
    }

    // MARK: - Copy.Docs

    @Test func formatsCopyDocsStrings() {
        #expect(Copy.Docs.rowsRange(start: 1, end: 200, total: 200_000) == "Rows 1 to 200 of 200,000")
        #expect(Copy.Docs.archiveItems(shown: 200, total: 1420) == "200 of 1,420 items")
        #expect(Copy.Docs.archiveItems(shown: 1, total: 1) == "1 of 1 item")
        #expect(Copy.Docs.pageOf(current: 1, total: 1) == "Page 1 of 1")
        #expect(Copy.Docs.download("84 MB") == "Download 84 MB")
        #expect(Copy.Docs.openLinkTitle("example.com") == "Open example.com in your browser?")
        #expect(Copy.Docs.toolConfirm(app: "Linear", tool: "list_issues") == "Linear is waiting to run list_issues")
        #expect(Copy.Docs.windowChip(app: "Safari", size: "4.2 KB") == "Window: Safari, text 4.2 KB")
        #expect(Copy.Docs.readingDoc("pricing.xlsx") == "Reading pricing.xlsx")
        #expect(Copy.Docs.writingDoc("report.docx") == "Writing report.docx")
        #expect(Copy.Docs.ocrPage(3, of: "scan.pdf") == "Reading text from page 3 of scan.pdf")

        let staticSamples = [
            Copy.Docs.emptySheet,
            Copy.Docs.emptyArchive,
            Copy.Docs.unsafeEntry,
            Copy.Docs.entryTooLarge,
            Copy.Docs.unsupportedArchive,
            Copy.Docs.passwordProtectedPDF,
            Copy.Docs.couldNotOpenFile,
            Copy.Docs.mathRenderFallback,
            Copy.Docs.sandboxCaption,
            Copy.Docs.capturePermissionTitle,
            Copy.Docs.capturePermissionNote,
            Copy.Docs.captureBlockedApp,
            Copy.Docs.updateMacForPreviews,
        ]
        for text in staticSamples {
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
        }
    }
}
