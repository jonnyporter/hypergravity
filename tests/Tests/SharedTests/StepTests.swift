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

        #expect(text.words == "Read 2 files, looked in 1 folder, searched 2 times, checked what changed")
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
        ("run_command", #"{"command":"pytest"}"#, "Cancelled by user.", "Did not finish pytest, stopped"),
        ("run_command", #"{"command":"pytest"}"#, "Skipped due to user steering update.", "Did not run pytest, skipped"),
        ("run_command", #"{"command":"pytest"}"#, "Blocked: session is in 'plan' (read-only) mode.", "Did not run pytest, held back"),
        ("edit_file", #"{"path":"App.swift"}"#, "Interrupted by user steering.", "Did not change App.swift, stopped"),
        ("read_file", #"{"path":"App.swift"}"#, "Cancelled by user.", "Read App.swift, stopped"),
        ("run_command", #"{"command":"pytest"}"#, "Rejected by user.", "You said no to pytest"),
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

        #expect(StepWords.describe(command).plain == "You said no to rm -rf build")
        #expect(StepWords.describe(edit).plain == "You said no to a change in App.swift")
        #expect(StepWords.describe(read).plain == "Read App.swift, you said no")
    }

    @Test func stepsWithoutArgumentsStillReadAsSentences() {
        let noCommand = makeTool(name: "run_command", status: .rejected)
        let noPath = makeTool(name: "edit_file", status: .rejected)

        #expect(StepWords.describe(noCommand).plain == "You said no to a command")
        #expect(StepWords.describe(noPath).plain == "You said no to a change")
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

        #expect(StepWords.describe(interruptedCommand).rest == ", stopped")
        #expect(StepWords.describe(interruptedCommand).isBad)
        #expect(StepWords.describe(cancelledEdit).rest == ", stopped")
        #expect(StepWords.describe(cancelledEdit).isBad)
        #expect(StepWords.describe(interruptedRead).rest == ", stopped")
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
