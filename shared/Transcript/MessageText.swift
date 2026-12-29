import SwiftUI

// MARK: - Markdown

struct MarkdownBlock: Identifiable, Equatable, Sendable {
    enum Kind: Equatable, Sendable {
        case paragraph(String)
        case heading(level: Int, text: String)
        case listItem(indent: Int, marker: String, text: String)
        case quote(String)
        case table(String)
        case rule
        case code(language: String, code: String)
        case displayMath(String)
        case sandbox(kind: SandboxContentKind, content: String)
        case mcpApp(MCPAppReference)
    }

    let id: Int
    let kind: Kind
    /// Keeps sandbox and MCP App view identities tied to content instead of position,
    /// while prose blocks keep stable IDs during streaming.
    let renderKey: String

    init(id: Int, kind: Kind, renderKey: String? = nil) {
        self.id = id
        self.kind = kind
        self.renderKey = renderKey ?? "block:\(id)"
    }

    func gap(after previous: Kind?) -> CGFloat {
        guard let previous else { return 0 }
        switch (previous, kind) {
        case (.listItem, .listItem), (.quote, .quote): return Sized.itemGap
        default: return Sized.blockGap
        }
    }

    var isSandboxBlock: Bool {
        switch kind {
        case .sandbox, .mcpApp: return true
        default: return false
        }
    }
}

/// Allocates the per-message sandbox budget across fenced blocks, inline SVGs, and MCP Apps.
struct MessageSandboxPlan: Equatable, Sendable {
    let allowedBlockIDs: Set<Int>
    let allowedInlineSVGByBlock: [Int: Set<Int>]
    let shownApps: [MCPAppDescriptor]
    let shownAppKeys: [String]
    let omittedCount: Int

    static func make(
        blocks: [MarkdownBlock],
        mcpApps: [MCPAppDescriptor],
        limit: Int = WebSandboxPolicy.maxBlocksPerMessage
    ) -> MessageSandboxPlan {
        let cap = max(0, limit)
        var used = 0
        var omitted = 0
        var allowedBlockIDs: Set<Int> = []
        var allowedInlineSVGByBlock: [Int: Set<Int>] = [:]

        for block in blocks {
            switch block.kind {
            case .sandbox, .mcpApp:
                if used < cap {
                    allowedBlockIDs.insert(block.id)
                    used += 1
                } else {
                    omitted += 1
                }
            case let .paragraph(text), let .heading(_, text), let .listItem(_, _, text), let .quote(text):
                var svgIndex = 0
                for segment in RichInlineParser.parse(text) {
                    guard case let .image(_, source) = segment, source.requiresSandbox else { continue }
                    if used < cap {
                        allowedInlineSVGByBlock[block.id, default: []].insert(svgIndex)
                        used += 1
                    } else {
                        omitted += 1
                    }
                    svgIndex += 1
                }
            case .table, .rule, .code, .displayMath:
                break
            }
        }

        let remaining = max(0, cap - used)
        let shownApps = Array(mcpApps.prefix(remaining))
        let shownAppKeys = MCPAppCardState.descriptorKeys(for: shownApps)
        omitted += max(0, mcpApps.count - shownApps.count)

        return MessageSandboxPlan(
            allowedBlockIDs: allowedBlockIDs,
            allowedInlineSVGByBlock: allowedInlineSVGByBlock,
            shownApps: shownApps,
            shownAppKeys: shownAppKeys,
            omittedCount: omitted
        )
    }
}

enum RichInlineSegment: Equatable, Hashable, Sendable {
    case text(String)
    case inlineMath(String)
    case displayMath(String)
    case image(alt: String, source: InlineImageSource)
}

/// Splits inline markdown prose into images first (so image alt text and URLs containing `$`
/// stay intact), then splits remaining text chunks into prose and LaTeX math segments.
enum RichInlineParser {
    static func parse(_ input: String) -> [RichInlineSegment] {
        guard !input.isEmpty else { return [] }
        var segments: [RichInlineSegment] = []
        for token in InlineImageParser.split(input) {
            switch token {
            case let .image(alt, source):
                segments.append(.image(alt: alt, source: source))
            case let .text(chunk):
                for math in MathParser.split(chunk) {
                    switch math {
                    case let .text(text):
                        if case let .text(existing) = segments.last {
                            segments[segments.count - 1] = .text(existing + text)
                        } else if !text.isEmpty {
                            segments.append(.text(text))
                        }
                    case let .inlineMath(latex):
                        segments.append(.inlineMath(latex))
                    case let .displayMath(latex):
                        segments.append(.displayMath(latex))
                    }
                }
            }
        }
        return segments
    }
}

struct InlineAttributedWord: Equatable {
    let text: AttributedString
    let spaceBefore: Bool
    let spaceAfter: Bool
}

struct InlineFlowItem: Equatable {
    enum Kind: Equatable {
        case word(AttributedString)
        case math(String)
    }

    let id: Int
    let kind: Kind
    var spaceBefore: Bool
    var spaceAfter: Bool
}

/// Converts inline text and math runs into wrapping items without inserting empty spacer views.
enum InlineFlowLayoutBuilder {
    static func items(from segments: [RichInlineSegment]) -> [InlineFlowItem] {
        var items: [InlineFlowItem] = []
        var pendingSpaceBefore = false

        for segment in segments {
            switch segment {
            case let .text(raw):
                let attributed = InlineMarkdownText.attributed(raw)
                let words = InlineMarkdownText.words(from: attributed)
                if words.isEmpty {
                    if raw.contains(where: \.isWhitespace) {
                        if !items.isEmpty {
                            items[items.count - 1].spaceAfter = true
                        } else {
                            pendingSpaceBefore = true
                        }
                    }
                } else {
                    for (index, word) in words.enumerated() {
                        items.append(InlineFlowItem(
                            id: items.count,
                            kind: .word(word.text),
                            spaceBefore: word.spaceBefore || (index == 0 && pendingSpaceBefore),
                            spaceAfter: word.spaceAfter
                        ))
                        pendingSpaceBefore = false
                    }
                }
            case let .inlineMath(latex):
                items.append(InlineFlowItem(
                    id: items.count,
                    kind: .math(latex),
                    spaceBefore: pendingSpaceBefore,
                    spaceAfter: false
                ))
                pendingSpaceBefore = false
            case .displayMath, .image:
                break
            }
        }
        return items
    }
}

private final class MarkdownBlockCacheEntry: NSObject {
    let blocks: [MarkdownBlock]

    init(_ blocks: [MarkdownBlock]) {
        self.blocks = blocks
    }
}

private final class AttributedStringCacheEntry: NSObject {
    let value: AttributedString

    init(_ value: AttributedString) {
        self.value = value
    }
}

/// A line-level Markdown parser. It handles the block structure that language models actually
/// produce, and stays stable while text streams in. Inline styling is left to Foundation.
enum MarkdownBlockParser {
    private static let cache: NSCache<NSString, MarkdownBlockCacheEntry> = {
        let cache = NSCache<NSString, MarkdownBlockCacheEntry>()
        cache.countLimit = 256
        return cache
    }()

    private enum PendingMath {
        case doubleDollar
        case bracket
    }

    static func parse(_ input: String) -> [MarkdownBlock] {
        guard !input.isEmpty else { return [] }
        let cacheKey = input as NSString
        if let cached = cache.object(forKey: cacheKey) {
            return cached.blocks
        }
        var blocks: [MarkdownBlock] = []
        var siblingCounts: [String: Int] = [:]
        var paragraph: [String] = []
        var quote: [String] = []
        var table: [String] = []
        var code: [String] = []
        var codeLanguage: String?
        var pendingMath: PendingMath?
        var mathLines: [String] = []

        func uniqueRenderKey(_ base: String) -> String {
            let occurrence = siblingCounts[base, default: 0]
            siblingCounts[base] = occurrence + 1
            return "\(base)#\(occurrence)"
        }
        func append(_ kind: MarkdownBlock.Kind) {
            let id = blocks.count
            let renderKey: String
            switch kind {
            case let .sandbox(sandboxKind, content):
                renderKey = uniqueRenderKey("sandbox:\(sandboxKind.rawValue):\(SandboxContentDigest.hex(content))")
            case let .mcpApp(reference):
                renderKey = uniqueRenderKey("mcp:\(reference.renderKey)")
            default:
                renderKey = "block:\(id)"
            }
            blocks.append(MarkdownBlock(id: id, kind: kind, renderKey: renderKey))
        }
        func flush() {
            if !paragraph.isEmpty {
                append(.paragraph(paragraph.joined(separator: "\n")))
                paragraph.removeAll()
            }
            if !quote.isEmpty {
                append(.quote(quote.joined(separator: "\n")))
                quote.removeAll()
            }
            if !table.isEmpty {
                append(.table(table.joined(separator: "\n")))
                table.removeAll()
            }
        }
        func flushPendingMathAsParagraph() {
            guard pendingMath != nil else { return }
            paragraph.append(contentsOf: mathLines)
            mathLines.removeAll()
            pendingMath = nil
        }

        for rawLine in input.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline) {
            let line = String(rawLine)
            let trimmed = line.trimmingCharacters(in: .whitespaces)

            if let activeMath = pendingMath {
                if trimmed.isEmpty {
                    flushPendingMathAsParagraph()
                    flush()
                    continue
                }
                if trimmed.hasPrefix("```") {
                    flushPendingMathAsParagraph()
                } else if let closedTail = closingMathLinePrefix(trimmed, for: activeMath) {
                    var candidateLines = mathLines
                    candidateLines.append(closedTail)
                    let body = openingMathBody(candidateLines.joined(separator: "\n"), for: activeMath)
                    if !body.isEmpty {
                        flush()
                        append(.displayMath(body))
                    } else {
                        mathLines.append(line)
                        flushPendingMathAsParagraph()
                    }
                    mathLines.removeAll()
                    pendingMath = nil
                    continue
                } else {
                    mathLines.append(line)
                    continue
                }
            }

            if trimmed.hasPrefix("```") {
                if let language = codeLanguage {
                    let body = code.joined(separator: "\n")
                    let normalized = language.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                    if let policy = WebSandboxPolicy.forCodeFence(language: normalized) {
                        append(.sandbox(kind: policy.kind, content: body))
                    } else if normalized == SandboxContentKind.mcpApp.rawValue,
                              let reference = MCPAppReference.parse(from: body) {
                        append(.mcpApp(reference))
                    } else {
                        append(.code(language: language, code: body))
                    }
                    code.removeAll()
                    codeLanguage = nil
                } else {
                    flush()
                    codeLanguage = String(trimmed.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                }
                continue
            }
            if codeLanguage != nil {
                code.append(line)
                continue
            }

            if trimmed.isEmpty {
                flush()
            } else if let mathAction = startOrCompleteDisplayMath(trimmed: trimmed) {
                switch mathAction {
                case let .complete(body):
                    flush()
                    append(.displayMath(body))
                case let .open(kind):
                    flush()
                    pendingMath = kind
                    mathLines = [line]
                }
            } else if let heading = heading(in: trimmed) {
                flush()
                append(heading)
            } else if isRule(trimmed) {
                flush()
                append(.rule)
            } else if let item = listItem(in: line, trimmed: trimmed) {
                flush()
                append(item)
            } else if trimmed.hasPrefix(">") {
                if quote.isEmpty { flush() }
                quote.append(String(trimmed.dropFirst()).trimmingCharacters(in: .whitespaces))
            } else if trimmed.hasPrefix("|") {
                if table.isEmpty { flush() }
                table.append(trimmed)
            } else {
                if !quote.isEmpty || !table.isEmpty { flush() }
                paragraph.append(line)
            }
        }

        // An unclosed fence stays plain code while streaming so no WebView mounts early.
        if let language = codeLanguage {
            append(.code(language: language, code: code.joined(separator: "\n")))
        }
        flushPendingMathAsParagraph()
        flush()
        cache.setObject(MarkdownBlockCacheEntry(blocks), forKey: cacheKey)
        return blocks
    }

    static func sandboxAllowedBlockIDs(
        in blocks: [MarkdownBlock],
        limit: Int = WebSandboxPolicy.maxBlocksPerMessage
    ) -> Set<Int> {
        MessageSandboxPlan.make(blocks: blocks, mcpApps: [], limit: limit).allowedBlockIDs
    }

    private enum MathStartAction {
        case complete(String)
        case open(PendingMath)
    }

    private static func startOrCompleteDisplayMath(trimmed: String) -> MathStartAction? {
        if trimmed.hasPrefix("$$") {
            if trimmed == "$$" {
                return .open(.doubleDollar)
            }
            let rest = trimmed.dropFirst(2)
            if rest.contains("$$") {
                let segments = MathParser.split(trimmed)
                if segments.count == 1, case let .displayMath(body) = segments[0] {
                    return .complete(body)
                }
                return nil
            }
            return .open(.doubleDollar)
        }
        if trimmed.hasPrefix("\\[") {
            if trimmed == "\\[" {
                return .open(.bracket)
            }
            let rest = trimmed.dropFirst(2)
            if rest.contains("\\]") {
                let segments = MathParser.split(trimmed)
                if segments.count == 1, case let .displayMath(body) = segments[0] {
                    return .complete(body)
                }
                return nil
            }
            return .open(.bracket)
        }
        return nil
    }

    private static func closingMathLinePrefix(_ trimmed: String, for kind: PendingMath) -> String? {
        switch kind {
        case .doubleDollar:
            guard trimmed.hasSuffix("$$") else { return nil }
            let prefix = String(trimmed.dropLast(2))
            let backslashes = prefix.reversed().prefix(while: { $0 == "\\" }).count
            guard backslashes.isMultiple(of: 2) else { return nil }
            return prefix
        case .bracket:
            guard trimmed.hasSuffix("]") else { return nil }
            let withoutBracket = trimmed.dropLast()
            let backslashes = withoutBracket.reversed().prefix(while: { $0 == "\\" }).count
            guard !backslashes.isMultiple(of: 2) else { return nil }
            return String(withoutBracket.dropLast())
        }
    }

    private static func openingMathBody(_ joined: String, for kind: PendingMath) -> String {
        let trimmedStart = joined.drop(while: { $0 == " " || $0 == "\t" })
        let opener = kind == .doubleDollar ? "$$" : "\\["
        let body = trimmedStart.hasPrefix(opener) ? trimmedStart.dropFirst(opener.count) : trimmedStart
        return body.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private static func heading(in line: String) -> MarkdownBlock.Kind? {
        let level = line.prefix(while: { $0 == "#" }).count
        guard (1...6).contains(level) else { return nil }
        let rest = line.dropFirst(level)
        guard rest.first == " " else { return nil }
        return .heading(level: level, text: rest.trimmingCharacters(in: .whitespaces))
    }

    private static func isRule(_ line: String) -> Bool {
        guard line.count >= 3, let first = line.first, "-*_".contains(first) else { return false }
        return line.allSatisfy { $0 == first }
    }

    private static func listItem(in line: String, trimmed: String) -> MarkdownBlock.Kind? {
        let leading = line.prefix(while: { $0 == " " || $0 == "\t" })
            .reduce(0) { $0 + ($1 == "\t" ? 4 : 1) }
        let indent = min(leading / 2, 4)

        for bullet in ["- ", "* ", "+ "] where trimmed.hasPrefix(bullet) {
            let text = String(trimmed.dropFirst(2))
            if text.hasPrefix("[ ] ") {
                return .listItem(indent: indent, marker: "☐", text: String(text.dropFirst(4)))
            }
            if text.lowercased().hasPrefix("[x] ") {
                return .listItem(indent: indent, marker: "☑", text: String(text.dropFirst(4)))
            }
            return .listItem(indent: indent, marker: "•", text: text)
        }

        let digits = trimmed.prefix(while: \.isNumber)
        guard (1...3).contains(digits.count) else { return nil }
        let rest = trimmed.dropFirst(digits.count)
        guard rest.hasPrefix(". ") || rest.hasPrefix(") ") else { return nil }
        return .listItem(indent: indent, marker: "\(digits).", text: String(rest.dropFirst(2)))
    }
}

/// A table as the model writes one, taken apart into its cells.
struct MarkdownTable: Equatable, Sendable {
    let header: [String]
    let rows: [[String]]

    /// `nil` without the line of dashes under the first one, as while it is still being written.
    init?(_ text: String) {
        let lines = text.split(separator: "\n").map { Self.cells(String($0)) }
        guard lines.count > 1, !lines[1].isEmpty,
              lines[1].allSatisfy({ !$0.isEmpty && $0.contains("-") && $0.allSatisfy { "-:".contains($0) } })
        else { return nil }
        let width = lines[0].count
        header = lines[0]
        rows = lines.dropFirst(2).map { row in (0..<width).map { $0 < row.count ? row[$0] : "" } }
    }

    private static func cells(_ line: String) -> [String] {
        var parts = [""]
        var escaped = false
        var inCode = false
        for character in line.trimmingCharacters(in: .whitespaces) {
            if character == "`" { inCode.toggle() }
            if character == "|", !escaped, !inCode {
                parts.append("")
            } else {
                if character == "|", escaped { parts[parts.count - 1].removeLast() }
                parts[parts.count - 1].append(character)
            }
            escaped = character == "\\"
        }
        if parts.first == "" { parts.removeFirst() }
        if parts.count > 1, parts.last == "" { parts.removeLast() }
        return parts.map { $0.trimmingCharacters(in: .whitespaces) }
    }
}

/// Thin lines between the rows. Up to four columns share the width, more of them scroll sideways.
private struct MarkdownTableView: View {
    private static let cellCache: NSCache<NSString, AttributedStringCacheEntry> = {
        let cache = NSCache<NSString, AttributedStringCacheEntry>()
        cache.countLimit = 512
        cache.totalCostLimit = 2 * 1024 * 1024
        return cache
    }()

    let table: MarkdownTable

    var body: some View {
        ViewThatFits(in: .horizontal) {
            grid(spacing: 18).fixedSize()
            grid(spacing: 10).fixedSize()
            ScrollView(.horizontal) { grid(spacing: 18).fixedSize() }
        }
        .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
    }

    private func grid(spacing: CGFloat) -> some View {
        Grid(alignment: .topLeading, horizontalSpacing: spacing, verticalSpacing: Sized.itemGap) {
            GridRow {
                ForEach(Array(table.header.enumerated()), id: \.offset) { cell($1, color: HG.muted) }
            }
            ForEach(Array(table.rows.enumerated()), id: \.offset) { _, row in
                Rule().gridCellUnsizedAxes(.horizontal)
                GridRow {
                    ForEach(Array(row.enumerated()), id: \.offset) { cell($1, color: HG.ink) }
                }
            }
        }
    }

    private func cell(_ text: String, color: Color) -> some View {
        let key = text as NSString
        let attributed: AttributedString
        if let cached = Self.cellCache.object(forKey: key) {
            attributed = cached.value
        } else {
            let inline = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
            let parsed = (try? AttributedString(markdown: text, options: inline)) ?? AttributedString(text)
            if text.utf8.count <= 4096 {
                Self.cellCache.setObject(AttributedStringCacheEntry(parsed), forKey: key, cost: text.utf8.count)
            }
            attributed = parsed
        }
        return Text(attributed)
            .type(Sized.row)
            .foregroundStyle(color)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
    }
}

/// What the model wrote: paragraphs, lists, headings, quotes, tables, code, math, images,
/// and sandboxed HTML or MCP App previews.
struct MessageText: View, Equatable {
    let text: String
    var mcpApps: [MCPAppDescriptor] = []

    static func == (lhs: MessageText, rhs: MessageText) -> Bool {
        lhs.text == rhs.text && lhs.mcpApps == rhs.mcpApps
    }

    var body: some View {
        let blocks = MarkdownBlockParser.parse(text)
        let plan = MessageSandboxPlan.make(blocks: blocks, mcpApps: mcpApps)

        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(blocks.enumerated()), id: \.element.renderKey) { index, block in
                MarkdownBlockView(
                    kind: block.kind,
                    allowsSandbox: plan.allowedBlockIDs.contains(block.id),
                    allowedInlineSVGIndices: plan.allowedInlineSVGByBlock[block.id] ?? []
                )
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, block.gap(after: index == 0 ? nil : blocks[index - 1].kind))
            }
            ForEach(Array(zip(plan.shownAppKeys, plan.shownApps)), id: \.0) { key, app in
                MCPAppCard(descriptor: app)
                    .id(key)
                    .padding(.top, Sized.blockGap)
            }
            if plan.omittedCount > 0 {
                Text(Copy.Docs.morePreviews(plan.omittedCount)).padding(.top, Sized.itemGap)
                    .type(.label)
                    .foregroundStyle(HG.dim)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct MarkdownBlockView: View {
    let kind: MarkdownBlock.Kind
    let allowsSandbox: Bool
    let allowedInlineSVGIndices: Set<Int>

    @ScaledMetric(relativeTo: .callout) private var indentStep: CGFloat = 18

    var body: some View {
        switch kind {
        case let .paragraph(text):
            RichInlineText(text: text, allowedInlineSVGIndices: allowedInlineSVGIndices)
        case let .heading(level, text):
            RichInlineText(
                text: text,
                style: level == 1 ? .heading : (level == 2 ? .bar : .rowStrong),
                allowedInlineSVGIndices: allowedInlineSVGIndices
            )
            .accessibilityAddTraits(.isHeader)
        case let .listItem(indent, marker, text):
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(marker)
                    .type(.body)
                    .foregroundStyle(HG.dim)
                    .frame(minWidth: 14, alignment: .trailing)
                RichInlineText(text: text, allowedInlineSVGIndices: allowedInlineSVGIndices)
            }
            .padding(.leading, CGFloat(indent) * indentStep)
        case let .quote(text):
            RichInlineText(text: text, color: HG.muted, allowedInlineSVGIndices: allowedInlineSVGIndices)
                .padding(.leading, 14)
                .overlay(alignment: .leading) { HG.dim.frame(width: 2) }
        case let .table(text):
            if let table = MarkdownTable(text) {
                MarkdownTableView(table: table)
            } else {
                Text(text)
                    .type(.monoSmall)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
            }
        case .rule:
            Rule()
        case let .code(language, code):
            CodeBlock(language: language, code: code)
        case let .displayMath(latex):
            MathView(latex: latex, isDisplay: true)
        case let .sandbox(sandboxKind, content):
            if allowsSandbox {
                let policy = WebSandboxPolicy(kind: sandboxKind)
                let cardKey = MCPAppCardState.contentKey(policy: policy, content: content)
                MCPAppCard(policy: policy, content: content)
                    .id(cardKey)
            } else {
                CodeBlock(language: sandboxKind.rawValue, code: content)
            }
        case let .mcpApp(reference):
            if allowsSandbox {
                MCPAppReferenceCard(reference: reference)
                    .id(reference.renderKey)
            } else {
                CodeBlock(language: SandboxContentKind.mcpApp.rawValue, code: reference.uri)
            }
        }
    }
}

private struct RichInlineText: View {
    private enum Group: Identifiable {
        case inline(key: String, segments: [RichInlineSegment])
        case displayMath(key: String, latex: String)
        case image(key: String, alt: String, source: InlineImageSource, allowsSandbox: Bool)

        var id: String { key }

        var key: String {
            switch self {
            case let .inline(key, _), let .displayMath(key, _), let .image(key, _, _, _):
                return key
            }
        }
    }

    let text: String
    var style: TypeStyle = .body
    var color: Color = HG.ink
    var allowedInlineSVGIndices: Set<Int> = []

    var body: some View {
        let segments = RichInlineParser.parse(text)
        if segments.isEmpty {
            EmptyView()
        } else if segments.count == 1, case let .text(only) = segments[0] {
            InlineMarkdownText(text: only, style: style, color: color)
        } else {
            let groups = Self.grouped(segments, allowedInlineSVGIndices: allowedInlineSVGIndices)
            if groups.count == 1, case let .inline(_, inlineSegments) = groups[0] {
                InlineFlowRun(segments: inlineSegments, style: style, color: color)
            } else {
                VStack(alignment: .leading, spacing: Sized.blockGap) {
                    ForEach(groups, id: \.key) { group in
                        switch group {
                        case let .inline(_, inlineSegments):
                            InlineFlowRun(segments: inlineSegments, style: style, color: color)
                        case let .displayMath(_, latex):
                            MathView(latex: latex, isDisplay: true)
                        case let .image(_, alt, source, allowsSandbox):
                            InlineMediaView(alt: alt, source: source, allowsSandbox: allowsSandbox)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    private static func grouped(
        _ segments: [RichInlineSegment],
        allowedInlineSVGIndices: Set<Int>
    ) -> [Group] {
        var result: [Group] = []
        var buffer: [RichInlineSegment] = []
        var siblingCounts: [String: Int] = [:]
        var inlineOrdinal = 0
        var svgIndex = 0

        func uniqueKey(_ base: String) -> String {
            let occurrence = siblingCounts[base, default: 0]
            siblingCounts[base] = occurrence + 1
            return "\(base)#\(occurrence)"
        }

        func flush() {
            guard !buffer.isEmpty else { return }
            result.append(.inline(key: "inline:\(inlineOrdinal)", segments: buffer))
            inlineOrdinal += 1
            buffer.removeAll()
        }

        for segment in segments {
            switch segment {
            case .text, .inlineMath:
                buffer.append(segment)
            case let .displayMath(latex):
                flush()
                result.append(.displayMath(key: uniqueKey("math:\(SandboxContentDigest.hex(latex))"), latex: latex))
            case let .image(alt, source):
                flush()
                let allowsSandbox: Bool
                if source.requiresSandbox {
                    allowsSandbox = allowedInlineSVGIndices.contains(svgIndex)
                    svgIndex += 1
                } else {
                    allowsSandbox = true
                }
                let sourceKey = Self.imageIdentity(source)
                result.append(.image(
                    key: uniqueKey("img:\(sourceKey):\(alt)"),
                    alt: alt,
                    source: source,
                    allowsSandbox: allowsSandbox
                ))
            }
        }
        flush()
        return result
    }

    private static func imageIdentity(_ source: InlineImageSource) -> String {
        switch source {
        case let .local(path, isSVG):
            return "local:\(isSVG):\(path)"
        case let .dataRaster(mime, data):
            return "data:\(mime):\(data.count):\(data.hashValue)"
        case let .dataSVG(svg):
            return "svg:\(SandboxContentDigest.hex(svg))"
        case let .remote(rawURL, _, _):
            return "remote:\(SandboxContentDigest.hex(rawURL))"
        case let .rejected(raw):
            return "rejected:\(SandboxContentDigest.hex(raw))"
        }
    }
}

private struct InlineFlowRun: View {
    let segments: [RichInlineSegment]
    let style: TypeStyle
    let color: Color

    @ScaledMetric(relativeTo: .callout) private var spaceWidth: CGFloat = 4

    var body: some View {
        let items = InlineFlowLayoutBuilder.items(from: segments)
        if items.count == 1, case let .word(word) = items[0].kind {
            Text(word)
                .type(style)
                .foregroundStyle(color)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        } else {
            InlineMathFlow(spaceWidth: spaceWidth, lineSpacing: max(2, style.lineSpacing)) {
                ForEach(items, id: \.id) { item in
                    switch item.kind {
                    case let .word(word):
                        Text(word)
                            .type(style)
                            .foregroundStyle(color)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                            .layoutValue(key: FlowSpaceBeforeKey.self, value: item.spaceBefore)
                            .layoutValue(key: FlowSpaceAfterKey.self, value: item.spaceAfter)
                    case let .math(latex):
                        MathView(latex: latex, isDisplay: false)
                            .layoutValue(key: FlowSpaceBeforeKey.self, value: item.spaceBefore)
                            .layoutValue(key: FlowSpaceAfterKey.self, value: item.spaceAfter)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

private struct FlowSpaceBeforeKey: LayoutValueKey {
    static let defaultValue = false
}

private struct FlowSpaceAfterKey: LayoutValueKey {
    static let defaultValue = false
}

/// Wraps inline prose words and interactive `MathView` expressions onto rows while preserving
/// punctuation spacing around formulas.
private struct InlineMathFlow: Layout {
    let spaceWidth: CGFloat
    let lineSpacing: CGFloat

    private struct PlacedRow {
        var indices: [Int] = []
        var offsets: [CGFloat] = []
        var sizes: [CGSize] = []
        var width: CGFloat = 0
        var height: CGFloat = 0
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let rows = layoutRows(proposalWidth: proposal.width, subviews: subviews)
        guard !rows.isEmpty else { return .zero }
        let width = rows.map(\.width).max() ?? 0
        let height = rows.reduce(CGFloat(0)) { $0 + $1.height } + lineSpacing * CGFloat(max(0, rows.count - 1))
        return CGSize(width: width, height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let rows = layoutRows(proposalWidth: bounds.width, subviews: subviews)
        var y = bounds.minY
        for row in rows {
            for idx in row.indices.indices {
                let subviewIndex = row.indices[idx]
                let size = row.sizes[idx]
                let x = bounds.minX + row.offsets[idx]
                let centeredY = y + (row.height - size.height) / 2
                subviews[subviewIndex].place(
                    at: CGPoint(x: x, y: centeredY),
                    anchor: .topLeading,
                    proposal: ProposedViewSize(size)
                )
            }
            y += row.height + lineSpacing
        }
    }

    private func layoutRows(proposalWidth: CGFloat?, subviews: Subviews) -> [PlacedRow] {
        guard !subviews.isEmpty else { return [] }
        let maxWidth: CGFloat = {
            guard let proposalWidth, proposalWidth.isFinite, proposalWidth > 0 else {
                return .greatestFiniteMagnitude
            }
            return proposalWidth
        }()

        var rows: [PlacedRow] = []
        var current = PlacedRow()
        var prevSpaceAfter = false

        for index in subviews.indices {
            let view = subviews[index]
            let natural = view.sizeThatFits(.unspecified)
            let size: CGSize
            if maxWidth.isFinite, natural.width > maxWidth {
                size = view.sizeThatFits(ProposedViewSize(width: maxWidth, height: nil))
            } else {
                size = natural
            }
            let currSpaceBefore = view[FlowSpaceBeforeKey.self]
            let currSpaceAfter = view[FlowSpaceAfterKey.self]
            let gap: CGFloat = current.indices.isEmpty ? 0 : ((prevSpaceAfter || currSpaceBefore) ? spaceWidth : 0)

            if !current.indices.isEmpty, current.width + gap + size.width > maxWidth {
                rows.append(current)
                current = PlacedRow()
                current.indices.append(index)
                current.offsets.append(0)
                current.sizes.append(size)
                current.width = size.width
                current.height = size.height
            } else {
                let offset = current.width + gap
                current.indices.append(index)
                current.offsets.append(offset)
                current.sizes.append(size)
                current.width = offset + size.width
                current.height = max(current.height, size.height)
            }
            prevSpaceAfter = currSpaceAfter
        }
        if !current.indices.isEmpty {
            rows.append(current)
        }
        return rows
    }
}

struct InlineMarkdownText: View {
    private static let cache: NSCache<NSString, AttributedStringCacheEntry> = {
        let cache = NSCache<NSString, AttributedStringCacheEntry>()
        cache.countLimit = 512
        return cache
    }()

    let text: String
    var style: TypeStyle = .body
    var color: Color = HG.ink

    var body: some View {
        Text(Self.attributed(text))
            .type(style)
            .foregroundStyle(color)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    static func attributed(_ raw: String) -> AttributedString {
        let cacheKey = raw as NSString
        if let cached = cache.object(forKey: cacheKey) {
            return cached.value
        }
        let parsed: AttributedString
        if var result = try? AttributedString(
            markdown: raw,
            options: AttributedString.MarkdownParsingOptions(
                interpretedSyntax: .inlineOnlyPreservingWhitespace
            )
        ) {
            let codeRanges = result.runs
                .filter { $0.inlinePresentationIntent?.contains(.code) == true }
                .map(\.range)
            for range in codeRanges {
                result[range].font = TypeStyle.mono.font
                result[range].backgroundColor = .white.opacity(0.07)
                // The name of a file leads to it.
                if result[range].link == nil, let spot = FileSpot(String(result[range].characters)) { result[range].link = spot.url }
            }
            parsed = result
        } else {
            parsed = AttributedString(raw)
        }
        cache.setObject(AttributedStringCacheEntry(parsed), forKey: cacheKey)
        return parsed
    }

    /// Splits a formatted `AttributedString` on whitespace so inline math can sit inside wrapping prose
    /// without breaking bold, code, or link attributes across words.
    static func words(from attributed: AttributedString) -> [InlineAttributedWord] {
        var result: [InlineAttributedWord] = []
        let chars = attributed.characters
        var cursor = chars.startIndex
        var sawSpace = false

        while cursor < chars.endIndex {
            while cursor < chars.endIndex, chars[cursor].isWhitespace {
                sawSpace = true
                cursor = chars.index(after: cursor)
            }
            guard cursor < chars.endIndex else { break }
            let wordStart = cursor
            while cursor < chars.endIndex, !chars[cursor].isWhitespace {
                cursor = chars.index(after: cursor)
            }
            let spaceBefore = sawSpace
            var spaceAfter = false
            var lookahead = cursor
            while lookahead < chars.endIndex, chars[lookahead].isWhitespace {
                spaceAfter = true
                lookahead = chars.index(after: lookahead)
            }
            result.append(InlineAttributedWord(
                text: AttributedString(attributed[wordStart..<cursor]),
                spaceBefore: spaceBefore,
                spaceAfter: spaceAfter
            ))
            sawSpace = spaceAfter
            cursor = lookahead
        }
        return result
    }
}
