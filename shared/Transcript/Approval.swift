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
    /// A question about work in another app. Only its own card answers it.
    let isComputer: Bool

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
        if let question = ComputerQuestion(approval) {
            // The yes belongs to what the card shows, so a list only says what is asked.
            title = question.title
            wants = question.title
            wantsCode = nil
            wantsRest = ""
            isComputer = true
            return
        }
        isComputer = false
        if isCommand {
            title = Copy.Screen.labelRunThisCommand
            wantsCode = command.map(Self.inOneLine).flatMap { $0.isEmpty ? nil : $0 }
            wants = wantsCode == nil ? Copy.Transcript.labelWaitingToRunACommand : Copy.Transcript.labelWaitingToRun
            wantsRest = ""
        } else if isChange, let file {
            title = isNew ? Copy.Transcript.labelCreate("\(file)") : Copy.Transcript.labelChange("\(file)")
            wants = isNew ? Copy.Transcript.labelWaitingToCreate : Copy.Transcript.labelWaitingToChange
            wantsCode = file
            wantsRest = diff.map { ", \(CountWords.changes(added: $0.added, removed: $0.removed))" } ?? ""
        } else if approval.toolName == "web_fetch", let url = arguments["url"] as? String {
            title = Copy.Screen.labelReadThisWebPage
            wants = Copy.Transcript.labelWaitingToRead
            wantsCode = StepWords.webPlace(url)
            wantsRest = ""
        } else if approval.toolName == "web_search" {
            title = Copy.Screen.labelSearchTheWeb
            wantsCode = (arguments["query"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            wants = wantsCode == nil ? Copy.Transcript.labelWaitingToSearchTheWeb : Copy.Transcript.labelWaitingToSearchTheWebFor
            wantsRest = ""
        } else if let tool = arguments["tool"] as? String {
            title = Copy.Screen.labelUse("\(tool)")
            wants = Copy.Transcript.labelWaitingToUse
            wantsCode = tool
            wantsRest = ""
        } else {
            title = Copy.Screen.labelAllowThisStep
            wants = Copy.Transcript.labelWaitingForApprovalToContinue
            wantsCode = nil
            wantsRest = ""
        }
    }

    /// In one line, with the file or command between backticks.
    var line: String {
        guard let wantsCode else { return wants }
        return "\(wants) `\(wantsCode.replacingOccurrences(of: "`", with: "'"))`\(wantsRest)"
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
        if isComputer { return false }
        guard isCommand else { return diff != nil && path != nil }
        guard let command, approval.sandboxed == true, !isBlank, !hidesSomething else { return false }
        return command.count <= 80 && !command.contains { $0.isNewline || $0 == "\t" }
    }

    /// The same for the row above the message box, where the command itself stands in the
    /// conversation.
    ///
    /// - Parameter isInSight: whether all of it can be read there right now.
    func canAllow(_ approval: ApprovalRequest, isInSight: Bool) -> Bool {
        if isComputer { return false }
        return isCommand ? isInSight && !isBlank && !hidesSomething : isInSight || canApproveFromCard(approval)
    }

    /// The command, where a sentence about it does not hold all of it. Whoever allows it there has
    /// to have seen it.
    func command(besides sentence: String) -> String? {
        guard let command = command?.trimmingCharacters(in: .whitespacesAndNewlines), !command.isEmpty,
              !sentence.contains("`\(command)`") else { return nil }
        return command
    }

    private var isBlank: Bool { command?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true }

    /// Characters that do not show could make it look like another command.
    var hidesSomething: Bool {
        guard let command else { return false }
        return command.unicodeScalars.contains { character in
            switch character.properties.generalCategory {
            case .format: return true
            case .control: return character != "\n" && character != "\t"
            default: return false
            }
        }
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
                CommandReach(approval: approval, folder: folder)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 14)
            } else if let diff = text.diff {
                DiffView(path: text.path ?? "Changes", diff: diff, limit: .max - 3, isBox: false)
                    .padding(.top, 20)
            } else {
                OutputBox(text: approval.readableArguments, limit: .max)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 20)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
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

extension ApprovalRequest {
    var isFileChange: Bool { toolName == "edit_file" || toolName == "write_file" }

    /// What the tool was given, laid out for reading.
    var readableArguments: String {
        guard let data = argumentsJSON.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data),
              let pretty = try? JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]),
              let text = String(data: pretty, encoding: .utf8) else { return argumentsJSON }
        return text
    }
}

enum ApprovalGuard {
    /// Long enough to notice that something moved under the finger, too short to wait for.
    static let delay = Duration.milliseconds(600)
}
