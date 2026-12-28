import Foundation
import SwiftUI
import Testing
@testable import Shared

@Suite(.serialized)
struct MessageRichTests {
    @MainActor @Test func queueOrderDoesNotRestoreCancelledMessagesOrLoseNewArrivals() throws {
        let config = ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:19715", token: "test")
        let socket = SessionSocket(sessionID: "s", apiClient: APIClient(config: config))
        for id in ["a", "b", "new"] {
            socket.handleIncomingData(try JSONSerialization.data(withJSONObject: [
                "type": "steer_queued", "steer": ["id": id, "content": id, "queue_group": "turn"]
            ]))
        }
        #expect(socket.queuedSteers.first?.queueGroup == "turn")
        socket.handleIncomingData(try JSONSerialization.data(withJSONObject: [
            "type": "steers_reordered", "ids": ["b", "gone", "a"]
        ]))
        #expect(socket.queuedSteers.map(\.content) == ["b", "a", "new"])
    }

    // MARK: - SessionSocket attachments

    @Test func outgoingSocketEventsCarryAndCapAttachments() throws {
        #expect(SessionSocket.outgoingSendMessageEvent(content: "  \n ", images: [], attachments: []) == nil)
        #expect(SessionSocket.outgoingSteerEvent(content: " ", mode: .queue, images: [], attachments: []) == nil)

        let oversizedText = String(repeating: "x", count: MessageAttachment.maxTextBytes + 500)
        let many = (1...6).map { index in
            MessageAttachment(kind: .window, title: "App\(index)", source: "window:App\(index)", text: oversizedText)
        }

        let sendEvent = try #require(SessionSocket.outgoingSendMessageEvent(content: "  ", images: [], attachments: many))
        let sendJSON = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(sendEvent)) as? [String: Any])
        #expect(sendJSON["type"] as? String == "send_message")
        #expect(sendJSON["content"] as? String == "")
        let sendItems = try #require(sendJSON["attachments"] as? [[String: Any]])
        #expect(sendItems.count == MessageAttachment.maxCount)
        #expect((sendItems[0]["text"] as? String)?.utf8.count == MessageAttachment.maxTextBytes)

        let steerEvent = try #require(SessionSocket.outgoingSteerEvent(content: "Look", mode: .interrupt, images: [], attachments: [many[0]]))
        let steerJSON = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(steerEvent)) as? [String: Any])
        #expect(steerJSON["type"] as? String == "steer")
        #expect(steerJSON["mode"] as? String == "interrupt")
        let steerItems = try #require(steerJSON["attachments"] as? [[String: Any]])
        #expect(steerItems.count == 1)
        #expect(steerItems[0]["title"] as? String == "App1")
    }

    @MainActor
    @Test func sessionSocketDecodesIncomingAttachmentsAndOlderHelpers() throws {
        let config = ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:8765", token: "tok")
        let client = APIClient(config: config)
        let socket = SessionSocket(sessionID: "s1", apiClient: client)

        let created = try JSONSerialization.data(withJSONObject: [
            "type": "message_created",
            "message": [
                "id": "m1",
                "session_id": "s1",
                "role": "user",
                "content": "Check this window",
                "attachments": [
                    ["kind": "window", "title": "Safari", "source": "window:Safari", "text": "Hello"],
                    ["kind": "future", "title": "Other", "source": "other:1", "text": "World"],
                ],
            ],
        ])
        socket.handleIncomingData(created)
        #expect(socket.messages.count == 1)
        #expect(socket.messages[0].attachments.count == 2)
        #expect(socket.messages[0].attachments[0].knownKind == .window)
        #expect(socket.messages[0].attachments[1].kind == "future")

        let older = try JSONSerialization.data(withJSONObject: [
            "type": "message_created",
            "message": [
                "id": "m2",
                "session_id": "s1",
                "role": "user",
                "content": "No attachments field",
            ],
        ])
        socket.handleIncomingData(older)
        #expect(socket.messages.count == 2)
        #expect(socket.messages[1].attachments.isEmpty)

        let queued = try JSONSerialization.data(withJSONObject: [
            "type": "steer_queued",
            "steer": [
                "id": "st1",
                "content": "Also check",
                "mode": "queue",
                "attachments": [
                    ["kind": "window", "title": "Notes", "source": "window:Notes", "text": "Memo"],
                ],
            ],
        ])
        socket.handleIncomingData(queued)
        #expect(socket.queuedSteers.count == 1)
        #expect(socket.queuedSteers[0].attachments.count == 1)
        #expect(socket.queuedSteers[0].attachments[0].title == "Notes")

        #expect(!socket.queuedSteers[0].canChange)
        let edited = try JSONSerialization.data(withJSONObject: [
            "type": "steer_queued",
            "steer": ["id": "st1", "content": "Changed", "can_change": true],
        ])
        socket.handleIncomingData(edited)
        #expect(socket.queuedSteers.map(\.content) == ["Changed"])
        #expect(socket.queuedSteers[0].canChange)
        #expect(!socket.queuedSteers[0].paused)

        // A Stop leaves it in the conversation, paused, also after the status says idle.
        let paused = try JSONSerialization.data(withJSONObject: [
            "type": "steer_queued",
            "steer": ["id": "st1", "content": "Changed", "paused": true],
        ])
        socket.handleIncomingData(paused)
        socket.handleIncomingData(try JSONSerialization.data(withJSONObject: ["type": "status", "state": "idle"]))
        #expect(socket.queuedSteers.map(\.paused) == [true])

        let applied = try JSONSerialization.data(withJSONObject: [
            "type": "steer_applied",
            "steer_id": "st1",
            "message": [
                "id": "m3",
                "session_id": "s1",
                "role": "steer",
                "content": "Also check",
                "attachments": [
                    ["kind": "window", "title": "Notes", "source": "window:Notes", "text": "Memo"],
                ],
            ],
        ])
        socket.handleIncomingData(applied)
        #expect(socket.queuedSteers.isEmpty)
        #expect(socket.messages.count == 3)
        #expect(socket.messages[2].attachments[0].title == "Notes")

        // Server scrubbed attachment with the same count must replace local text.
        let localMsg = ChatMessage(
            id: "m1",
            sessionID: "s1",
            role: .user,
            content: "Check",
            attachments: [MessageAttachment(kind: .window, title: "Safari", source: "window:Safari", text: "raw secret")]
        )
        let serverScrubbed = ChatMessage(
            id: "m1",
            sessionID: "s1",
            role: .user,
            content: "Check",
            attachments: [MessageAttachment(kind: .window, title: "Safari", source: "window:Safari", text: "[redacted]")]
        )
        #expect(socket.mergeMessage(server: serverScrubbed, local: localMsg).attachments[0].text == "[redacted]")

        let serverShorter = ChatMessage(id: "m1", sessionID: "s1", role: .user, content: "Check", attachments: [])
        #expect(socket.mergeMessage(server: serverShorter, local: localMsg).attachments.isEmpty)
    }

    // MARK: - AttachmentChip

    @Test func formatsAttachmentChipsAndSanitizesLabels() {
        let safari = MessageAttachment(
            kind: .window,
            title: "Safari",
            source: "window:Safari",
            text: String(repeating: "a", count: 4200)
        )
        let chip = AttachmentChip(safari)
        #expect(chip.label == "Window: Safari, text 4.2 KB")
        #expect(chip.sizeText == "4.2 KB")
        #expect(chip.canExpand)

        let empty = MessageAttachment(kind: .window, title: "", source: "window:Terminal", text: "")
        let emptyChip = AttachmentChip(empty)
        #expect(emptyChip.label == "Window: Terminal, text 0 B")
        #expect(!emptyChip.canExpand)

        let bidi = MessageAttachment(
            kind: .window,
            title: "Safe\u{202E}App\u{200B}",
            source: "window:Safe",
            text: String(repeating: "b", count: 512)
        )
        #expect(AttachmentChip(bidi).label == "Window: SafeApp, text 512 B")

        let future = MessageAttachment(rawKind: "clipboard", title: "Selection", source: "clipboard", text: "hello")
        let futureChip = AttachmentChip(future)
        #expect(futureChip.label == "Selection, text 5 B")
        #expect(!futureChip.label.hasPrefix("Window:"))
    }

    // MARK: - MathRenderer and Registry

    @MainActor
    @Test func mathRendererRegistryDefaultsToPlainMathViewAndSupportsOverride() {
        defer { MathRendererRegistry.reset() }
        MathRendererRegistry.reset()

        #expect(!MathRendererRegistry.isCustom)

        let plain = PlainMathView(latex: #"E = mc^2"#, isDisplay: true)
        #expect(plain.latex == #"E = mc^2"#)
        #expect(plain.isDisplay)
        #expect(!plain.showsFallbackNotice)

        var recorded: [(String, Bool)] = []
        MathRendererRegistry.make = { latex, isDisplay in
            recorded.append((latex, isDisplay))
            return AnyView(PlainMathView(latex: latex, isDisplay: isDisplay))
        }
        #expect(MathRendererRegistry.isCustom)
        _ = MathRendererRegistry.make(#"\frac{a}{b}"#, true)
        _ = MathRendererRegistry.make("x^2", false)
        #expect(recorded.count == 2)
        #expect(recorded[0].0 == #"\frac{a}{b}"# && recorded[0].1 == true)
        #expect(recorded[1].0 == "x^2" && recorded[1].1 == false)

        MathRendererRegistry.reset()
        #expect(!MathRendererRegistry.isCustom)
        _ = MathRendererRegistry.make("a+b", false)
    }

    // MARK: - InlineImageSource & InlineImageParser

    @Test func classifiesLocalDataRemoteAndRejectedImagesWithoutFetching() {
        #expect(InlineImageSource.classify("chart.png") == .local(path: "chart.png", isSVG: false))
        #expect(InlineImageSource.classify("./charts/q3.webp") == .local(path: "charts/q3.webp", isSVG: false))
        #expect(InlineImageSource.classify("assets/diagram.SVG") == .local(path: "assets/diagram.SVG", isSVG: true))

        let rejectedPaths = [
            "",
            "../secret.png",
            "charts/../../secret.png",
            "/etc/passwd.png",
            "~/Pictures/a.png",
            #"charts\a.png"#,
            "charts/%2e%2e/a.png",
            "chart.png?raw=1",
            "chart.png#frag",
            "notes.txt",
            "file:///tmp/a.png",
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "data:image/png;base64,!!!not-base64!!!",
            "data:image/png,raw-not-base64",
        ]
        for path in rejectedPaths {
            if case .rejected = InlineImageSource.classify(path) {
                continue
            }
            Issue.record("Expected rejection for \(path).")
        }

        #expect(InlineImageSource.classify("charts/last%20week.png") == .local(path: "charts/last week.png", isSVG: false))

        // A whole path counts when it lies in the session's folder, and only then.
        let folder = "/Users/sam/Developer/fieldnotes"
        #expect(InlineImageSource.inside(folder, "\(folder)/charts/q3.png") == .local(path: "charts/q3.png", isSVG: false))
        #expect(InlineImageSource.inside("/private/tmp/work/", "/tmp/work/a.png") == .local(path: "a.png", isSVG: false))
        for (place, path) in [
            (folder, "/etc/passwd.png"), (folder, "\(folder)-old/a.png"), (folder, "\(folder)/../secret.png"),
            (folder, "\(folder)/charts/%2e%2e/a.png"), (folder, "\(folder)/notes.txt"), (folder, folder), (folder, "charts/q3.png"),
            ("/", "/etc/a.png"), ("", "/etc/a.png"), ("fieldnotes", "/etc/a.png"),
        ] { #expect(InlineImageSource.inside(place, path) == nil, "\(place) \(path)") }
        #expect(InlineImageSource.inside(nil, "/etc/a.png") == nil)

        let pngBytes = Data([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])
        let pngBase64 = pngBytes.base64EncodedString()
        if case let .dataRaster(mime, data) = InlineImageSource.classify("data:image/png;base64,\(pngBase64)") {
            #expect(mime == "image/png")
            #expect(data == pngBytes)
        } else {
            Issue.record("Expected dataRaster for valid PNG data URL.")
        }

        // Wrapped base64 payloads with ASCII tabs and line breaks must decode cleanly.
        let wrappedPNGBase64 = "\r\n\t" + pngBase64.prefix(6) + "\n" + pngBase64.dropFirst(6) + "\r\n"
        if case let .dataRaster(mime, data) = InlineImageSource.classify("data:image/png;base64,\(wrappedPNGBase64)") {
            #expect(mime == "image/png")
            #expect(data == pngBytes)
        } else {
            Issue.record("Expected dataRaster for wrapped base64 PNG data URL.")
        }

        let svg = "<svg><circle r=\"5\"/></svg>"
        let svgBase64 = Data(svg.utf8).base64EncodedString()
        #expect(InlineImageSource.classify("data:image/svg+xml;base64,\(svgBase64)") == .dataSVG(svg: svg))
        let wrappedSVGBase64 = "\n" + svgBase64.prefix(8) + "\r\n" + svgBase64.dropFirst(8)
        #expect(InlineImageSource.classify("data:image/svg+xml;base64,\(wrappedSVGBase64)") == .dataSVG(svg: svg))
        #expect(InlineImageSource.classify("data:image/svg+xml,%3Csvg%3E%3C/svg%3E") == .dataSVG(svg: "<svg></svg>"))

        let rejectedDataURLs = [
            "data:image/png;\nbase64,\(pngBase64)",
            "data:image/png;base64,\u{202E}\(pngBase64)",
            "data:image/png;base64,\u{0000}\(pngBase64)",
            "data:image/svg+xml,%3Csvg%3E\n%3C/svg%3E",
        ]
        for raw in rejectedDataURLs {
            if case .rejected = InlineImageSource.classify(raw) {
                continue
            }
            Issue.record("Expected rejection for malformed data URL.")
        }

        let hugeSVG = Data(repeating: 65, count: InlineImageSource.maxSVGBytes + 1).base64EncodedString()
        if case .rejected = InlineImageSource.classify("data:image/svg+xml;base64,\(hugeSVG)") {
            // Rejected as expected.
        } else {
            Issue.record("Expected oversized SVG data URL to be rejected.")
        }

        if case let .remote(_, openURL, host) = InlineImageSource.classify("https://cdn.example.com/chart.png") {
            #expect(openURL == URL(string: "https://cdn.example.com/chart.png"))
            #expect(host == "cdn.example.com")
        } else {
            Issue.record("Expected remote classification for https image.")
        }

        let unopenableRemotes = [
            "http://example.com/tracker.png",
            "//cdn.example.com/tracker.png",
            "https://good.com@evil.com/x.png",
            "https://good.com\u{202E}evil.com/x.png",
        ]
        for url in unopenableRemotes {
            if case let .remote(_, openURL, host) = InlineImageSource.classify(url) {
                #expect(openURL == nil)
                #expect(host == nil)
            } else {
                Issue.record("Expected unopenable remote classification for \(url).")
            }
        }
    }

    @Test func parsesMarkdownImagesWhileSkippingCodeAndEscapes() {
        let tokens = InlineImageParser.split(#"See ![Q3 chart](charts/q3.png "Revenue") and ![](<assets/my chart.png>)."#)
        #expect(tokens == [
            .text("See "),
            .image(alt: "Q3 chart", source: .local(path: "charts/q3.png", isSVG: false)),
            .text(" and "),
            .image(alt: "", source: .local(path: "assets/my chart.png", isSVG: false)),
            .text("."),
        ])

        let paren = InlineImageParser.split("![Plot](https://example.com/a(1).png)")
        #expect(paren == [
            .image(
                alt: "Plot",
                source: .remote(
                    rawURL: "https://example.com/a(1).png",
                    openURL: URL(string: "https://example.com/a(1).png"),
                    host: "example.com"
                )
            ),
        ])

        let skipped = #"Keep `![code](a.png)` and \![escaped](b.png) plain."#
        #expect(InlineImageParser.split(skipped) == [.text(skipped)])
    }

    // MARK: - MarkdownBlockParser & RichInlineParser

    @Test func parsesSandboxesMCPAppsMathAndEnforcesSixBlockLimit() {
        let markdown = """
        Intro with $x = 1$ and $5 to $10.

        $$
        P(n) = a + b n^2
        $$

        \\[a^2 + b^2 = c^2\\]

        ```html-preview
        <p>Hello</p>
        ```

        ```SVG
        <svg></svg>
        ```

        ```html
        <p>Plain code</p>
        ```

        ```mcp-app
        {"server_id":"srv_linear","uri":"ui://linear/board","title":"Board"}
        ```

        ```mcp-app
        {"html":"<script>x()</script>","server_id":"srv_linear","allowed_tools":["delete"]}
        ```
        """
        let blocks = MarkdownBlockParser.parse(markdown)
        #expect(blocks.count == 8)
        #expect(blocks[0].kind == .paragraph("Intro with $x = 1$ and $5 to $10."))
        #expect(blocks[1].kind == .displayMath("P(n) = a + b n^2"))
        #expect(blocks[2].kind == .displayMath("a^2 + b^2 = c^2"))
        #expect(blocks[3].kind == .sandbox(kind: .htmlPreview, content: "<p>Hello</p>"))
        #expect(blocks[4].kind == .sandbox(kind: .svg, content: "<svg></svg>"))
        #expect(blocks[5].kind == .code(language: "html", code: "<p>Plain code</p>"))
        #expect(blocks[6].kind == .mcpApp(MCPAppReference(serverID: "srv_linear", uri: "ui://linear/board", title: "Board")))
        // Missing ui:// reference must stay plain code and never mount a bridged WebView.
        if case let .code(language, _) = blocks[7].kind {
            #expect(language == "mcp-app")
        } else {
            Issue.record("Expected unverified mcp-app block to fall back to plain code.")
        }

        // Unclosed fences and partial display math stay plain while streaming.
        let streaming = "```html-preview\n<p>half"
        let streamingBlocks = MarkdownBlockParser.parse(streaming)
        #expect(streamingBlocks.count == 1)
        #expect(streamingBlocks[0].kind == .code(language: "html-preview", code: "<p>half"))

        let partialMath = "$$\nE = mc^2"
        #expect(MarkdownBlockParser.parse(partialMath)[0].kind == .paragraph("$$\nE = mc^2"))

        let escapedBracket = "\\[\na \\\\\\]"
        #expect(MarkdownBlockParser.parse(escapedBracket)[0].kind == .displayMath("a \\\\"))

        // Enforces WebSandboxPolicy.maxBlocksPerMessage (6) across fences, inline SVGs, and MCP Apps.
        let seven = (1...7).map { "```html-preview\n<p>\($0)</p>\n```" }.joined(separator: "\n\n")
        let sevenBlocks = MarkdownBlockParser.parse(seven)
        #expect(sevenBlocks.count == 7)
        let allowed = MarkdownBlockParser.sandboxAllowedBlockIDs(in: sevenBlocks)
        #expect(allowed.count == WebSandboxPolicy.maxBlocksPerMessage)
        #expect(allowed.contains(sevenBlocks[5].id))
        #expect(!allowed.contains(sevenBlocks[6].id))

        let tenSVGs = (1...10).map { "![s\($0)](data:image/svg+xml,%3Csvg%3E\($0)%3C/svg%3E)" }.joined(separator: " ")
        let svgPlan = MessageSandboxPlan.make(blocks: MarkdownBlockParser.parse(tenSVGs), mcpApps: [])
        #expect(svgPlan.allowedInlineSVGByBlock[0] == Set(0..<6))
        #expect(svgPlan.omittedCount == 4)

        let mixedBudgetText = [
            "```html-preview\n<p>1</p>\n```",
            "```html-preview\n<p>2</p>\n```",
            "```html-preview\n<p>3</p>\n```",
            "```html-preview\n<p>4</p>\n```",
            "![a](a.svg) ![b](b.png) ![c](data:image/svg+xml,%3Csvg%3E%3C/svg%3E) ![d](d.svg) ![e](e.svg)",
        ].joined(separator: "\n\n")
        let extraApps = [
            MCPAppDescriptor(html: "<p>App1</p>", title: "App1", serverID: "s1", allowedTools: []),
            MCPAppDescriptor(html: "<p>App2</p>", title: "App2", serverID: "s2", allowedTools: []),
        ]
        let mixedPlan = MessageSandboxPlan.make(blocks: MarkdownBlockParser.parse(mixedBudgetText), mcpApps: extraApps)
        #expect(mixedPlan.allowedBlockIDs.count == 4)
        #expect(mixedPlan.allowedInlineSVGByBlock[4] == Set([0, 1]))
        #expect(mixedPlan.shownApps.isEmpty)
        #expect(mixedPlan.omittedCount == 4)

        // Content-based render keys distinguish changed and duplicate sibling sandboxes.
        let dupBlocks = MarkdownBlockParser.parse("```html-preview\n<p>A</p>\n```\n\n```html-preview\n<p>A</p>\n```")
        let changedBlocks = MarkdownBlockParser.parse("```html-preview\n<p>B</p>\n```")
        #expect(dupBlocks[0].renderKey != dupBlocks[1].renderKey)
        #expect(dupBlocks[0].renderKey != changedBlocks[0].renderKey)

        // Image alt/URL with '$' must not be torn apart by MathParser.
        let mixed = RichInlineParser.parse("![Cost $x$](https://example.com/a?p=$1$) and $y = 2$ for $5 to $10.")
        #expect(mixed == [
            .image(
                alt: "Cost $x$",
                source: .remote(
                    rawURL: "https://example.com/a?p=$1$",
                    openURL: URL(string: "https://example.com/a?p=$1$"),
                    host: "example.com"
                )
            ),
            .text(" and "),
            .inlineMath("y = 2"),
            .text(" for $5 to $10."),
        ])

        // Non-ui:// and conflicting-alias mcp-app references are rejected.
        #expect(MCPAppReference.parse(from: #"{"server_id":"srv","uri":"https://evil.example/app"}"#) == nil)
        #expect(MCPAppReference.parse(from: #"{"server_id":"","uri":"ui://ok"}"#) == nil)
        #expect(MCPAppReference.parse(from: #"{"server_id":"srv_a","server":"srv_b","uri":"ui://ok"}"#) == nil)
        #expect(MCPAppReference.parse(from: #"{"server_id":"srv_a","uri":"ui://a","resourceUri":"ui://b"}"#) == nil)
    }

    @MainActor
    @Test func inlineMarkdownWordSplittingPreservesAttributesAndSpacing() {
        let attributed = InlineMarkdownText.attributed("If **bold text**, then")
        let words = InlineMarkdownText.words(from: attributed)
        #expect(words.count == 4)
        #expect(String(words[0].text.characters) == "If")
        #expect(words[0].spaceBefore == false && words[0].spaceAfter == true)
        #expect(String(words[1].text.characters) == "bold")
        #expect(words[1].text.runs.first?.inlinePresentationIntent?.contains(.stronglyEmphasized) == true)
        #expect(String(words[2].text.characters) == "text,")
        #expect(String(words[3].text.characters) == "then")
        #expect(words[3].spaceBefore == true && words[3].spaceAfter == false)

        // Whitespace between inline formulas attaches a single space flag instead of a 0-width spacer item.
        let mathPair = InlineFlowLayoutBuilder.items(from: RichInlineParser.parse("$x$ $y$"))
        #expect(mathPair.count == 2)
        #expect(mathPair[0].kind == .math("x"))
        #expect(mathPair[0].spaceBefore == false && mathPair[0].spaceAfter == true)
        #expect(mathPair[1].kind == .math("y"))
        #expect(mathPair[1].spaceBefore == false && mathPair[1].spaceAfter == false)
    }

    // MARK: - MCPAppCardState

    @Test func mcpAppCardStateChecksHeightsLimitsTitlesPendingToolsAndDialogs() {
        #expect(MCPAppCardState.height(isExpanded: false) == 480)
        #expect(MCPAppCardState.height(isExpanded: true) == 720)
        #expect(MCPAppCardState.unmountedButtonTitle == Copy.Docs.showPreview)
        #expect(MCPAppCardState.unmountedButtonTitle != Copy.Docs.loadingPreview)

        #expect(MCPAppDialogRouting.target(isExpanded: false, isIOS: true) == .card)
        #expect(MCPAppDialogRouting.target(isExpanded: true, isIOS: true) == .sheet)
        #expect(MCPAppDialogRouting.target(isExpanded: true, isIOS: false) == .card)

        let exact = String(repeating: "a", count: WebSandboxPolicy.maxHTMLBytes)
        #expect(MCPAppCardState.isContentWithinLimit(exact))
        #expect(!MCPAppCardState.isContentWithinLimit(exact + "b"))

        let policy = WebSandboxPolicy(kind: .htmlPreview)
        #expect(MCPAppCardState.title(for: policy) == Copy.Docs.interactivePreview)
        #expect(MCPAppCardState.title(for: policy, descriptorTitle: "  Linear board  ") == "Linear board")
        #expect(MCPAppCardState.contentKey(policy: policy, content: "<p>A</p>") != MCPAppCardState.contentKey(policy: policy, content: "<p>B</p>"))

        let appA = MCPAppDescriptor(html: "<p>Same</p>", title: "App", serverID: "s1", allowedTools: [])
        let appB = MCPAppDescriptor(html: "<p>Same</p>", title: "App", serverID: "s1", allowedTools: [])
        let appKeys = MCPAppCardState.descriptorKeys(for: [appA, appB])
        #expect(appKeys.count == 2)
        #expect(appKeys[0] != appKeys[1])

        var pending = SandboxPendingTools()
        let first = pending.begin(name: "list_issues")
        let second = pending.begin(name: "get_issue")
        #expect(pending.names == ["list_issues", "get_issue"])
        pending.finish(id: first)
        #expect(pending.names == ["get_issue"])
        pending.finish(id: second)
        #expect(pending.isEmpty)
        _ = pending.begin(name: "update_issue")
        pending.clear()
        #expect(pending.isEmpty)
    }

    // MARK: - StepWords for document tools

    @Test func formatsDocumentAndOCRStepsAndGroupsLooks() {
        let readRunning = ToolCallItem(
            id: "t1",
            name: "read_document",
            argumentsJSON: #"{"path":"docs/pricing.xlsx","sheet":"Prices"}"#,
            status: .running
        )
        #expect(StepWords.describe(readRunning).plain == "Reading pricing.xlsx")
        #expect(StepWords.isLook("read_document"))

        let readDone = ToolCallItem(
            id: "t1",
            name: "read_document",
            argumentsJSON: #"{"path":"docs/pricing.xlsx"}"#,
            status: .completed
        )
        #expect(StepWords.describe(readDone).plain == "Read pricing.xlsx")

        let ocrRunning = ToolCallItem(
            id: "t2",
            name: "read_document",
            argumentsJSON: #"{"path":"scan.pdf","page_start":3,"page_end":3,"ocr":true}"#,
            status: .running
        )
        #expect(StepWords.describe(ocrRunning).plain == "Reading text from page 3 of scan.pdf")

        let ocrRange = ToolCallItem(
            id: "t3",
            name: "read_document",
            argumentsJSON: #"{"path":"scan.pdf","page_start":2,"page_end":4,"ocr":true}"#,
            status: .completed
        )
        #expect(StepWords.describe(ocrRange).plain == "Read text from pages 2 to 4 of scan.pdf")

        // Numeric 1 and boolean true must not coerce across JSON types.
        let fakeOCR = ToolCallItem(
            id: "t4",
            name: "read_document",
            argumentsJSON: #"{"path":"scan.pdf","ocr":1}"#,
            status: .running
        )
        #expect(StepWords.describe(fakeOCR).plain == "Reading scan.pdf")
        let fakePage = ToolCallItem(
            id: "t5",
            name: "read_document",
            argumentsJSON: #"{"path":"scan.pdf","ocr":true,"page_start":true}"#,
            status: .running
        )
        #expect(StepWords.describe(fakePage).plain == "Reading text from scan.pdf")

        let writeRunning = ToolCallItem(
            id: "t6",
            name: "write_document",
            argumentsJSON: #"{"path":"out/report.docx","kind":"docx"}"#,
            status: .running
        )
        #expect(StepWords.describe(writeRunning).plain == "Writing report.docx")
        #expect(!StepWords.isLook("write_document"))

        let writeDone = ToolCallItem(
            id: "t6",
            name: "write_document",
            argumentsJSON: #"{"path":"out/report.docx","kind":"docx"}"#,
            status: .completed
        )
        #expect(StepWords.describe(writeDone).plain == "Wrote report.docx")

        let readFile = ToolCallItem(
            id: "t7",
            name: "read_file",
            argumentsJSON: #"{"path":"notes.md"}"#,
            status: .completed
        )
        let grouped = TranscriptStep(id: "s1", tools: [readDone, readFile])
        #expect(StepWords.describe(grouped).plain == "Read 2 files")
        #expect(StepWords.spot(TranscriptStep(id: "s2", tools: [readDone])) == FileSpot(path: "docs/pricing.xlsx"))
        #expect(StepWords.spot(TranscriptStep(id: "s3", tools: [writeDone])) == FileSpot(path: "out/report.docx"))
    }
}
