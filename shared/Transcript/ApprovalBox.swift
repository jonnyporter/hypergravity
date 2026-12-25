import SwiftUI

/// An open approval at the end of a conversation: what would be allowed, all of it as long as
/// it is not very long. The buttons stand in the row above the message box, and only while all
/// of this can be seen.
struct ApprovalBox: View {
    let approval: ApprovalRequest
    /// The folder the session works in.
    var folder: String?
    /// Whether nothing of it is cut or out of the page.
    @Binding var isInSight: Bool
    let onOpen: () -> Void

    /// More lines than this are opened on a page of their own.
    static let mostLines = 14

    /// Whether the box shows all of it.
    static func fits(_ approval: ApprovalRequest) -> Bool { whole(ApprovalText(approval), approval).lines <= mostLines }

    var body: some View {
        let text = ApprovalText(approval)
        let whole = Self.whole(text, approval)
        let isCut = whole.lines > Self.mostLines
        VStack(alignment: .leading, spacing: 0) {
            if let path = text.path {
                HStack(spacing: 12) {
                    Text(verbatim: path).lineLimit(1).truncationMode(.head)
                    Spacer(minLength: 0)
                    if let diff = text.diff { ChangeCounts(added: diff.added, removed: diff.removed) }
                }
                .type(.monoSmall)
                .foregroundStyle(HG.muted)
                .padding(.horizontal, 14)
                .padding(.vertical, 11)
            }
            if let diff = text.diff {
                DiffLines(places: diff.places, limit: isCut ? Self.mostLines : nil).padding(.bottom, 10)
            } else {
                Text(verbatim: isCut ? Self.first(whole.text) : whole.text)
                    .type(.monoSmall)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 14)
                    .padding(.top, text.path == nil ? 12 : 0)
                    .padding(.bottom, 12)
            }
            if isCut {
                Rule()
                Button(Copy.Approval.all(whole.lines), action: onOpen)
                    .plainButton()
                    .padding(.horizontal, 14)
            }
            if text.isCommand {
                CommandReach(approval: approval, folder: folder)
                    .padding(.horizontal, 14)
                    .padding(.bottom, 12)
                    .padding(.top, isCut ? 4 : 0)
            }
        }
        .codeSurface()
        .background { sight(isCut: isCut) }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Approval.box)
        .id(approval.id)
    }

    private func sight(isCut: Bool) -> some View {
        GeometryReader { proxy in
            let sight = isCut ? .part : Sight(of: proxy.size.height, on: proxy.bounds(of: .scrollView))
            Color.clear
                .onAppear { isInSight = sight == .all }
                .onChange(of: sight) { _, new in if new != .most { isInSight = new == .all } }
                .onDisappear { isInSight = false }
        }
    }

    /// How much of it is on the page. Once all of it was, it may lose a little: the row below
    /// grows by a line when its buttons change, and must not take back what it just offered.
    enum Sight {
        case all, most, part

        init(of height: CGFloat, on page: CGRect?) {
            guard let page else { self = .all; return }
            let hidden = max(0, page.minY) + max(0, height - page.maxY)
            // Half a line may be under the edge.
            self = hidden <= 9 ? .all : hidden <= 64 ? .most : .part
        }
    }

    /// The command, or what the tool was given, and how many lines there are to read.
    private static func whole(_ text: ApprovalText, _ approval: ApprovalRequest) -> (text: String, lines: Int) {
        if let diff = text.diff { return ("", diff.lineCount) }
        let words = text.command ?? approval.readableArguments
        // A long line wraps, so it counts for as many as it takes.
        let lines = words.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline).reduce(0) { $0 + max(1, ($1.count + 71) / 72) }
        return (words, lines)
    }

    private static func first(_ text: String) -> String {
        let lines = text.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
        let some = lines.prefix(mostLines).joined(separator: "\n")
        return String(some.prefix(mostLines * 72))
    }
}

/// Where a command may write. The warning stays even when everything else is quiet.
struct CommandReach: View {
    let approval: ApprovalRequest
    let folder: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if approval.sandboxed == true {
                Text(Copy.Approval.stays(in: folder.map(PathWords.short))).foregroundStyle(HG.muted)
            } else if approval.sandboxed == false {
                Text(Copy.Approval.anywhere).foregroundStyle(HG.bad)
            }
            if ApprovalText(approval).hidesSomething {
                Text(Copy.Approval.hidden).foregroundStyle(HG.bad)
            }
        }
        .type(Sized.note)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Yes and no below an approval that is shown in full on a page of its own.
struct ApprovalFoot: View {
    let approval: ApprovalRequest
    /// Offers for this approval, where the Mac makes them.
    let work: Work?
    var isSending = false
    let onStep: (Work.Action) -> Void
    let onAllChanges: () -> Void
    /// `nil` where stopping stands somewhere else.
    var onStop: (() -> Void)?

    @State private var armedID: String?

    private var isArmed: Bool { armedID == approval.id && !isSending }

    var body: some View {
        let known = work?.reason == .approval && (work?.asks == nil || work?.asks?.id == approval.id) ? work : nil
        VStack(spacing: 6) {
            ButtonPair {
                Button(known?.offers(.refuse)?.title ?? Copy.Row.refuse) { onStep(.refuse) }.mainButton(isFilled: false)
                Button(known?.offers(.allow)?.title ?? Copy.Row.allow) { if isArmed { onStep(.allow) } }.mainButton()
            }
            if let always = known?.offers(.alwaysAllow) {
                Button(always.title) { if isArmed { onStep(.alwaysAllow) } }.plainButton()
                Text(Copy.Row.alwaysNote)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, -6)
            }
            // The Mac confirms commands one at a time outside Auto, so this is only for files.
            if approval.isFileChange {
                Button(Copy.Approval.allChanges) { if isArmed { onAllChanges() } }.plainButton()
            }
            if let onStop { Button(Copy.Approval.stop, action: onStop).plainButton(HG.bad) }
        }
        .disabled(isSending)
        .task(id: approval.id) {
            armedID = nil
            try? await Task.sleep(for: ApprovalGuard.delay)
            if !Task.isCancelled { armedID = approval.id }
        }
    }
}
