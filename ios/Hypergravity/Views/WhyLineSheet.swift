import SwiftUI

/// Fetches and polls `GET /api/project/why-line` for one file and line.
@MainActor
final class WhyLineLoader: ObservableObject {
    @Published private(set) var result: WhyLine?
    @Published private(set) var isLoading = false
    @Published private(set) var isUnsupported = false
    @Published private(set) var problem: String?

    let target: WhyLineTarget
    private let client: any WhyLineHelper
    private var task: Task<Void, Never>?
    private var generation = 0

    init(target: WhyLineTarget, client: any WhyLineHelper) {
        self.target = target
        self.client = client
    }

    func load() {
        cancel()
        generation &+= 1
        let started = generation
        isLoading = true
        isUnsupported = false
        problem = nil
        task = Task { [weak self] in
            guard let self else { return }
            await self.fetchLoop(generation: started)
        }
    }

    func cancel() {
        generation &+= 1
        task?.cancel()
        task = nil
        isLoading = false
    }

    private func fetchLoop(generation started: Int) async {
        // Bound polling so a stalled scan does not spin forever while the sheet stays open.
        for attempt in 0..<20 {
            guard !Task.isCancelled, generation == started else { return }
            do {
                let fetched = try await client.fetchWhyLine(
                    path: target.path,
                    file: target.file,
                    line: max(1, target.line),
                    sessionID: target.sessionID
                )
                guard !Task.isCancelled, generation == started else { return }
                result = fetched
                problem = nil
                if !fetched.isLooking {
                    isLoading = false
                    return
                }
                if attempt < 19 {
                    try? await Task.sleep(for: .milliseconds(900))
                }
            } catch {
                guard !Task.isCancelled, generation == started else { return }
                isLoading = false
                if error.isCancellation { return }
                if let code = (error as? APIError)?.statusCode, code == 404 || code == 405 {
                    isUnsupported = true
                    problem = nil
                    return
                }
                problem = error.localizedDescription
                return
            }
        }
        guard generation == started else { return }
        if result?.isLooking == true {
            problem = Copy.WhyLine.timedOut
        }
        isLoading = false
    }
}

/// Bottom sheet answering why a line exists, with commit facts and `Open message` when allowed.
struct WhyLineSheet: View {
    let target: WhyLineTarget
    var onOpenMessage: ((String, String) -> Void)?

    @StateObject private var loader: WhyLineLoader
    @Environment(\.dismiss) private var dismiss

    init(
        target: WhyLineTarget,
        client: any WhyLineHelper,
        onOpenMessage: ((String, String) -> Void)? = nil
    ) {
        self.target = target
        self.onOpenMessage = onOpenMessage
        _loader = StateObject(wrappedValue: WhyLineLoader(target: target, client: client))
    }

    var body: some View {
        BottomSheet(title: Copy.WhyLine.heading) {
            Text(verbatim: Copy.Main.place(target.file, line: target.line))
                .type(.monoSmall)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 8)
                .accessibilityLabel(Copy.Main.place(target.file, line: target.line))

            content
                .padding(.top, 14)
        }
        .onAppear { loader.load() }
        .onDisappear { loader.cancel() }
    }

    @ViewBuilder
    private var content: some View {
        if loader.isUnsupported {
            SheetText(Copy.WhyLine.missing)
            closeButton(Copy.Git.notNow)
        } else if loader.isLoading && (loader.result == nil || loader.result?.isLooking == true) {
            checkingState
        } else if let problem = loader.problem {
            ProblemText(problem)
            VStack(spacing: 12) {
                Button(Copy.Files.tryAgain) { loader.load() }
                    .buttonStyle(.pill(.outlined))
                Button(Copy.Git.notNow) { dismiss() }
                    .plainButton()
            }
            .padding(.top, 18)
        } else if let result = loader.result {
            if result.isEmpty {
                SheetText(Copy.WhyLine.missing)
                closeButton(Copy.Git.notNow)
            } else if result.isLooking {
                SheetText(Copy.WhyLine.timedOut)
                VStack(spacing: 12) {
                    Button(Copy.Files.tryAgain) { loader.load() }
                        .buttonStyle(.pill(.outlined))
                    Button(Copy.Git.notNow) { dismiss() }
                        .plainButton()
                }
                .padding(.top, 18)
            } else {
                foundState(result)
            }
        }
    }

    private var checkingState: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 12) {
                TurningArc(size: 16, lineWidth: 1.8)
                Text(Copy.WhyLine.checking)
                    .type(.body)
                    .foregroundStyle(HG.muted)
            }
            .accessibilityElement(children: .combine)
            Button(Copy.Git.notNow) {
                loader.cancel()
                dismiss()
            }
            .buttonStyle(.pill(.outlined))
        }
    }

    @ViewBuilder
    private func foundState(_ result: WhyLine) -> some View {
        Text.marked(primarySentence(for: result), code: .monoInline)
            .type(.body)
            .foregroundStyle(HG.ink)
            .fixedSize(horizontal: false, vertical: true)

        if result.isHeldBack {
            SheetText(Copy.WhyLine.heldBackNote)
        } else if let message = result.message, !message.isEmpty {
            Text(verbatim: message)
                .type(.small)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 10)
        }

        metadataRows(for: result)
            .padding(.top, 16)

        if result.origins.count > 1 {
            earlierOrigins(Array(result.origins.dropFirst().prefix(5)))
                .padding(.top, 18)
        }

        if result.canOpenMessage,
           let sessionID = result.session,
           let messageID = result.messageID,
           let onOpenMessage {
            VStack(spacing: 12) {
                Button(Copy.WhyLine.openMessage) {
                    onOpenMessage(sessionID, messageID)
                    dismiss()
                }
                .buttonStyle(.pill())
                Button(Copy.Git.notNow) { dismiss() }
                    .plainButton()
            }
            .padding(.top, 22)
        } else {
            closeButton(Copy.Git.notNow)
        }
    }

    @ViewBuilder
    private func metadataRows(for result: WhyLine) -> some View {
        let commitText = commitSummary(shortSHA: result.shortCommit, author: result.author, date: result.date, pullRequest: result.pullRequest)
        let checksText = result.checks.flatMap(checksSummary)
        if commitText != nil || checksText != nil {
            VStack(spacing: 0) {
                if let commitText {
                    factRow(title: Copy.WhyLine.commit, value: commitText, isMono: true, hasRule: false)
                }
                if let checksText {
                    factRow(title: Copy.Checks.name, value: checksText, isMono: false, hasRule: commitText != nil)
                }
                Rule()
            }
        }
    }

    private func factRow(title: String, value: String, isMono: Bool, hasRule: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 14) {
            Text(title)
                .type(.label)
                .foregroundStyle(HG.muted)
                .fixedSize()
            Text(verbatim: value)
                .type(isMono ? .monoSmall : .label)
                .foregroundStyle(HG.ink)
                .multilineTextAlignment(.trailing)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .trailing)
        }
        .padding(.vertical, 8)
        .overlay(alignment: .top) { if hasRule { Rule() } }
        .accessibilityElement(children: .combine)
    }

    private func earlierOrigins(_ origins: [LineOrigin]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.WhyLine.earlierHistory)
                .padding(.bottom, 6)
            ForEach(Array(origins.enumerated()), id: \.offset) { index, origin in
                let heading = originHeading(origin)
                let note = origin.isHeldBack ? Copy.WhyLine.heldBackNote : origin.message
                VStack(alignment: .leading, spacing: 2) {
                    Text(verbatim: heading)
                        .type(.label)
                        .foregroundStyle(HG.ink)
                    if let note, !note.isEmpty {
                        Text(verbatim: note)
                            .type(.label)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 8)
                .overlay(alignment: .top) { if index > 0 { Rule() } }
                .accessibilityElement(children: .combine)
            }
            Rule()
        }
    }

    private func closeButton(_ title: String) -> some View {
        Button(title) { dismiss() }
            .buttonStyle(.pill(.outlined))
            .padding(.top, 20)
    }

    private func primarySentence(for result: WhyLine) -> String {
        if !result.note.isEmpty { return result.note }
        if result.knownKind == .git {
            let formattedDate = result.date.flatMap { raw -> String? in
                let text = TimestampFormatter.short(raw)
                return text.isEmpty ? nil : text
            }
            return Copy.WhyLine.outside(author: result.author, date: formattedDate)
        }
        return result.displayNote
    }

    private func originHeading(_ origin: LineOrigin) -> String {
        let parts = [
            origin.shortCommit,
            origin.author,
            origin.date.flatMap { raw -> String? in
                let text = TimestampFormatter.short(raw)
                return text.isEmpty ? nil : text
            },
            origin.pullRequest.map { Copy.PullRequest.tab($0) },
        ].compactMap { $0 }.filter { !$0.isEmpty }
        if parts.isEmpty { return origin.worker ?? origin.kind }
        return parts.joined(separator: ", ")
    }

    private func commitSummary(shortSHA: String?, author: String?, date: String?, pullRequest: Int?) -> String? {
        let formattedDate = date.flatMap { raw -> String? in
            let text = TimestampFormatter.short(raw)
            return text.isEmpty ? nil : text
        }
        let parts = [shortSHA, author, formattedDate, pullRequest.map { Copy.PullRequest.tab($0) }]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: ", ")
    }

    private func checksSummary(_ checks: LineOrigin.Checks) -> String? {
        let base: String?
        if checks.state == "blocked" {
            base = Copy.Checks.blocked(max(checks.failed, 1))
        } else if checks.passed > 0 || checks.failed > 0 {
            base = Copy.Checks.numbers(passed: checks.passed, failed: checks.failed)
        } else if let state = checks.state, !state.isEmpty {
            base = state
        } else {
            base = nil
        }
        guard let base else { return nil }
        if let name = checks.name, !name.isEmpty {
            return "\(name), \(base)"
        }
        return base
    }
}

/// Attaches a long-press context menu item opening `WhyLineSheet` when enabled.
struct WhyLineLongPressModifier: ViewModifier {
    let path: String
    let file: String
    let line: Int
    let sessionID: String?
    let client: any WhyLineHelper
    let isEnabled: Bool
    var onOpenMessage: ((String, String) -> Void)?

    @State private var target: WhyLineTarget?

    func body(content: Content) -> some View {
        if isEnabled && !path.isEmpty && !file.isEmpty && line > 0 {
            content
                .contextMenu {
                    Button(Copy.WhyLine.menuItem, sign: .ask) {
                        target = WhyLineTarget(path: path, file: file, line: line, sessionID: sessionID)
                    }
                }
                .sheet(item: $target) { item in
                    WhyLineSheet(target: item, client: client, onOpenMessage: onOpenMessage)
                }
        } else {
            content
        }
    }
}

extension View {
    /// Adds a long-press `Why is this line here?` menu and sheet when `isEnabled` is true.
    func whyLineLongPress(
        path: String,
        file: String,
        line: Int,
        sessionID: String? = nil,
        client: any WhyLineHelper,
        isEnabled: Bool = true,
        onOpenMessage: ((String, String) -> Void)? = nil
    ) -> some View {
        modifier(WhyLineLongPressModifier(
            path: path,
            file: file,
            line: line,
            sessionID: sessionID,
            client: client,
            isEnabled: isEnabled,
            onOpenMessage: onOpenMessage
        ))
    }
}
