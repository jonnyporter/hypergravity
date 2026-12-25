import SwiftUI

// MARK: - Words

/// What an approval is about, in plain words.
struct ApprovalText: Equatable {
    /// "Change SessionSocket.swift?"
    let title: String
    /// The same as a statement, for a card: words, a file or command, the rest.
    let wants: String
    let wantsCode: String?
    let wantsRest: String

    let path: String?
    let command: String?
    let diff: FileDiff?
    let isCommand: Bool

    init(_ approval: ApprovalRequest) {
        let data = approval.argumentsJSON.data(using: .utf8) ?? Data()
        let arguments = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        let isChange = approval.toolName == "edit_file" || approval.toolName == "write_file"
        let path = (arguments["path"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        self.path = path
        isCommand = approval.toolName == "run_command"
        command = isCommand ? (approval.command ?? arguments["command"] as? String) : nil
        // A preview without lines says nothing about the change.
        diff = approval.diffPreview.map(FileDiff.cached).flatMap { $0.isEmpty ? nil : $0 }

        let file = path.map(PathWords.name)
        let isNew = approval.toolName == "write_file" && diff?.isNewFile == true
        if isCommand {
            title = "Run this command?"
            wants = "Wants to run"
            wantsCode = command.map(Self.inOneLine)
            wantsRest = wantsCode?.hasSuffix("…") == true ? "" : "."
        } else if isChange, let file {
            title = isNew ? "Create \(file)?" : "Change \(file)?"
            wants = isNew ? "Wants to create" : "Wants to change"
            wantsCode = file
            wantsRest = diff.map { ", \(CountWords.changes(added: $0.added, removed: $0.removed))." } ?? "."
        } else if approval.toolName == "web_fetch", let url = arguments["url"] as? String {
            title = "Open this web page?"
            wants = "Wants to read"
            wantsCode = StepWords.webPlace(url)
            wantsRest = "."
        } else if approval.toolName == "web_search" {
            title = "Search the web?"
            wants = "Wants to search the web for"
            wantsCode = arguments["query"] as? String ?? "something"
            wantsRest = "."
        } else if let tool = arguments["tool"] as? String {
            title = "Use \(tool)?"
            wants = "Wants to use"
            wantsCode = tool
            wantsRest = "."
        } else {
            title = "Allow this step?"
            wants = "Wants to go on with a step that needs your approval."
            wantsCode = nil
            wantsRest = ""
        }
    }

    /// The command as it is, with nothing left out unless it ends in "…".
    private static func inOneLine(_ command: String) -> String {
        let trimmed = command.trimmingCharacters(in: .whitespacesAndNewlines)
        let line = trimmed.prefix { !$0.isNewline }
        let start = line.prefix(120)
        return start.count < trimmed.count ? start + " …" : String(start)
    }

    /// The whole of what would be approved fits in the card, so a button there is safe. A
    /// command that is long, or that may write outside the folder, has to be looked at first.
    func canApproveFromCard(_ approval: ApprovalRequest) -> Bool {
        guard isCommand else { return diff != nil && path != nil }
        guard let command, approval.sandboxed == true,
              !command.trimmingCharacters(in: .whitespaces).isEmpty else { return false }
        // Characters that do not show could make it look like another command.
        let isPlain = command.unicodeScalars.allSatisfy {
            $0.properties.generalCategory != .control && $0.properties.generalCategory != .format
        }
        return command.count <= 80 && isPlain && !command.contains(where: \.isNewline)
    }
}

// MARK: - The whole change

/// Everything about one approval except the buttons: the question, why, and what would happen
/// line by line. Nothing is cut.
struct ApprovalView: View {
    let approval: ApprovalRequest
    /// Why it wants this, in its own words.
    var reason: String?
    /// The folder the session works in.
    var folder: String?

    var body: some View {
        let text = ApprovalText(approval)
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 10) {
                Text(text.title)
                    .type(.headline)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                if let reason {
                    MessageReason(text: reason)
                }
            }
            .padding(.horizontal, Space.side)

            if let command = text.command {
                CommandBox(command: command)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 20)
                CommandReach(sandboxed: approval.sandboxed, folder: folder)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 14)
            } else if let diff = text.diff {
                DiffView(path: text.path ?? "Changes", diff: diff, limit: .max - 3, isBox: false)
                    .padding(.top, 20)
            } else {
                OutputBox(text: Self.readable(approval.argumentsJSON), limit: .max)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 20)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private static func readable(_ json: String) -> String {
        guard let data = json.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data),
              let pretty = try? JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]),
              let text = String(data: pretty, encoding: .utf8) else { return json }
        return text
    }
}

private struct MessageReason: View {
    let text: String

    var body: some View {
        Text((try? AttributedString(
            markdown: text,
            options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        )) ?? AttributedString(text))
            .type(.body)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
    }
}

/// Where a command may write. The warning stays even when everything else is quiet.
private struct CommandReach: View {
    let sandboxed: Bool?
    let folder: String?

    var body: some View {
        switch sandboxed {
        case true:
            Text("It can only write inside \(folder.map(PathWords.short) ?? "the folder") and the usual build caches.")
                .type(.small)
                .foregroundStyle(HG.muted)
        case false:
            Text("This command can write anywhere on your Mac.")
                .type(.small)
                .foregroundStyle(HG.bad)
        default:
            EmptyView()
        }
    }
}

// MARK: - The buttons

/// Reject and Approve. They answer for exactly the approval they were made with, and take no
/// tap in the first moment, so a tap meant for something else cannot approve.
struct ApprovalButtons: View {
    let approval: ApprovalRequest
    var isSending = false
    let onDecide: (ApprovalRequest, ApprovalDecision) -> Void

    @State private var armedID: String?

    private var isArmed: Bool { armedID == approval.id && !isSending }

    var body: some View {
        VStack(spacing: 6) {
            ButtonPair {
                Button("Reject") { onDecide(approval, .reject) }
                    .buttonStyle(.pill(.outlined))
                    .disabled(isSending)
                Button("Approve") {
                    guard isArmed else { return }
                    onDecide(approval, .approve)
                }
                .buttonStyle(.pill())
                .disabled(isSending)
            }
            // The Mac confirms shell commands one at a time outside Auto, so this is offered
            // only for files.
            if approval.isFileChange {
                Button("Approve all file edits in this session") {
                    guard isArmed else { return }
                    onDecide(approval, .approveSession)
                }
                .buttonStyle(.quiet())
                .disabled(isSending)
            }
        }
        .task(id: approval.id) {
            armedID = nil
            try? await Task.sleep(for: ApprovalGuard.delay)
            guard !Task.isCancelled else { return }
            armedID = approval.id
        }
    }
}

extension ApprovalRequest {
    var isFileChange: Bool { toolName == "edit_file" || toolName == "write_file" }
}

enum ApprovalGuard {
    /// Long enough to notice that something moved under the finger, too short to wait for.
    static let delay = Duration.milliseconds(600)
}

// MARK: - The card

/// A session that waits: what it wants in one sentence, and the way to it. The same card
/// stands on the home screen and under a conversation.
struct WaitingCard: View {
    enum Need {
        case approval(ApprovalRequest)
        case question(UserQuestion)
        /// It waits, but what for is not known here yet.
        case unknown
    }

    /// `nil` inside the conversation itself, where the title is already on screen.
    var title: String?
    let need: Need
    var isSending = false
    /// Changes when the card moves, so that a tap on its way is not taken.
    var place: Int = 0
    let onLook: () -> Void
    let onApprove: (ApprovalRequest) -> Void

    @State private var armedKey: String?

    private var key: String {
        switch need {
        case let .approval(approval): return "\(approval.id) \(place)"
        case let .question(question): return "\(question.id) \(place)"
        case .unknown: return "\(place)"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let title {
                HStack(spacing: 12) {
                    StatusMark(kind: .waiting, size: 18)
                    Text(title)
                        .type(.bar)
                        .foregroundStyle(HG.ink)
                }
                .accessibilityElement(children: .combine)
                sentence.padding(.top, 8)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    StatusMark(kind: .waiting, size: 14)
                        .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1 }
                    sentence
                }
            }
            buttons.padding(.top, 14)
        }
        .padding(Space.card)
        .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.raised) }
        .task(id: key) {
            armedKey = nil
            try? await Task.sleep(for: ApprovalGuard.delay)
            guard !Task.isCancelled else { return }
            armedKey = key
        }
    }

    private var sentence: some View {
        let words: Text
        switch need {
        case let .approval(approval):
            let text = ApprovalText(approval)
            if let code = text.wantsCode {
                words = Text(text.wants + " ") + Text.code(code) + Text(text.wantsRest)
            } else {
                words = Text(text.wants)
            }
        case let .question(question):
            words = Text(question.question)
        case .unknown:
            words = Text("Waits for you to look at something.")
        }
        return words
            .type(.small)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private var buttons: some View {
        switch need {
        case let .approval(approval) where ApprovalText(approval).canApproveFromCard(approval):
            ButtonPair {
                Button("Look at it", action: onLook)
                    .buttonStyle(.pill(.outlined, height: 44))
                Button("Approve") {
                    guard armedKey == key else { return }
                    onApprove(approval)
                }
                .buttonStyle(.pill(height: 44))
                .disabled(isSending)
            }
        case .approval, .unknown:
            Button("Look at it", action: onLook)
                .buttonStyle(.pill(.outlined, height: 44))
        case .question:
            Button("Answer", action: onLook)
                .buttonStyle(.pill(height: 44))
        }
    }
}
