import SwiftUI

// MARK: - Reading a diff

/// One line of a change.
struct DiffLine: Identifiable, Equatable, Sendable {
    enum Kind: Sendable { case added, removed, context, note }

    let id: Int
    let kind: Kind
    /// Without its leading sign, which is drawn on its own.
    let text: String
    /// In the new file, or in the old one for removed lines.
    let number: Int?

    /// For VoiceOver, which sees no colours.
    var spoken: String {
        switch kind {
        case .added: return Copy.Changes.added(text)
        case .removed: return Copy.Changes.removed(text)
        case .context, .note: return text
        }
    }
}

/// A stretch of changed lines with the lines around it.
struct DiffPlace: Identifiable, Equatable, Sendable {
    let id: Int
    var lines: [DiffLine]
}

/// A unified diff of one file, without git's own header lines.
struct FileDiff: Equatable, Sendable {
    private(set) var places: [DiffPlace] = []
    private(set) var added = 0
    private(set) var removed = 0
    /// The same lines cut between changes that lie apart, for looking at one change at a time.
    private(set) var stops: [DiffPlace] = []
    /// The old side was empty.
    private(set) var isNewFile = false

    var isEmpty: Bool { places.isEmpty }
    /// Where the file looks different now, for a page that opens there.
    var firstLine: Int? {
        let lines = places.first?.lines ?? []
        guard let first = lines.firstIndex(where: { $0.kind == .added || $0.kind == .removed }) else { return nil }
        return lines[first...].first { $0.kind == .added || $0.kind == .context }?.number ?? lines[first].number
    }
    var lineCount: Int { places.reduce(0) { $0 + $1.lines.count } }

    init(_ diff: String) {
        var oldNumber = 0
        var newNumber = 0
        var isInsidePlace = false
        var nextID = 0

        func append(_ kind: DiffLine.Kind, _ text: some StringProtocol, _ number: Int?) {
            // Lines outside any place come from a diff without @@ marks.
            if places.isEmpty { places.append(DiffPlace(id: 0, lines: [])) }
            places[places.count - 1].lines.append(DiffLine(id: nextID, kind: kind, text: String(text), number: number))
            nextID += 1
        }

        var source = diff.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
        if source.last?.isEmpty == true { source.removeLast() }

        for line in source {
            if line.hasPrefix("@@") {
                // @@ -12,7 +12,9 @@
                let ranges = line.split(separator: " ").prefix(3).dropFirst()
                oldNumber = ranges.first.flatMap(Self.startLine) ?? 0
                newNumber = ranges.last.flatMap(Self.startLine) ?? 0
                isInsidePlace = true
                places.append(DiffPlace(id: places.count, lines: []))
            } else if line.hasPrefix("diff --git") {
                isInsidePlace = false
            } else if !isInsidePlace, Self.isHeader(line) {
                if line.hasPrefix("--- /dev/null") || line.hasPrefix("new file mode") { isNewFile = true }
            } else if line.hasPrefix("\\") {
                append(.note, "No line break at end of file", nil)
            } else if line.hasPrefix("+") {
                append(.added, line.dropFirst(), isInsidePlace ? newNumber : nil)
                newNumber += 1
                added += 1
            } else if line.hasPrefix("-") {
                append(.removed, line.dropFirst(), isInsidePlace ? oldNumber : nil)
                oldNumber += 1
                removed += 1
            } else {
                append(.context, line.hasPrefix(" ") ? line.dropFirst() : line, isInsidePlace ? newNumber : nil)
                oldNumber += 1
                newNumber += 1
            }
        }
        places.removeAll { $0.lines.isEmpty }
        for place in places {
            for lines in Self.cut(place.lines) { stops.append(DiffPlace(id: stops.count, lines: lines)) }
        }
    }

    /// Cuts in the middle of every stretch of four or more unchanged lines with changes on both
    /// sides. Git puts such changes into one place when they are close together.
    private static func cut(_ lines: [DiffLine]) -> [[DiffLine]] {
        var pieces: [[DiffLine]] = []
        var start = 0
        var lastChange: Int?
        for (index, line) in lines.enumerated() where line.kind == .added || line.kind == .removed {
            if let last = lastChange, index - last > 4 {
                let middle = last + 1 + (index - last - 1) / 2
                pieces.append(Array(lines[start..<middle]))
                start = middle
            }
            lastChange = index
        }
        pieces.append(Array(lines[start...]))
        return pieces
    }

    private static let headerStarts = [
        "+++ ", "--- ", "index ", "new file mode", "deleted file mode", "old mode", "new mode",
        "similarity index", "rename from", "rename to",
    ]

    private static func isHeader(_ line: Substring) -> Bool {
        headerStarts.contains { line.hasPrefix($0) }
    }

    private static func startLine(_ range: Substring) -> Int? {
        range.dropFirst().split(separator: ",").first.flatMap { Int($0) }
    }

    // Diffs are read again on every redraw of a list, so the last ones are kept.
    private final class Entry: NSObject {
        let value: FileDiff
        init(_ value: FileDiff) { self.value = value }
    }

    private static let cache: NSCache<NSString, Entry> = {
        let cache = NSCache<NSString, Entry>()
        cache.countLimit = 64
        return cache
    }()

    static func cached(_ diff: String) -> FileDiff {
        let key = diff as NSString
        if let entry = cache.object(forKey: key) { return entry.value }
        let value = FileDiff(diff)
        cache.setObject(Entry(value), forKey: key)
        return value
    }
}

// MARK: - Counts

/// "+12 -3" in the two colours of changed lines.
struct ChangeCounts: View {
    let added: Int
    let removed: Int
    var style: TypeStyle = .monoSmall

    var body: some View {
        var text = Text("")
        if added > 0 || removed == 0 { text = Text(verbatim: "+\(added)").foregroundStyle(HG.added) }
        if removed > 0 {
            let part = Text(verbatim: "-\(removed)").foregroundStyle(HG.removed)
            text = added > 0 ? text + Text(verbatim: " ") + part : part
        }
        return text
            .type(style)
            .lineLimit(1)
            .fixedSize()
            .accessibilityLabel(CountWords.changes(added: added, removed: removed))
    }
}

// MARK: - The lines

/// Changed lines with numbers and signs. Added and removed lines carry their sign as well as
/// their colour. Long lines scroll sideways together.
struct DiffLines: View {
    let places: [DiffPlace]
    /// How many lines to show, or `nil` for all of them.
    var limit: Int?
    var language: CodeLanguage?

    @ScaledMetric(relativeTo: .footnote) private var pitch: CGFloat = 21
    @ScaledMetric(relativeTo: .footnote) private var numberWidth: CGFloat = 42
    @ScaledMetric(relativeTo: .footnote) private var signWidth: CGFloat = 22
    @State private var width: CGFloat = 0

    /// Room for the highest number.
    static func numberWidth(_ highest: Int, at usual: CGFloat) -> CGFloat {
        max(usual, CGFloat(String(highest).count) * usual * 0.2 + usual * 0.3)
    }

    /// Lines are drawn in blocks, so a long file does not become one view per line.
    private struct Block: Identifiable {
        let id: Int
        let lines: ArraySlice<DiffLine?>
    }

    private var rows: [DiffLine?] {
        var rows: [DiffLine?] = []
        for place in places {
            // An empty row stands for the lines left out between two places.
            if !rows.isEmpty { rows.append(nil) }
            rows += place.lines
        }
        if let limit, rows.count > limit { rows = Array(rows.prefix(limit)) }
        return rows
    }

    var body: some View {
        let rows = rows
        let blocks = stride(from: 0, to: rows.count, by: 120).map {
            Block(id: $0, lines: rows[$0..<min($0 + 120, rows.count)])
        }
        let numbers = Self.numberWidth(rows.compactMap { $0?.number }.max() ?? 0, at: numberWidth)

        Sideways {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(blocks) { block in
                    DiffBlock(lines: Array(block.lines), pitch: pitch, numberWidth: numbers, signWidth: signWidth, minWidth: width, language: language)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background {
            GeometryReader { proxy in
                Color.clear
                    .onAppear { width = proxy.size.width }
                    .onChange(of: proxy.size.width) { _, new in width = new }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Changed lines")
    }
}

/// Code that is wider than the screen scrolls sideways. A shade at the right edge says that it
/// goes on there.
struct Sideways<Content: View>: View {
    @ViewBuilder let content: Content

    @State private var goesOn = false

    var body: some View {
        ScrollView(.horizontal) {
            content.onGeometryChange(for: Bool.self) { proxy in
                guard let seen = proxy.bounds(of: .scrollView(axis: .horizontal)) else { return false }
                return seen.maxX < proxy.size.width - 1
            } action: { goesOn = $0 }
        }
        .scrollIndicators(.hidden)
        .overlay(alignment: .trailing) {
            if goesOn {
                LinearGradient(colors: [HG.code.opacity(0), HG.code], startPoint: .leading, endPoint: .trailing)
                    .frame(width: 32)
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
            }
        }
    }
}

/// Some lines with their numbers and signs, at least as wide as what they scroll in.
struct DiffBlock: View {
    let lines: [DiffLine?]
    let pitch: CGFloat
    let numberWidth: CGFloat
    let signWidth: CGFloat
    let minWidth: CGFloat
    var language: CodeLanguage?

    var body: some View {
        let added = HG.addedBack
        let removed = HG.removedBack
        HStack(alignment: .top, spacing: 0) {
            column(numbers).frame(width: numberWidth, alignment: .trailing)
            column(signs).frame(width: signWidth)
            column(code).padding(.trailing, 20)
        }
        .frame(minWidth: minWidth, alignment: .leading)
        .frame(height: pitch * CGFloat(lines.count), alignment: .top)
        .background(alignment: .topLeading) {
            Canvas { context, size in
                for (row, line) in lines.enumerated() {
                    let color: Color
                    switch line?.kind {
                    case .added: color = added
                    case .removed: color = removed
                    default: continue
                    }
                    // Half a point of overlap, so no hairline shows between two rows.
                    let rect = CGRect(x: 0, y: CGFloat(row) * pitch, width: size.width, height: pitch + 0.5)
                    context.fill(Path(rect), with: .color(color))
                }
            }
        }
        .accessibilityChildren {
            ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                if let line { Text(line.spoken) }
            }
        }
    }

    private func column(_ text: AttributedString) -> some View {
        MonoColumn(text: text, pitch: pitch)
    }

    private func join(_ part: (DiffLine?) -> (String, Color)) -> AttributedString {
        var result = AttributedString()
        for (index, line) in lines.enumerated() {
            let (string, color) = part(line)
            var piece = AttributedString((string.isEmpty ? " " : string) + (index + 1 < lines.count ? "\n" : ""))
            piece.foregroundColor = color
            result += piece
        }
        return result
    }

    private var numbers: AttributedString {
        let quiet = HG.dim, onColor = HG.muted
        return join { line in
            guard let line else { return ("···", quiet) }
            let isChanged = line.kind == .added || line.kind == .removed
            return (line.number.map(String.init) ?? "", isChanged ? onColor : quiet)
        }
    }

    private var signs: AttributedString {
        let added = HG.added, removed = HG.removed
        return join { line in
            switch line?.kind {
            case .added: return ("+", added)
            case .removed: return ("-", removed)
            default: return ("", added)
            }
        }
    }

    /// What changed is in colour, what stands around it is quiet. Each side is read for itself.
    private var code: AttributedString {
        let ink = HG.ink, muted = HG.muted, dim = HG.dim
        var old = CodeText(language, isOnColor: true), new = CodeText(language, isOnColor: true), result = AttributedString()
        for (index, line) in lines.enumerated() {
            let text = line?.text.replacingOccurrences(of: "\t", with: "    ") ?? ""
            var piece: AttributedString
            switch line?.kind {
            case .added: piece = new.line(text, ink)
            case .removed: piece = old.line(text, ink)
            case .context, .note, nil:
                piece = AttributedString(text)
                piece.foregroundColor = line?.kind == .context ? muted : dim
                // Between two places something is left out, so both begin anew.
                if line == nil { (old, new) = (CodeText(language, isOnColor: true), CodeText(language, isOnColor: true)) } else { _ = (old.line(text, muted), new.line(text, muted)) }
            }
            if text.isEmpty { piece = AttributedString(" ") }
            result += piece
            if index + 1 < lines.count { result += AttributedString("\n") }
        }
        return result
    }
}

/// Text whose lines stand exactly `pitch` apart.
private struct MonoColumn: View {
    let text: AttributedString
    let pitch: CGFloat

    @ScaledMetric(relativeTo: .footnote) private var natural: CGFloat = 13 * 1.3

    var body: some View {
        Text(text)
            .font(TypeStyle.monoSmall.font)
            .lineSpacing(max(0, pitch - natural))
            .multilineTextAlignment(.leading)
            .fixedSize()
            .textSelection(.enabled)
            .padding(.top, max(0, pitch - natural) / 2)
    }
}

// MARK: - One file

/// A file's change: its name, how much, and the lines. Long changes end with a button that
/// says how much more there is, so nothing is cut without a word.
struct DiffView: View {
    let path: String
    let diff: FileDiff
    var limit = 14
    /// Off where the lines run from edge to edge of the screen.
    var isBox = true

    @State private var showsAll = false

    var body: some View {
        let isCut = !showsAll && diff.lineCount > limit + 3
        let content = VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 12) {
                FileLink(spot: FileSpot(path: path, line: diff.firstLine)) {
                    Text(verbatim: path)
                        .type(.monoSmall)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                        .truncationMode(.head)
                }
                Spacer(minLength: 0)
                ChangeCounts(added: diff.added, removed: diff.removed)
            }
            .padding(.horizontal, isBox ? 14 : Space.side)
            .padding(.vertical, 11)
            DiffLines(places: diff.places, limit: isCut ? limit : nil, language: .of(path: path))
                .padding(.top, 4)
                .padding(.bottom, isCut ? 8 : 14)
            if isCut {
                Rule()
                Button("Show all \(diff.lineCount) lines") { showsAll = true }
                    .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    .padding(.horizontal, isBox ? 14 : Space.side)
            }
        }
        if isBox {
            content.codeSurface()
        } else {
            content
                .background(HG.code)
                .overlay(alignment: .top) { Rule() }
                .overlay(alignment: .bottom) { Rule() }
        }
    }
}
