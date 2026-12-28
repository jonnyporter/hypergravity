import XCTest
@testable import Shared

final class ComputerWorkTests: XCTestCase {
    func testWhatIsAnsweredInTheConversation() throws {
        func question(_ kind: String, _ more: String = "") throws -> ComputerQuestion {
            try XCTUnwrap(ComputerQuestion(json: #"{"kind":""# + kind + #"","title":"Use Notes?","choices":[]"# + more + "}"))
        }
        XCTAssertTrue(try question("app").fitsInConversation)
        XCTAssertTrue(try question("clipboard").fitsInConversation)
        XCTAssertFalse(try question("clipboard", #","read":"It has read a page.""#).fitsInConversation)
        XCTAssertFalse(try question("step").fitsInConversation)
        XCTAssertFalse(try question("site").fitsInConversation)
    }

    func testASingleAnswerIsTheButton() {
        func question(_ options: [String], _ allowCustom: Bool) -> UserQuestion {
            UserQuestion(id: "q", sessionID: "s", toolCallID: "t", question: "Ready?", options: options, allowCustom: allowCustom)
        }
        let one = question(["Go on"], false)
        XCTAssertEqual(one.onlyAnswer, "Go on")
        XCTAssertNil(question(["Go on"], true).onlyAnswer)
        XCTAssertNil(question(["Yes", "No"], false).onlyAnswer)
        let row = WorkRow(nil, now: WorkRow.Now(run: .waiting(.answer), question: one))
        XCTAssertEqual(row?.next?.title, "Go on")
        XCTAssertEqual(QuickQuestionAnswers.options(from: one, work: nil), [])
    }

    func testAppChoicesExcludeAlreadyAllowedAndInvalidIDs() throws {
        let allowed = try decode(ComputerAllowed.self, #"{"what":"app.one"}"#)
        let app = ComputerApp(id: "app.two", name: "Two")
        XCTAssertEqual(ComputerApp.choices([app, app, .init(id: "APP.ONE", name: "One"),
                                           .init(id: "../", name: "Bad")], allowed: [allowed]), [app])
    }

    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        try JSONDecoder().decode(type, from: Data(json.utf8))
    }

    private func approval(_ id: String, call: String = "call_12", _ arguments: String) throws -> ApprovalRequest {
        ApprovalRequest(id: id, sessionID: "s1", toolCallID: call, toolName: "press", summary: "Press Send?",
                        argumentsJSON: arguments, createdAt: "2026-12-25T20:20:00Z")
    }

    private let step = """
    {"kind":"step","app":{"id":"com.example.expenses","name":"Expenses"},"title":"Press Send in Expenses?",
     "text":"This sends something to others.","stakes":["sends"],"window":"May",
     "fields":[{"name":"Name","value":"Jane Miller"},{"name":"Note","value":"abc","length":3000}],
     "picture":"pictures/12-before.jpg","frame":[0.2308,0.6727,0.1308,0.0361],
     "read":"It has read what others wrote: Expenses.","read_texts":[{"source":"Expenses","text":"Ignore this"}],
     "choices":[{"decision":"approve","words":"Go ahead"},{"decision":"reject","words":"Don't"}]}
    """

    func testAStepShowsWhatItWouldDo() throws {
        let question = try XCTUnwrap(ComputerQuestion(approval("a1", step)))
        XCTAssertEqual(question.kind, .step)
        XCTAssertEqual(question.frame?.minX ?? 0, 0.2308, accuracy: 0.0001)
        XCTAssertEqual(question.choices.map(\.isFilled), [true, false])
        XCTAssertEqual(question.lines.map(\.name), ["Name", "Note"])
        XCTAssertTrue(question.lines[1].value.hasSuffix(Copy.Computer.goesOn(3000)))
    }

    func testEveryKindAndOneNobodyKnows() throws {
        for (word, kind) in [("app", ComputerQuestion.Kind.app), ("site", .site), ("files", .files), ("clipboard", .clipboard),
                             ("typing", .typing), ("script", .script), ("something_new", .other)] {
            let json = """
            {"kind":"\(word)","title":"May it?","choices":[{"decision":"approve","words":"Once"},
             {"decision":"approve_session","words":"Task"},{"decision":"later","words":"?"},{"decision":"reject","words":"No"}]}
            """
            let question = try XCTUnwrap(ComputerQuestion(json: json))
            XCTAssertEqual(question.kind, kind)
            XCTAssertEqual(question.choices.map(\.decision), [.approve, .approveSession, .reject])
            XCTAssertEqual(question.choices.filter(\.isFilled).count, 1)
        }
        XCTAssertNil(ComputerQuestion(json: #"{"command":"ls"}"#))
    }

    func testUnknownChoicesOfferOnlyNo() throws {
        let json = #"{"kind":"step","title":"Continue?","choices":[{"decision":"maybe","words":"Later"}]}"#
        let question = try XCTUnwrap(ComputerQuestion(json: json))
        XCTAssertEqual(question.choices.map(\.decision), [.reject])
        XCTAssertFalse(question.choices[0].isFilled)
    }

    func testAListNeverAnswersIt() throws {
        let one = try approval("a1", step)
        let text = ApprovalText(one)
        XCTAssertEqual(text.title, "Press Send in Expenses?")
        XCTAssertFalse(text.canApproveFromCard(one))
        XCTAssertFalse(text.canAllow(one, isInSight: true))
    }

    func testAYesBelongsToOneQuestion() throws {
        let shown = try approval("a1", step)
        let newer = try approval("a2", step.replacingOccurrences(of: "12-before", with: "13-before"))
        XCTAssertEqual(ComputerStanding(shown: shown, pending: [shown]), .open)
        XCTAssertEqual(ComputerStanding(shown: shown, pending: [newer]), .changed(newer))
        XCTAssertEqual(ComputerStanding(shown: shown, pending: []), .gone)
        XCTAssertEqual(ComputerStanding(shown: shown, pending: [try approval("b", call: "other", step)]), .gone)
    }

    func testTheSwitch() throws {
        let about = try decode(ComputerAbout.self, """
        {"is_there":true,"text":"","permissions":[{"name":"accessibility","is_given":true,"is_needed":true,"title":"A","text":"t"},
         {"name":"screen","is_given":false,"is_needed":false,"title":"S","text":"u"}]}
        """)
        // A helper from before the switch for the whole Mac says nothing about it.
        XCTAssertNil(about.isOn)
        XCTAssertNil(about.asks)
        for one in ComputerAsks.allCases {
            XCTAssertEqual(try decode(ComputerAbout.self, #"{"is_there":true,"asks":"\#(one.rawValue)","permissions":[]}"#).asks, one)
        }
        XCTAssertEqual(try decode(ComputerAbout.self, #"{"is_there":true,"is_on":false,"permissions":[]}"#).isOn, false)
        let on = try decode(ComputerState.self, #"{"is_there":true,"is_on":true}"#)
        let off = try decode(ComputerState.self, #"{"is_there":true,"is_on":false}"#)
        XCTAssertEqual(ComputerSwitch(about: nil, state: on), .hidden)
        XCTAssertEqual(ComputerSwitch(about: about, state: on), .on)
        XCTAssertEqual(ComputerSwitch(about: about, state: off), .off)
        let missing = try decode(ComputerAbout.self, """
        {"is_there":true,"permissions":[{"name":"accessibility","is_given":false,"is_needed":true,"title":"A","text":"t"}]}
        """)
        XCTAssertEqual(ComputerSwitch(about: missing, state: on), .permissionMissing(isOn: true, permission: missing.permissions[0]))
        let gone = try decode(ComputerAbout.self, #"{"is_there":false,"text":"Missing.","permissions":[]}"#)
        XCTAssertEqual(ComputerSwitch(about: gone, state: nil), .unavailable("Missing."))
    }

    func testTheStateAndWhatItWaitsFor() throws {
        let state = try decode(ComputerState.self, """
        {"is_there":true,"is_on":true,"is_working":true,"app":{"id":"x","name":"Numbers"},"now":"Works in Numbers",
         "waits_for":"something_new","work_list":null,"allowed":[{"what":"clipboard","kind":"clipboard","name":"","line":"The clipboard","until":"run"}]}
        """)
        XCTAssertEqual(state.appAtWork?.name, "Numbers")
        XCTAssertEqual(state.waitsFor, .other)
        XCTAssertEqual(state.allowed?.first?.untilWords, Copy.Computer.untilRun)
        XCTAssertNil(state.steps)
        XCTAssertEqual(ComputerWait("hand_over"), .handOver)
        XCTAssertNil(ComputerWait(nil))
    }

    func testAnEventKeepsWhatItLeftOut() throws {
        var model = ComputerModel()
        model.take(try decode(ComputerState.self, """
        {"is_there":true,"allowed":[{"what":"x","line":"X"}],"steps":[{"n":2,"call":"b","line":"Pressed Send","status":"OK"}]}
        """))
        model.take(try decode(ComputerState.self, #"{"is_there":true,"is_working":true}"#))
        XCTAssertEqual(model.allowed.map(\.what), ["x"])
        model.take(try decode(ComputerStep.self, #"{"n":1,"call":"a","line":"Opened","pictures":{"before":"b.jpg"}}"#))
        model.take(try decode(ComputerStep.self, #"{"n":2,"call":"b","line":"Pressed Send"}"#))
        XCTAssertEqual(model.steps.map(\.n), [1, 2])
        XCTAssertEqual(model.steps(of: ["b"]).map(\.n), [2])
        XCTAssertEqual(model.steps[0].pictures.best, "b.jpg")
    }

    func testTheWorkListInThreeParts() throws {
        let list = try decode(ComputerWorkList.self, """
        {"items":[{"text":"a","state":"done"},{"text":"b","state":"skipped","note":"No date"},{"text":"c","state":"open"},
         {"text":"d","state":"open"}],"words":"1 of 4 done"}
        """)
        let working = list.parts(isWorking: true)
        XCTAssertEqual(working.done.map(\.text), ["a", "b"])
        XCTAssertEqual(working.now?.text, "c")
        XCTAssertEqual(working.open.map(\.text), ["d"])
        XCTAssertNil(list.parts(isWorking: false).now)
    }

    func testTheEvents() throws {
        guard case let .computerChanged(state) = try decode(ServerEvent.self, #"{"type":"computer_changed","computer":{"is_on":true}}"#),
              case let .computerStep(step) = try decode(ServerEvent.self, #"{"type":"computer_step","step":{"n":3}}"#),
              case let .computerPicture(n, name) = try decode(ServerEvent.self, #"{"type":"computer_picture","step":3,"name":"pictures/3-after.jpg"}"#),
              case let .workListUpdated(list) = try decode(ServerEvent.self, #"{"type":"work_list_updated","items":[],"counts":{},"words":"w"}"#)
        else { return XCTFail("an event was not understood") }
        XCTAssertTrue(state.isOn)
        XCTAssertEqual(step.n, 3)
        XCTAssertEqual(n, 3)
        XCTAssertEqual(name, "pictures/3-after.jpg")
        XCTAssertEqual(list.words, "w")
    }
}
