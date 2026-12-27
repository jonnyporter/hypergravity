import Foundation
import Testing
@testable import Shared

private final class QuestionTransport: URLProtocol {
    private static let lock = NSLock()
    private static var requests: [URLRequest] = []
    static var sent: [URLRequest] { lock.withLock { requests } }
    static func clear() { lock.withLock { requests.removeAll() } }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        Self.lock.withLock { Self.requests.append(request) }
        let status: Int
        let text: String
        switch request.url?.path {
        case "/health":
            status = 200
            text = #"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0","server_id":"mac"}"#
        case "/api/sessions" where request.value(forHTTPHeaderField: "X-Hypergravity-Code") == "first":
            status = 200
            text = #"{"id":"new","title":"Draft","workspace_path":"/project","model_id":"local","created_at":"","updated_at":"","message_count":0,"agent_mode":"auto","bypass":true,"reasoning_effort":"medium","sandbox_policy":"workspace","auto_approve":false,"context_length":0,"plan_steps":[]}"#
        case "/api/sessions/one/restore" where request.httpMethod == "GET":
            status = 200
            text = #"{"files":[{"path":"menu.txt","change":"removed"}]}"#
        case "/api/sure":
            status = 200
            text = #"{"required":true,"code":"first","title":"Merge into main?","action":"Merge","facts":["Calendar"],"undo":"No undo","reversible":false,"destructive":false}"#
        case "/api/sessions/one/land" where request.value(forHTTPHeaderField: "X-Hypergravity-Code") == "first":
            status = 409
            text = #"{"sure":{"required":true,"code":"second","title":"Merge into main?","action":"Merge","warning":"New files","facts":["Calendar"],"undo":"No undo","reversible":false,"destructive":false}}"#
        case "/api/sessions/one/land" where request.value(forHTTPHeaderField: "X-Hypergravity-Code") == "second":
            status = 200
            text = #"{"done":true}"#
        default:
            status = 403
            text = "{}"
        }
        let answer = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: answer, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(text.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}

@Suite(.serialized)
@MainActor
struct SureTests {
    @Test func testComparisonSpeaksBothAnswers() throws {
        let data = Data(#"""
        {"required":true,"code":"c","title":"Merge?","action":"Merge","warning":"Changed",
         "facts":[],"undo":"Undo","reversible":true,"destructive":false,
         "comparison":[{"path":"gate.py","name":"entry","before":"reject","after":"accept","after_line":8}]}
        """#.utf8)
        let decoded = try Sure.decode(data)
        let value = try #require(decoded)
        #expect(value.comparison?.first?.line == 8)
        #expect(value.spoken.contains("Before reject. After accept"))
        #expect(!value.acceptsReturn)
    }

    @Test func consequencePrecedesNamesButNeverReplacesAWarning() {
        var question = Sure(title: "Restore?", action: "Restore",
                            facts: ["Harbor", "Weekend", "Replaces edits in 14 files."],
                            undo: "Cannot undo", reversible: false, destructive: true, warning: "Conflict")
        #expect(question.consequence == "Replaces edits in 14 files.")
        #expect(question.context == ["Harbor", "Weekend"])
        #expect(question.spoken.hasPrefix("Restore?. Conflict. Replaces edits in 14 files."))
        question.tasks = [.init(id: "1", title: "Weekend", project: "Harbor", files: 14)]
        #expect(question.consequence == nil)
        #expect(question.context == ["Replaces edits in 14 files."])
        question.tasks = []
        question.facts = []
        #expect(question.consequence == nil)
        #expect(question.context.isEmpty)
    }

    private func client(_ review: @escaping SurePrompt.Present) -> APIClient {
        QuestionTransport.clear()
        let session = URLSessionConfiguration.ephemeral
        session.protocolClasses = [QuestionTransport.self]
        return APIClient(config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:28931", token: "local", serverID: "mac"),
                         urlSessionConfiguration: session, presenter: review)
    }

    @Test func bypassWaitsForConsentAndAutoNeedsNoPreview() async throws {
        let api = client { prompt in
            #expect(prompt.facts.action == Copy.Sure.bypass)
            await prompt.load()
            #expect(prompt.ready)
            throw CancellationError()
        }
        for mode in [AgentMode.auto, .bypass] {
            let request = CreateSessionRequest(title: nil, workspacePath: "/project", modelID: "local",
                                               reasoningEffort: .medium, agentMode: mode, contextLength: 0, autoApprove: false)
            for create in [true, false] {
                QuestionTransport.clear()
                do {
                    if create { _ = try await api.createSession(request) }
                    else { _ = try await api.updateSession(id: "one", request: .init(agentMode: mode)) }
                    Issue.record("The stand-in never accepts a write")
                } catch is CancellationError {
                    #expect(mode == .bypass)
                } catch APIError.forbidden {
                    #expect(mode == .auto)
                }
                let sent = QuestionTransport.sent.filter { $0.httpMethod != "GET" }
                let target = create ? "/api/sessions" : "/api/sessions/one"
                #expect(sent.compactMap { $0.url?.path } == [mode == .auto ? target : "/api/sure"])
            }
        }
    }

    @Test func defaultConsentCoversOnlyNewSessionsOnTheSameMac() async throws {
        let status = try JSONDecoder().decode(ServerStatus.self, from: Data(#"{"server_id":"mac","bypass_modes":true}"#.utf8))
        let api = client { prompt in
            #expect(prompt.facts.action == Copy.Sure.bypass)
            throw CancellationError()
        }
        do {
            _ = try await status.confirmBypassDefault(using: api, worker: nil, folder: "/project") { _ in
                throw CancellationError()
            }
            Issue.record("Cancel granted access")
        } catch is CancellationError {}
        let id = try await status.confirmBypassDefault(using: api, worker: nil, folder: "/project") { prompt in
            #expect(!prompt.facts.acceptsReturn)
            #expect(prompt.facts.facts.contains(Copy.Freely.defaultScope))
            return prompt.facts
        }
        #expect(QuestionTransport.sent.filter { $0.httpMethod != "GET" }.compactMap { $0.url?.path } == ["/api/sure", "/api/sure"])
        #expect(AgentMode.plan.starting(on: status, approved: id) == .bypass)
        #expect(AgentMode.plan.starting(on: status, approved: "other") == .plan)
        #expect(AgentMode.plan.starting(on: nil, approved: id) == .plan)
        QuestionTransport.clear()
        let request = CreateSessionRequest(title: nil, workspacePath: "/project", modelID: "local",
                                           reasoningEffort: .medium, agentMode: .bypass, contextLength: 0, autoApprove: false)
        do {
            _ = try await api.createSession(request, bypassDefault: "other")
            Issue.record("The wrong Mac received access")
        } catch APIError.notConfigured {}
        #expect(QuestionTransport.sent.isEmpty)
        for _ in 0..<2 {
            let created = try await api.createSession(request, bypassDefault: id)
            #expect(created.agentMode == .bypass)
        }
        let posts = QuestionTransport.sent.filter { $0.httpMethod == "POST" }
        #expect(posts.compactMap { $0.url?.path } == ["/api/sure", "/api/sessions", "/api/sure", "/api/sessions"])
        do {
            _ = try await api.updateSession(id: "one", request: .init(agentMode: .bypass))
            Issue.record("Default consent changed an existing session")
        } catch is CancellationError {}
        #expect(!QuestionTransport.sent.contains { $0.httpMethod == "PATCH" })
    }

    @Test func everySeriousWriteWaitsForTheSheet() async throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let data = try Data(contentsOf: root.appendingPathComponent("server/tests/sure_writes.json"))
        let writes = try JSONDecoder().decode([String: JSONValue].self, from: data)
        let api = client { prompt in
            await prompt.load()
            #expect(prompt.ready)
            throw CancellationError()
        }
        for (request, body) in writes {
            let parts = request.split(separator: " ", maxSplits: 1)
            let method = String(parts[0]), path = String(parts[1])
            for raw in [true, false] {
                QuestionTransport.clear()
                do {
                    if raw {
                        _ = try await api.sendStatus(method: method, path: path, body: body)
                    } else {
                        let _: JSONValue = try await api.send(method: method, path: path, body: body)
                    }
                    Issue.record("Sent \(request) after Cancel")
                } catch is CancellationError {}
                let sent = QuestionTransport.sent.filter { $0.httpMethod != "GET" }
                #expect(sent.compactMap { $0.url?.path } == ["/api/sure"], "\(request)")
                #expect(sent.first?.value(forHTTPHeaderField: "X-Hypergravity-Sure") == "1")
            }
        }
    }

    @Test func newFactsNeedAnotherYes() async throws {
        let client = client { prompt in
            await prompt.load()
            #expect(prompt.ready)
            if prompt.facts.code == "second" { #expect(prompt.facts.warning == "New files") }
            else { #expect(prompt.facts.warning == nil) }
            return prompt.facts
        }
        let result: [String: Bool] = try await client.send(method: "POST", path: "/api/sessions/one/land", body: ["message": "Title"])
        #expect(result["done"] == true)
        let sent = QuestionTransport.sent.filter { $0.httpMethod == "POST" }
        #expect(sent.compactMap { $0.url?.path } == ["/api/sure", "/api/sessions/one/land", "/api/sessions/one/land"])
        #expect(sent.allSatisfy { $0.value(forHTTPHeaderField: "X-Hypergravity-Sure") == "1" })
        #expect(sent.compactMap { $0.value(forHTTPHeaderField: "X-Hypergravity-Code") } == ["first", "second"])
    }

    @Test func cancelBeforeOrAfterRefresh() async throws {
        for code in ["first", "second"] {
            let client = client { prompt in
                await prompt.load()
                if prompt.facts.code == code { throw CancellationError() }
                return prompt.facts
            }
            do {
                let _: [String: Bool] = try await client.send(method: "POST", path: "/api/sessions/one/land", body: ["message": "Title"])
                Issue.record("Cancelled action ran")
            } catch is CancellationError {}
            let attempts = QuestionTransport.sent.filter { $0.url?.path.hasSuffix("/land") == true }
            #expect(attempts.count == (code == "first" ? 0 : 1))
        }
    }

    @Test func cancellingKeepsTheCommitMessageAndTheRestoreChoice() async throws {
        let client = client { _ in throw CancellationError() }
        let git = GitWork(sessionID: "one", client: client)
        git.message = "A draft"
        let committed = await git.commit(thenPush: true)
        #expect(!committed)
        #expect(!git.isBusy)
        #expect(git.message == "A draft")
        let restore = RestoreWork(sessionID: "one", messageID: "a", client: client)
        await restore.look()
        let before = restore.phase
        guard case .ready = before else { Issue.record("Missing restore preview"); return }
        await restore.goBack()
        #expect(restore.phase == before)
        #expect(QuestionTransport.sent.allSatisfy { $0.httpMethod == "GET" })
    }

    @Test func noImmediateOrRepeatedPress() async throws {
        let facts = try #require(Sure.draft(method: "POST", path: "/api/sessions/a/land", body: nil))
        let prompt = SurePrompt(facts, preview: { facts })
        prompt.accept()
        #expect(!prompt.finished)
        await prompt.load()
        prompt.accept()
        #expect(!prompt.finished)
        async let delay: Void = prompt.arm()
        try await Task.sleep(for: .milliseconds(120))
        #expect(!prompt.armed)
        await delay
        #expect(prompt.armed)
        prompt.accept()
        #expect(prompt.finished && !prompt.armed)
        prompt.accept()
        #expect(prompt.finished && !prompt.armed)
    }

    @Test func editedFormRetiresTheButtonAndTheOldCode() async throws {
        let client = client { _ in
            Issue.record("Opened a second sheet on top of the editor")
            throw CancellationError()
        }
        let body = ["message": "Title"]
        let path = "/api/sessions/one/land"
        let approved = try #require(try await client.prepare(path: path, body: body))
        let prompt = SurePrompt(approved.facts)
        async let before: Void = prompt.arm()
        try await Task.sleep(for: .milliseconds(100))
        prompt.edit()
        prompt.edit(approved.facts)
        await before
        #expect(!prompt.armed)
        let update = Sure.Update()
        await Sure.$update.withValue(update) {
            await Sure.$approval.withValue(approved) {
                for message in ["Edit", "Title"] {
                    do {
                        let _: [String: Bool] = try await client.send(method: "POST", path: path, body: ["message": message])
                        Issue.record("Changed request ran")
                    } catch is CancellationError {
                    } catch {
                        Issue.record(error)
                    }
                }
            }
        }
        #expect(update.facts?.warning == "New files")
        #expect(QuestionTransport.sent.filter { $0.url?.path == path }.count == 1)
    }

    @Test func aWarningAlwaysRetiresReturn() {
        var facts = Sure(title: "Merge into main?", action: "Merge", facts: [], undo: "Undo merge",
                         reversible: true, destructive: false)
        #expect(facts.acceptsReturn && facts.button == facts.action)
        facts.warning = "Checks are still running."
        #expect(!facts.acceptsReturn && facts.button == Copy.Sure.anyway(facts.action))
    }

    @Test func choicesAndTargets() throws {
        func draft(_ method: String, _ path: String, _ body: String = "{}") -> Sure? {
            Sure.draft(method: method, path: path, body: Data(body.utf8))
        }
        #expect(draft("POST", "/api/models/trash", #"{"confirmed":false}"#) == nil)
        #expect(draft("POST", "/api/models/trash", #"{"confirmed":true}"#) != nil)
        #expect(draft("POST", "/api/hosts/a/token", #"{"clear":true}"#) != nil)
        #expect(draft("POST", "/api/sessions/a/do", #"{"do":"land"}"#)?.action == Copy.Sure.merge)
        #expect(draft("POST", "/api/sessions/a/do", #"{"do":"allow"}"#) == nil)
        #expect(draft("POST", "/api/approvals/b", #"{"decision":"approve_always"}"#) != nil)
        #expect(draft("POST", "/api/approvals/b", #"{"decision":"approve_session"}"#) != nil)
        #expect(draft("POST", "/api/approvals/b", #"{"decision":"approve"}"#) == nil)
        #expect(draft("POST", "/api/sessions/a/request/merge") != nil)
        #expect(draft("POST", "/api/sessions/a/request/reply") == nil)
        #expect(draft("POST", "/api/sessions/a/reset-care") != nil)
        #expect(draft("PATCH", "/api/agents/endpoints/a", #"{"clear_key":true}"#) != nil)
        #expect(draft("PATCH", "/api/agents/endpoints/a", #"{"name":"A"}"#) == nil)
        #expect(draft("DELETE", "/api/agents/a/sign-in") == nil)
        #expect(draft("POST", "/api/env/save", #"{"set":{"KEY":"new"}}"#) != nil)
        #expect(draft("POST", "/api/env/save", #"{"set":{"KEY":"new"},"only_new":true}"#) == nil)
        #expect(draft("DELETE", "/api/widgets/soon")?.action == Copy.Sure.widget)
        #expect(draft("DELETE", "/api/guests/id") != nil)
        #expect(draft("GET", "/api/guests/id") == nil)
        #expect(draft("PATCH", "/api/sessions/a", #"{"pinned":true}"#) == nil)
        #expect(draft("DELETE", "/api/sessions/a/computer/allowed/a/b") != nil)
        let body = Data(#"{"name":"A & B","token":"hidden"}"#.utf8)
        let value = try #require(Sure.draft(method: "POST", path: "/api/project/publish", body: body))
        #expect(!value.spoken.contains("hidden"))
        let data = try Sure.proposal(method: "POST", target: "/api/project/publish?path=a%20b", body: body)
        let sent = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
        #expect(sent["path"] as? String == "/api/project/publish?path=a%20b")
        #expect((sent["body"] as? [String: String])?["name"] == "A & B")
        #expect(try Sure.decode(Data(#"{"required":false}"#.utf8)) == nil)
        #expect(throws: (any Error).self) { try Sure.decode(Data(#"{"required":true}"#.utf8)) }
    }
}
