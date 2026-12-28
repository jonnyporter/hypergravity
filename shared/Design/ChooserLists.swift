import SwiftUI

// What stands in the lists of the chooser, the same in the popover on the Mac and in the sheet on the phone.

// MARK: - The models of one agent

/// The models of one agent, or what has to be done before it has any.
struct ChooserPage: View {
    let page: ModelChoices.Page
    let desk: ChooserDesk
    let look: ChooserLook
    @Binding var state: ModelChooserState
    let onTake: (Worker) -> Void
    /// The pointer stands on a line.
    var onPoint: (ModelChooserState.Spot) -> Void = { _ in }

    var body: some View {
        if let agent = page.setup {
            ScrollView {
                AgentSetup(
                    agent: agent, client: desk.client,
                    signIn: { await desk.signIn(agent) }, stop: { await desk.stopSigningIn(agent) },
                    lookAgain: desk.lookAgain
                )
                .padding(.horizontal, look.side)
                .padding(.vertical, 14)
            }
            .scrollBounceBehavior(.basedOnSize)
        } else {
            list
        }
    }

    private var list: some View {
        let isUnfolded = state.isUnfolded(page.who)
        let columns = ChoiceColumns(page.choices + (isUnfolded ? page.folded : []))
        return ListArea(first: state.spot, spot: state.spot) {
            LazyVStack(alignment: .leading, spacing: 0) {
                if page.who == .thisMac, let notice = desk.notice, notice.hasPlaceIssues {
                    ModelPlacesNoticeView(notice: notice, onOpenSetting: desk.openPrivacy)
                        .padding(.horizontal, look.side)
                        .padding(.vertical, 8)
                }
                ForEach(page.choices) { choice in row(choice, columns) }
                if !page.folded.isEmpty {
                    foldRow(isUnfolded)
                    if isUnfolded { ForEach(page.folded) { choice in row(choice, columns) } }
                }
                if page.choices.isEmpty, page.folded.isEmpty { nothing }
                ForEach(page.hints, id: \.self) { hint in
                    Text.marked(hint, code: look.digits, HG.muted)
                        .type(look.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, look.side)
                        .padding(.vertical, 8)
                }
                let extras = desk.extras(page.who)
                if !extras.isEmpty {
                    Rule().padding(.horizontal, look.side).padding(.vertical, 5)
                    ForEach(extras) { ChooserExtra(extra: $0, look: look).padding(.horizontal, look.inset) }
                }
            }
            .padding(.bottom, 6)
        }
    }

    private func row(_ choice: ModelChoices.Choice, _ columns: ChoiceColumns) -> some View {
        ModelRow(choice: choice, columns: columns, look: look, spot: state.spot, onTake: onTake, onPoint: onPoint)
    }

    private func foldRow(_ isUnfolded: Bool) -> some View {
        let spot = ModelChooserState.Spot.fold(page.who)
        return Button { state.toggle(page.who) } label: {
            HStack(spacing: 8) {
                Text(page.foldTitle).type(look.note).foregroundStyle(HG.muted).lineLimit(1)
                Chevron(direction: isUnfolded ? .up : .down, width: 8, lineWidth: 1.4).foregroundStyle(HG.dim)
                Spacer(minLength: 0)
            }
            .padding(.horizontal, look.side - look.inset)
            .frame(minHeight: look.row)
            .background { RoundedRectangle(cornerRadius: look.corner).fill(state.spot == spot && !look.isSheet ? look.here : .clear) }
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .padding(.horizontal, look.inset)
        .accessibilityLabel(page.foldTitle)
        .accessibilityValue(isUnfolded ? Copy.Files.isOpen : Copy.Files.isClosed)
        #if os(macOS)
        .onHover { isOver in if isOver { onPoint(spot) } }
        #endif
        .id(spot)
    }

    @ViewBuilder
    private var nothing: some View {
        if let empty = page.empty {
            Text(empty)
                .type(look.note)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, look.side)
                .padding(.vertical, 8)
        } else if page.isLooking {
            HStack(spacing: 10) {
                TurningArc(size: look.ring > 20 ? 18 : look.ring, lineWidth: look.ring > 20 ? 2 : 1.6)
                Text(Copy.Models.looking).type(look.note).foregroundStyle(HG.muted)
            }
            .padding(.horizontal, look.side)
            .frame(minHeight: look.row)
        }
    }
}

/// Above the models of an agent: what is left of its plan, or why nothing can be chosen there now.
struct ChooserPageLine: View {
    let page: ModelChoices.Page
    let choices: ModelChoices
    let look: ChooserLook

    var body: some View {
        if let line = page.line {
            let left = choices.row(page.who)?.left
            Text(line)
                .type(look.note)
                .foregroundStyle(left?.isLow == true && choices.hindrance(page.who) == nil ? HG.bad : HG.muted)
                .lineLimit(look.isSheet ? 2 : 1)
                .minimumScaleFactor(0.85)
                .help(left?.spoken ?? line)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

/// One model to choose.
struct ModelRow: View {
    let choice: ModelChoices.Choice
    let columns: ChoiceColumns
    let look: ChooserLook
    /// Where the keys or the pointer stand.
    let spot: ModelChooserState.Spot?
    var owner: String?
    let onTake: (Worker) -> Void
    var onPoint: (ModelChooserState.Spot) -> Void = { _ in }

    var body: some View {
        let own = ModelChooserState.Spot.model(choice.worker)
        Button { onTake(choice.worker) } label: {
            // Nobody has keys or a pointer in a sheet.
            ChoiceLine(choice: choice, columns: columns, look: look, isHere: spot == own && choice.canTake && !look.isSheet)
        }
        .buttonStyle(.row)
        .disabled(!choice.canTake)
        .padding(.horizontal, look.inset)
        .help(choice.note.map { "\(choice.name)\n\($0)" } ?? choice.name)
        .accessibilityLabel([owner, choice.spoken].compactMap { $0 }.joined(separator: ", "))
        .accessibilityAddTraits(choice.isChosen ? .isSelected : [])
        #if os(macOS)
        .onHover { isOver in if isOver, choice.canTake { onPoint(own) } }
        #endif
        .id(own)
    }
}

/// A quiet line for something else than to choose.
struct ChooserExtra: View {
    let extra: ChooserDesk.Extra
    let look: ChooserLook

    var body: some View {
        Button(action: extra.action) {
            HStack(spacing: WhoLine.gap) {
                if let icon = extra.icon { IconView(icon, size: Sized.iconSmall).frame(width: look.ring) }
                Text(extra.title)
            }
            .frame(maxWidth: .infinity, minHeight: look.row, alignment: .leading)
            .padding(.horizontal, extra.icon == nil ? look.side - look.inset : WhoLine.side)
        }
        .buttonStyle(.chooserQuiet(look))
        .disabled(!extra.isAble)
    }
}

// MARK: - Lines

/// Who: a ring that shows what is left, the name, and the number or the one thing to do.
struct WhoLine: View {
    /// Between the ring and the name, and from the edge of the line to the ring.
    static let gap: CGFloat = 9, side: CGFloat = 10

    let row: ModelChoices.Row
    let look: ChooserLook
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let isAble = row.need == nil
        HStack(spacing: 0) {
            Group {
                if row.isLooking {
                    TurningArc(size: look.ring, lineWidth: look.ringLine)
                } else if row.isWindows {
                    IconView(.pc, size: look.ring * 4 / 3).padding(-look.ring / 6)
                } else if row.who == .recent {
                    // Its own circle is as large as the rings below it.
                    IconView(.clock, size: look.ring * 4 / 3).padding(-look.ring / 6)
                } else {
                    LeftRing(left: row.left, size: look.ring, lineWidth: look.ringLine, isAble: isAble)
                }
            }
            .padding(.trailing, Self.gap)
            Text(row.name)
                .type(!isAble ? look.note : row.holdsChosen ? look.strong : look.name)
                .foregroundStyle(!isAble ? HG.dim : row.holdsChosen ? HG.accentText : HG.ink)
                .lineLimit(typeSize.isAccessibilitySize || !look.isSheet ? 2 : 1)
                .fixedSize(horizontal: false, vertical: true)
                // Two accounts of the same agent differ at the end.
                .truncationMode(.middle)
            Spacer(minLength: 7)
            if let need = row.need {
                Text(need.word).type(look.note).foregroundStyle(HG.muted).fixedSize()
            } else if let number = row.left?.number {
                Text(number).type(look.note).monospacedDigit()
                    .foregroundStyle(row.left?.isLow == true ? HG.bad : HG.muted).fixedSize()
            }
        }
        .padding(.horizontal, Self.side)
        .frame(minHeight: look.row)
        .contentShape(Rectangle())
    }
}

/// How much room the names of a list and their sizes take, the same in every row.
struct ChoiceColumns {
    /// The longest ones. Which of them is the widest is only known when they are drawn.
    let names: [String]
    let notes: [String]
    let sizes: [String]

    init(_ choices: [ModelChoices.Choice]) {
        func longest(_ words: [String]) -> [String] { Array(Set(words).sorted { ($0.count, $0) > ($1.count, $1) }.prefix(4)) }
        // Where a size stands at the end, a name has all the room before it.
        names = longest(choices.filter { $0.size == nil }.map(\.name))
        notes = longest(choices.filter { $0.size == nil }.compactMap(\.note))
        sizes = longest(choices.compactMap(\.size))
    }
}

/// Takes as much room as the widest of these, and shows nothing.
private struct RoomFor: View {
    let words: [String]
    let style: TypeStyle
    /// Set in columns, where all digits are equally wide.
    var isNumber = false

    var body: some View {
        ZStack(alignment: .leading) {
            ForEach(words.indices, id: \.self) { index in
                let word = Text(words[index])
                (isNumber ? word.monospacedDigit() : word).type(style).lineLimit(1)
            }
        }
        .hidden()
        .accessibilityHidden(true)
    }
}

/// One model: its name, a few words about it, its size where that matters, and a check mark when it is chosen.
struct ChoiceLine: View {
    let choice: ModelChoices.Choice
    let columns: ChoiceColumns
    let look: ChooserLook
    let isHere: Bool

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        HStack(spacing: 8) {
            if typeSize.isAccessibilitySize { below } else { beside }
            // Sizes stand in one column, so there the room for the sign is kept.
            if choice.isChosen || choice.size != nil {
                IconView(.check, size: look.check, color: HG.accentText).opacity(choice.isChosen ? 1 : 0)
            }
        }
        .padding(.leading, look.side - look.inset)
        .padding(.trailing, look.isSheet ? look.side - look.inset : 8)
        .frame(minHeight: look.row)
        .background { RoundedRectangle(cornerRadius: look.corner).fill(choice.isChosen ? HG.accentSoft : isHere ? look.here : .clear) }
        .overlay {
            // Keys can stand on the chosen one too.
            if choice.isChosen, isHere { RoundedRectangle(cornerRadius: look.corner).strokeBorder(HG.accent.opacity(0.45), lineWidth: 1) }
        }
        .contentShape(Rectangle())
        .opacity(choice.canTake ? 1 : 0.45)
    }

    @ViewBuilder
    private var beside: some View {
        // The line with the sign has less room than the others.
        NameAndNote(gap: 14, isNoteLast: choice.size != nil, spare: choice.isChosen || choice.size != nil ? 0 : look.check + 8) {
            RoomFor(words: choice.size == nil ? columns.names : [choice.name], style: look.strong)
            RoomFor(words: choice.size == nil ? columns.notes : [choice.note].compactMap { $0 }, style: look.note)
            name
            note
        }
        if let size = choice.size {
            RoomFor(words: columns.sizes, style: look.note, isNumber: true)
                .overlay(alignment: .trailing) { sizeText(size).fixedSize() }
        }
    }

    /// In very large type one line has no room for both.
    private var below: some View {
        VStack(alignment: .leading, spacing: 2) {
            name
            HStack(spacing: 10) {
                if !choice.notes.isEmpty { note }
                if let size = choice.size { sizeText(size) }
            }
        }
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func sizeText(_ size: String) -> some View {
        Text(size).type(look.note).monospacedDigit().foregroundStyle(HG.dim).lineLimit(1)
    }

    private var name: some View {
        Text(choice.name)
            .type(choice.isChosen ? look.strong : look.name)
            .foregroundStyle(HG.ink)
            .lineLimit(typeSize.isAccessibilitySize ? 3 : 1)
            .fixedSize(horizontal: false, vertical: true)
            .truncationMode(.middle)
    }

    @ViewBuilder
    private var note: some View {
        let notes = choice.notes
        if let shortest = notes.last {
            ViewThatFits(in: .horizontal) {
                ForEach(notes.indices, id: \.self) { Text(notes[$0]).lineLimit(1).fixedSize() }
                Text(shortest).lineLimit(1)
            }
            .type(look.note)
            .foregroundStyle(choice.isUsedUp ? HG.bad : choice.isInMemory ? HG.accentText : HG.muted)
        } else {
            Color.clear.frame(width: 0, height: 0)
        }
    }
}

/// One line of what a search found, with who it is on the first of theirs.
struct ChoiceFound: Identifiable {
    let id: Int
    let row: ModelChoices.Row?
    let choice: ModelChoices.Choice?

    var isFirst: Bool { row != nil }

    static func lines(_ found: [ModelChoices.Found]) -> [ChoiceFound] {
        var lines: [ChoiceFound] = []
        for group in found {
            if group.choices.isEmpty { lines.append(ChoiceFound(id: lines.count, row: group.row, choice: nil)) }
            for (index, choice) in group.choices.enumerated() {
                lines.append(ChoiceFound(id: lines.count, row: index == 0 ? group.row : nil, choice: choice))
            }
        }
        return lines
    }
}

// MARK: - Styles

/// Quiet words that can be clicked, in the size of the list they stand in.
struct ChooserQuietStyle: ButtonStyle {
    let look: ChooserLook

    func makeBody(configuration: Configuration) -> some View {
        Drawing(look: look, configuration: configuration)
    }

    private struct Drawing: View {
        let look: ChooserLook
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled
        @State private var isOver = false

        var body: some View {
            configuration.label
                .type(look.note)
                .foregroundStyle(isOver && isEnabled ? HG.ink : HG.muted)
                .contentShape(Rectangle())
                .opacity(isEnabled ? (configuration.isPressed ? 0.6 : 1) : 0.4)
                .onHover { isOver = $0 }
        }
    }
}

extension ButtonStyle where Self == ChooserQuietStyle {
    static func chooserQuiet(_ look: ChooserLook) -> ChooserQuietStyle { ChooserQuietStyle(look: look) }
}
