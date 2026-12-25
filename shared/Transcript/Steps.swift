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

/// One line in the list of what it did: a tool, several looks in a row, or a thought.
struct TranscriptStep: Identifiable, Equatable, Sendable {
    let id: String
    var tools: [ToolCallItem] = []
    var thoughts: [Thought] = []
    /// Short remarks between two tools, kept with the step they led to.
    var remarks: [String] = []
    /// When the work under way began.
    var startedAt: Date?

    var isRunning: Bool {
        tools.contains { $0.status == .running }
            || (tools.isEmpty && thoughts.contains(where: \.isRunning))
    }

    var hasDetails: Bool {
        !remarks.isEmpty || !thoughts.isEmpty || tools.contains(where: StepWords.hasDetails)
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
        for line in text.split(whereSeparator: \.isNewline) {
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

    static func describe(_ tool: ToolCallItem) -> StepText {
        let arguments = tool.parsedArguments
        func value(_ key: String) -> String? {
            guard let text = arguments[key] as? String, !text.isEmpty else { return nil }
            return text
        }
        let file = value("path").map(PathWords.name)
        let isRunning = tool.status == .running
        let wasCut = wasCut(tool)

        var text: StepText
        switch tool.name {
        case "run_command":
            let command = value("command").map(shortCommand)
            switch tool.status {
            case .running: text = StepText(words: "Running", code: command)
            case .rejected where wasCut:
                let words = tool.output?.hasPrefix("Skipped") == true || tool.output?.hasPrefix("Blocked") == true ? "Didn’t run" : "Didn’t finish"
                return StepText(words: command == nil ? words + " a command" : words, code: command, rest: ending(tool))
            case .rejected: return StepText(words: command == nil ? "Denied a command" : "Denied", code: command)
            default: text = StepText(words: "Ran", code: command)
            }
            if command == nil { text.words += " a command" }
        case "edit_file", "write_file":
            let diff = tool.diffPreview.map(FileDiff.cached)
            let isNew = tool.name == "write_file" && (diff?.isNewFile ?? true)
            if wasCut {
                let words = isNew ? "Didn’t write" : "Didn’t change"
                return StepText(words: file == nil ? words + " a file" : words, code: file, rest: ending(tool))
            }
            if tool.status == .rejected {
                return StepText(words: file == nil ? "Denied change" : "Denied change to", code: file)
            }
            if tool.status == .error {
                let words = isNew ? "Couldn’t write" : "Couldn’t change"
                return StepText(words: file == nil ? words + " a file" : words, code: file, rest: ending(tool), isBad: true)
            }
            let verb = isNew ? (isRunning ? "Writing" : "Wrote") : (isRunning ? "Changing" : "Changed")
            text = StepText(words: verb, code: file)
            if file == nil { text.words += " a file" }
            if let diff, !diff.isEmpty {
                text.trailing = .counts(added: diff.added, removed: diff.removed)
            }
            return text
        case "read_file":
            text = StepText(words: isRunning ? "Reading" : "Read", code: file)
            if file == nil { text.words += " a file" }
        case "list_dir":
            let folder = value("path").flatMap { $0 == "." ? nil : PathWords.name($0) }
            text = StepText(words: isRunning ? "Looking in" : "Looked in", code: folder)
            if folder == nil { text.words += " the folder" }
        case "find_files":
            text = StepText(words: isRunning ? "Looking for" : "Looked for", code: value("pattern"))
            if text.code == nil { text.words += " files" }
        case "search_files":
            text = StepText(words: isRunning ? "Searching for" : "Searched for", code: value("query"))
            if text.code == nil { text.words = isRunning ? "Searching files" : "Searched files" }
        case "git_status":
            text = StepText(words: isRunning ? "Checking changes" : "Checked changes")
        case "git_diff":
            text = StepText(words: isRunning ? "Viewing changes" : "Viewed changes")
            if let file { text.words += " in"; text.code = file }
        case "update_plan":
            text = StepText(words: isRunning ? "Updating plan" : "Updated plan")
        case "update_focus":
            text = StepText(words: isRunning ? "Moving to next step" : "Moved to next step")
        case "ask_user":
            text = StepText(words: tool.status == .completed ? "Question answered" : "Asked a question")
            if tool.status == .rejected, !wasCut { return StepText(words: "Question unanswered") }
        case "web_search":
            text = StepText(words: isRunning ? "Searching the web for" : "Searched the web for", code: value("query"))
            if text.code == nil { text.words = isRunning ? "Searching the web" : "Searched the web" }
        case "web_fetch":
            text = StepText(words: isRunning ? "Reading" : "Read", code: value("url").map(webPlace))
            if text.code == nil { text.words += " a web page" }
        case "helper":
            text = StepText(words: isRunning ? "Using another agent for" : "Used another agent for", code: value("task").map(shortCommand))
            if text.code == nil { text.words = isRunning ? "Using another agent" : "Used another agent" }
        default:
            let name = value("tool") ?? tool.name.replacingOccurrences(of: "_", with: " ")
            text = StepText(words: isRunning ? "Using" : "Used", code: name)
        }
        if tool.status == .error {
            text.rest = ending(tool)
            text.isBad = true
        } else if tool.status == .rejected {
            text.rest = wasCut ? ending(tool) : ", denied"
        }
        return text
    }

    /// The helper writes a step that was cut off, skipped or not allowed as rejected, like one
    /// the user said no to. Only its output tells them apart.
    static func wasCut(_ tool: ToolCallItem) -> Bool {
        guard tool.status == .rejected, let output = tool.output else { return false }
        return ["Interrupted", "Cancelled", "Skipped", "Blocked"].contains { output.hasPrefix($0) }
    }

    /// How a step that did not work ended, as far as its output says.
    private static func ending(_ tool: ToolCallItem) -> String {
        let output = tool.output ?? ""
        if output.hasPrefix("Interrupted") || output.hasPrefix("Cancelled") { return ", stopped" }
        if output.hasPrefix("Skipped") { return ", skipped" }
        if output.hasPrefix("Blocked") { return ", not allowed" }
        if output.hasPrefix("Command timed out") { return ", timed out" }
        if tool.name == "run_command",
           let match = output.matches(of: #/\b(\d{1,6}) (failed|failures?|errors?)\b/#).first(where: { Int($0.1) != 0 }) {
            return ", \(match.1) failed"
        }
        return tool.name == "run_command" ? ", failed" : ", failed"
    }

    /// The server and the page, without what a program needs in between.
    static func webPlace(_ address: String) -> String {
        guard let url = URL(string: address), let host = url.host() else { return address }
        let path = url.path()
        return host + (path == "/" ? "" : path)
    }

    /// The first line, without the change of folder that models like to put in front.
    static func shortCommand(_ command: String) -> String {
        let lines = command.split(whereSeparator: \.isNewline).map(String.init)
        var line = (lines.first ?? command).trimmingCharacters(in: .whitespaces)
        // Only a plain change of folder goes. Anything else in front of the && stays in sight.
        if line.hasPrefix("cd "), let range = line.range(of: "&& "),
           !line[..<range.lowerBound].contains(where: { ";|&`$()<>".contains($0) }) {
            line = String(line[range.upperBound...])
        }
        return lines.count > 1 ? line + " …" : line
    }

    private static func thinking(_ thoughts: [Thought]) -> StepText {
        if thoughts.contains(where: \.isRunning) { return StepText(words: "Thinking") }
        var text = StepText(words: "Thought")
        let seconds = thoughts.compactMap(\.seconds).reduce(0, +)
        if seconds >= 1 { text.trailing = .duration(seconds) }
        return text
    }

    /// Several looks in a row on one line: "Read 6 files, searched 2 times".
    private static func looks(_ tools: [ToolCallItem]) -> StepText {
        var parts: [String] = []
        func count(_ name: String) -> Int { tools.filter { $0.name == name }.count }
        let read = Set(tools.filter { $0.name == "read_file" }.map { $0.parsedArguments["path"] as? String ?? $0.id }).count
        if read > 0 { parts.append("read \(CountWords.files(read))") }
        let folders = count("list_dir")
        if folders > 0 { parts.append(folders == 1 ? "looked in 1 folder" : "looked in \(folders) folders") }
        let searches = count("search_files") + count("find_files")
        let pages = count("web_search") + count("web_fetch")
        if pages > 0 { parts.append("checked the web") }
        if searches > 0 { parts.append(searches == 1 ? "searched once" : "searched \(searches) times") }
        if count("git_status") + count("git_diff") > 0 { parts.append("checked changes") }
        if count("update_plan") + count("update_focus") > 0 { parts.append("updated plan") }
        var words = parts.joined(separator: ", ")
        words = words.prefix(1).uppercased() + words.dropFirst()
        let failed = tools.filter { $0.status == .error }.count
        return StepText(words: words, rest: failed > 0 ? ", \(failed) failed" : "", isBad: false)
    }

    /// The file that a step is about, and the first line that it changed or read.
    static func spot(_ step: TranscriptStep) -> FileSpot? {
        guard step.tools.count == 1, let tool = step.tools.first, ["edit_file", "write_file", "read_file", "git_diff"].contains(tool.name),
              let path = tool.parsedArguments["path"] as? String, !path.isEmpty else { return nil }
        let line = tool.diffPreview.map(FileDiff.cached)?.firstLine ?? tool.parsedArguments["start_line"] as? Int
        return FileSpot(path: path, line: line)
    }

    /// Tools that only look. Several in a row share one line.
    static func isLook(_ name: String) -> Bool {
        ["read_file", "list_dir", "find_files", "search_files", "git_status", "git_diff", "update_plan", "update_focus", "web_search", "web_fetch"].contains(name)
    }

    static func hasDetails(_ tool: ToolCallItem) -> Bool {
        if tool.name == "run_command" { return true }
        return !(tool.diffPreview ?? "").isEmpty || !(tool.output ?? "").isEmpty
    }

    /// The output without the lines that only the model needs.
    static func readableOutput(_ tool: ToolCallItem) -> String? {
        guard var output = tool.output, !output.isEmpty else { return nil }
        guard tool.name == "run_command" else { return output }
        output = output.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
            .filter { $0 != "exit_code: 0" && $0 != "stdout:" && $0 != "stderr:" }
            .map { $0.hasPrefix("exit_code: ") ? "Exited with code \($0.dropFirst(11))" : String($0) }
            .joined(separator: "\n")
            .trimmingCharacters(in: .newlines)
        return output.isEmpty ? nil : output
    }
}

// MARK: - Views

/// What it did, one line per step, joined by a thin line. A tap on a line opens what is
/// behind it.
struct StepList: View {
    let steps: [TranscriptStep]
    /// How long finished steps took, by step, where it was seen.
    var seconds: [String: Double] = [:]
    /// Older steps of a long list stay behind one line until asked for.
    var visibleCount = 7

    @State private var openIDs: Set<String> = []
    @State private var showsAll = false
    @ScaledMetric(relativeTo: .subheadline) private var markWidth: CGFloat = 14
    @ScaledMetric(relativeTo: .subheadline) private var rowHeight: CGFloat = 34
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let hidden = showsAll || steps.count <= visibleCount + 1 ? 0 : steps.count - visibleCount
        VStack(alignment: .leading, spacing: 0) {
            if hidden > 0 {
                Button { showsAll = true } label: {
                    HStack(spacing: 12) {
                        StepDot(width: markWidth)
                        Text("\(hidden) earlier steps")
                    }
                }
                .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
            }
            ForEach(steps.dropFirst(hidden)) { step in
                StepRow(
                    step: step,
                    seconds: seconds[step.id],
                    isOpen: openIDs.contains(step.id),
                    markWidth: markWidth,
                    minHeight: rowHeight
                ) {
                    withAnimation(reduceMotion ? nil : .snappy(duration: 0.22)) {
                        if openIDs.remove(step.id) == nil { openIDs.insert(step.id) }
                    }
                }
            }
        }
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
    var markWidth: CGFloat = 14
    var minHeight: CGFloat = 34
    let onToggle: () -> Void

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

    var body: some View {
        let text = StepWords.describe(step, seconds: seconds)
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
                    Button(action: onToggle) { Color.clear }
                        .buttonStyle(.row)
                        .disabled(!step.hasDetails)
                        .accessibilityLabel(isOpen ? "Hide details" : "Show details")
                }
                .accessibilityElement(children: .contain)
            } else {
                Button(action: onToggle) {
                    HStack(spacing: 12) {
                        mark
                        StepSentence(text: text)
                        StepTrailing(trailing: text.trailing, startedAt: step.isRunning ? step.startedAt : nil)
                    }
                    .padding(.vertical, 4)
                    .frame(minHeight: minHeight)
                }
                .buttonStyle(.row)
                .disabled(!step.hasDetails)
                .accessibilityElement(children: .combine)
                .accessibilityHint(step.hasDetails ? (isOpen ? "Hides details" : "Shows details") : "")
            }

            if !isOpen, let thought = step.thoughts.last {
                Button(action: onToggle) {
                    ThoughtGlimpse(thought: thought).frame(maxWidth: .infinity, alignment: .leading)
                }
                .buttonStyle(.row)
                .padding(.leading, markWidth + 12)
                .padding(.bottom, 8)
                .accessibilityHint("Shows full thought")
            }

            if isOpen {
                StepDetails(step: step)
                    .padding(.leading, markWidth + 12)
                    .padding(.top, 4)
                    .padding(.bottom, 12)
                    .transition(.opacity)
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
            .lineLimit(2)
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
                    .accessibilityLabel("took \(DurationFormatter.spoken(seconds: seconds.rounded()))")
            case .none:
                EmptyView()
            }
        }
    }
}

extension EnvironmentValues {
    /// Off while the Mac does not answer, so that nothing old looks as if it were happening now.
    @Entry var isMacInReach = true
}

/// Counts up once a second.
///
/// It disappears while the Mac is out of reach: nobody knows then whether the work still runs.
struct RunningClock: View {
    let since: Date
    var color: Color = HG.dim

    @Environment(\.isMacInReach) private var isMacInReach

    var body: some View {
        if isMacInReach { clock }
    }

    private var clock: some View {
        TimelineView(.periodic(from: since, by: 1)) { context in
            let seconds = context.date.timeIntervalSince(since)
            Text(DurationFormatter.clock(seconds: seconds))
                .type(.monoSmall)
                .foregroundStyle(color)
                .fixedSize()
                .accessibilityLabel("for \(DurationFormatter.spoken(seconds: seconds))")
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
                        Text(thought.seconds.map { "Thought for \(DurationFormatter.short(seconds: $0))" } ?? "Thought")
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

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if showsTitle {
                StepSentence(text: StepWords.describe(tool))
            }
            if tool.name == "run_command", let command = tool.parsedArguments["command"] as? String {
                CommandBox(command: command)
            }
            if let raw = tool.diffPreview, !raw.isEmpty {
                DiffView(path: tool.parsedArguments["path"] as? String ?? "Changes", diff: .cached(raw))
            } else if let output = StepWords.readableOutput(tool) {
                OutputBox(text: output, isRunning: tool.status == .running, isBad: tool.status == .error && tool.name != "run_command")
            }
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
            .accessibilityLabel("Command: \(command)")
    }
}
