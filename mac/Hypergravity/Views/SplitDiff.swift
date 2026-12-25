import SwiftUI

// MARK: - Side by side lines

/// Changed lines drawn in two equal halves with a thin rule between them. Each half scrolls
/// sideways on its own.
struct SplitDiffLines: View {
    let places: [DiffPlace]
    var language: CodeLanguage?

    @ScaledMetric(relativeTo: .footnote) private var pitch: CGFloat = 21
    @ScaledMetric(relativeTo: .footnote) private var numberWidth: CGFloat = 42
    @ScaledMetric(relativeTo: .footnote) private var signWidth: CGFloat = 22
    @State private var width: CGFloat = 0

    /// Rows are drawn in blocks, so a long file does not become one view per line.
    private struct Block: Identifiable {
        let id: Int
        let rows: ArraySlice<SplitRow>
    }

    var body: some View {
        let rows = SplitRows.make(places)
        let blocks = stride(from: 0, to: rows.count, by: 120).map {
            Block(id: $0, rows: rows[$0..<min($0 + 120, rows.count)])
        }
        let maxNumber = rows.reduce(0) { best, row in
            max(best, row.old?.number ?? 0, row.new?.number ?? 0)
        }
        let digits = String(maxNumber).count
        let numbers = max(numberWidth, CGFloat(digits) * numberWidth * 0.2 + numberWidth * 0.3)
        let halfWidth = max(0, (width - 1) / 2)

        HStack(alignment: .top, spacing: 1) {
            half(.old, blocks: blocks, numberWidth: numbers, minWidth: halfWidth)
            half(.new, blocks: blocks, numberWidth: numbers, minWidth: halfWidth)
        }
        .overlay {
            HG.rule
                .frame(width: 1)
                .accessibilityHidden(true)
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

    private func half(_ side: SplitSide, blocks: [Block], numberWidth: CGFloat, minWidth: CGFloat) -> some View {
        ScrollView(.horizontal) {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(blocks) { block in
                    SplitDiffBlock(
                        rows: Array(block.rows),
                        side: side,
                        pitch: pitch,
                        numberWidth: numberWidth,
                        signWidth: signWidth,
                        minWidth: minWidth,
                        language: language
                    )
                }
            }
        }
        .scrollIndicators(.hidden)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private enum SplitSide {
    case old, new

    func line(in row: SplitRow) -> DiffLine? {
        switch self {
        case .old: return row.old
        case .new: return row.new
        }
    }
}

private struct SplitDiffBlock: View {
    let rows: [SplitRow]
    let side: SplitSide
    let pitch: CGFloat
    let numberWidth: CGFloat
    let signWidth: CGFloat
    let minWidth: CGFloat
    let language: CodeLanguage?

    var body: some View {
        let added = HG.addedBack
        let removed = HG.removedBack
        let empty = HG.raised.opacity(0.5)
        HStack(alignment: .top, spacing: 0) {
            column(numbers, alignment: .trailing).frame(width: numberWidth, alignment: .trailing)
            column(signs, alignment: .center).frame(width: signWidth)
            column(code, alignment: .leading).padding(.trailing, 20)
        }
        .frame(minWidth: minWidth, alignment: .leading)
        .frame(height: pitch * CGFloat(rows.count), alignment: .top)
        .background(alignment: .topLeading) {
            Canvas { context, size in
                for (index, row) in rows.enumerated() {
                    if row.isGap { continue }
                    let color: Color
                    if let line = side.line(in: row) {
                        switch line.kind {
                        case .added: color = added
                        case .removed: color = removed
                        case .context, .note: continue
                        }
                    } else {
                        color = empty
                    }
                    // Half a point of overlap, so no hairline shows between two rows.
                    let rect = CGRect(x: 0, y: CGFloat(index) * pitch, width: size.width, height: pitch + 0.5)
                    context.fill(Path(rect), with: .color(color))
                }
            }
        }
        .accessibilityChildren {
            ForEach(rows) { row in
                if let line = side.line(in: row) {
                    Text(spoken(line))
                }
            }
        }
    }

    private func column(_ text: AttributedString, alignment: TextAlignment) -> some View {
        SplitMonoColumn(text: text, pitch: pitch, alignment: alignment)
    }

    private func join(_ part: (SplitRow) -> (String, Color)) -> AttributedString {
        var result = AttributedString()
        for (index, row) in rows.enumerated() {
            let (string, color) = part(row)
            var piece = AttributedString((string.isEmpty ? " " : string) + (index + 1 < rows.count ? "\n" : ""))
            piece.foregroundColor = color
            result += piece
        }
        return result
    }

    private var numbers: AttributedString {
        let quiet = HG.dim, onColor = HG.muted
        return join { row in
            if row.isGap { return ("···", quiet) }
            guard let line = side.line(in: row) else { return ("", quiet) }
            let isChanged = line.kind == .added || line.kind == .removed
            return (line.number.map(String.init) ?? "", isChanged ? onColor : quiet)
        }
    }

    private var signs: AttributedString {
        let added = HG.added, removed = HG.removed
        return join { row in
            switch side.line(in: row)?.kind {
            case .added: return ("+", added)
            case .removed: return ("-", removed)
            default: return ("", added)
            }
        }
    }

    private var code: AttributedString {
        let ink = HG.ink, muted = HG.muted, dim = HG.dim
        var reader = CodeText(language, isOnColor: true), result = AttributedString()
        for (index, row) in rows.enumerated() {
            let line = side.line(in: row), text = line?.text.replacingOccurrences(of: "\t", with: "    ") ?? ""
            let read = reader.line(text, ink)
            var piece = AttributedString(text.isEmpty ? " " : text)
            piece.foregroundColor = line?.kind == .context ? muted : dim
            result += !text.isEmpty && (line?.kind == .added || line?.kind == .removed) ? read : piece
            if index + 1 < rows.count { result += AttributedString("\n") }
        }
        return result
    }

    private func spoken(_ line: DiffLine) -> String {
        switch line.kind {
        case .added: return Copy.Changes.added(line.text)
        case .removed: return Copy.Changes.removed(line.text)
        case .context, .note: return line.text
        }
    }
}

/// Text whose lines stand exactly `pitch` apart.
private struct SplitMonoColumn: View {
    let text: AttributedString
    let pitch: CGFloat
    let alignment: TextAlignment

    @ScaledMetric(relativeTo: .footnote) private var natural: CGFloat = 13 * 1.3

    var body: some View {
        Text(text)
            .font(TypeStyle.monoSmall.font)
            .lineSpacing(max(0, pitch - natural))
            .multilineTextAlignment(alignment)
            .fixedSize()
            .textSelection(.enabled)
            .padding(.top, max(0, pitch - natural) / 2)
    }
}
