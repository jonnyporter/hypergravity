import Foundation
import SwiftUI

// MARK: - Data

/// Something the model thought about before a step or an answer.
struct Thought: Identifiable, Equatable, Sendable {
    let id: String
    let text: String
    var isRunning = false
    var seconds: Double?
    var startedAt: Date?
}

/// One sub-agent spawned by a step, with the ordered tool calls it made.
struct TranscriptSubAgent: Identifiable, Equatable, Sendable {
    let id: String
    let title: String
    let helper: ToolCallItem
    var tools: [ToolCallItem] = []
    /// Nesting level inside the parent step's sub-agent block (0 at the first level under the row).
    var depth: Int = 0
    var stoppedWithParent: Bool = false
    /// False for the step's own root helper, whose details are rendered by StepDetails.
    var showsHelperDetails: Bool = false

    static func toolExpansionKey(agentID: String, toolID: String) -> String {
        "\(agentID)::\(toolID)"
    }

    var isRunning: Bool {
        helper.status == .running || tools.contains { $0.status == .running }
    }

    var statusKind: StatusMark.Kind {
        if isRunning { return .working }
        if helper.status == .pendingApproval || helper.status == .waitingAnswer
            || tools.contains(where: { $0.status == .pendingApproval || $0.status == .waitingAnswer }) {
            return .waiting
        }
        if helper.status == .error || tools.contains(where: { $0.status == .error }) {
            return .failed
        }
        if helper.status == .rejected || stoppedWithParent {
            return .unfinished
        }
        return .arrived
    }
}

/// One line in the list of what it did: a tool, several looks in a row, or a thought.
struct TranscriptStep: Identifiable, Equatable, Sendable {
    let id: String
    var tools: [ToolCallItem] = []
    var thoughts: [Thought] = []
    /// Short remarks between two tools, kept with the step they led to.
    var remarks: [String] = []
    /// Sub-agents and their ordered tool calls folded under this step.
    var subAgents: [TranscriptSubAgent] = []
    /// When the work under way began.
    var startedAt: Date?
    var sourceMessageIDs: Set<String> = []

    var isRunning: Bool {
        tools.contains { $0.status == .running }
            || subAgents.contains(where: \.isRunning)
            || (tools.isEmpty && thoughts.contains(where: \.isRunning))
    }

    var hasOwnDetails: Bool {
        !remarks.isEmpty || !thoughts.isEmpty || tools.contains(where: StepWords.hasDetails)
    }

    var hasDetails: Bool {
        hasOwnDetails || !subAgents.isEmpty
    }

    var isHelper: Bool {
        tools.contains { $0.name == "helper" } || !subAgents.isEmpty
    }

    var needsAttention: Bool {
        (tools + subAgents.flatMap(\.tools)).contains {
            [.error, .rejected, .pendingApproval, .waitingAnswer].contains($0.status)
        }
    }

    var subAgentCount: Int { subAgents.count }

    var subAgentStepCount: Int { subAgents.reduce(0) { $0 + $1.tools.count } }

    var subAgentsSummary: String? {
        guard !subAgents.isEmpty else { return nil }
        return Copy.Agents.subAgentsSummary(agents: subAgentCount, steps: subAgentStepCount)
    }
}

// MARK: - Words

/// A step in words, with the file or command as code, and something short at the right.
struct StepText: Equatable, Sendable {
    enum Trailing: Equatable, Sendable {
        case counts(added: Int, removed: Int)
        /// How long it took, in seconds.
        case duration(Double)
        case none
    }

    var words: String
    var code: String?
    var rest: String = ""
    var isBad = false
    var trailing: Trailing = .none

    var plain: String { words + (code.map { " " + $0 } ?? "") + rest }
}

/// A thought in few words: what is shown of it before anyone opens it.
enum ThoughtWords {
    /// Its first sentence, without marks for headings and the like.
    static func gist(_ text: String) -> String? {
        for line in text.split(whereSeparator: \.isNewline) where !isMarkup(line) {
            let plain = line
                .replacingOccurrences(of: "**", with: "")
                .replacingOccurrences(of: "`", with: "")
                .trimmingCharacters(in: CharacterSet(charactersIn: "#>*- ").union(.whitespaces))
            guard plain.contains(where: \.isLetter) else { continue }
            var end = plain.endIndex
            for mark in [". ", "? ", "! "] {
                if let found = plain.range(of: mark), found.lowerBound < end { end = found.lowerBound }
            }
            let sentence = String(plain[..<end])
            // "1. Look at the file" is cut after the number otherwise.
            return sentence.count < 12 ? plain : sentence
        }
        return nil
    }

    /// Models repeat the tags around what they were given ("<project_instructions"). Nobody else has to read them.
    private static func isMarkup(_ line: Substring) -> Bool {
        let line = line.trimmingCharacters(in: .whitespaces)
        guard line.hasPrefix("<"), let first = line.dropFirst().first, first == "/" || first.isLetter else { return false }
        return line.hasSuffix(">") || !line.contains(" ")
    }

    /// The last words of a thought under way. Laying out all of it with every new word would
    /// make a long one slow.
    static func tail(_ text: String, limit: Int = 700) -> String {
        guard text.count > limit else { return text }
        let cut = text.suffix(limit)
        let start = cut.firstIndex(where: \.isWhitespace).map(cut.index(after:)) ?? cut.startIndex
        return "… " + cut[start...]
    }
}

/// Turns the tools' own names into sentences. No tool name reaches the screen.
enum StepWords {
    static func describe(_ step: TranscriptStep, seconds: Double? = nil) -> StepText {
        var text: StepText
        if step.tools.isEmpty {
            text = thinking(step.thoughts)
        } else if step.tools.count == 1 {
            text = describe(step.tools[0])
        } else {
            text = looks(step.tools)
        }
        if text.trailing == .none, let seconds, seconds >= 1, !step.isRunning {
            text.trailing = .duration(seconds)
        }
        return text
    }

    /// What a tool does, in the forms that a line about it needs.
    private struct Doing {
        /// "Reading"
        let now: String
        /// "Read"
        let past: String
        /// "read", for what it did not do.
        let plain: String
        /// Between that and the name: "for" in "Searched for App".
        var link: String?
        /// The file, the command or the words it looks for.
        var name: String?
        /// Trailing context after `name`, such as " on Linear".
        var after: String?
        /// Where the name is not known: "a file".
        var any: String?

        func text(_ words: String, rest: String = "", isBad: Bool = false) -> StepText {
            let end = name == nil ? any : link
            return StepText(
                words: end.map { "\(words) \($0)" } ?? words,
                code: name,
                rest: (after ?? "") + rest,
                isBad: isBad
            )
        }
    }

    /// How a step ended that did not do what it was for.
    private enum Ending: String, CaseIterable {
        case denied, stopped, skipped
        case notAllowed = "not allowed"
        case timedOut = "timed out"
        case failed

        var title: String {
            switch self {
            case .denied: return Copy.Transcript.labelDenied
            case .stopped: return Copy.Transcript.labelStopped2
            case .skipped: return Copy.Transcript.labelSkipped
            case .notAllowed: return Copy.Transcript.labelNotAllowed
            case .timedOut: return Copy.Transcript.labelTimedOut
            case .failed: return Copy.Transcript.labelFailed
            }
        }

        /// It never got to it, or not to the end.
        var isNotDone: Bool { self != .timedOut && self != .failed }

        init?(_ tool: ToolCallItem) {
            guard tool.status == .rejected || tool.status == .error else { return nil }
            switch tool.stopReason {
            case "Interrupted", "Cancelled": self = .stopped
            case "Skipped": self = .skipped
            case "Blocked": self = .notAllowed
            default:
                if let timedOut = tool.timedOut {
                    self = tool.status == .rejected ? .denied : (timedOut ? .timedOut : .failed)
                } else {
                    self = Self.legacy(tool)
                }
            }
        }

        // Older helpers and saved transcripts only have output for some endings.
        private static func legacy(_ tool: ToolCallItem) -> Self {
            let output = tool.output ?? ""
            if output.hasPrefix("Interrupted") || output.hasPrefix("Cancelled") { return .stopped }
            if output.hasPrefix("Skipped") { return .skipped }
            if output.hasPrefix("Blocked") { return .notAllowed }
            if tool.status == .rejected { return .denied }
            return output.hasPrefix("Command timed out") ? .timedOut : .failed
        }
    }

    static func describe(_ tool: ToolCallItem) -> StepText {
        let ending = Ending(tool)
        if tool.name == "ask_user" { return question(tool, ending) }
        let doing = doing(tool)
        if let ending, askedSession(tool) != nil {
            // The other session started, even if its work ended early.
            return doing.text(doing.past, rest: ", " + ending.title, isBad: tool.status == .error)
        }
        if let ending, ending.isNotDone {
            // What was stopped had begun.
            let plain = tool.name == "run_command" && ending == .stopped ? Copy.Transcript.labelFinish : doing.plain
            return doing.text(Copy.Screen.labelDidnT("\(plain)"), rest: ", \(ending.title)", isBad: tool.status == .error)
        }
        if let ending {
            // A command that fails has run. Anything else did nothing.
            guard tool.name != "run_command" else {
                let reason = ending == .failed ? failures(tool) ?? ending.title : ending.title
                return doing.text(doing.past, rest: ", " + reason, isBad: true)
            }
            return doing.text(Copy.Screen.labelCouldnT("\(doing.plain)"), rest: ending == .failed ? "" : ", \(ending.title)", isBad: true)
        }
        // One that waits for a yes or an answer has not done it yet either.
        var text = doing.text(tool.status == .completed ? doing.past : doing.now)
        if ["edit_file", "write_file"].contains(tool.name), let diff = tool.diffPreview.map(FileDiff.cached), !diff.isEmpty {
            text.trailing = .counts(added: diff.added, removed: diff.removed)
        }
        return text
    }

    private static func question(_ tool: ToolCallItem, _ ending: Ending?) -> StepText {
        switch ending {
        case nil: return StepText(words: tool.status == .completed ? Copy.Transcript.labelQuestionAnswered : Copy.Transcript.labelWaitingForYourAnswer)
        case .denied?: return StepText(words: Copy.Transcript.labelQuestionUnanswered)
        case let ending? where ending.isNotDone:
            return StepText(words: Copy.Transcript.labelQuestionUnanswered, rest: ", \(ending.title)", isBad: tool.status == .error)
        default: return StepText(words: Copy.Transcript.labelCouldnTAskAQuestion, isBad: true)
        }
    }

    private static func trimmed(_ arguments: [String: Any], _ key: String) -> String? {
        guard let text = arguments[key] as? String else { return nil }
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return value.isEmpty ? nil : value
    }

    private static func skillFileName(_ arguments: [String: Any]) -> String? {
        guard let raw = trimmed(arguments, "path"), !raw.hasSuffix("/") else { return nil }
        let leaf = PathWords.name(raw)
        guard !leaf.isEmpty,
              leaf != ".",
              leaf != "..",
              leaf != "/",
              leaf.caseInsensitiveCompare("SKILL.md") != .orderedSame else {
            return nil
        }
        return leaf
    }

    private static func boolArg(_ arguments: [String: Any], _ key: String) -> Bool {
        guard let number = arguments[key] as? NSNumber else { return false }
        return CFGetTypeID(number) == CFBooleanGetTypeID() && number.boolValue
    }

    private static func intArg(_ arguments: [String: Any], _ key: String) -> Int? {
        guard let number = arguments[key] as? NSNumber,
              CFGetTypeID(number) != CFBooleanGetTypeID(),
              !CFNumberIsFloatType(number) else { return nil }
        return number.intValue
    }

    private static func doing(_ tool: ToolCallItem) -> Doing {
        let arguments = tool.parsedArguments
        func value(_ key: String) -> String? {
            guard let text = arguments[key] as? String, !text.isEmpty else { return nil }
            return text
        }
        let file = value("path").map(PathWords.name)

        switch tool.name {
        case "run_command":
            let summary = tool.status == .pendingApproval ? nil : trimmed(arguments, "summary")
            return Doing(
                now: Copy.Transcript.labelRunning,
                past: Copy.Transcript.labelRan,
                plain: Copy.Transcript.labelRun,
                name: summary ?? value("command").map { tool.status == .pendingApproval ? firstLine($0) : shortCommand($0) },
                any: Copy.Transcript.labelACommand
            )
        case "edit_file", "write_file":
            let isNew = tool.name == "write_file" && (tool.diffPreview.map(FileDiff.cached)?.isNewFile ?? true)
            return isNew ? Doing(now: Copy.Transcript.labelWriting, past: Copy.Transcript.labelWrote, plain: Copy.Transcript.labelWrite, name: file, any: Copy.Transcript.labelAFile)
                : Doing(now: Copy.Transcript.labelChanging, past: Copy.Transcript.labelChanged, plain: Copy.Transcript.labelChange2, name: file, any: Copy.Transcript.labelAFile)
        case "read_file":
            return Doing(now: Copy.Transcript.labelReading, past: Copy.Transcript.labelRead, plain: Copy.Transcript.labelRead2, name: file, any: Copy.Transcript.labelAFile)
        case "read_document":
            if boolArg(arguments, "ocr") {
                if let pageStart = intArg(arguments, "page_start"), pageStart > 0 {
                    let span: String
                    if let pageEnd = intArg(arguments, "page_end"), pageEnd > pageStart {
                        span = Copy.Transcript.labelPagesTo("\(CountWords.number(pageStart))", "\(CountWords.number(pageEnd))")
                    } else {
                        span = Copy.Transcript.labelPage("\(CountWords.number(pageStart))")
                    }
                    return Doing(
                        now: Copy.Transcript.labelRunningOcrOnOf("\(span)"),
                        past: Copy.Transcript.labelRanOcrOnOf("\(span)"),
                        plain: Copy.Transcript.labelRunOcrOnOf("\(span)"),
                        name: file,
                        any: Copy.Transcript.labelADocument
                    )
                }
                return Doing(now: Copy.Transcript.labelRunningOcrOn, past: Copy.Transcript.labelRanOcrOn, plain: Copy.Transcript.labelRunOcrOn, name: file, any: Copy.Transcript.labelADocument)
            }
            return Doing(now: Copy.Transcript.labelReading, past: Copy.Transcript.labelRead, plain: Copy.Transcript.labelRead2, name: file, any: Copy.Transcript.labelADocument)
        case "write_document":
            return Doing(now: Copy.Transcript.labelWriting, past: Copy.Transcript.labelWrote, plain: Copy.Transcript.labelWrite, name: file, any: Copy.Transcript.labelADocument)
        case "list_dir":
            let folder = value("path").flatMap { $0 == "." ? nil : PathWords.name($0) }
            return Doing(now: Copy.Transcript.labelLooking, past: Copy.Transcript.labelLooked, plain: Copy.Transcript.labelLook, link: Copy.Transcript.labelIn, name: folder, any: Copy.Transcript.labelInTheFolder)
        case "find_files":
            return Doing(now: Copy.Transcript.labelLooking, past: Copy.Transcript.labelLooked, plain: Copy.Transcript.labelLook, link: Copy.Transcript.labelFor, name: value("pattern"), any: Copy.Transcript.labelForFiles)
        case "search_files":
            return Doing(now: Copy.Transcript.labelSearching, past: Copy.Transcript.labelSearched, plain: Copy.Transcript.labelSearch, link: Copy.Transcript.labelFor, name: value("query"), any: Copy.Transcript.labelFiles)
        case "git_status":
            return Doing(now: Copy.Transcript.labelChecking, past: Copy.Transcript.labelChecked, plain: Copy.Transcript.labelCheck, any: Copy.Transcript.labelChanges)
        case "git_diff":
            return Doing(now: Copy.Transcript.labelViewing, past: Copy.Transcript.labelViewed, plain: Copy.Transcript.labelView, link: Copy.Transcript.labelChangesIn, name: file, any: Copy.Transcript.labelChanges)
        case "update_plan":
            return Doing(now: Copy.Transcript.labelUpdating, past: Copy.Transcript.labelUpdated, plain: Copy.Transcript.labelUpdate, any: Copy.Transcript.labelPlan)
        case "update_focus":
            return Doing(now: Copy.Transcript.labelMoving, past: Copy.Transcript.labelMoved, plain: Copy.Transcript.labelMove, any: Copy.Transcript.labelToNextStep)
        case "web_search":
            return Doing(now: Copy.Transcript.labelSearchingTheWeb, past: Copy.Transcript.labelSearchedTheWeb, plain: Copy.Transcript.labelSearchTheWeb, link: Copy.Transcript.labelFor, name: value("query"))
        case "web_fetch":
            return Doing(now: Copy.Transcript.labelReading, past: Copy.Transcript.labelRead, plain: Copy.Transcript.labelRead2, name: value("url").map(webPlace), any: Copy.Transcript.labelAWebPage)
        case "describe_tool":
            let server = trimmed(arguments, "server")
            let toolName = trimmed(arguments, "tool")
            let query = trimmed(arguments, "query")
            if let toolName {
                return Doing(
                    now: Copy.Transcript.labelChecking, past: Copy.Transcript.labelChecked, plain: Copy.Transcript.labelCheck,
                    link: Copy.Transcript.labelTool, name: toolName, after: server.map { Copy.Transcript.labelOn("\($0)") }
                )
            }
            if let query {
                return Doing(
                    now: Copy.Transcript.labelChecking, past: Copy.Transcript.labelChecked, plain: Copy.Transcript.labelCheck,
                    link: Copy.Transcript.labelToolsFor, name: query, after: server.map { Copy.Transcript.labelOn("\($0)") }
                )
            }
            if let server {
                return Doing(now: Copy.Transcript.labelChecking, past: Copy.Transcript.labelChecked, plain: Copy.Transcript.labelCheck, link: Copy.Transcript.labelToolsOn, name: server)
            }
            return Doing(now: Copy.Transcript.labelChecking, past: Copy.Transcript.labelChecked, plain: Copy.Transcript.labelCheck, any: Copy.Transcript.labelTools)
        case "call_tool":
            let server = trimmed(arguments, "server")
            let toolName = trimmed(arguments, "tool")
            if let toolName {
                return Doing(
                    now: Copy.Transcript.labelUsing, past: Copy.Transcript.labelUsed, plain: Copy.Transcript.labelUse,
                    name: toolName, after: server.map { Copy.Transcript.labelOn("\($0)") }
                )
            }
            if let server {
                return Doing(now: Copy.Transcript.labelUsing, past: Copy.Transcript.labelUsed, plain: Copy.Transcript.labelUse, link: Copy.Transcript.labelAToolOn, name: server)
            }
            return Doing(now: Copy.Transcript.labelUsing, past: Copy.Transcript.labelUsed, plain: Copy.Transcript.labelUse, any: Copy.Transcript.labelATool)
        case "use_skill":
            let skillName = trimmed(arguments, "name")
            if let skillFile = skillFileName(arguments) {
                return Doing(
                    now: Copy.Transcript.labelLoading, past: Copy.Transcript.labelLoaded, plain: Copy.Transcript.labelLoad,
                    name: skillFile, after: Copy.Transcript.labelFrom("\(skillName ?? "a skill")")
                )
            }
            if let skillName {
                return Doing(now: Copy.Transcript.labelLoading, past: Copy.Transcript.labelLoaded, plain: Copy.Transcript.labelLoad, link: Copy.Transcript.labelSkill, name: skillName)
            }
            if let query = trimmed(arguments, "query") {
                return Doing(now: Copy.Transcript.labelSearching, past: Copy.Transcript.labelSearched, plain: Copy.Transcript.labelSearch, link: Copy.Transcript.labelSkillsFor, name: query)
            }
            return Doing(now: Copy.Transcript.labelLoading, past: Copy.Transcript.labelLoaded, plain: Copy.Transcript.labelLoad, any: Copy.Transcript.labelASkill)
        case "helper":
            if (arguments["kind"] as? String) == "swarm" {
                let action = trimmed(arguments, "swarm_action") ?? "status"
                let agent = trimmed(arguments, "agent") ?? Copy.Helpers.swarm
                let count = intArg(arguments, "worker_count") ?? 1
                switch action {
                case "add":
                    let label = count > 1 ? Copy.Helpers.swarmWorkers(count, agent) : Copy.Helpers.swarmWorker(agent)
                    return Doing(now: Copy.Helpers.starting, past: Copy.Helpers.started, plain: Copy.Helpers.start, name: label)
                case "kill":
                    return Doing(now: Copy.Helpers.stopping, past: Copy.Helpers.stopped, plain: Copy.Helpers.stop, name: Copy.Helpers.swarmWorker(agent))
                case "model":
                    let model = trimmed(arguments, "model")
                    return Doing(now: Copy.Helpers.switching, past: Copy.Helpers.switched, plain: Copy.Helpers.switchTo, name: agent, after: model.map(Copy.Helpers.toModel))
                default:
                    return Doing(now: Copy.Helpers.checking, past: Copy.Helpers.checked, plain: Copy.Helpers.check, name: Copy.Helpers.swarmStatus)
                }
            }
            if let agent = helperLabel(tool) {
                if let phase = trimmed(arguments, "phase"), let owner = intArg(arguments, "owner"),
                   trimmed(arguments, "team_id") != nil {
                    let files = arguments["files"] as? [String] ?? []
                    let summary = (["\(owner) · " + phase] + files.prefix(2)).joined(separator: " · ")
                    return Doing(now: Copy.Helpers.agents, past: Copy.Helpers.agents, plain: Copy.Helpers.agents,
                                 link: agent, name: summary, any: agent)
                }
                let task = trimmed(arguments, "task").map { task in
                    let line = task.prefix { !$0.isNewline }
                    return String(line) + (line.endIndex == task.endIndex ? "" : " …")
                }
                return Doing(
                    now: Copy.Transcript.labelAsking, past: Copy.Transcript.labelAsked, plain: Copy.Transcript.labelAsk,
                    link: agent, name: task, any: agent
                )
            }
            return Doing(
                now: Copy.Transcript.labelUsingAnotherAgent, past: Copy.Transcript.labelUsedAnotherAgent, plain: Copy.Transcript.labelUseAnotherAgent,
                link: Copy.Transcript.labelFor, name: value("task").map(shortCommand)
            )
        default:
            // `mcp__server__tool`, as other agents name what a connected tool does.
            let parts = tool.name.components(separatedBy: "__")
            if parts.count > 2, parts[0] == "mcp" {
                return Doing(
                    now: "Using", past: "Used", plain: "use",
                    name: parts.dropFirst(2).joined(separator: " ").replacingOccurrences(of: "_", with: " "),
                    after: " on \(parts[1])"
                )
            }
            let name = value("tool") ?? tool.name.replacingOccurrences(of: "_", with: " ")
            return Doing(now: Copy.Transcript.labelUsing, past: Copy.Transcript.labelUsed, plain: Copy.Transcript.labelUse, name: name)
        }
    }

    /// "3 failed", where the output of a command says how many.
    private static func failures(_ tool: ToolCallItem) -> String? {
        (tool.output ?? "").matches(of: #/\b(\d{1,6}) (failed|failures?|errors?)\b/#).first { Int($0.1) != 0 }
            .map { Copy.Transcript.labelFailed2("\($0.1)") }
    }

    /// The server and the page, without what a program needs in between.
    static func webPlace(_ address: String) -> String {
        guard let url = URL(string: address), let host = url.host() else { return address }
        let path = url.path()
        return host + (path == "/" ? "" : path)
    }

    /// The first line, without the change of folder that models like to put in front.
    /// The first line as it stands, for a command that waits for a yes: nothing after an && may be missing there.
    private static func firstLine(_ command: String) -> String {
        let lines = command.split(whereSeparator: \.isNewline)
        guard let first = lines.first else { return command }
        return lines.count > 1 ? first + " …" : String(first)
    }

    static func shortCommand(_ command: String) -> String {
        let lines = command.split(whereSeparator: \.isNewline).map(String.init)
        var line = (lines.first ?? command).trimmingCharacters(in: .whitespaces)
        var trimmed = lines.count > 1
        // Only a plain change of folder goes. Anything else in front of the && stays in sight.
        if line.hasPrefix("cd "), let range = line.range(of: "&& "),
           !line[..<range.lowerBound].contains(where: { ";|&`$()<>".contains($0) }) {
            line = String(line[range.upperBound...])
        }
        if let chain = line.range(of: " && ") ?? line.range(of: " ; ") {
            let head = line[..<chain.lowerBound].trimmingCharacters(in: .whitespaces)
            if !head.isEmpty {
                line = head
                trimmed = true
            }
        }
        let maxChars = 72
        if line.count > maxChars {
            line = String(line.prefix(maxChars - 1)).trimmingCharacters(in: .whitespaces)
            trimmed = true
        }
        return trimmed ? line + " …" : line
    }

    private static func thinking(_ thoughts: [Thought]) -> StepText {
        if thoughts.contains(where: \.isRunning) { return StepText(words: Copy.Transcript.labelThinking) }
        var text = StepText(words: Copy.Transcript.labelThought)
        let seconds = thoughts.compactMap(\.seconds).reduce(0, +)
        if seconds >= 1 { text.trailing = .duration(seconds) }
        return text
    }

    /// Several looks in a row on one line: "Read 6 files, searched 2 times". What was denied, was
    /// cut off or did not work is not counted as done, it stands at the end.
    private static func looks(_ tools: [ToolCallItem]) -> StepText {
        let endings = tools.compactMap(Ending.init)
        var rest: String = Ending.allCases.compactMap { ending -> String? in
            let count = endings.filter { $0 == ending }.count
            return count > 0 ? ", \(count) \(ending.title)" : nil
        }.joined()
        guard endings.count < tools.count else {
            var text = describe(tools[0])
            let after = doing(tools[0]).after ?? ""
            // All for the same reason: the first says it for them.
            if endings.allSatisfy({ $0 == endings[0] }) {
                rest = text.rest.hasPrefix(after) ? String(text.rest.dropFirst(after.count)) : text.rest
            }
            text.rest = "\(after) and \(tools.count - 1) more" + rest
            return text
        }

        let done = tools.filter { Ending($0) == nil }
        var parts: [String] = []
        func count(_ names: String...) -> Int { done.filter { names.contains($0.name) }.count }
        let read = Set(done.filter { $0.name == "read_file" || $0.name == "read_document" }.map { $0.parsedArguments["path"] as? String ?? $0.id }).count
        if read > 0 { parts.append(Copy.Transcript.labelRead3("\(CountWords.files(read))")) }
        let folders = count("list_dir")
        if folders > 0 { parts.append(Copy.Transcript.labelLookedIn("\(trPlural("CountWords.folder", folders, "{1} folder", "{1} folders", CountWords.number(folders)))")) }
        if count("web_search", "web_fetch") > 0 { parts.append(Copy.Transcript.labelCheckedTheWeb) }
        let searches = count("search_files", "find_files")
        if searches > 0 { parts.append(searches == 1 ? Copy.Transcript.labelSearchedOnce : Copy.Transcript.labelSearchedTimes("\(CountWords.number(searches))")) }
        if count("git_status", "git_diff") > 0 { parts.append(Copy.Transcript.labelCheckedChanges) }
        if count("update_plan", "update_focus") > 0 { parts.append(Copy.Transcript.labelUpdatedPlan) }
        let described = count("describe_tool")
        if described > 0 { parts.append(Copy.Transcript.labelChecked2("\(trPlural("CountWords.tool", described, "{1} tool", "{1} tools", CountWords.number(described)))")) }
        var skillNames: Set<String> = []
        var unnamedSkillFiles = 0
        var skillSearches = 0
        var bareSkills = 0
        for call in done where call.name == "use_skill" {
            let args = call.parsedArguments
            if let name = trimmed(args, "name") {
                skillNames.insert(name)
            } else if skillFileName(args) != nil {
                unnamedSkillFiles += 1
            } else if trimmed(args, "query") != nil {
                skillSearches += 1
            } else {
                bareSkills += 1
            }
        }
        let loadedSkills = skillNames.count + bareSkills
        if loadedSkills > 0 { parts.append(Copy.Transcript.labelLoaded2("\(trPlural("CountWords.skill", loadedSkills, "{1} skill", "{1} skills", CountWords.number(loadedSkills)))")) }
        if unnamedSkillFiles > 0 { parts.append(Copy.Transcript.labelLoaded2("\(trPlural("CountWords.skill_file", unnamedSkillFiles, "{1} skill file", "{1} skill files", CountWords.number(unnamedSkillFiles)))")) }
        if skillSearches > 0 {
            parts.append(skillSearches == 1 ? Copy.Transcript.labelSearchedSkills : Copy.Transcript.labelSearchedSkillsTimes("\(CountWords.number(skillSearches))"))
        }
        let words = parts.joined(separator: ", ")
        return StepText(words: words.prefix(1).uppercased() + words.dropFirst(), rest: rest)
    }

    /// The file that a step is about, and the first line that it changed or read.
    static func spot(_ step: TranscriptStep) -> FileSpot? {
        guard step.tools.count == 1, let tool = step.tools.first,
              ["edit_file", "write_file", "read_file", "read_document", "write_document", "git_diff"].contains(tool.name),
              let path = tool.parsedArguments["path"] as? String, !path.isEmpty else { return nil }
        let line = tool.diffPreview.map(FileDiff.cached)?.firstLine ?? tool.parsedArguments["start_line"] as? Int
        return FileSpot(path: path, line: line)
    }

    /// Tools that only look. Several in a row share one line.
    static func isLook(_ name: String) -> Bool {
        [
            "read_file", "read_document", "list_dir", "find_files", "search_files", "git_status", "git_diff",
            "update_plan", "update_focus", "web_search", "web_fetch", "describe_tool", "use_skill",
        ].contains(name)
    }

    static func isStopped(_ tool: ToolCallItem) -> Bool {
        Ending(tool) == .stopped
    }

    static func statusKind(_ tool: ToolCallItem) -> StatusMark.Kind {
        switch tool.status {
        case .running: return .working
        case .pendingApproval, .waitingAnswer: return .waiting
        case .completed: return .arrived
        case .rejected: return .unfinished
        case .error: return .failed
        }
    }

    static func hasDetails(_ tool: ToolCallItem) -> Bool {
        if tool.name == "run_command" || tool.name == "helper" { return true }
        return !(tool.diffPreview ?? "").isEmpty || !(tool.output ?? "").isEmpty
    }

    /// The session in which another agent does what this step asks for.
    static func askedSession(_ tool: ToolCallItem) -> String? {
        tool.name == "helper" ? trimmed(tool.parsedArguments, "session") : nil
    }

    static func askedTask(_ tool: ToolCallItem) -> String? {
        guard tool.name == "helper" else { return nil }
        return trimmed(tool.parsedArguments, "task") ?? trimmed(tool.parsedArguments, "prompt")
    }

    /// Keep the exact model visible even when the Agents panel is closed.
    static func helperLabel(_ tool: ToolCallItem) -> String? {
        guard tool.name == "helper", !isSwarm(tool),
              let agent = trimmed(tool.parsedArguments, "agent") else { return nil }
        guard let model = trimmed(tool.parsedArguments, "model_name"),
              model != agent else { return agent }
        return "\(agent) · \(model)"
    }

    static func providerID(_ tool: ToolCallItem, fallback: String? = nil) -> String? {
        let args = tool.parsedArguments
        if let explicit = trimmed(args, "provider") { return explicit }
        if let agentID = trimmed(args, "agent_id") { return agentID }
        return fallback
    }

    static func isSwarm(_ tool: ToolCallItem) -> Bool {
        tool.name == "helper" && trimmed(tool.parsedArguments, "kind") == "swarm"
    }

    /// The output without the lines that only the model needs.
    static func readableOutput(_ tool: ToolCallItem) -> String? {
        guard var output = tool.output, !output.isEmpty else { return nil }
        guard tool.name == "run_command" else { return output }
        output = output.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
            .filter { $0 != "exit_code: 0" && $0 != "stdout:" && $0 != "stderr:" }
            .map { $0.hasPrefix("exit_code: ") ? Copy.GitResult.exitedWithCode("\($0.dropFirst(11))") : String($0) }
            .joined(separator: "\n")
            .trimmingCharacters(in: .newlines)
        return output.isEmpty ? nil : output
    }
}

// MARK: - Views

enum ConversationDisplay {
    static let quietKey = "conversation.quietSteps"
    static let questionFolder = "hypergravity://question"

    static func isQuestionFolder(_ path: String) -> Bool {
        if path == questionFolder { return true }
        let url = URL(fileURLWithPath: path)
        return url.deletingLastPathComponent().lastPathComponent == "Questions"
            && UUID(uuidString: url.lastPathComponent) != nil
    }

    static func folded(_ steps: [TranscriptStep], quiet: Bool, expanded: Bool, visible: Int) -> Int {
        if expanded { return 0 }
        if quiet {
            // Never fold a refusal, failure or outstanding decision into a quiet summary.
            return steps.prefix { step in
                (step.tools + step.subAgents.flatMap(\.tools)).allSatisfy {
                    $0.status == .completed || $0.status == .running
                }
            }.count
        }
        return steps.count <= visible + 1 ? 0 : steps.count - visible
    }

    /// Keeps collaborating-agent and attention-needing steps visible outside the collapsed count.
    static func partition(
        _ steps: [TranscriptStep],
        quiet: Bool,
        expanded: Bool,
        visible: Int
    ) -> (hiddenCount: Int, pinned: [TranscriptStep], shown: [TranscriptStep]) {
        let rawHidden = folded(steps, quiet: quiet, expanded: expanded, visible: visible)
        if quiet || expanded || rawHidden == 0 {
            return (rawHidden, [], Array(steps.dropFirst(rawHidden)))
        }
        let earlier = steps.prefix(rawHidden)
        let pinned = earlier.filter { $0.isHelper || $0.needsAttention }
        return (rawHidden - pinned.count, pinned, Array(steps.dropFirst(rawHidden)))
    }
}

/// What it did, one line per step. A tap opens the details.
struct StepList: View {
    @AppStorage(ConversationDisplay.quietKey) private var quiet = false
    let steps: [TranscriptStep]
    /// How long finished steps took, by step, where it was seen.
    var seconds: [String: Double] = [:]
    /// Older steps of a long list stay behind one line until asked for.
    var visibleCount = 3

    @State private var openIDs: Set<String> = []
    @State private var openSubAgentIDs: Set<String> = []
    @State private var showsAll = false
    @ScaledMetric(relativeTo: .subheadline) private var markWidth: CGFloat = 14
    @ScaledMetric(relativeTo: .subheadline) private var rowHeight: CGFloat = 34
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.openAgentsPanel) private var openAgentsPanel

    private var stepHeight: CGFloat {
        #if os(iOS)
        max(44, rowHeight)
        #else
        typeSize.isAccessibilitySize ? max(44, rowHeight) : rowHeight
        #endif
    }

    var body: some View {
        let view = ConversationDisplay.partition(steps, quiet: quiet, expanded: showsAll, visible: visibleCount)
        let agentSteps = steps.filter(\.isHelper)
        VStack(alignment: .leading, spacing: 0) {
            if view.hiddenCount > 0 || !agentSteps.isEmpty {
                HStack(spacing: 10) {
                    if view.hiddenCount > 0 {
                        Button { showsAll = true } label: {
                            HStack(spacing: 12) {
                                StepDot(width: markWidth)
                                Text(quiet ? Copy.Screen.showQuietSteps : Copy.Screen.labelEarlierSteps("\(view.hiddenCount)"))
                            }
                        }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    } else {
                        StepDot(width: markWidth)
                    }
                    if !agentSteps.isEmpty {
                        Button {
                            if let openAgentsPanel {
                                openAgentsPanel(agentSteps.first?.tools.first(where: { $0.name == "helper" })?.id)
                            } else {
                                showsAll = true
                            }
                        } label: {
                            Text(Copy.Helpers.count(agentSteps.count))
                                .type(.label)
                                .foregroundStyle(agentSteps.contains(where: \.needsAttention) ? HG.bad : HG.accentText)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2)
                                .background(HG.raised, in: Capsule())
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            ForEach(view.pinned + view.shown) { step in
                StepRow(
                    step: step,
                    seconds: seconds[step.id],
                    isOpen: openIDs.contains(step.id),
                    isSubAgentsOpen: openSubAgentIDs.contains(step.id),
                    markWidth: markWidth,
                    minHeight: stepHeight,
                    onToggle: {
                        withAnimation(reduceMotion ? nil : .snappy(duration: 0.22)) {
                            if openIDs.remove(step.id) == nil { openIDs.insert(step.id) }
                        }
                    },
                    onToggleSubAgents: {
                        withAnimation(reduceMotion ? nil : .snappy(duration: 0.22)) {
                            if openSubAgentIDs.remove(step.id) == nil { openSubAgentIDs.insert(step.id) }
                        }
                    }
                )
                .id(step.id)
            }
        }
        .onChange(of: quiet) { _, _ in showsAll = false }
        .background(alignment: .topLeading) {
            // Runs from the first dot to the last, behind them.
            HG.rule
                .frame(width: 1)
                .padding(.vertical, rowHeight / 2)
                .padding(.leading, markWidth / 2 - 0.5)
                .accessibilityHidden(true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct StepDot: View {
    let width: CGFloat

    var body: some View {
        Circle()
            .fill(HG.dim)
            .frame(width: width / 2, height: width / 2)
            .frame(width: width)
            .accessibilityHidden(true)
    }
}

/// One line of the list: a mark, a sentence, and how much or how long at the right.
struct StepRow: View {
    let step: TranscriptStep
    var seconds: Double?
    let isOpen: Bool
    var isSubAgentsOpen = false
    var markWidth: CGFloat = 14
    var minHeight: CGFloat = 34
    let onToggle: () -> Void
    var onToggleSubAgents: (() -> Void)? = nil

    @Environment(\.isMacInReach) private var isMacInReach

    /// With a pointer one can see and hit the name of the file apart from its row. A finger finds
    /// it above the changed lines.
    private var spot: FileSpot? {
        #if os(macOS)
        StepWords.spot(step)
        #else
        nil
        #endif
    }

    private var toggleSubAgents: () -> Void {
        onToggleSubAgents ?? onToggle
    }

    private var opensSubAgentsFromRow: Bool {
        !step.hasOwnDetails && !step.subAgents.isEmpty
    }

    private var rowToggle: () -> Void {
        opensSubAgentsFromRow ? toggleSubAgents : onToggle
    }

    private var foldState: String {
        guard step.hasDetails else { return "" }
        return (opensSubAgentsFromRow ? isSubAgentsOpen : isOpen) ? Copy.Files.isOpen : Copy.Files.isClosed
    }

    private var rowHint: String {
        guard step.hasDetails else { return "" }
        if opensSubAgentsFromRow {
            return isSubAgentsOpen ? Copy.Screen.labelHidesOtherAgentSteps : Copy.Screen.labelShowsOtherAgentSteps // words: draft
        }
        return isOpen ? Copy.Transcript.labelHidesDetails : Copy.Transcript.labelShowsDetails
    }

    var body: some View {
        let text = StepWords.describe(step, seconds: seconds)
        let asks = step.tools.count == 1 && step.tools[0].name == "helper"
        VStack(alignment: .leading, spacing: 0) {
            if let spot, text.code != nil {
                HStack(spacing: 12) {
                    mark.allowsHitTesting(false)
                    StepWithFile(text: text, spot: spot)
                    StepTrailing(trailing: text.trailing, startedAt: step.isRunning ? step.startedAt : nil).allowsHitTesting(false)
                }
                .padding(.vertical, 4)
                .frame(minHeight: minHeight)
                .background {
                    Button(action: rowToggle) { Color.clear }
                        .buttonStyle(.row)
                        .disabled(!step.hasDetails)
                        .accessibilityValue(foldState)
                        .accessibilityLabel(opensSubAgentsFromRow
                            ? (isSubAgentsOpen ? Copy.Screen.labelHideOtherAgentSteps : Copy.Screen.labelShowOtherAgentSteps) // words: draft
                            : (isOpen ? Copy.Transcript.labelHideDetails : Copy.Transcript.labelShowDetails))
                }
                .accessibilityElement(children: .contain)
            } else {
                Button(action: rowToggle) {
                    HStack(spacing: 12) {
                        mark
                        if asks, let provider = StepWords.providerID(step.tools[0]) {
                            ProviderMark(providerID: provider, size: 14)
                        }
                        if asks {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(verbatim: text.words + text.rest).foregroundStyle(HG.ink)
                                if !isOpen, let task = text.code {
                                    Text(verbatim: task).foregroundStyle(HG.muted).lineLimit(2)
                                }
                            }
                            .type(.small)
                            .multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        } else {
                            StepSentence(text: text)
                        }
                        StepTrailing(trailing: text.trailing, startedAt: step.isRunning ? step.startedAt : nil)
                        if asks { IconView(isOpen ? .up : .down, size: 16).accessibilityHidden(true) }
                    }
                    .padding(.vertical, 4)
                    .frame(minHeight: minHeight)
                }
                .buttonStyle(.row)
                .disabled(!step.hasDetails)
                .accessibilityElement(children: .combine)
                .accessibilityValue(foldState)
                .accessibilityHint(rowHint)
            }

            if !isOpen, let thought = step.thoughts.last {
                Button(action: onToggle) {
                    ThoughtGlimpse(thought: thought).frame(maxWidth: .infinity, alignment: .leading)
                }
                .buttonStyle(.row)
                .padding(.leading, markWidth + 12)
                #if os(iOS)
                // It belongs to the line above it. Both open the same, so they may share the room for a finger.
                .padding(.top, -14)
                #else
                .padding(.bottom, 8)
                #endif
                .accessibilityHint(Copy.Screen.labelShowsFullThought)
            }

            if isOpen, step.hasOwnDetails {
                StepDetails(step: step)
                    .padding(.leading, markWidth + 12)
                    .padding(.top, 4)
                    .padding(.bottom, 12)
                    .transition(.opacity)
            }

            if let summary = step.subAgentsSummary {
                SubAgentsBlock(
                    subAgents: step.subAgents,
                    summary: summary,
                    isOpen: isSubAgentsOpen,
                    minHeight: minHeight,
                    onToggle: toggleSubAgents
                )
                .padding(.leading, markWidth + 12)
                .padding(.bottom, 4)
            }
        }
    }

    @ViewBuilder
    private var mark: some View {
        if step.isRunning, isMacInReach {
            TurningArc(size: markWidth, lineWidth: markWidth / 7.8)
                .background { Circle().fill(HG.background) }
                .accessibilityHidden(true)
        } else {
            StepDot(width: markWidth)
        }
    }
}

/// A sentence in which the name of the file is a way to that file.
private struct StepWithFile: View {
    let text: StepText
    let spot: FileSpot

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 0) {
            Text(verbatim: text.words + " ").allowsHitTesting(false).fixedSize()
            FileLink(spot: spot) { Text.code(text.code ?? "").truncationMode(.middle) }
            if !text.rest.isEmpty { Text(text.rest).allowsHitTesting(false).fixedSize() }
            Spacer(minLength: 0)
        }
        .type(.small)
        .foregroundStyle(HG.ink)
        .lineLimit(1)
    }
}

/// What it thinks, readable while it thinks it. Afterwards one line of it stays.
private struct ThoughtGlimpse: View {
    let thought: Thought

    @ScaledMetric(relativeTo: .subheadline) private var mostHeight: CGFloat = 128

    var body: some View {
        if thought.isRunning {
            Text(ThoughtWords.tail(thought.text))
                .type(.small)
                .foregroundStyle(HG.muted)
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
                // The newest words stay in sight, older ones leave at the top.
                .frame(maxHeight: mostHeight, alignment: .bottom)
                .clipped()
                .fixedSize(horizontal: false, vertical: true)
        } else if let gist = ThoughtWords.gist(thought.text) {
            Text(gist)
                .type(.small)
                .foregroundStyle(HG.dim)
                .lineLimit(1)
        }
    }
}

private struct StepSentence: View {
    let text: StepText

    var body: some View {
        var sentence = Text(text.words)
        if let code = text.code {
            sentence = sentence + Text(verbatim: " ") + Text.code(code)
        }
        if !text.rest.isEmpty {
            sentence = sentence + Text(text.rest)
        }
        return sentence
            .type(.small)
            .foregroundStyle(HG.ink)
            .lineLimit(1)
            .truncationMode(.tail)
            .multilineTextAlignment(.leading)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct StepTrailing: View {
    let trailing: StepText.Trailing
    let startedAt: Date?

    var body: some View {
        if let startedAt {
            RunningClock(since: startedAt)
        } else {
            switch trailing {
            case let .counts(added, removed):
                ChangeCounts(added: added, removed: removed)
            case let .duration(seconds):
                // Written like the clock that counted it.
                Text(DurationFormatter.clock(seconds: seconds.rounded()))
                    .type(.monoSmall)
                    .foregroundStyle(HG.dim)
                    .fixedSize()
                    .accessibilityLabel(Copy.Screen.labelTook("\(DurationFormatter.spoken(seconds: seconds.rounded()))"))
            case .none:
                EmptyView()
            }
        }
    }
}

extension EnvironmentValues {
    /// Off while the Mac does not answer, so that nothing old looks as if it were happening now.
    @Entry var isMacInReach = true
    /// Undo for a step that emptied a file. `nil` where nothing can be done about it.
    @Entry var putBackStep: (@MainActor @Sendable (String) -> Void)? = nil
    /// Opens the session of an agent that this one has asked. `nil` where there is no way to it.
    @Entry var openAskedSession: (@MainActor @Sendable (String) -> Void)? = nil
    /// Opens the collaborating agents panel, optionally focused on one helper call or session ID.
    @Entry var openAgentsPanel: (@MainActor @Sendable (String?) -> Void)? = nil
}

/// Once a second from the start on, or only once while nobody can see it.
struct TickingSchedule: TimelineSchedule {
    let start: Date
    let isPaused: Bool

    func entries(from now: Date, mode: Mode) -> AnyIterator<Date> {
        // The last full second, so that the first entry is not in the future.
        let first = start.addingTimeInterval(max(0, now.timeIntervalSince(start).rounded(.down)))
        var count = 0
        return AnyIterator {
            guard count == 0 || !isPaused else { return nil }
            defer { count += 1 }
            return first.addingTimeInterval(Double(count))
        }
    }
}

/// Counts up once a second.
///
/// It disappears while the Mac is out of reach: nobody knows then whether the work still runs.
struct RunningClock: View {
    let since: Date
    var color: Color = HG.dim

    @Environment(\.isMacInReach) private var isMacInReach
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        if isMacInReach {
            // In a window that is covered it does not tick.
            TimelineView(TickingSchedule(start: since, isPaused: scenePhase == .background)) { context in
                let seconds = context.date.timeIntervalSince(since)
                Text(DurationFormatter.clock(seconds: seconds))
                    .type(.monoSmall)
                    .foregroundStyle(color)
                    .fixedSize()
                    .accessibilityLabel(Copy.Screen.labelFor("\(DurationFormatter.spoken(seconds: seconds))"))
            }
        }
    }
}

/// What is behind a step: what it thought, the command, the output, the changed lines.
struct StepDetails: View {
    let step: TranscriptStep

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            ForEach(step.thoughts) { thought in
                VStack(alignment: .leading, spacing: 4) {
                    if !step.tools.isEmpty {
                        Text(thought.seconds.map { Copy.Screen.labelThoughtFor("\(DurationFormatter.short(seconds: $0))") } ?? Copy.Screen.labelThought)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                    }
                    Text(thought.text)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .textSelection(.enabled)
                }
            }
            ForEach(Array(step.remarks.enumerated()), id: \.offset) { _, remark in
                Text(remark).type(.small).foregroundStyle(HG.ink).textSelection(.enabled)
            }
            ForEach(step.tools) { tool in
                ToolDetails(tool: tool, showsTitle: step.tools.count > 1)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct ToolDetails: View {
    let tool: ToolCallItem
    let showsTitle: Bool

    @Environment(\.putBackStep) private var putBack
    @Environment(\.openAskedSession) private var openAsked
    @Environment(\.openAgentsPanel) private var openAgentsPanel
    @Environment(\.isMacInReach) private var isMacInReach

    var body: some View {
        let asked = StepWords.askedSession(tool)
        VStack(alignment: .leading, spacing: 6) {
            if showsTitle {
                StepSentence(text: StepWords.describe(tool))
            }
            if let asked, let openAsked {
                Button(Copy.Screen.labelOpenSession) { openAsked(asked) }
                    .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                    .disabled(!isMacInReach)
                if !isMacInReach { Text(Copy.Screen.labelNotConnected).type(.label).foregroundStyle(HG.muted) }
            } else if tool.name == "helper", let openAgentsPanel {
                Button(Copy.Helpers.openInPanel) { openAgentsPanel(tool.id) }
                    .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
            }
            if let task = StepWords.askedTask(tool) {
                Text(verbatim: task).type(.small).foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
            if tool.name == "run_command", let command = tool.parsedArguments["command"] as? String {
                CommandBox(command: command)
            }
            if let raw = tool.diffPreview, !raw.isEmpty {
                DiffView(path: tool.parsedArguments["path"] as? String ?? "Changes", diff: .cached(raw))
                if tool.kept != nil, let output = StepWords.readableOutput(tool) {
                    OutputBox(text: output, isRunning: false, isBad: false)
                }
            } else if let output = StepWords.readableOutput(tool) {
                OutputBox(text: output, isRunning: tool.status == .running,
                          isBad: tool.status == .error && tool.name != "run_command", wraps: tool.name == "helper" || asked != nil)
            }
            if tool.kept != nil, let putBack {
                Button(Copy.Screen.labelUndo) { putBack(tool.id) }
                    .buttonStyle(.quiet(HG.ink, .small, alignment: .leading))
                    .disabled(!isMacInReach)
            }
        }
    }
}

private struct SubAgentsBlock: View {
    let subAgents: [TranscriptSubAgent]
    let summary: String
    let isOpen: Bool
    let minHeight: CGFloat
    let onToggle: () -> Void

    @State private var closedAgentIDs: Set<String> = []
    @State private var openToolIDs: Set<String> = []
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button(action: onToggle) {
                Text(summary)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .multilineTextAlignment(.leading)
                    .padding(.vertical, 4)
                    .frame(maxWidth: .infinity, minHeight: minHeight, alignment: .leading)
            }
            .buttonStyle(.row)
            .accessibilityValue(isOpen ? Copy.Files.isOpen : Copy.Files.isClosed)
            .accessibilityHint(isOpen ? Copy.Screen.labelHidesOtherAgentSteps : Copy.Screen.labelShowsOtherAgentSteps) // words: draft

            if isOpen {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(subAgents.enumerated()), id: \.element.id) { index, agent in
                        if index > 0 {
                            Rule()
                        }
                        SubAgentSection(
                            agent: agent,
                            isOpen: !closedAgentIDs.contains(agent.id),
                            minHeight: minHeight,
                            openToolIDs: $openToolIDs
                        ) {
                            withAnimation(reduceMotion ? nil : .snappy(duration: 0.22)) {
                                if closedAgentIDs.remove(agent.id) == nil { closedAgentIDs.insert(agent.id) }
                            }
                        }
                    }
                }
                .transition(.opacity)
            }
        }
        .padding(.leading, 12)
        .background(alignment: .leading) {
            HG.rule
                .frame(width: 1)
                .padding(.vertical, 6)
                .accessibilityHidden(true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct SubAgentSection: View {
    let agent: TranscriptSubAgent
    let isOpen: Bool
    let minHeight: CGFloat
    @Binding var openToolIDs: Set<String>
    let onToggle: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var indent: CGFloat {
        // Cap visual nesting so narrow screens keep room for tool text.
        CGFloat(min(agent.depth, 4)) * 16
    }

    var body: some View {
        let hasHelperDetails = agent.showsHelperDetails && StepWords.hasDetails(agent.helper)
        let canExpand = !agent.tools.isEmpty || hasHelperDetails
        let hint: String = {
            guard canExpand else { return "" }
            if agent.tools.isEmpty {
                return isOpen ? Copy.Transcript.labelHidesDetails : Copy.Transcript.labelShowsDetails
            }
            return isOpen ? Copy.Screen.labelHidesSteps : Copy.Screen.labelShowsSteps // words: draft
        }()
        // StatusMark hides .arrived and .unfinished from VoiceOver, so announce them here only.
        let statusValue = agent.statusKind == .arrived || agent.statusKind == .unfinished
            ? agent.statusKind.spoken
            : ""
        VStack(alignment: .leading, spacing: 0) {
            Button(action: onToggle) {
                HStack(spacing: 10) {
                    SubAgentMark(kind: agent.statusKind)
                    Text(agent.title)
                        .type(.smallStrong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(.vertical, 4)
                .frame(minHeight: minHeight)
            }
            .buttonStyle(.row)
            .disabled(!canExpand)
            .accessibilityElement(children: .combine)
            .accessibilityValue(statusValue)
            .accessibilityHint(hint)

            if agent.stoppedWithParent {
                Text(Copy.Agents.subAgentStopped)
                    .type(.label)
                    .foregroundStyle(HG.muted)
                    .padding(.leading, 22)
                    .padding(.bottom, 4)
            }

            if isOpen, canExpand {
                VStack(alignment: .leading, spacing: 0) {
                    if hasHelperDetails {
                        ToolDetails(tool: agent.helper, showsTitle: false)
                            .padding(.top, 2)
                            .padding(.bottom, agent.tools.isEmpty ? 6 : 8)
                    }
                    ForEach(agent.tools) { tool in
                        let toolKey = TranscriptSubAgent.toolExpansionKey(agentID: agent.id, toolID: tool.id)
                        SubAgentToolRow(
                            tool: tool,
                            isOpen: openToolIDs.contains(toolKey),
                            minHeight: minHeight
                        ) {
                            withAnimation(reduceMotion ? nil : .snappy(duration: 0.22)) {
                                if openToolIDs.remove(toolKey) == nil { openToolIDs.insert(toolKey) }
                            }
                        }
                    }
                }
                .padding(.leading, 12)
                .background(alignment: .leading) {
                    HG.rule
                        .frame(width: 1)
                        .padding(.vertical, 6)
                        .accessibilityHidden(true)
                }
                .padding(.leading, 5)
                .padding(.bottom, 4)
                .transition(.opacity)
            }
        }
        .padding(.leading, indent)
    }
}

private struct SubAgentToolRow: View {
    let tool: ToolCallItem
    let isOpen: Bool
    let minHeight: CGFloat
    let onToggle: () -> Void

    var body: some View {
        let hasDetails = StepWords.hasDetails(tool)
        VStack(alignment: .leading, spacing: 0) {
            Button(action: onToggle) {
                HStack(spacing: 10) {
                    SubAgentMark(kind: StepWords.statusKind(tool))
                    StepSentence(text: StepWords.describe(tool))
                }
                .padding(.vertical, 4)
                .frame(minHeight: minHeight)
            }
            .buttonStyle(.row)
            .disabled(!hasDetails)
            .accessibilityElement(children: .combine)
            .accessibilityHint(hasDetails ? (isOpen ? Copy.Screen.labelHidesDetails : Copy.Screen.labelShowsDetails) : "")

            if isOpen, hasDetails {
                ToolDetails(tool: tool, showsTitle: false)
                    .padding(.leading, 22)
                    .padding(.top, 2)
                    .padding(.bottom, 10)
                    .transition(.opacity)
            }
        }
    }
}

private struct SubAgentMark: View {
    let kind: StatusMark.Kind

    @Environment(\.isMacInReach) private var isMacInReach

    var body: some View {
        if kind == .working, !isMacInReach {
            StepDot(width: 12)
        } else {
            StatusMark(kind: kind, size: 12)
        }
    }
}

/// A command in full, wrapped, so nothing of it can hide past the edge.
struct CommandBox: View {
    let command: String

    var body: some View {
        Text(command)
            .type(.monoSmall)
            .foregroundStyle(HG.ink)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .codeSurface()
            .accessibilityLabel(Copy.Screen.labelCommand("\(command)"))
    }
}
