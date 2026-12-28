import SwiftUI

/// Selects up to three short, non-empty options for quick answer buttons above the message box.
enum QuickQuestionAnswers {
    static let maxCount = 3
    static let maxLength = 48

    static func options(from question: UserQuestion?, work: Work?) -> [String] {
        // The one button of the row says a single answer itself.
        guard let question, question.onlyAnswer == nil, work == nil || work?.reason == .question else { return [] }
        return options(from: question.choices)
    }

    static func shown(for row: WorkRow, options: [String], hasHandler: Bool) -> [String] {
        guard hasHandler, row.next?.action == .answer else { return [] }
        return Self.options(from: options)
    }

    static func options(from raw: [String]) -> [String] {
        var seen: Set<String> = []
        var picked: [String] = []
        for item in raw {
            let trimmed = item.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { continue }
            picked.append(trimmed)
            if picked.count == maxCount { break }
        }
        // Hide quick buttons rather than dropping an overlong first option and biasing the rest.
        guard picked.allSatisfy({ $0.count <= maxLength }) else { return [] }
        return picked
    }
}

/// The row above the message box: how the session stands and the one thing to do about it.
///
/// While something is under way it keeps to one line, so that nothing moves when the words
/// change. A button that has just appeared takes no tap for a moment, since the finger may have
/// been on its way to what stood there before.
struct WorkRowView: View {
    let row: WorkRow
    /// The step under way, if there is one.
    var running: Work.Action?
    /// Off while the Mac does not answer.
    var isInReach = true
    /// What the buttons are about, where the same ones can mean something else.
    var subject: String?
    /// Whether a choice can be made now. An answer has to be there before it can be sent.
    var isReady: (WorkRow.Choice) -> Bool = { _ in true }
    /// Up to three short options shown as outlined quick-answer buttons when a question waits.
    var quickAnswers: [String] = []
    var onQuickAnswer: ((String) -> Void)?
    /// A question is read in full where it is answered.
    var showsWholeSentence = false
    /// The round button of the message box stops it, so it isn't offered twice.
    var stopsBelow = false
    /// Set where a tap on the sentence shows more.
    var onOpen: (() -> Void)?
    var agents: [AgentInfo] = []
    let onChoose: (WorkRow.Choice) -> Void

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var armed: String?

    private var shownQuickAnswers: [String] {
        QuickQuestionAnswers.shown(for: row, options: quickAnswers, hasHandler: onQuickAnswer != nil)
    }

    private var key: String {
        ([subject ?? ""] + ([row.next].compactMap { $0 } + row.also).map(\.id) + shownQuickAnswers).joined(separator: " ")
    }

    var body: some View {
        Group {
            if !shownQuickAnswers.isEmpty, let onQuickAnswer {
                VStack(alignment: .leading, spacing: 10) {
                    content
                    quickAnswerButtons(shownQuickAnswers, onQuickAnswer)
                }
            } else {
                content
            }
        }
        .frame(minHeight: least)
        .task(id: key) {
            armed = nil
            try? await Task.sleep(for: ApprovalGuard.delay)
            if !Task.isCancelled { armed = key }
        }
    }

    @ViewBuilder
    private func quickAnswerButtons(_ options: [String], _ onAnswer: @escaping (String) -> Void) -> some View {
        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(options, id: \.self) { option in
                    quickAnswerButton(option, onAnswer)
                }
            }
        } else {
            Flow(spacing: 8, lineSpacing: 8) {
                ForEach(options, id: \.self) { option in
                    quickAnswerButton(option, onAnswer)
                }
            }
        }
    }

    private func quickAnswerButton(_ option: String, _ onAnswer: @escaping (String) -> Void) -> some View {
        Button(option) {
            guard armed == key else { return }
            onAnswer(option)
        }
        .mainButton(isFilled: false, size: .small)
        .disabled(!isInReach || running != nil)
    }

    /// With nothing to press in it, the row is only as high as its words on a phone.
    private var least: CGFloat {
        #if os(iOS)
        let noButtons = row.next == nil && row.also.isEmpty && onOpen == nil
        return (stopsBelow && hasOnlyStop || noButtons) && shownQuickAnswers.isEmpty ? 30 : 44
        #else
        44
        #endif
    }

    /// Stop is an icon, so there is room for it beside the words in every size of type.
    private var hasOnlyStop: Bool {
        row.filled == nil && ([row.next].compactMap { $0 } + row.also).allSatisfy { $0.action == .stop }
    }

    @ViewBuilder
    private var content: some View {
        #if os(macOS)
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 12) {
                sentence(mostLines: 3)
                    // So little is enough before the buttons go below.
                    .frame(idealWidth: 200, maxWidth: .infinity, alignment: .leading)
                HStack(spacing: 16) { buttons }.fixedSize()
            }
            VStack(alignment: .leading, spacing: 4) {
                sentence(mostLines: 4)
                Flow(spacing: 12, lineSpacing: 4, isTrailing: true) { buttons }
                    .frame(maxWidth: .infinity, alignment: .trailing)
            }
        }
        #else
        if row.mark == .done, row.next == nil, row.also.isEmpty, row.note == nil, let when = row.when {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    sentence(mostLines: 1, showsNote: false)
                    Text(when).type(Sized.note).foregroundStyle(HG.muted)
                }
                sentence(mostLines: 4)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        } else if row.isWorking, !typeSize.isAccessibilitySize || hasOnlyStop {
            HStack(spacing: 12) {
                // What waits for somebody else keeps its words, so it may take a second line.
                sentence(row.short, mostLines: row.next?.action == .stop ? 1 : 2).frame(maxWidth: .infinity, alignment: .leading)
                buttons
            }
        } else if row.filled == nil {
            // Only plain words, if any. They stand beside the sentence where there is room.
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 16) {
                    sentence(mostLines: 2)
                    Spacer(minLength: 0)
                    buttons.fixedSize()
                }
                VStack(alignment: .leading, spacing: 0) {
                    sentence(mostLines: 4)
                    HStack(spacing: 20) { buttons }.fixedSize(horizontal: false, vertical: true)
                }
            }
        } else {
            VStack(alignment: .leading, spacing: 10) {
                sentence(mostLines: 4)
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 18) { buttons }
                    VStack(spacing: 2) {
                        filledButton
                        HStack(spacing: 24) { plainButtons }
                    }
                    VStack(spacing: 2) {
                        filledButton
                        plainButtons
                    }
                }
            }
        }
        #endif
    }

    // MARK: The sentence

    private func sentence(_ short: String? = nil, mostLines: Int, showsNote: Bool = true) -> some View {
        let words = HStack(alignment: .firstTextBaseline, spacing: 10) {
            StatusMark(kind: row.mark, size: 14)
                .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
            VStack(alignment: .leading, spacing: 1) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text.marked(short ?? row.line, code: Sized.mono)
                        .type(Sized.strong)
                        .foregroundStyle(row.mark == .failed ? HG.bad : (row.mark == .done || row.mark == .arrived ? HG.muted : HG.ink))
                        .lineLimit(typeSize.isAccessibilitySize || showsWholeSentence ? nil : mostLines)
                        .truncationMode(.tail)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: mostLines > 1 || typeSize.isAccessibilitySize)
                    if let since = row.since { RunningClock(since: since, color: HG.muted) }
                }
                if showsNote, let note {
                    Text.marked(note, code: Sized.mono)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
        return Group {
            if let onOpen {
                Button(action: onOpen) { words }
                    .buttonStyle(.row)
                    .accessibilityHint(Copy.Row.opensAll)
            } else {
                words
            }
        }
    }

    /// The time goes where it would take a line of its own away from the conversation.
    private var note: String? {
        #if os(macOS)
        return row.note ?? row.when
        #else
        return row.note ?? (row.filled == nil ? row.when : nil)
        #endif
    }

    // MARK: The buttons

    @ViewBuilder
    private var buttons: some View {
        plainButtons
        filledButton
    }

    /// The first of the other choices stands next to the button, so they come in reverse.
    @ViewBuilder
    private var plainButtons: some View {
        ForEach(row.also.reversed()) { choice in
            if choice.action == .alwaysAllow {
                button(choice).plainButton(isStrong: true)
                    .help(Copy.Row.alwaysNote)
                    .accessibilityHint(Copy.Row.alwaysNote)
            } else if choice.action == .stop {
                stop(choice)
            } else {
                button(choice).plainButton(isStrong: true)
            }
        }
        if let next = row.next, row.filled == nil, !(stopsBelow && next.action == .stop) {
            if next.action == .stop {
                stop(next).padding(.trailing, Self.overRound)
            } else {
                button(next).plainButton(HG.accentText, isStrong: true)
            }
        }
    }

    @ViewBuilder
    private var filledButton: some View {
        if let filled = row.filled {
            button(filled).mainButton(size: .row)
        }
    }

    private func button(_ choice: WorkRow.Choice) -> some View {
        Group {
            if case let .step(step) = choice, step.action == .switch || step.action == .cleanSwitch {
                HandoverButton(step: step, agents: agents) {
                    guard armed == key else { return }
                    onChoose(.step($0))
                }
            } else {
                Button(choice.title) {
                    guard armed == key else { return }
                    onChoose(choice)
                }
            }
        }
        .lineLimit(1)
        .disabled(!isInReach || running != nil || !isReady(choice))
    }

    /// Right above the round button of the message box, which it comes from.
    #if os(macOS)
    private static let overRound: CGFloat = 13
    #else
    private static let overRound: CGFloat = 15
    #endif

    /// Stopping can do no harm, so it needs no moment to arm.
    private func stop(_ choice: WorkRow.Choice) -> some View {
        RoundButton(.stop, Copy.Row.stopSpoken, size: Sized.roundSmall, isFilled: false) { onChoose(choice) }
            .disabled(!isInReach || running != nil || !isReady(choice))
    }
}

struct HandoverButton: View {
    let step: Work.Step
    let agents: [AgentInfo]
    let choose: (Work.Step) -> Void
    @State private var showing = false

    var body: some View {
        if step.action == .switch || step.action == .cleanSwitch,
           let agent = agents.first(where: { $0.id == step.agentID && $0.worker.isOnThisMac }),
           agent.kind == .acp || agent.kind == .api, agent.models.count > 1 {
            let choices = ModelChoices(.init(agents: [agent]), chosen: [], rules: .init(takesModels: false))
            Button(step.title) { showing = true }
                #if os(macOS)
                .popover(isPresented: $showing) {
                    ModelChooser(choices, onTake: take, onClose: { showing = false })
                }
                #else
                .sheet(isPresented: $showing) { ModelChooserSheet(choices, onTake: take) }
                #endif
        } else {
            Button(step.title) { choose(step) }
        }
    }

    private func take(_ worker: Worker) {
        showing = false
        guard worker.agentID == step.agentID else { return }
        var picked = step
        picked.modelID = worker.chosenAgentModel
        choose(picked)
    }
}
