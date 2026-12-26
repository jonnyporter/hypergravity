import Foundation
import Testing
@testable import Shared

private func makeToolCall(
    id: String = "tc1",
    name: String,
    argumentsJSON: String = "{}",
    status: ToolCallStatus = .running,
    output: String? = nil
) -> ToolCallItem {
    ToolCallItem(id: id, name: name, argumentsJSON: argumentsJSON, status: status, output: output)
}

private func jsonObject(_ value: some Encodable) throws -> [String: Any] {
    let data = try JSONEncoder().encode(value)
    let raw = try JSONSerialization.jsonObject(with: data)
    return try #require(raw as? [String: Any])
}

private func mirrorValues(of value: Any) -> [String] {
    Mirror(reflecting: value).children.map { "\($0.label ?? ""):\($0.value)" }
}

private struct RecordedRequest: Sendable {
    let method: String
    let path: String
    let queryItems: [URLQueryItem]
    let bodyData: Data?
    let timeout: TimeInterval

    func bodyObject() throws -> [String: Any] {
        let data = try #require(bodyData)
        let raw = try JSONSerialization.jsonObject(with: data)
        return try #require(raw as? [String: Any])
    }
}

private actor RecordingToolsSender: ToolsSender, ToolsHelper {
    private var nextResult: Result<Data, Error> = .success(Data("{}".utf8))
    private(set) var requests: [RecordedRequest] = []

    func setResponse(_ object: [String: Any]) throws {
        nextResult = .success(try JSONSerialization.data(withJSONObject: object))
    }

    func setError(_ error: Error) {
        nextResult = .failure(error)
    }

    func lastRequest() throws -> RecordedRequest {
        try #require(requests.last)
    }

    func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws -> Response {
        requests.append(RecordedRequest(method: method, path: path, queryItems: queryItems, bodyData: nil, timeout: timeout))
        let data = try nextResult.get()
        return try JSONDecoder().decode(Response.self, from: data)
    }

    func send<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        body: Body,
        timeout: TimeInterval
    ) async throws -> Response {
        let encoded = try JSONEncoder().encode(body)
        requests.append(RecordedRequest(method: method, path: path, queryItems: queryItems, bodyData: encoded, timeout: timeout))
        let data = try nextResult.get()
        return try JSONDecoder().decode(Response.self, from: data)
    }
}

struct ToolsStepWordsTests {
    // MARK: - StepWords for describe_tool, call_tool, and use_skill

    @Test func describeToolCoversArgumentsAndEndings() {
        let serverAndTool = makeToolCall(
            name: "describe_tool",
            argumentsJSON: #"{"server":"Linear","tool":"list_issues","query":"ignored"}"#,
            status: .running
        )
        let serverAndToolText = StepWords.describe(serverAndTool)
        #expect(serverAndToolText.words == "Checking tool")
        #expect(serverAndToolText.code == "list_issues")
        #expect(serverAndToolText.rest == " on Linear")
        #expect(serverAndToolText.plain == "Checking tool list_issues on Linear")

        let done = makeToolCall(name: "describe_tool", argumentsJSON: #"{"tool":"list_issues"}"#, status: .completed)
        #expect(StepWords.describe(done).plain == "Checked tool list_issues")

        let serverAndQuery = makeToolCall(
            name: "describe_tool",
            argumentsJSON: #"{"server":"Linear","query":"issue"}"#,
            status: .running
        )
        #expect(StepWords.describe(serverAndQuery).plain == "Checking tools for issue on Linear")

        let queryOnly = makeToolCall(name: "describe_tool", argumentsJSON: #"{"query":"issue"}"#, status: .completed)
        #expect(StepWords.describe(queryOnly).plain == "Checked tools for issue")

        let serverOnly = makeToolCall(name: "describe_tool", argumentsJSON: #"{"server":"Linear"}"#, status: .running)
        #expect(StepWords.describe(serverOnly).plain == "Checking tools on Linear")

        let empty = makeToolCall(name: "describe_tool", argumentsJSON: #"{"server":"  ","tool":""}"#, status: .running)
        #expect(StepWords.describe(empty).plain == "Checking tools")

        let malformed = makeToolCall(name: "describe_tool", argumentsJSON: "not-json", status: .error)
        let malformedText = StepWords.describe(malformed)
        #expect(malformedText.plain == "Couldn’t check tools")
        #expect(malformedText.isBad)

        let denied = makeToolCall(
            name: "describe_tool",
            argumentsJSON: #"{"server":"Linear","tool":"list_issues"}"#,
            status: .rejected
        )
        #expect(StepWords.describe(denied).plain == "Didn’t check tool list_issues on Linear, denied")

        let blocked = makeToolCall(
            name: "describe_tool",
            argumentsJSON: #"{"server":"Linear"}"#,
            status: .rejected,
            output: "Blocked in ask mode"
        )
        #expect(StepWords.describe(blocked).plain == "Didn’t check tools on Linear, not allowed")
    }

    @Test func callToolCoversArgumentsAndEndings() {
        let running = makeToolCall(
            name: "call_tool",
            argumentsJSON: #"{"server":"Linear","tool":"list_issues","arguments":{"limit":10}}"#,
            status: .running
        )
        let runningText = StepWords.describe(running)
        #expect(runningText.words == "Using")
        #expect(runningText.code == "list_issues")
        #expect(runningText.rest == " on Linear")
        #expect(runningText.plain == "Using list_issues on Linear")

        let completed = makeToolCall(
            name: "call_tool",
            argumentsJSON: #"{"server":"Linear","tool":"list_issues"}"#,
            status: .completed,
            output: "[]"
        )
        #expect(StepWords.describe(completed).plain == "Used list_issues on Linear")
        #expect(StepWords.hasDetails(completed))
        #expect(!StepWords.hasDetails(running))

        let toolOnly = makeToolCall(name: "call_tool", argumentsJSON: #"{"tool":"list_issues"}"#, status: .running)
        #expect(StepWords.describe(toolOnly).plain == "Using list_issues")

        let serverOnly = makeToolCall(name: "call_tool", argumentsJSON: #"{"server":"Linear"}"#, status: .running)
        #expect(StepWords.describe(serverOnly).plain == "Using a tool on Linear")

        let empty = makeToolCall(name: "call_tool", argumentsJSON: #"{"server":123,"tool":"  "}"#, status: .running)
        #expect(StepWords.describe(empty).plain == "Using a tool")

        let denied = makeToolCall(
            name: "call_tool",
            argumentsJSON: #"{"server":"Linear","tool":"create_issue"}"#,
            status: .rejected
        )
        #expect(StepWords.describe(denied).plain == "Didn’t use create_issue on Linear, denied")

        let stopped = makeToolCall(
            name: "call_tool",
            argumentsJSON: #"{"server":"Linear","tool":"create_issue"}"#,
            status: .rejected,
            output: "Cancelled by user"
        )
        #expect(StepWords.describe(stopped).plain == "Didn’t use create_issue on Linear, stopped")

        let failed = makeToolCall(
            name: "call_tool",
            argumentsJSON: #"{"server":"Linear","tool":"create_issue"}"#,
            status: .error,
            output: "Server returned 500"
        )
        let failedText = StepWords.describe(failed)
        #expect(failedText.plain == "Couldn’t use create_issue on Linear")
        #expect(failedText.isBad)

        let timedOut = makeToolCall(
            name: "call_tool",
            argumentsJSON: #"{"server":"Linear","tool":"create_issue"}"#,
            status: .error,
            output: "Command timed out after 30s"
        )
        #expect(StepWords.describe(timedOut).plain == "Couldn’t use create_issue on Linear, timed out")
    }

    @Test func useSkillCoversNamePathQueryAndEndings() {
        let load = makeToolCall(name: "use_skill", argumentsJSON: #"{"name":"swift-checks"}"#, status: .running)
        let loadText = StepWords.describe(load)
        #expect(loadText.words == "Loading skill")
        #expect(loadText.code == "swift-checks")
        #expect(loadText.plain == "Loading skill swift-checks")

        let skillMD = makeToolCall(
            name: "use_skill",
            argumentsJSON: #"{"name":"swift-checks","path":"./SKILL.md"}"#,
            status: .completed
        )
        #expect(StepWords.describe(skillMD).plain == "Loaded skill swift-checks")

        for nonFile in [".", "./", "dir/.", "/", "..", "../", "scripts/", "scripts/check.sh/"] {
            let call = makeToolCall(
                name: "use_skill",
                argumentsJSON: #"{"name":"swift-checks","path":"\#(nonFile)"}"#,
                status: .completed
            )
            #expect(StepWords.describe(call).plain == "Loaded skill swift-checks")
        }

        let unnamedDir = makeToolCall(name: "use_skill", argumentsJSON: #"{"path":"scripts/"}"#, status: .running)
        #expect(StepWords.describe(unnamedDir).plain == "Loading a skill")

        let script = makeToolCall(
            name: "use_skill",
            argumentsJSON: #"{"name":"swift-checks","path":"scripts/check.sh"}"#,
            status: .completed
        )
        let scriptText = StepWords.describe(script)
        #expect(scriptText.words == "Loaded")
        #expect(scriptText.code == "check.sh")
        #expect(scriptText.rest == " from swift-checks")
        #expect(scriptText.plain == "Loaded check.sh from swift-checks")

        let pathOnly = makeToolCall(name: "use_skill", argumentsJSON: #"{"path":"scripts/check.sh"}"#, status: .running)
        #expect(StepWords.describe(pathOnly).plain == "Loading check.sh from a skill")

        let queryOnly = makeToolCall(name: "use_skill", argumentsJSON: #"{"query":"deploy"}"#, status: .running)
        #expect(StepWords.describe(queryOnly).plain == "Searching skills for deploy")

        let queryDone = makeToolCall(name: "use_skill", argumentsJSON: #"{"query":"deploy"}"#, status: .completed)
        #expect(StepWords.describe(queryDone).plain == "Searched skills for deploy")

        let empty = makeToolCall(name: "use_skill", argumentsJSON: #"{"name":"  ","path":"."}"#, status: .running)
        #expect(StepWords.describe(empty).plain == "Loading a skill")

        let failed = makeToolCall(name: "use_skill", argumentsJSON: #"{"name":"swift-checks"}"#, status: .error)
        #expect(StepWords.describe(failed).plain == "Couldn’t load skill swift-checks")
        #expect(StepWords.describe(failed).isBad)

        // Skill paths live outside the project folder, so StepWords.spot must not link them.
        #expect(StepWords.spot(TranscriptStep(id: "s1", tools: [script])) == nil)
        #expect(StepWords.spot(TranscriptStep(id: "s2", tools: [load])) == nil)
    }

    @Test func lookGroupingIncludesDescribeToolAndUseSkillButNotCallTool() {
        #expect(StepWords.isLook("describe_tool"))
        #expect(StepWords.isLook("use_skill"))
        #expect(!StepWords.isLook("call_tool"))

        let step = TranscriptStep(id: "g1", tools: [
            makeToolCall(id: "1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .completed),
            makeToolCall(id: "2", name: "describe_tool", argumentsJSON: #"{"server":"Linear"}"#, status: .completed),
            makeToolCall(id: "3", name: "describe_tool", argumentsJSON: #"{"server":"GitHub"}"#, status: .completed),
            makeToolCall(id: "4", name: "use_skill", argumentsJSON: #"{"name":"swift-checks"}"#, status: .completed),
            makeToolCall(id: "5", name: "use_skill", argumentsJSON: #"{"name":"swift-checks","path":"scripts/run.sh"}"#, status: .completed),
            makeToolCall(id: "6", name: "use_skill", argumentsJSON: #"{"query":"deploy"}"#, status: .completed),
        ])
        #expect(StepWords.describe(step).plain == "Read 1 file, checked 2 tools, loaded 1 skill, searched skills")

        let unnamedFileAndQueries = TranscriptStep(id: "g1b", tools: [
            makeToolCall(id: "1", name: "read_file", argumentsJSON: #"{"path":"a.swift"}"#, status: .completed),
            makeToolCall(id: "2", name: "use_skill", argumentsJSON: #"{"path":"scripts/run.sh"}"#, status: .completed),
            makeToolCall(id: "3", name: "use_skill", argumentsJSON: #"{"query":"deploy"}"#, status: .completed),
            makeToolCall(id: "4", name: "use_skill", argumentsJSON: #"{"query":"test"}"#, status: .completed),
        ])
        #expect(StepWords.describe(unnamedFileAndQueries).plain == "Read 1 file, loaded 1 skill file, searched skills 2 times")

        let withDenied = TranscriptStep(id: "g2", tools: [
            makeToolCall(id: "1", name: "describe_tool", argumentsJSON: #"{"server":"Linear"}"#, status: .completed),
            makeToolCall(id: "2", name: "use_skill", argumentsJSON: #"{"name":"swift-checks"}"#, status: .rejected),
        ])
        #expect(StepWords.describe(withDenied).plain == "Checked 1 tool, 1 denied")

        let allDenied = TranscriptStep(id: "g3", tools: [
            makeToolCall(id: "1", name: "describe_tool", argumentsJSON: #"{"server":"Linear","tool":"list_issues"}"#, status: .rejected),
            makeToolCall(id: "2", name: "describe_tool", argumentsJSON: #"{"server":"GitHub","tool":"list_prs"}"#, status: .rejected),
        ])
        #expect(StepWords.describe(allDenied).plain == "Didn’t check tool list_issues on Linear and 1 more, denied")

        let allStopped = TranscriptStep(id: "g4", tools: [
            makeToolCall(id: "1", name: "use_skill", argumentsJSON: #"{"name":"swift-checks","path":"scripts/check.sh"}"#, status: .rejected, output: "Interrupted"),
            makeToolCall(id: "2", name: "describe_tool", argumentsJSON: #"{"server":"Linear"}"#, status: .rejected, output: "Cancelled"),
        ])
        #expect(StepWords.describe(allStopped).plain == "Didn’t load check.sh from swift-checks and 1 more, stopped")

        let allFailed = TranscriptStep(id: "g5", tools: [
            makeToolCall(id: "1", name: "describe_tool", argumentsJSON: #"{"server":"Linear","tool":"list_issues"}"#, status: .error),
            makeToolCall(id: "2", name: "describe_tool", argumentsJSON: #"{"server":"GitHub","tool":"list_prs"}"#, status: .error),
        ])
        #expect(StepWords.describe(allFailed).plain == "Couldn’t check tool list_issues on Linear and 1 more")

        let mixedEndings = TranscriptStep(id: "g6", tools: [
            makeToolCall(id: "1", name: "describe_tool", argumentsJSON: #"{"server":"Linear","tool":"list_issues"}"#, status: .rejected),
            makeToolCall(id: "2", name: "describe_tool", argumentsJSON: #"{"server":"GitHub"}"#, status: .rejected, output: "Interrupted"),
        ])
        #expect(StepWords.describe(mixedEndings).plain == "Didn’t check tool list_issues on Linear and 1 more, 1 denied, 1 stopped")
    }

    // MARK: - ToolsCalls paths, payloads, secrets, and decoding

    @Test func toolsPathsEncodeOnceAndRejectTraversalSegments() throws {
        func encoded(_ path: String) -> String? {
            var parts = URLComponents()
            parts.path = path
            return parts.percentEncodedPath
        }
        #expect(encoded(try ToolsPath.server("srv a%b")) == "/api/tools/servers/srv%20a%25b")
        #expect(encoded(try ToolsPath.serverStop("srv_1")) == "/api/tools/servers/srv_1/stop")
        #expect(encoded(try ToolsPath.serverRetry("srv_1")) == "/api/tools/servers/srv_1/retry")
        #expect(encoded(try ToolsPath.serverSecret("srv_1")) == "/api/tools/servers/srv_1/secret")
        #expect(encoded(try ToolsPath.serverSignIn("srv_1")) == "/api/tools/servers/srv_1/sign-in")
        #expect(encoded(try ToolsPath.skill("sk?1#2")) == "/api/tools/skills/sk%3F1%232")
        #expect(encoded(try ToolsPath.skillReveal("sk_1")) == "/api/tools/skills/sk_1/reveal")
        #expect(encoded(try ToolsPath.resetCare(sessionID: "sess_1")) == "/api/sessions/sess_1/reset-care")

        for invalid in ["", ".", "..", "a/b", "a\\b"] {
            #expect(throws: APIError.self) { _ = try ToolsPath.server(invalid) }
            #expect(throws: APIError.self) { _ = try ToolsPath.skill(invalid) }
            #expect(throws: APIError.self) { _ = try ToolsPath.resetCare(sessionID: invalid) }
        }
    }

    @Test func requestBodiesEncodeOnlySetFieldsSkipUnknownEnumsClearNullAndRedactSecrets() throws {
        let webPatch = try jsonObject(ToolsWebUpdate(enabled: true, provider: .custom, customURL: "https://search.example.com"))
        #expect(webPatch.count == 3)
        #expect(webPatch["enabled"] as? Bool == true)
        #expect(webPatch["provider"] as? String == "custom")
        #expect(webPatch["custom_url"] as? String == "https://search.example.com")

        let webUnknown = try jsonObject(ToolsWebUpdate(enabled: true, provider: .unknown, clearCustomURL: true))
        #expect(webUnknown.count == 2)
        #expect(webUnknown["enabled"] as? Bool == true)
        #expect(webUnknown["provider"] == nil)
        #expect(webUnknown["custom_url"] is NSNull)

        let saveWebKey = WebSecretRequest.save("super-secret-web-key")
        let saveWebJSON = try jsonObject(saveWebKey)
        #expect(saveWebJSON.count == 1)
        #expect(saveWebJSON["key"] as? String == "super-secret-web-key")
        #expect(!String(describing: saveWebKey).contains("super-secret-web-key"))
        #expect(!String(reflecting: saveWebKey).contains("super-secret-web-key"))
        #expect(!mirrorValues(of: saveWebKey).joined(separator: " ").contains("super-secret-web-key"))

        let clearWebJSON = try jsonObject(WebSecretRequest.clear)
        #expect(clearWebJSON.count == 1)
        #expect(clearWebJSON["clear"] as? Bool == true)
        #expect(mirrorValues(of: WebSecretRequest.clear) == ["clear:true"])

        let createJSON = try jsonObject(ToolServerCreate(
            name: "Linear",
            transport: .http,
            url: "https://mcp.linear.app/mcp",
            authKind: .oauth,
            scope: .global,
            timeoutSeconds: 30
        ))
        #expect(createJSON.count == 6)
        #expect(createJSON["auth_kind"] as? String == "oauth")
        #expect(createJSON["timeout_seconds"] as? Int == 30)

        let createUnknownOptionals = try jsonObject(ToolServerCreate(
            name: "Other",
            transport: .http,
            authKind: .unknown,
            scope: .unknown
        ))
        #expect(createUnknownOptionals.count == 2)
        #expect(createUnknownOptionals["auth_kind"] == nil)
        #expect(createUnknownOptionals["scope"] == nil)

        #expect(throws: EncodingError.self) {
            _ = try JSONEncoder().encode(ToolServerCreate(name: "Future", transport: .unknown))
        }

        let patchJSON = try jsonObject(ToolServerUpdate(
            enabled: false,
            clearHeaderName: true,
            authKind: .unknown,
            scope: .unknown,
            toolPolicies: ["list_issues": ToolPolicyUpdate(mode: .allow)]
        ))
        #expect(patchJSON.count == 3)
        #expect(patchJSON["enabled"] as? Bool == false)
        #expect(patchJSON["header_name"] is NSNull)
        #expect(patchJSON["auth_kind"] == nil)
        #expect(patchJSON["scope"] == nil)
        let policies = try #require(patchJSON["tool_policies"] as? [String: [String: String]])
        #expect(policies == ["list_issues": ["mode": "allow"]])

        let headerSecret = ToolServerSecretRequest.header("Authorization", value: "Bearer top-secret")
        let headerJSON = try jsonObject(headerSecret)
        #expect(headerJSON["header"] as? String == "Authorization")
        #expect(headerJSON["value"] as? String == "Bearer top-secret")
        #expect(!String(describing: headerSecret).contains("top-secret"))
        #expect(!String(reflecting: headerSecret).contains("top-secret"))
        #expect(!mirrorValues(of: headerSecret).joined(separator: " ").contains("top-secret"))

        let envSecret = ToolServerSecretRequest.env(["API_TOKEN": "env-secret-value"])
        let envJSON = try jsonObject(envSecret)
        #expect(envJSON["env"] as? [String: String] == ["API_TOKEN": "env-secret-value"])
        #expect(!String(describing: envSecret).contains("env-secret-value"))
        #expect(!String(reflecting: envSecret).contains("env-secret-value"))
        #expect(!mirrorValues(of: envSecret).joined(separator: " ").contains("env-secret-value"))
        #expect(mirrorValues(of: envSecret) == ["envKeys:[\"API_TOKEN\"]"])

        let skillPatch = try jsonObject(ToolSkillUpdate(isHidden: true, scope: .unknown))
        #expect(skillPatch.count == 1)
        #expect(skillPatch["is_hidden"] as? Bool == true)
        #expect(skillPatch["scope"] == nil)
    }

    @Test func responseBodiesDecodeAllShapesAndRejectEmptySignIn() throws {
        #expect(try Made.decode(WebSecretResponse.self, ["has_secret": true]).hasSecret)
        #expect(!(try Made.decode(WebSecretResponse.self, [:]).hasSecret))

        #expect(try Made.decode(DeleteToolServerResponse.self, ["deleted": true]).deleted)
        #expect(!(try Made.decode(DeleteToolServerResponse.self, [:]).deleted))

        let secret = try Made.decode(ToolServerSecretResponse.self, [
            "has_secret": true,
            "secret_names": ["API_TOKEN", 42, NSNull()],
        ])
        #expect(secret.hasSecret)
        #expect(secret.secretNames == ["API_TOKEN"])

        let bareSignIn = try Made.decode(ToolServerSignInResponse.self, [
            "state": "waiting",
            "link": "https://example.com/oauth",
            "line": "Waiting for sign-in",
        ])
        #expect(bareSignIn.server == nil)
        #expect(bareSignIn.signIn?.state == "waiting")
        #expect(bareSignIn.signIn?.link == "https://example.com/oauth")

        let badCodeSignIn = try Made.decode(ToolServerSignInResponse.self, [
            "state": "waiting",
            "link": "https://linear.app/oauth",
            "line": "Waiting for sign-in",
            "code": 123456,
        ])
        #expect(badCodeSignIn.server == nil)
        #expect(badCodeSignIn.signIn?.state == "waiting")
        #expect(badCodeSignIn.signIn?.link == "https://linear.app/oauth")
        #expect(badCodeSignIn.signIn?.line == "Waiting for sign-in")
        #expect(badCodeSignIn.signIn?.code == nil)

        let wrappedSignIn = try Made.decode(ToolServerSignInResponse.self, [
            "sign_in": [
                "state": "waiting",
                "link": "https://linear.app/oauth",
                "line": "Waiting for sign-in",
            ],
        ])
        #expect(wrappedSignIn.server == nil)
        #expect(wrappedSignIn.signIn?.state == "waiting")
        #expect(wrappedSignIn.signIn?.link == "https://linear.app/oauth")

        let serverSignIn = try Made.decode(ToolServerSignInResponse.self, [
            "id": "srv_linear",
            "name": "Linear",
            "state": "signing_in",
            "sign_in": [
                "state": "waiting",
                "link": "https://linear.app/oauth",
                "line": "Waiting for sign-in",
                "code": 999,
            ],
        ])
        #expect(serverSignIn.server?.id == "srv_linear")
        #expect(serverSignIn.server?.state == .signingIn)
        #expect(serverSignIn.signIn?.link == "https://linear.app/oauth")
        #expect(serverSignIn.signIn?.code == nil)

        #expect(throws: DecodingError.self) {
            _ = try Made.decode(ToolServerSignInResponse.self, [:])
        }
        #expect(throws: DecodingError.self) {
            _ = try Made.decode(ToolServerSignInResponse.self, ["state": ""])
        }

        #expect(try Made.decode(SkillFolderResponse.self, ["looking": true]).looking)
        #expect(!(try Made.decode(SkillFolderResponse.self, [:]).looking))
    }

    @Test func allToolsHelperMethodsBuildExpectedMethodPathQueryAndBody() async throws {
        let sender = RecordingToolsSender()

        try await sender.setResponse(["is_looking": false])
        _ = try await sender.fetchTools()
        var req = try await sender.lastRequest()
        #expect(req.method == "GET")
        #expect(req.path == "/api/tools")
        #expect(req.queryItems.isEmpty)

        _ = try await sender.fetchTools(project: "/work/app")
        req = try await sender.lastRequest()
        #expect(req.method == "GET")
        #expect(req.path == "/api/tools")
        #expect(req.queryItems == [URLQueryItem(name: "project", value: "/work/app")])

        _ = try await sender.fetchTools(project: "")
        req = try await sender.lastRequest()
        #expect(req.queryItems.isEmpty)

        try await sender.setResponse(["enabled": true, "provider": "duckduckgo"])
        _ = try await sender.updateWeb(ToolsWebUpdate(enabled: true))
        req = try await sender.lastRequest()
        #expect(req.method == "PATCH")
        #expect(req.path == "/api/tools/web")
        #expect(try req.bodyObject()["enabled"] as? Bool == true)

        try await sender.setResponse(["has_secret": true])
        _ = try await sender.updateWebSecret(.save("web-key"))
        req = try await sender.lastRequest()
        #expect(req.method == "POST")
        #expect(req.path == "/api/tools/web/secret")
        #expect(try req.bodyObject()["key"] as? String == "web-key")

        try await sender.setResponse(["id": "srv_1", "name": "Linear"])
        _ = try await sender.fetchToolServer(id: "srv_1")
        req = try await sender.lastRequest()
        #expect(req.method == "GET")
        #expect(req.path == "/api/tools/servers/srv_1")
        #expect(req.bodyData == nil)

        _ = try await sender.createToolServer(ToolServerCreate(name: "Linear", transport: .http, url: "https://mcp.linear.app/mcp"))
        req = try await sender.lastRequest()
        #expect(req.method == "POST")
        #expect(req.path == "/api/tools/servers")
        #expect(try req.bodyObject()["name"] as? String == "Linear")

        _ = try await sender.updateToolServer(id: "srv_1", ToolServerUpdate(enabled: false))
        req = try await sender.lastRequest()
        #expect(req.method == "PATCH")
        #expect(req.path == "/api/tools/servers/srv_1")
        #expect(try req.bodyObject()["enabled"] as? Bool == false)

        try await sender.setResponse(["deleted": true])
        #expect(try await sender.deleteToolServer(id: "srv_1").deleted)
        req = try await sender.lastRequest()
        #expect(req.method == "DELETE")
        #expect(req.path == "/api/tools/servers/srv_1")

        try await sender.setResponse(["id": "srv_1", "state": "stopped"])
        _ = try await sender.stopToolServer(id: "srv_1")
        req = try await sender.lastRequest()
        #expect(req.method == "POST")
        #expect(req.path == "/api/tools/servers/srv_1/stop")

        try await sender.setResponse(["id": "srv_1", "state": "connecting"])
        _ = try await sender.retryToolServer(id: "srv_1")
        req = try await sender.lastRequest()
        #expect(req.method == "POST")
        #expect(req.path == "/api/tools/servers/srv_1/retry")

        try await sender.setResponse(["has_secret": true, "secret_names": ["Authorization"]])
        _ = try await sender.saveToolServerSecret(id: "srv_1", .header("Authorization", value: "Bearer abc"))
        req = try await sender.lastRequest()
        #expect(req.method == "POST")
        #expect(req.path == "/api/tools/servers/srv_1/secret")
        #expect(try req.bodyObject()["header"] as? String == "Authorization")

        try await sender.setResponse(["state": "waiting", "link": "https://linear.app/oauth"])
        let signIn = try await sender.signInToolServer(id: "srv_1")
        req = try await sender.lastRequest()
        #expect(req.method == "POST")
        #expect(req.path == "/api/tools/servers/srv_1/sign-in")
        #expect(signIn.signIn?.state == "waiting")

        try await sender.setResponse(["id": "srv_1", "state": "sign_in_needed"])
        _ = try await sender.cancelToolServerSignIn(id: "srv_1")
        req = try await sender.lastRequest()
        #expect(req.method == "DELETE")
        #expect(req.path == "/api/tools/servers/srv_1/sign-in")

        try await sender.setResponse(["id": "sk_1", "name": "swift-checks"])
        _ = try await sender.fetchToolSkill(id: "sk_1")
        req = try await sender.lastRequest()
        #expect(req.method == "GET")
        #expect(req.path == "/api/tools/skills/sk_1")

        _ = try await sender.updateToolSkill(id: "sk_1", ToolSkillUpdate(enabled: false))
        req = try await sender.lastRequest()
        #expect(req.method == "PATCH")
        #expect(req.path == "/api/tools/skills/sk_1")
        #expect(try req.bodyObject()["enabled"] as? Bool == false)

        try await sender.setResponse(["looking": true])
        #expect(try await sender.addSkillFolder(path: "/Users/me/skills").looking)
        req = try await sender.lastRequest()
        #expect(req.method == "POST")
        #expect(req.path == "/api/tools/skill-folders")
        #expect(try req.bodyObject()["path"] as? String == "/Users/me/skills")

        #expect(try await sender.removeSkillFolder(path: "/Users/me/skills").looking)
        req = try await sender.lastRequest()
        #expect(req.method == "DELETE")
        #expect(req.path == "/api/tools/skill-folders")
        #expect(try req.bodyObject()["path"] as? String == "/Users/me/skills")

        try await sender.setResponse([:])
        try await sender.revealToolSkill(id: "sk_1")
        req = try await sender.lastRequest()
        #expect(req.method == "POST")
        #expect(req.path == "/api/tools/skills/sk_1/reveal")

        try await sender.setResponse([
            "work": ["state": "ready", "why": "checked", "line": "34 checks passed", "outside_read": []],
        ])
        let reset = try await sender.resetCare(sessionID: "sess_1")
        req = try await sender.lastRequest()
        #expect(req.method == "POST")
        #expect(req.path == "/api/sessions/sess_1/reset-care")
        #expect(reset?.outsideRead == [])
    }

    @Test func fetchToolsStatusHidesToolsOnlyOnMissingRoute404() async throws {
        let sender = RecordingToolsSender()
        await sender.setError(APIError.serverError(statusCode: 404, message: "Not Found"))
        #expect(try await sender.fetchToolsStatus() == ToolsSnapshotResult(snapshot: nil, isSupported: false))

        await sender.setError(APIError.serverError(statusCode: 404, message: ""))
        #expect(try await sender.fetchToolsStatus() == ToolsSnapshotResult(snapshot: nil, isSupported: false))

        await sender.setError(APIError.serverError(statusCode: 404, message: "Project not found."))
        await #expect(throws: APIError.self) {
            _ = try await sender.fetchToolsStatus(project: "/missing")
        }

        try await sender.setResponse(["is_looking": false])
        #expect(try await sender.fetchToolsStatus(project: "/work/app") == ToolsSnapshotResult(snapshot: ToolsSnapshot(), isSupported: true))

        await sender.setError(APIError.serverError(statusCode: 500, message: "Failed"))
        await #expect(throws: APIError.self) {
            _ = try await sender.fetchToolsStatus()
        }
    }

    // MARK: - Copy.Tools drafts

    @Test func copyToolsDraftsFormatAndAvoidDashesAndExclamationMarks() {
        #expect(Copy.Tools.serversActive(3) == "3 active")
        #expect(Copy.Tools.serversNeedSignIn(1) == "1 needs sign-in")
        #expect(Copy.Tools.serversNeedSignIn(2) == "2 need sign-in")
        #expect(Copy.Tools.tooManyTools(82) == "This server lists 82 tools. Choose up to 64 to keep conversation length small.")
        #expect(Copy.Tools.agentCoverage(3) == "Used by 3 of 4 agents")
        #expect(Copy.Tools.removeServerTitle("Linear") == "Remove Linear server?")
        #expect(Copy.Tools.showAll(200) == "Show all 200")
        #expect(Copy.Tools.approveSearch("swift actors") == "Waiting to search the web for “swift actors”")
        #expect(Copy.Tools.approveFetch("docs.rs/tokio") == "Waiting to read docs.rs/tokio")
        #expect(Copy.Tools.approveTool("list_issues", on: "Linear") == "Waiting to run `list_issues` on Linear")
        #expect(Copy.Tools.outsideReadNotice("docs.rs") == "Read outside text from docs.rs. New commands and sends ask first, even in Auto.")
        #expect(Copy.Tools.outsideReadNotice("docs.rs", moreCount: -1) == "Read outside text from docs.rs. New commands and sends ask first, even in Auto.")
        #expect(Copy.Tools.outsideReadNotice("docs.rs", moreCount: 2) == "Read outside text from docs.rs and 2 more. New commands and sends ask first, even in Auto.")
        #expect(Copy.Tools.serverFailed("GitHub") == "GitHub couldn’t start. Other servers still work.")

        let all = [
            Copy.Tools.title, Copy.Tools.back, Copy.Tools.searchPlaceholder, Copy.Tools.searchLabel,
            Copy.Tools.noMatch, Copy.Tools.addServer, Copy.Tools.tryAgain,
            Copy.Tools.webHeading, Copy.Tools.webTitle, Copy.Tools.webNote, Copy.Tools.webNotePhone,
            Copy.Tools.provider, Copy.Tools.providerDuckDuckGo, Copy.Tools.providerCustom, Copy.Tools.providerChange,
            Copy.Tools.allowedDomains, Copy.Tools.allowedDomainsEmpty, Copy.Tools.allowedDomainsEdit,
            Copy.Tools.blockedDomains, Copy.Tools.originChangeWarning,
            Copy.Tools.serversHeading, Copy.Tools.serversEmpty,
            Copy.Tools.serversActive(2), Copy.Tools.serversNeedSignIn(1),
            Copy.Tools.stateReady, Copy.Tools.stateConnecting, Copy.Tools.stateSigningIn,
            Copy.Tools.stateSignInNeeded, Copy.Tools.stateOff, Copy.Tools.stateStopped,
            Copy.Tools.stateFailed, Copy.Tools.stateTooManyTools,
            Copy.Tools.stdioWarning, Copy.Tools.claimsReadOnly, Copy.Tools.schemaChanged,
            Copy.Tools.tooManyTools(82), Copy.Tools.agentCoverage(3),
            Copy.Tools.signIn, Copy.Tools.signInFailed, Copy.Tools.cancel, Copy.Tools.save,
            Copy.Tools.add, Copy.Tools.stop, Copy.Tools.retry, Copy.Tools.remove,
            Copy.Tools.trustAsk, Copy.Tools.trustAllow, Copy.Tools.trustBlocked,
            Copy.Tools.removeServerTitle("Linear"), Copy.Tools.removeServerNote,
            Copy.Tools.skillsHeading, Copy.Tools.skillsEmpty, Copy.Tools.addFolder, Copy.Tools.forgetFolder,
            Copy.Tools.enable, Copy.Tools.hide, Copy.Tools.revealInFinder,
            Copy.Tools.showAll(200), Copy.Tools.showFewer,
            Copy.Tools.cueCommands, Copy.Tools.cueNetwork, Copy.Tools.cueOutsideFiles,
            Copy.Tools.skillUnseenWarning, Copy.Tools.skillShadowed,
            Copy.Tools.looking, Copy.Tools.finishOnMac,
            Copy.Tools.approveSearch("swift actors"), Copy.Tools.approveFetch("docs.rs/tokio"),
            Copy.Tools.approveTool("list_issues", on: "Linear"),
            Copy.Tools.outsideReadNotice("docs.rs"), Copy.Tools.outsideReadNotice("docs.rs", moreCount: -1),
            Copy.Tools.outsideReadNotice("docs.rs", moreCount: 2),
            Copy.Tools.outsideReadExternalNote,
            Copy.Tools.resetCare, Copy.Tools.resetCareTitle, Copy.Tools.resetCareNote,
            Copy.Tools.webDisabled, Copy.Tools.updateMac, Copy.Tools.serverFailed("GitHub"),
        ]
        for text in all {
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
        }
    }
}
