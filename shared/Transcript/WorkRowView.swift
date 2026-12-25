import SwiftUI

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
    /// Set where a tap on the sentence shows more.
    var onOpen: (() -> Void)?
    let onChoose: (WorkRow.Choice) -> Void

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var armed: String?

    private var key: String {
        ([subject ?? ""] + ([row.next].compactMap { $0 } + row.also).map(\.id)).joined(separator: " ")
    }

    /// Without the running clock and the live words, which change all the time.
    private var spokenState: String { row.isWorking ? "working" : "\(row.mark) \(row.line)" }

    var body: some View {
        content
            .frame(minHeight: 44)
            .task(id: key) {
                armed = nil
                try? await Task.sleep(for: ApprovalGuard.delay)
                if !Task.isCancelled { armed = key }
            }
            .onChange(of: spokenState) { _, _ in
                AccessibilityNotification.Announcement("\(row.mark.spoken). \(row.line.withoutMarks)").post()
            }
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
                HStack(spacing: 16) {
                    Spacer(minLength: 0)
                    buttons
                }
            }
        }
        #else
        if row.isWorking, !typeSize.isAccessibilitySize {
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

    private func sentence(_ short: String? = nil, mostLines: Int) -> some View {
        let words = HStack(alignment: .firstTextBaseline, spacing: 10) {
            StatusMark(kind: row.mark, size: 14)
                .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
            VStack(alignment: .leading, spacing: 1) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text.marked(short ?? row.line, code: Sized.mono)
                        .type(Sized.strong)
                        .foregroundStyle(row.mark == .done || row.mark == .arrived ? HG.muted : HG.ink)
                        .lineLimit(typeSize.isAccessibilitySize ? nil : mostLines)
                        .truncationMode(.tail)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: mostLines > 1 || typeSize.isAccessibilitySize)
                    if let since = row.since { RunningClock(since: since, color: HG.muted) }
                }
                if let note {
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
            } else {
                button(choice).plainButton(choice.action == .stop ? HG.bad : HG.muted, isStrong: true)
            }
        }
        if let next = row.next, row.filled == nil {
            button(next).plainButton(next.action == .stop ? HG.bad : HG.accentText, isStrong: true)
        }
    }

    @ViewBuilder
    private var filledButton: some View {
        if let filled = row.filled {
            button(filled).mainButton(size: .row)
        }
    }

    private func button(_ choice: WorkRow.Choice) -> some View {
        Button(choice.title) {
            // Stopping can do no harm.
            guard choice.action == .stop || armed == key else { return }
            onChoose(choice)
        }
        .lineLimit(1)
        .accessibilityLabel(choice.action == .stop ? Copy.Row.stopSpoken : choice.title)
        .disabled(!isInReach || running != nil || !isReady(choice))
    }
}
