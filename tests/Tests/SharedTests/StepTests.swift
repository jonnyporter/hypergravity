import Foundation
import Testing
@testable import Shared

private func makeTool(
    id: String = "t1",
    name: String,
    argumentsJSON: String = "{}",
    status: ToolCallStatus = .completed,
    diffPreview: String? = nil,
    output: String? = nil
) -> ToolCallItem {
    ToolCallItem(
        id: id,
        name: name,
        argumentsJSON: argumentsJSON,
        status: status,
        diffPreview: diffPreview,
        output: output
    )
}

private let allStatuses: [ToolCallStatus] = [
    .pendingApproval,
    .waitingAnswer,
    .running,
    .completed,
    .rejected,
    .error,
]

private let knownToolsWithArguments: [(name: String, arguments: String)] = [
    ("run_command", #"{"command":"swift test"}"#),
    ("edit_file", #"{"path":"src/App.swift"}"#),
    ("write_file", #"{"path":"src/New.swift"}"#),
    ("read_file", #"{"path":"src/App.swift"}"#),
    ("list_dir", #"{"path":"src"}"#),
    ("find_files", #"{"pattern":"*.swift"}"#),
    ("search_files", #"{"query":"FileDiff"}"#),
    ("git_status", "{}"),
    ("git_diff", #"{"path":"src/App.swift"}"#),
    ("update_plan", "{}"),
    ("update_focus", #"{"focus":"Check tests"}"#),
    ("ask_user", #"{"question":"Keep the old format?"}"#),
]

struct StepWordsTests {
    @Test func temporaryQuestionFoldersStayOutOfRecentProjects() {
        #expect(ConversationDisplay.isQuestionFolder(ConversationDisplay.questionFolder))
        #expect(ConversationDisplay.isQuestionFolder("/private/Questions/\(UUID().uuidString)"))
        #expect(!ConversationDisplay.isQuestionFolder("/projects/Questions/Personal"))
        #expect(!ConversationDisplay.isQuestionFolder("/projects/\(UUID().uuidString)"))
    }

    @Test func quietViewKeepsDecisionsAndFailuresVisible() {
        let steps = allStatuses.map { TranscriptStep(id: $0.rawValue, tools: [makeTool(name: "run_command", status: $0)]) }
        for step in steps {
            let status = step.tools[0].status
            let hidden = ConversationDisplay.folded([step], quiet: true, expanded: false, visible: 7)
            #expect(hidden == (status == .completed || status == .running ? 1 : 0))
            #expect(ConversationDisplay.folded([step], quiet: true, expanded: true, visible: 7) == 0)
        }
        #expect(ConversationDisplay.folded(steps, quiet: false, expanded: false, visible: 7) == 0)
    }

    @Test func noKnownToolNameAppearsInTheWordsForAnyStatus() {
        for entry in knownToolsWithArguments {
            for status in allStatuses {
                for arguments in [entry.arguments, "{}"] {
                    let tool = makeTool(name: entry.name, argumentsJSON: arguments, status: status)
                    let text = StepWords.describe(tool)
                    #expect(!text.words.isEmpty, "\(entry.name) \(status)")
                    #expect(!text.plain.contains(entry.name), "\(entry.name) \(status): \(text.plain)")

                    let stepText = StepWords.describe(TranscriptStep(id: "s1", tools: [tool]))
                    #expect(!stepText.plain.contains(entry.name), "\(entry.name) \(status): \(stepText.plain)")
                }
            }
        }
    }

    @Test func toolOutputCannotOverrideTheEnding() {
        var tool = makeTool(name: "run_command", argumentsJSON: #"{"command":"ls"}"#, status: .error)
        tool.output = "Blocked"
        tool.timedOut = true
        #expect(StepWords.describe(tool).rest == ", timed out")
        tool.output = "Command timed out"
        tool.timedOut = false
        #expect(StepWords.describe(tool).rest == ", failed")
        tool.timedOut = nil
        #expect(StepWords.describe(tool).rest == ", timed out")
        tool.output = "Abgebrochen"
        tool.stopReason = "Skipped"
        #expect(StepWords.describe(tool).rest == ", skipped")
        #expect(!PreviewError.isRouteMissing(APIError.sourceFileMissing("Not Found")))
    }

    @Test func aFailedTestCommandReportsTheFailureCount() {
        let tool = makeTool(
            name: "run_command",
            argumentsJSON: #"{"command":"pytest"}"#,
            status: .error,
            output: "1 failed, 12 passed in 0.4s"
        )

        let text = StepWords.describe(tool)

        #expect(text.words == "Ran")
        #expect(text.code == "pytest")
        #expect(text.rest == ", 1 failed")
        #expect(text.plain == "Ran pytest, 1 failed")
        #expect(text.isBad)
    }

    @Test func zeroFailedIsNotReportedAsAFailureCount() {
        let tool = makeTool(
            name: "run_command",
            argumentsJSON: #"{"command":"pytest"}"#,
            status: .error,
            output: "12 passed, 0 failed"
        )

        let text = StepWords.describe(tool)

        #expect(text.rest == ", failed")
        #expect(!text.plain.contains("0 failed"))
        #expect(text.isBad)
    }

    @Test func aCompletedCommandWithZeroFailedIsNotMarkedBad() {
        let tool = makeTool(
            name: "run_command",
            argumentsJSON: #"{"command":"pytest"}"#,
            status: .completed,
            output: "12 passed, 0 failed"
        )

        let text = StepWords.describe(tool)

        #expect(text.plain == "Ran pytest")
        #expect(!text.isBad)
    }

    @Test func cdPrefixIsRemovedFromCommandDisplay() {
        #expect(StepWords.shortCommand("cd folder && pytest -q") == "pytest -q")
        #expect(StepWords.shortCommand("cd folder && echo one\necho two") == "echo one …")
        #expect(StepWords.shortCommand("cd folder; rm -r build && pytest") == "cd folder; rm -r build && pytest")

        let tool = makeTool(
            name: "run_command",
            argumentsJSON: #"{"command":"cd src/app && swift test"}"#,
            status: .completed
        )
        let text = StepWords.describe(tool)

        #expect(text.words == "Ran")
        #expect(text.code == "swift test")
        #expect(text.plain == "Ran swift test")
    }

    @Test func severalLooksInARowAreCountedAndRepeatedReadsCountOnce() {
        let tools = [
            makeTool(id: "t1", name: "read_file", argumentsJSON: #"{"path":"src/App.swift"}"#),
            makeTool(id: "t2", name: "read_file", argumentsJSON: #"{"path":"src/App.swift"}"#),
            makeTool(id: "t3", name: "read_file", argumentsJSON: #"{"path":"src/Diff.swift"}"#),
            makeTool(id: "t4", name: "list_dir", argumentsJSON: #"{"path":"src"}"#),
            makeTool(id: "t5", name: "search_files", argumentsJSON: #"{"query":"FileDiff"}"#),
            makeTool(id: "t6", name: "find_files", argumentsJSON: #"{"pattern":"*.swift"}"#),
            makeTool(id: "t7", name: "git_status"),
        ]

        let text = StepWords.describe(TranscriptStep(id: "s1", tools: tools))

        #expect(text.words == "Read 2 files, looked in 1 folder, searched 2 times, checked changes")
        #expect(text.rest.isEmpty)
    }

    @Test func readingTheSameFileTwiceCountsAsOneFile() {
        let tools = [
            makeTool(id: "t1", name: "read_file", argumentsJSON: #"{"path":"src/App.swift"}"#),
            makeTool(id: "t2", name: "read_file", argumentsJSON: #"{"path":"src/App.swift"}"#),
        ]

        let text = StepWords.describe(TranscriptStep(id: "s1", tools: tools))

        #expect(text.words == "Read 1 file")
    }

    @Test(arguments: [
        ("run_command", #"{"command":"pytest"}"#, "Cancelled by user.", "Didn’t finish pytest, stopped"),
        ("run_command", #"{"command":"pytest"}"#, "Skipped due to user steering update.", "Didn’t run pytest, skipped"),
        ("run_command", #"{"command":"pytest"}"#, "Blocked: session is in 'plan' (read-only) mode.", "Didn’t run pytest, not allowed"),
        ("edit_file", #"{"path":"App.swift"}"#, "Interrupted by user steering.", "Didn’t change App.swift, stopped"),
        ("read_file", #"{"path":"App.swift"}"#, "Cancelled by user.", "Didn’t read App.swift, stopped"),
        ("web_fetch", #"{"url":"https://example.com/a"}"#, "Skipped due to user steering update.", "Didn’t read example.com/a, skipped"),
        ("ask_user", #"{"question":"Which one?"}"#, "Cancelled by user.", "Question unanswered, stopped"),
        ("run_command", #"{"command":"pytest"}"#, "Rejected by user.", "Didn’t run pytest, denied"),
    ])
    func onlyWhatYouRefusedSaysYouSaidNo(name: String, arguments: String, output: String, words: String) {
        let tool = makeTool(name: name, argumentsJSON: arguments, status: .rejected, output: output)
        #expect(StepWords.describe(tool).plain == words)
    }

    @Test func rejectedStepsSayYouSaidNo() {
        let command = makeTool(
            name: "run_command",
            argumentsJSON: #"{"command":"rm -rf build"}"#,
            status: .rejected
        )
        let edit = makeTool(
            name: "edit_file",
            argumentsJSON: #"{"path":"src/App.swift"}"#,
            status: .rejected
        )
        let read = makeTool(
            name: "read_file",
            argumentsJSON: #"{"path":"src/App.swift"}"#,
            status: .rejected
        )

        #expect(StepWords.describe(command).plain == "Didn’t run rm -rf build, denied")
        #expect(StepWords.describe(edit).plain == "Didn’t change App.swift, denied")
        #expect(StepWords.describe(read).plain == "Didn’t read App.swift, denied")
    }

    @Test func stepsWithoutArgumentsStillReadAsSentences() {
        let noCommand = makeTool(name: "run_command", status: .rejected)
        let noPath = makeTool(name: "edit_file", status: .rejected)

        #expect(StepWords.describe(noCommand).plain == "Didn’t run a command, denied")
        #expect(StepWords.describe(noPath).plain == "Didn’t change a file, denied")
    }

    /// The helper says the same in `hyg`, from `_TO_DO` in hyg/words.py.
    @Test(arguments: [
        ("run_command", #"{"command":"npm test"}"#, "Running npm test", "Ran npm test", "Didn’t run npm test, denied", "Ran npm test, failed"),
        ("write_file", #"{"path":"a/New.swift"}"#, "Writing New.swift", "Wrote New.swift", "Didn’t write New.swift, denied", "Couldn’t write New.swift"),
        ("edit_file", #"{"path":"a/App.swift"}"#, "Changing App.swift", "Changed App.swift", "Didn’t change App.swift, denied", "Couldn’t change App.swift"),
        ("read_file", #"{"path":"a/App.swift"}"#, "Reading App.swift", "Read App.swift", "Didn’t read App.swift, denied", "Couldn’t read App.swift"),
        ("list_dir", #"{"path":"a/src"}"#, "Looking in src", "Looked in src", "Didn’t look in src, denied", "Couldn’t look in src"),
        ("list_dir", "{}", "Looking in the folder", "Looked in the folder", "Didn’t look in the folder, denied", "Couldn’t look in the folder"),
        ("find_files", #"{"pattern":"*.py"}"#, "Looking for *.py", "Looked for *.py", "Didn’t look for *.py, denied", "Couldn’t look for *.py"),
        ("search_files", #"{"query":"Diff"}"#, "Searching for Diff", "Searched for Diff", "Didn’t search for Diff, denied", "Couldn’t search for Diff"),
        ("search_files", "{}", "Searching files", "Searched files", "Didn’t search files, denied", "Couldn’t search files"),
        ("git_diff", #"{"path":"App.swift"}"#, "Viewing changes in App.swift", "Viewed changes in App.swift", "Didn’t view changes in App.swift, denied", "Couldn’t view changes in App.swift"),
        ("web_search", #"{"query":"swift"}"#, "Searching the web for swift", "Searched the web for swift", "Didn’t search the web for swift, denied", "Couldn’t search the web for swift"),
        ("web_search", "{}", "Searching the web", "Searched the web", "Didn’t search the web, denied", "Couldn’t search the web"),
        ("web_fetch", #"{"url":"https://example.com/a"}"#, "Reading example.com/a", "Read example.com/a", "Didn’t read example.com/a, denied", "Couldn’t read example.com/a"),
        ("helper", #"{"task":"Look for it"}"#, "Using another agent for Look for it", "Used another agent for Look for it", "Didn’t use another agent for Look for it, denied", "Couldn’t use another agent for Look for it"),
        ("helper", "{}", "Using another agent", "Used another agent", "Didn’t use another agent, denied", "Couldn’t use another agent"),
        ("mcp_tool", #"{"tool":"linear"}"#, "Using linear", "Used linear", "Didn’t use linear, denied", "Couldn’t use linear"),
        ("ask_user", "{}", "Waiting for your answer", "Question answered", "Question unanswered", "Couldn’t ask a question"),
    ])
    func everyKindOfStepSaysWhatHappened(name: String, arguments: String, now: String, past: String, denied: String, failed: String) {
        func words(_ status: ToolCallStatus) -> String { StepWords.describe(makeTool(name: name, argumentsJSON: arguments, status: status)).plain }
        #expect(words(.running) == now)
        #expect(words(.pendingApproval) == now)
        #expect(words(.completed) == past)
        #expect(words(.rejected) == denied)
        #expect(words(.error) == failed)
        #expect(StepWords.describe(makeTool(name: name, argumentsJSON: arguments, status: .error)).isBad)
        #expect(!StepWords.describe(makeTool(name: name, argumentsJSON: arguments, status: .rejected)).isBad)
    }

    @Test func whatWasNotDoneIsNotCounted() {
        func read(_ file: String, _ status: ToolCallStatus = .completed, _ output: String? = nil) -> ToolCallItem {
            makeTool(id: file, name: "read_file", argumentsJSON: #"{"path":"\#(file)"}"#, status: status, output: output)
        }
        func words(_ tools: ToolCallItem...) -> StepText { StepWords.describe(TranscriptStep(id: "s", tools: tools)) }

        #expect(words(read("a"), read("b"), read("c", .rejected)).plain == "Read 2 files, 1 denied")
        #expect(words(read("a"), read("b", .error), read("c", .rejected, "Skipped due to user steering update.")).plain == "Read 1 file, 1 skipped, 1 failed")
        #expect(words(read("a", .rejected), read("b", .rejected), read("c", .rejected)).plain == "Didn’t read a and 2 more, denied")
        #expect(words(read("a", .error), read("b", .error)).plain == "Couldn’t read a and 1 more")
        #expect(words(read("a", .error), read("b", .error)).isBad)
        #expect(words(read("a", .rejected), read("b", .error)).plain == "Didn’t read a and 1 more, 1 denied, 1 failed")
        #expect(!words(read("a"), read("b", .error)).isBad)
    }

    @Test func aZeroInFrontDoesNotHideTheRealNumber() {
        let tool = makeTool(
            name: "run_command", argumentsJSON: #"{"command":"make test"}"#, status: .error, output: "0 failed, 2 errors"
        )

        #expect(StepWords.describe(tool).rest == ", 2 failed")
    }

    @Test func interruptedAndCancelledStepsSayStopped() {
        let interruptedCommand = makeTool(
            name: "run_command",
            argumentsJSON: #"{"command":"swift build"}"#,
            status: .error,
            output: "Interrupted by user"
        )
        let cancelledEdit = makeTool(
            name: "edit_file",
            argumentsJSON: #"{"path":"src/App.swift"}"#,
            status: .error,
            output: "Cancelled"
        )
        let interruptedRead = makeTool(
            name: "read_file",
            argumentsJSON: #"{"path":"src/App.swift"}"#,
            status: .error,
            output: "Interrupted"
        )

        #expect(StepWords.describe(interruptedCommand).plain == "Didn’t finish swift build, stopped")
        #expect(StepWords.describe(interruptedCommand).isBad)
        #expect(StepWords.describe(cancelledEdit).plain == "Didn’t change App.swift, stopped")
        #expect(StepWords.describe(cancelledEdit).isBad)
        #expect(StepWords.describe(interruptedRead).plain == "Didn’t read App.swift, stopped")
        #expect(StepWords.describe(interruptedRead).isBad)
    }

    @Test func fileChangesShowAddedAndRemovedCounts() {
        let editDiff = """
        @@ -1,2 +1,3 @@
         keep
        -old
        +new1
        +new2
        """
        let edit = makeTool(
            name: "edit_file",
            argumentsJSON: #"{"path":"src/App.swift"}"#,
            status: .completed,
            diffPreview: editDiff
        )

        let newDiff = """
        --- /dev/null
        +++ b/src/New.swift
        @@ -0,0 +1,2 @@
        +let a = 1
        +let b = 2
        """
        let write = makeTool(
            name: "write_file",
            argumentsJSON: #"{"path":"src/New.swift"}"#,
            status: .completed,
            diffPreview: newDiff
        )

        let editText = StepWords.describe(edit)
        #expect(editText.words == "Changed")
        #expect(editText.code == "App.swift")
        #expect(editText.trailing == .counts(added: 2, removed: 1))

        let writeText = StepWords.describe(write)
        #expect(writeText.words == "Wrote")
        #expect(writeText.code == "New.swift")
        #expect(writeText.trailing == .counts(added: 2, removed: 0))
    }

    @Test func finishedStepShowsDurationWhenNoOtherTrailingExists() {
        let done = TranscriptStep(
            id: "s1",
            tools: [makeTool(name: "run_command", argumentsJSON: #"{"command":"swift test"}"#, status: .completed)]
        )
        let running = TranscriptStep(
            id: "s2",
            tools: [makeTool(name: "run_command", argumentsJSON: #"{"command":"swift test"}"#, status: .running)]
        )

        #expect(StepWords.describe(done, seconds: 12).trailing == .duration(12))
        #expect(StepWords.describe(running, seconds: 12).trailing == .none)
    }
}
