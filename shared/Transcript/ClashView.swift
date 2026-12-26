import SwiftUI

/// Both sides of a clash, one place below the other: what stood there before, what this
/// session made of it, and what the other side did.
struct ClashView: View {
    @ObservedObject var clash: ClashWork
    let work: Work?
    /// "Importer tests, Codex"
    let ourName: String
    /// The filled button of the screen stands somewhere else.
    var isQuiet = false
    /// What stands on the screen already.
    var elsewhere: Set<Work.Action> = []
    var running: Work.Action?
    let onStep: (Work.Step) -> Void

    var body: some View {
        let others = ClashWork.others(work)
        let other = clash.other(in: work)
        let branch = work?.main?.branch ?? "main"
        WorkPage {
            VStack(alignment: .leading, spacing: 0) {
                if others.count > 1 { sides(others, other, branch) }
                if let other, let detail = clash.detail {
                    let words = ClashWords(detail, with: other, branch: branch)
                    WorkHead(title: words.title, note: words.note)
                    ForEach(words.files.filter { !$0.places.isEmpty }) { file in
                        ClashFile(file: file, ourName: ourName, otherName: other.label(branch)).padding(.top, 20)
                    }
                    let whole = words.files.filter(\.places.isEmpty)
                    if !whole.isEmpty { list(whole, note: other.kind == .lines ? Copy.Clash.wholeNote : nil) }
                } else {
                    WorkHead(title: other == nil ? Copy.Clash.gone : Copy.Clash.looking)
                }
            }
        } foot: {
            VStack(alignment: .leading, spacing: 12) {
                if let problem = clash.problem { WorkProblem(text: problem) }
                if other?.isMain == true, let fix = work?.steps(on: .clash, besides: elsewhere).first {
                    WorkButtons {} main: {
                        Button(fix.title) { onStep(fix) }.mainButton(isFilled: !isQuiet).disabled(running != nil)
                    }
                }
            }
        }
        .task(id: other) { await clash.look(at: other) }
    }

    private func sides(_ others: [Work.Clash.Other], _ shown: Work.Clash.Other?, _ branch: String) -> some View {
        Flow(spacing: 18) {
            ForEach(others, id: \.key) { other in
                let isShown = other.key == shown?.key
                Button(other.label(branch)) { clash.chosen = other.key }
                    .plainButton(isShown ? HG.ink : HG.muted, isStrong: isShown)
                    .lineLimit(1)
                    .accessibilityAddTraits(isShown ? .isSelected : [])
            }
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 8)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Clash.sides)
    }

    private func list(_ files: [ClashWords.File], note: String?) -> some View {
        VStack(spacing: 0) {
            ForEach(files) { file in
                VStack(alignment: .leading, spacing: 2) {
                    Text(verbatim: file.path).type(Sized.mono).foregroundStyle(HG.ink)
                    if let note { Text(note).type(Sized.note).foregroundStyle(HG.muted) }
                }
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 8)
                .frame(minHeight: Sized.lineHeight)
                .overlay(alignment: .top) { Rule() }
                .accessibilityElement(children: .combine)
            }
            Rule()
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 20)
    }
}

private struct ClashFile: View {
    let file: ClashWords.File
    let ourName: String
    let otherName: String

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(verbatim: file.path)
                .type(.monoSmall)
                .foregroundStyle(HG.muted)
                .lineLimit(1)
                .truncationMode(.head)
                .padding(.horizontal, Sized.side)
                .padding(.vertical, 11)
                .accessibilityAddTraits(.isHeader)
            ForEach(file.places) { place in
                if place.id != file.places.first?.id { Rule() }
                ClashPlace(place: place, ourName: ourName, otherName: otherName)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(HG.code)
        .overlay(alignment: .top) { Rule() }
        .overlay(alignment: .bottom) { Rule() }
    }
}

/// One place. Long lines of all its parts scroll sideways together, as they do in a change.
struct ClashPlace: View {
    let place: ClashWords.Place
    let ourName: String
    let otherName: String

    @ScaledMetric(relativeTo: .footnote) private var pitch: CGFloat = 21
    @ScaledMetric(relativeTo: .footnote) private var numberWidth: CGFloat = 42
    @ScaledMetric(relativeTo: .footnote) private var signWidth: CGFloat = 22
    @State private var width: CGFloat = 0

    var body: some View {
        let marks = Self.marks(place.ours.lines, place.theirs.lines)
        let hasMarks = marks.ours.contains { !$0.isEmpty } || marks.theirs.contains { !$0.isEmpty }
        let mark = hasMarks ? Self.markColor(for: ColorStore.shared.palette.added, ink: ColorStore.shared.palette.ink).color : nil
        Sideways {
            VStack(alignment: .leading, spacing: 12) {
                if !place.above.isEmpty { lines(place.above) }
                part(Copy.Clash.before, place.base, place.base.isEmpty ? Copy.Clash.bothAdded : nil)
                part(ourName, place.ours.lines, place.ours.words, marks: marks.ours, mark: mark)
                part(otherName, place.theirs.lines, place.theirs.words, marks: marks.theirs, mark: mark)
                if !place.below.isEmpty { lines(place.below) }
            }
            .padding(.top, 4)
            .padding(.bottom, 14)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background {
            GeometryReader { proxy in
                Color.clear
                    .onAppear { width = proxy.size.width }
                    .onChange(of: proxy.size.width) { _, new in width = new }
            }
        }
    }

    /// Differing letter ranges for both sides, only when they have equally many lines.
    static func marks(_ ours: [DiffLine], _ theirs: [DiffLine]) -> (ours: [Range<String.Index>], theirs: [Range<String.Index>]) {
        guard ours.count == theirs.count else { return ([], []) }
        let pairs = zip(ours, theirs).map { LineChange.difference($0.text, $1.text) }
        return (pairs.map(\.0), pairs.map(\.1))
    }

    /// A stronger tone of a line's colour, still dark enough that the letters on it read clearly.
    static func markColor(for line: Palette.Line, ink: RGB) -> RGB {
        stride(from: 0.3, to: 0, by: -0.02)
            .lazy
            .map { RGB(line.back.mixed(with: line.sign, $0).hex) }
            .first { ink.contrast(with: $0) >= 4.5 } ?? line.back
    }

    private func part(_ name: String, _ lines: [DiffLine], _ words: String?, marks: [Range<String.Index>] = [], mark: Color? = nil) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Group {
                Text(name).type(Sized.note).foregroundStyle(HG.muted)
                if let words { Text(words).type(Sized.row).foregroundStyle(HG.ink) }
            }
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, Sized.side)
            .frame(width: width > 0 ? width : nil, alignment: .leading)
            if !lines.isEmpty { self.lines(lines, marks: marks, mark: mark) }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(([name, words].compactMap { $0 } + lines.map(\.spoken)).joined(separator: "\n"))
    }

    @ViewBuilder
    private func lines(_ lines: [DiffLine], marks: [Range<String.Index>] = [], mark: Color? = nil) -> some View {
        let numbers = DiffLines.numberWidth(place.highestNumber, at: numberWidth)
        if let mark, marks.contains(where: { !$0.isEmpty }) {
            ClashBlock(lines: lines, marks: marks, mark: mark, pitch: pitch, numberWidth: numbers, signWidth: signWidth, minWidth: width)
        } else {
            DiffBlock(lines: lines, pitch: pitch, numberWidth: numbers, signWidth: signWidth, minWidth: width)
        }
    }
}

/// Lines of one side of a clash, with a stronger background behind the letters that differ.
/// Both sides only carry `.added` and `.context` lines (`ClashWords.side`).
private struct ClashBlock: View {
    let lines: [DiffLine]
    let marks: [Range<String.Index>]
    let mark: Color
    let pitch: CGFloat
    let numberWidth: CGFloat
    let signWidth: CGFloat
    let minWidth: CGFloat

    @ScaledMetric(relativeTo: .footnote) private var natural: CGFloat = 13 * 1.3

    var body: some View {
        let added = HG.addedBack
        HStack(alignment: .top, spacing: 0) {
            column(numbers).frame(width: numberWidth, alignment: .trailing)
            column(signs).frame(width: signWidth)
            column(code).padding(.trailing, 20)
        }
        .frame(minWidth: minWidth, alignment: .leading)
        .frame(height: pitch * CGFloat(lines.count), alignment: .top)
        .background(alignment: .topLeading) {
            Canvas { context, size in
                for (row, line) in lines.enumerated() where line.kind == .added {
                    // Half a point of overlap, so no hairline shows between two rows.
                    let rect = CGRect(x: 0, y: CGFloat(row) * pitch, width: size.width, height: pitch + 0.5)
                    context.fill(Path(rect), with: .color(added))
                }
            }
        }
    }

    private func column(_ text: AttributedString) -> some View {
        Text(text)
            .font(TypeStyle.monoSmall.font)
            .lineSpacing(max(0, pitch - natural))
            .multilineTextAlignment(.leading)
            .fixedSize()
            .textSelection(.enabled)
            .padding(.top, max(0, pitch - natural) / 2)
    }

    private func join(_ part: (DiffLine) -> (String, Color)) -> AttributedString {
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
            (line.number.map(String.init) ?? "", line.kind == .added ? onColor : quiet)
        }
    }

    private var signs: AttributedString {
        let added = HG.added
        return join { line in
            (line.kind == .added ? "+" : "", added)
        }
    }

    private var code: AttributedString {
        let ink = HG.ink, muted = HG.muted
        var result = AttributedString()
        for (index, line) in lines.enumerated() {
            let color = line.kind == .added ? ink : muted
            let range = index < marks.count ? marks[index] : nil
            if let range, !range.isEmpty {
                let parts: [(Substring, Color, Color?)] = [
                    (line.text[..<range.lowerBound], color, nil),
                    (line.text[range], ink, mark),
                    (line.text[range.upperBound...], color, nil),
                ]
                for (part, foreground, background) in parts where !part.isEmpty {
                    var piece = AttributedString(String(part).replacingOccurrences(of: "\t", with: "    "))
                    piece.foregroundColor = foreground
                    if let background { piece.backgroundColor = background }
                    result += piece
                }
            } else {
                let text = line.text.replacingOccurrences(of: "\t", with: "    ")
                var piece = AttributedString(text.isEmpty ? " " : text)
                piece.foregroundColor = color
                result += piece
            }
            if index + 1 < lines.count { result += AttributedString("\n") }
        }
        return result
    }
}
