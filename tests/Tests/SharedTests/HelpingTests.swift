import Foundation
@testable import Shared
import Testing

/// One agent asks another one for help: the step says whom, opens its session, and that one stays out of the list.
struct HelpingTests {
    private func step(_ arguments: String, output: String? = nil, status: ToolCallStatus = .running) -> ToolCallItem {
        ToolCallItem(id: "t", name: "helper", argumentsJSON: arguments, status: status, output: output)
    }

    @Test func theStepSaysWhomAndWhat() {
        let asked = #"{"task": "Write the tests\nAll of them", "agent": "Codex", "session": "s2"}"#
        let now = StepWords.describe(step(asked))
        #expect(now.words == "\(Copy.Transcript.labelAsking) Codex")
        #expect(now.code == "Write the tests …")
        #expect(StepWords.describe(step(asked, output: "Codex has finished.", status: .completed)).words == "\(Copy.Transcript.labelAsked) Codex")
        // An agent's own helpers have no session here and keep their words.
        #expect(StepWords.describe(step(#"{"task": "Look around"}"#)).words.hasPrefix(Copy.Transcript.labelUsingAnotherAgent))
    }

    @Test func itsSessionCanBeOpenedWhileItWorks() {
        let asked = step(#"{"task": "Write the tests", "agent": "Codex", "session": "s2"}"#)
        #expect(StepWords.askedSession(asked) == "s2")
        #expect(StepWords.hasDetails(asked))
        #expect(StepWords.askedSession(step(#"{"task": "Look around"}"#)) == nil)
        // Its whole task can be read, also without a session of its own.
        #expect(StepWords.hasDetails(step(#"{"task": "Look around"}"#)))
    }

    @Test func keepsTheWholeTaskAndOnlyOpensAnExistingSession() {
        let asked = step(#"{"task":" cd Calendar && run checks\nTry February too. ","agent":"Codex","session":" s2 "}"#)
        #expect(StepWords.askedSession(asked) == "s2")
        #expect(StepWords.describe(asked).code == "cd Calendar && run checks …")
        #expect(StepWords.askedTask(asked) == "cd Calendar && run checks\nTry February too.")
        let missing = step(#"{"task":"Look around","session":" "}"#)
        #expect(StepWords.askedSession(missing) == nil)
        #expect(StepWords.askedTask(missing) == "Look around")
        #expect(StepWords.hasDetails(missing))
        #expect(StepWords.askedTask(step(#"{"task":" ","session":"s2"}"#)) == nil)
    }

    @Test func anEarlyEndDoesNotMeanNobodyAsked() {
        let asked = step(#"{"task":"Look around","agent":"Codex","session":"s2"}"#, output: "Codex ended early.", status: .error)
        let text = StepWords.describe(asked)
        #expect(text.words == "\(Copy.Transcript.labelAsked) Codex")
        #expect(text.rest.contains(Copy.Transcript.labelFailed))
        #expect(text.isBad)
    }

    @Test func staysOutOfTheListUntilItNeedsThePerson() throws {
        let asker = try Made.session("asker")
        let quiet = try Made.session("quiet", with: ["helper_of": "asker", "is_active": true, "active_state": "running"])
        let asks = try Made.session("asks", with: ["helper_of": "asker", "has_pending_approval": true])
        let gone = try Made.session("gone", with: ["helper_of": "asker", "archived_at": "2026-12-27T12:00:00Z"])
        #expect(quiet.helpsUnseen && gone.helpsUnseen && !asks.helpsUnseen && !asker.helpsUnseen)
        let groups = SessionGroups([asker, quiet, asks, gone])
        #expect(Set(groups.groups.flatMap(\.sessions).map(\.id)) == ["asker", "asks"])
        #expect(groups.archived.isEmpty)
        #expect(try JSONDecoder().decode(SessionSummary.self, from: JSONEncoder().encode(quiet)).helperOf == "asker")
    }
}
