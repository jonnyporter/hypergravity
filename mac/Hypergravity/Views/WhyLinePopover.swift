import Foundation
import SwiftUI

/// Maps Option-click coordinates in diffs to an exact current-file (`HEAD`) line number.
/// Returns `nil` for removed lines, hunk gaps, and when variable-height overlays are active.
enum WhyLineHitTest {
    static func unifiedLine(
        y: CGFloat,
        pitch: CGFloat,
        topPadding: CGFloat = 8,
        places: [DiffPlace],
        usesCompactGaps: Bool = true,
        hasOverlays: Bool = false
    ) -> Int? {
        guard !hasOverlays, pitch > 0 else { return nil }
        let adjusted = y - topPadding
        guard adjusted >= 0 else { return nil }
        if usesCompactGaps {
            var rows: [DiffLine?] = []
            for place in places {
                if !rows.isEmpty { rows.append(nil) }
                rows.append(contentsOf: place.lines.map(Optional.some))
            }
            let index = Int(adjusted / pitch)
            guard rows.indices.contains(index), let line = rows[index], line.kind != .removed else { return nil }
            return line.number
        }
        var cursor: CGFloat = 0
        for place in places where !place.lines.isEmpty {
            if cursor > 0 {
                if adjusted < cursor + 1 { return nil }
                cursor += 1
            }
            let blockHeight = CGFloat(place.lines.count) * pitch
            if adjusted < cursor + blockHeight {
                let index = Int((adjusted - cursor) / pitch)
                guard place.lines.indices.contains(index) else { return nil }
                let line = place.lines[index]
                return line.kind == .removed ? nil : line.number
            }
            cursor += blockHeight
        }
        return nil
    }

    static func splitLine(
        y: CGFloat,
        pitch: CGFloat,
        topPadding: CGFloat = 8,
        places: [DiffPlace],
        isLeftHalf: Bool,
        usesCompactGaps: Bool = true,
        hasOverlays: Bool = false
    ) -> Int? {
        guard !hasOverlays, pitch > 0 else { return nil }
        let adjusted = y - topPadding
        guard adjusted >= 0 else { return nil }
        let allRows = SplitRows.make(places)
        if usesCompactGaps {
            let index = Int(adjusted / pitch)
            guard allRows.indices.contains(index) else { return nil }
            return currentLineNumber(in: allRows[index], isLeftHalf: isLeftHalf)
        }
        var hunks: [[SplitRow]] = []
        var current: [SplitRow] = []
        for row in allRows {
            if row.isGap {
                if !current.isEmpty {
                    hunks.append(current)
                    current = []
                }
            } else {
                current.append(row)
            }
        }
        if !current.isEmpty { hunks.append(current) }

        var cursor: CGFloat = 0
        for hunk in hunks where !hunk.isEmpty {
            if cursor > 0 {
                if adjusted < cursor + 1 { return nil }
                cursor += 1
            }
            let blockHeight = CGFloat(hunk.count) * pitch
            if adjusted < cursor + blockHeight {
                let index = Int((adjusted - cursor) / pitch)
                guard hunk.indices.contains(index) else { return nil }
                return currentLineNumber(in: hunk[index], isLeftHalf: isLeftHalf)
            }
            cursor += blockHeight
        }
        return nil
    }

    /// Returns the first added or context line number that exists in `HEAD`, skipping removed-only hunks.
    static func firstCurrentLine(in diff: FileDiff) -> Int? {
        for place in diff.places {
            if let line = place.lines.first(where: { ($0.kind == .added || $0.kind == .context) && $0.number != nil }) {
                return line.number
            }
        }
        return nil
    }

    private static func currentLineNumber(in row: SplitRow, isLeftHalf: Bool) -> Int? {
        guard !row.isGap else { return nil }
        if isLeftHalf {
            guard let old = row.old, old.kind == .context else { return nil }
            return row.new?.number ?? old.number
        }
        guard let new = row.new, new.kind != .removed else { return nil }
        return new.number
    }
}

/// Forwards `Open message` jumps to the owning window, preserving `messageID` across standalone windows.
@MainActor
enum WhyLineNavigation {
    static func openMessage(
        from window: WindowModel,
        targetSessionID: String,
        messageID: String,
        existingWindow: (String) -> WindowModel?,
        showExisting: (String) -> Void,
        openMainWindow: () -> WindowModel
    ) {
        if window.isSingle && window.sessionID != targetSessionID {
            window.clearWhyLine()
            if let other = existingWindow(targetSessionID) {
                showExisting(targetSessionID)
                other.openMessage(sessionID: targetSessionID, messageID: messageID)
            } else {
                openMainWindow().openMessage(sessionID: targetSessionID, messageID: messageID)
            }
        } else {
            window.openMessage(sessionID: targetSessionID, messageID: messageID)
        }
    }
}

/// Display values for one `WhyLine` answer, enforcing held-back redaction and empty states.
struct WhyLineDisplay: Equatable, Sendable {
    let note: String
    let messageExcerpt: String?
    let shortCommit: String?
    let isLooking: Bool
    let canOpenMessage: Bool
    let sessionID: String?
    let messageID: String?

    init(_ why: WhyLine, now: Date = Date()) {
        isLooking = why.isLooking
        if !why.note.isEmpty {
            note = why.note
        } else if why.isLooking {
            note = Copy.WhyLine.checking
        } else if why.knownKind == .git {
            let formatted = why.date.map { TimestampFormatter.short($0, now: now) }
            note = Copy.WhyLine.outside(author: why.author, date: (formatted?.isEmpty == false) ? formatted : nil)
        } else if why.isEmpty {
            note = Copy.WhyLine.missing
        } else {
            note = why.displayNote
        }
        if why.isHeldBack {
            messageExcerpt = nil
            canOpenMessage = false
            sessionID = nil
            messageID = nil
        } else {
            let trimmed = why.message?.trimmingCharacters(in: .whitespacesAndNewlines)
            messageExcerpt = (trimmed?.isEmpty == false) ? trimmed : nil
            canOpenMessage = why.canOpenMessage
            sessionID = why.session
            messageID = why.messageID
        }
        shortCommit = why.shortCommit
    }
}

/// Async loader for one `WhyLineTarget` inside `WhyLinePopover`.
@MainActor
final class WhyLineModel: ObservableObject {
    enum Phase: Equatable {
        case idle
        case loading
        case loaded(WhyLine)
        case unsupported
        case failed(String)
    }

    @Published private(set) var phase: Phase = .idle

    private let client: any WhyLineHelper
    private var generation: UInt64 = 0
    private var task: Task<Void, Never>?

    init(client: any WhyLineHelper) {
        self.client = client
    }

    func load(_ target: WhyLineTarget) {
        cancel()
        generation &+= 1
        let started = generation
        phase = .loading
        task = Task { [weak self] in
            guard let self else { return }
            do {
                let result = try await self.client.fetchWhyLine(
                    path: target.path,
                    file: target.file,
                    line: target.line,
                    sessionID: target.sessionID
                )
                guard self.generation == started, !Task.isCancelled else { return }
                self.phase = .loaded(result)
            } catch {
                guard self.generation == started, !error.isCancellation, !Task.isCancelled else { return }
                if let apiError = error as? APIError, apiError.isMissingRoute || apiError.statusCode == 405 {
                    self.phase = .unsupported
                } else {
                    self.phase = .failed(error.localizedDescription)
                }
            }
        }
    }

    func cancel() {
        generation &+= 1
        task?.cancel()
        task = nil
        phase = .idle
    }
}

/// Mac popover answering "Why is this line here?" with link back to the original message.
struct WhyLinePopover: View {
    let target: WhyLineTarget
    let onOpenMessage: (String, String) -> Void
    let onUnsupported: () -> Void
    let onClose: () -> Void

    @StateObject private var model: WhyLineModel

    init(
        target: WhyLineTarget,
        client: any WhyLineHelper,
        onOpenMessage: @escaping (String, String) -> Void,
        onUnsupported: @escaping () -> Void,
        onClose: @escaping () -> Void
    ) {
        self.target = target
        self.onOpenMessage = onOpenMessage
        self.onUnsupported = onUnsupported
        self.onClose = onClose
        _model = StateObject(wrappedValue: WhyLineModel(client: client))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(Copy.WhyLine.heading)
                    .type(.macRowStrong)
                    .foregroundStyle(HG.ink)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 0)
                CloseButton(label: Copy.WhyLine.cancel) {
                    model.cancel()
                    onClose()
                }
            }
            Text(verbatim: target.displayLocation)
                .type(.macMonoSmall)
                .foregroundStyle(HG.muted)
                .lineLimit(1)
                .truncationMode(.head)
                .help(target.displayLocation)
            Rule()
            content
        }
        .padding(16)
        .frame(width: 320, alignment: .leading)
        .macLook()
        .onAppear { model.load(target) }
        .onChange(of: target) { _, next in model.load(next) }
        .onDisappear { model.cancel() }
        .onChange(of: model.phase) { _, phase in
            if case .unsupported = phase {
                onUnsupported()
                onClose()
            }
        }
    }

    @ViewBuilder
    private var content: some View {
        switch model.phase {
        case .idle, .loading:
            checkingRow
        case let .loaded(why):
            let display = WhyLineDisplay(why)
            if display.isLooking {
                checkingRow
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    MacRowText(title: display.note, note: display.messageExcerpt, noteLines: 3)
                    HStack(spacing: 12) {
                        if let shortCommit = display.shortCommit {
                            Text(verbatim: shortCommit)
                                .type(.macMonoSmall)
                                .foregroundStyle(HG.dim)
                        }
                        Spacer(minLength: 0)
                        if display.canOpenMessage,
                           let sessionID = display.sessionID,
                           let messageID = display.messageID {
                            Button(Copy.WhyLine.openMessage) {
                                onOpenMessage(sessionID, messageID)
                            }
                            .buttonStyle(.macQuiet(HG.accentText))
                        }
                    }
                }
            }
        case .unsupported:
            EmptyView()
        case let .failed(text):
            VStack(alignment: .leading, spacing: 8) {
                WorkProblem(text: text)
                Button(Copy.Changes.tryAgain) { model.load(target) }
                    .buttonStyle(.macQuiet(HG.accentText))
            }
        }
    }

    private var checkingRow: some View {
        HStack(spacing: 10) {
            TurningArc(size: 13, lineWidth: 1.4)
            Text(Copy.WhyLine.checking)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button(Copy.WhyLine.cancel) {
                model.cancel()
                onClose()
            }
            .buttonStyle(.macQuiet())
        }
    }
}
