import SwiftUI

// MARK: - Markdown

struct MarkdownBlock: Identifiable {
    enum Kind {
        case paragraph(String)
        case heading(level: Int, text: String)
        case listItem(indent: Int, marker: String, text: String)
        case quote(String)
        case table(String)
        case rule
        case code(language: String, code: String)
    }

    let id: Int
    let kind: Kind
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

    static func parse(_ input: String) -> [MarkdownBlock] {
        guard !input.isEmpty else { return [] }
        let cacheKey = input as NSString
        if let cached = cache.object(forKey: cacheKey) {
            return cached.blocks
        }
        var blocks: [MarkdownBlock] = []
        var paragraph: [String] = []
        var quote: [String] = []
        var table: [String] = []
        var code: [String] = []
        var codeLanguage: String?

        func append(_ kind: MarkdownBlock.Kind) {
            blocks.append(MarkdownBlock(id: blocks.count, kind: kind))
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

        for rawLine in input.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline) {
            let line = String(rawLine)
            let trimmed = line.trimmingCharacters(in: .whitespaces)

            if trimmed.hasPrefix("```") {
                if let language = codeLanguage {
                    append(.code(language: language, code: code.joined(separator: "\n")))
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

        // A fence that has not closed yet is still streaming in.
        if let language = codeLanguage {
            append(.code(language: language, code: code.joined(separator: "\n")))
        }
        flush()
        cache.setObject(MarkdownBlockCacheEntry(blocks), forKey: cacheKey)
        return blocks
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

/// What the model wrote: paragraphs, lists, headings, quotes, tables and code.
struct MessageText: View, Equatable {
    let text: String

    static func == (lhs: MessageText, rhs: MessageText) -> Bool {
        lhs.text == rhs.text
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(MarkdownBlockParser.parse(text)) { block in
                MarkdownBlockView(kind: block.kind)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct MarkdownBlockView: View {
    let kind: MarkdownBlock.Kind

    @ScaledMetric(relativeTo: .callout) private var indentStep: CGFloat = 18

    var body: some View {
        switch kind {
        case let .paragraph(text):
            InlineMarkdownText(text: text)
        case let .heading(level, text):
            InlineMarkdownText(text: text, style: level == 1 ? .heading : (level == 2 ? .bar : .rowStrong))
                .padding(.top, level <= 2 ? 8 : 4)
                .accessibilityAddTraits(.isHeader)
        case let .listItem(indent, marker, text):
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(marker)
                    .type(.body)
                    .foregroundStyle(HG.dim)
                    .frame(minWidth: 14, alignment: .trailing)
                InlineMarkdownText(text: text)
            }
            .padding(.leading, CGFloat(indent) * indentStep)
        case let .quote(text):
            InlineMarkdownText(text: text, color: HG.muted)
                .padding(.leading, 14)
                .overlay(alignment: .leading) { HG.dim.frame(width: 2) }
        case let .table(text):
            ScrollView(.horizontal) {
                Text(text)
                    .type(.monoSmall)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
                    .padding(12)
            }
            .scrollIndicators(.hidden)
            .codeSurface()
        case .rule:
            Rule().padding(.vertical, 4)
        case let .code(language, code):
            CodeBlock(language: language, code: code)
        }
    }
}

private struct InlineMarkdownText: View {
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

    private static func attributed(_ raw: String) -> AttributedString {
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
}
