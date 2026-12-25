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
                    WorkHead(title: words.title, note: other.kind == .lines ? nil : words.note)
                    ForEach(words.files.filter { !$0.places.isEmpty }) { file in
                        ClashFile(file: file, ourName: ourName, otherName: other.label(branch)).padding(.top, 20)
                    }
                    let whole = words.files.filter(\.places.isEmpty)
                    if !whole.isEmpty { list(whole, note: other.kind == .lines ? Copy.Clash.wholeNote : nil) }
                    if other.kind == .lines, let note = words.note {
                        Text(note)
                            .type(Sized.row)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.horizontal, Sized.side)
                            .padding(.top, 20)
                    }
                } else {
                    WorkHead(title: other == nil ? Copy.Clash.gone : Copy.Clash.looking)
                }
            }
        } foot: {
            VStack(alignment: .leading, spacing: 12) {
                if let problem = clash.problem { WorkProblem(text: problem) }
                if other?.isMain == true, let fix = work?.offers(.fixClash) {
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
private struct ClashPlace: View {
    let place: ClashWords.Place
    let ourName: String
    let otherName: String

    @ScaledMetric(relativeTo: .footnote) private var pitch: CGFloat = 21
    @ScaledMetric(relativeTo: .footnote) private var numberWidth: CGFloat = 42
    @ScaledMetric(relativeTo: .footnote) private var signWidth: CGFloat = 22
    @State private var width: CGFloat = 0

    var body: some View {
        ScrollView(.horizontal) {
            VStack(alignment: .leading, spacing: 12) {
                if !place.above.isEmpty { lines(place.above) }
                part(Copy.Clash.before, place.base, place.base.isEmpty ? Copy.Clash.bothAdded : nil)
                part(ourName, place.ours.lines, place.ours.words)
                part(otherName, place.theirs.lines, place.theirs.words)
                if !place.below.isEmpty { lines(place.below) }
            }
            .padding(.top, 4)
            .padding(.bottom, 14)
        }
        .scrollIndicators(.hidden)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background {
            GeometryReader { proxy in
                Color.clear
                    .onAppear { width = proxy.size.width }
                    .onChange(of: proxy.size.width) { _, new in width = new }
            }
        }
    }

    private func part(_ name: String, _ lines: [DiffLine], _ words: String?) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Group {
                Text(name).type(Sized.note).foregroundStyle(HG.muted)
                if let words { Text(words).type(Sized.row).foregroundStyle(HG.ink) }
            }
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, Sized.side)
            .frame(width: width > 0 ? width : nil, alignment: .leading)
            if !lines.isEmpty { self.lines(lines) }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(([name, words].compactMap { $0 } + lines.map(\.spoken)).joined(separator: "\n"))
    }

    private func lines(_ lines: [DiffLine]) -> some View {
        DiffBlock(
            lines: lines, pitch: pitch, numberWidth: DiffLines.numberWidth(place.highestNumber, at: numberWidth), signWidth: signWidth, minWidth: width
        )
    }
}
