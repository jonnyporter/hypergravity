import SwiftUI
import UIKit

// MARK: - Image Thumbnails

/// Decodes away from the main thread: a full-size photo as base64 is slow enough to drop
/// frames when it scrolls into view.
struct DataURLThumbnailView: View {
    let dataURL: String
    var size: CGFloat = 72

    @Environment(\.displayScale) private var displayScale
    @State private var image: UIImage?

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 12, style: .continuous)
        ZStack {
            HGTheme.surfaceElevated
            if let image {
                Image(uiImage: image)
                    .resizable()
                    .scaledToFill()
                    .transition(.opacity)
            } else {
                Image(systemName: "photo")
                    .foregroundStyle(HGTheme.textTertiary)
            }
        }
        .frame(width: size, height: size)
        .clipShape(shape)
        .overlay { shape.strokeBorder(HGTheme.border, lineWidth: 1) }
        .task(id: dataURL) {
            let decoded = await ImageEncodingHelper.decodeThumbnailOffMain(
                from: dataURL,
                maxPixelSize: Int(size * displayScale * 1.4)
            )
            guard !Task.isCancelled else { return }
            withAnimation(.easeOut(duration: 0.15)) { image = decoded }
        }
        .accessibilityLabel("Attached image")
    }
}

// MARK: - Mac Memory

struct MacMemoryBarView: View {
    let status: ServerStatus
    var compact: Bool = false

    private var tint: Color {
        let ratio = status.memoryUsageRatio
        if ratio >= 0.88 { return HGTheme.danger }
        if ratio >= 0.72 { return HGTheme.amberGold }
        return HGTheme.cyan
    }

    private static func gigabytes(_ value: Double) -> String {
        value.formatted(.number.precision(.fractionLength(value >= 100 ? 0 : 1)))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: compact ? 7 : 9) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text("\(Self.gigabytes(status.memoryAvailableGB)) GB free")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(HGTheme.textPrimary)
                Spacer(minLength: 4)
                if status.swapUsedGB > 0.05 {
                    Text("\(Self.gigabytes(status.swapUsedGB)) GB swap")
                        .foregroundStyle(status.swapUsedGB > 4 ? HGTheme.amberGold : HGTheme.textTertiary)
                }
                Text("\(Self.gigabytes(status.memoryUsedGB)) of \(Self.gigabytes(status.memoryTotalGB)) GB")
                    .foregroundStyle(HGTheme.textSecondary)
            }
            .font(.caption)
            .monospacedDigit()
            .lineLimit(1)
            .minimumScaleFactor(0.8)

            Capsule()
                .fill(.white.opacity(0.08))
                .overlay {
                    GeometryReader { proxy in
                        Capsule()
                            .fill(tint)
                            .frame(width: max(proxy.size.height, proxy.size.width * status.memoryUsageRatio))
                    }
                }
                .frame(height: compact ? 4 : 6)
                .animation(.easeInOut(duration: 0.5), value: status.memoryUsageRatio)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Mac memory")
        .accessibilityValue(
            "\(Self.gigabytes(status.memoryUsedGB)) of \(Self.gigabytes(status.memoryTotalGB)) gigabytes used"
        )
    }
}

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

struct MarkdownContentView: View, Equatable {
    let text: String

    static func == (lhs: MarkdownContentView, rhs: MarkdownContentView) -> Bool {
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

    var body: some View {
        switch kind {
        case let .paragraph(text):
            InlineMarkdownText(text: text)
        case let .heading(level, text):
            InlineMarkdownText(text: text, font: headingFont(level))
                .padding(.top, level <= 2 ? 8 : 4)
                .accessibilityAddTraits(.isHeader)
        case let .listItem(indent, marker, text):
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(marker)
                    .font(.callout.monospacedDigit())
                    .foregroundStyle(HGTheme.textTertiary)
                    .frame(minWidth: 14, alignment: .trailing)
                InlineMarkdownText(text: text)
            }
            .padding(.leading, CGFloat(indent) * 16)
        case let .quote(text):
            InlineMarkdownText(text: text, color: HGTheme.textSecondary)
                .padding(.leading, 14)
                .overlay(alignment: .leading) {
                    Capsule().fill(HGTheme.borderStrong).frame(width: 3)
                }
        case let .table(text):
            ScrollView(.horizontal) {
                Text(text)
                    .font(.system(.caption, design: .monospaced))
                    .foregroundStyle(HGTheme.textPrimary)
                    .textSelection(.enabled)
                    .padding(12)
            }
            .scrollIndicators(.hidden)
            .codeSurface(cornerRadius: 12)
        case .rule:
            Rectangle()
                .fill(HGTheme.border)
                .frame(height: 1)
                .padding(.vertical, 4)
        case let .code(language, code):
            CodeBlockView(language: language, code: code)
        }
    }

    private func headingFont(_ level: Int) -> Font {
        switch level {
        case 1: return .title3.weight(.bold)
        case 2: return .headline
        default: return .callout.weight(.semibold)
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
    var font: Font = .callout
    var color: Color = HGTheme.textPrimary

    var body: some View {
        Text(Self.attributed(text))
            .font(font)
            .foregroundStyle(color)
            .lineSpacing(3)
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
                result[range].font = .system(.subheadline, design: .monospaced)
                result[range].backgroundColor = .white.opacity(0.08)
            }
            parsed = result
        } else {
            parsed = AttributedString(raw)
        }
        cache.setObject(AttributedStringCacheEntry(parsed), forKey: cacheKey)
        return parsed
    }
}

struct CodeBlockView: View {
    let language: String
    let code: String

    @State private var copyCount = 0
    @State private var showsCopied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(language.isEmpty ? "code" : language.lowercased())
                    .font(.caption2.weight(.medium))
                    .foregroundStyle(HGTheme.textTertiary)
                Spacer()
                Button {
                    UIPasteboard.general.string = code
                    showsCopied = true
                    copyCount += 1
                } label: {
                    Label(
                        showsCopied ? "Copied" : "Copy",
                        systemImage: showsCopied ? "checkmark" : "square.on.square"
                    )
                    .font(.caption2.weight(.medium))
                    .foregroundStyle(showsCopied ? HGTheme.success : HGTheme.textSecondary)
                    .contentTransition(.symbolEffect(.replace))
                    .padding(.vertical, 9)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 14)

            Rectangle().fill(HGTheme.border).frame(height: 1)

            ScrollView(.horizontal) {
                Text(code)
                    .font(.system(.footnote, design: .monospaced))
                    .foregroundStyle(HGTheme.textPrimary)
                    .lineSpacing(3)
                    .textSelection(.enabled)
                    .padding(14)
            }
            .scrollIndicators(.hidden)
        }
        .codeSurface(cornerRadius: 14)
        .sensoryFeedback(.success, trigger: copyCount)
        .task(id: copyCount) {
            guard copyCount > 0 else { return }
            try? await Task.sleep(for: .seconds(1.6))
            guard !Task.isCancelled else { return }
            showsCopied = false
        }
    }
}

// MARK: - Unified Diff

struct DiffLine: Identifiable {
    enum Kind { case added, removed, hunk, fileHeader, noNewline, context }

    let id: Int
    let kind: Kind
    /// Without its leading marker, which is drawn in the gutter.
    let text: String
    /// In the new file, or in the old one for removed lines.
    let number: Int?

    static func parse(_ diff: String) -> [DiffLine] {
        var lines: [DiffLine] = []
        var oldNumber = 0
        var newNumber = 0
        var isInsideHunk = false

        func append(_ kind: Kind, _ text: some StringProtocol, _ number: Int? = nil) {
            lines.append(DiffLine(id: lines.count, kind: kind, text: String(text), number: number))
        }

        var source = diff.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
        if source.last?.isEmpty == true { source.removeLast() }

        for line in source {
            if line.hasPrefix("@@") {
                // @@ -12,7 +12,9 @@
                let ranges = line.split(separator: " ").prefix(3).dropFirst()
                oldNumber = ranges.first.flatMap(startLine) ?? 0
                newNumber = ranges.last.flatMap(startLine) ?? 0
                isInsideHunk = true
                append(.hunk, line)
            } else if line.hasPrefix("diff --git") {
                isInsideHunk = false
                append(.fileHeader, line)
            } else if !isInsideHunk, line.hasPrefix("+++") || line.hasPrefix("---") || line.hasPrefix("index ") {
                append(.fileHeader, line)
            } else if line.hasPrefix("\\") {
                append(.noNewline, line)
            } else if line.hasPrefix("+") {
                append(.added, line.dropFirst(), isInsideHunk ? newNumber : nil)
                newNumber += 1
            } else if line.hasPrefix("-") {
                append(.removed, line.dropFirst(), isInsideHunk ? oldNumber : nil)
                oldNumber += 1
            } else {
                append(.context, line.hasPrefix(" ") ? line.dropFirst() : line, isInsideHunk ? newNumber : nil)
                oldNumber += 1
                newNumber += 1
            }
        }
        return lines
    }

    private static func startLine(_ range: Substring) -> Int? {
        range.dropFirst().split(separator: ",").first.flatMap { Int($0) }
    }
}

struct UnifiedDiffView: View {
    let diff: String
    var maxHeight: CGFloat = 280

    @ScaledMetric(relativeTo: .caption) private var rowHeight: CGFloat = 18
    @State private var width: CGFloat = 0

    var body: some View {
        let lines = DiffLine.parse(diff)
        let gutter = CGFloat(max(2, String(lines.compactMap(\.number).max() ?? 0).count)) * rowHeight * 0.42

        ScrollView([.horizontal, .vertical]) {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(lines) { line in
                    DiffLineRow(line: line, gutterWidth: gutter, height: rowHeight)
                }
            }
            .frame(minWidth: width, alignment: .leading)
            .padding(.vertical, 6)
        }
        // Row heights are fixed, so short diffs can hug their content.
        .frame(height: min(maxHeight, CGFloat(lines.count) * rowHeight + 12))
        .background {
            GeometryReader { proxy in
                Color.clear
                    .onAppear { width = proxy.size.width }
                    .onChange(of: proxy.size.width) { _, newWidth in width = newWidth }
            }
        }
        .codeSurface()
    }
}

private struct DiffLineRow: View {
    let line: DiffLine
    let gutterWidth: CGFloat
    let height: CGFloat

    private var marker: String {
        switch line.kind {
        case .added: return "+"
        case .removed: return "−"
        case .hunk, .fileHeader, .noNewline, .context: return " "
        }
    }

    private var foreground: Color {
        switch line.kind {
        case .added: return Color(red: 0.72, green: 0.95, blue: 0.84)
        case .removed: return Color(red: 0.99, green: 0.76, blue: 0.76)
        case .hunk: return HGTheme.cyan.opacity(0.85)
        case .fileHeader, .noNewline: return HGTheme.textTertiary
        case .context: return HGTheme.textPrimary.opacity(0.78)
        }
    }

    private var tint: Color {
        switch line.kind {
        case .added: return HGTheme.success
        case .removed: return HGTheme.danger
        case .hunk: return HGTheme.cyan
        case .fileHeader, .noNewline, .context: return .clear
        }
    }

    var body: some View {
        HStack(spacing: 0) {
            Text(line.number.map(String.init) ?? "")
                .foregroundStyle(HGTheme.textTertiary.opacity(0.8))
                .frame(width: gutterWidth, alignment: .trailing)
            Text(marker)
                .foregroundStyle(tint)
                .frame(width: height)
            Text(line.text.isEmpty ? " " : line.text)
                .foregroundStyle(foreground)
                .fixedSize(horizontal: true, vertical: false)
                .padding(.trailing, 12)
        }
        .font(.system(.caption, design: .monospaced))
        .lineLimit(1)
        .padding(.leading, 6)
        .frame(maxWidth: .infinity, minHeight: height, maxHeight: height, alignment: .leading)
        .background(tint.opacity(line.kind == .hunk ? 0.06 : 0.11))
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Pill

struct StatusPill: View {
    let text: String
    var systemImage: String? = nil
    var tint: Color = HGTheme.accent

    var body: some View {
        HStack(spacing: 4) {
            if let systemImage {
                Image(systemName: systemImage)
            }
            Text(text)
                .lineLimit(1)
        }
        .font(.caption2.weight(.semibold))
        .foregroundStyle(tint)
        .padding(.horizontal, 8)
        .padding(.vertical, 4)
        .background(tint.opacity(0.13), in: Capsule())
    }
}
