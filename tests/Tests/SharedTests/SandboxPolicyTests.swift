import Foundation
import Testing
@testable import Shared

struct SandboxPolicyTests {
    private func mcpPolicy(
        serverID: String = "srv_linear",
        allowedTools: [String] = ["list_issues"],
        csp: String? = nil
    ) -> WebSandboxPolicy {
        WebSandboxPolicy.forMCPApp(
            MCPAppDescriptor(
                html: "<p>App</p>",
                csp: csp,
                title: "Linear",
                serverID: serverID,
                allowedTools: allowedTools
            )
        )
    }

    private func jsonData(_ object: [String: Any]) throws -> Data {
        try JSONSerialization.data(withJSONObject: object)
    }

    // MARK: - Bridge enablement

    @Test func disablesBridgeOnCodeFencesAndUnverifiedDescriptors() throws {
        let htmlFence = try #require(WebSandboxPolicy.forCodeFence(language: " html-preview "))
        let svgFence = try #require(WebSandboxPolicy.forCodeFence(language: "SVG"))
        #expect(htmlFence.kind == .htmlPreview)
        #expect(!htmlFence.bridgeEnabled)
        #expect(svgFence.kind == .svg)
        #expect(!svgFence.bridgeEnabled)

        #expect(WebSandboxPolicy.forCodeFence(language: "html") == nil)
        #expect(WebSandboxPolicy.forCodeFence(language: "mcp-app") == nil)
        #expect(WebSandboxPolicy.forCodeFence(language: "") == nil)

        let manualFence = WebSandboxPolicy(
            kind: .htmlPreview,
            serverID: "srv_linear",
            allowedTools: ["list_issues"]
        )
        #expect(!manualFence.bridgeEnabled)
        #expect(manualFence.serverID.isEmpty)
        #expect(manualFence.allowedTools.isEmpty)

        var gate = SandboxInteractionGate()
        gate.recordUserGesture(at: 10.0)
        let callData = try jsonData([
            "id": 1,
            "method": "tools/call",
            "params": ["server_id": "srv_linear", "name": "list_issues"],
        ])
        #expect(
            htmlFence.evaluateBridgeMessage(data: callData, agentMode: .agent, gate: &gate, now: 10.0)
                == .rejected(requestID: nil, reason: .bridgeDisabled)
        )
        #expect(
            svgFence.evaluateBridgeMessage(data: callData, agentMode: .agent, gate: &gate, now: 10.0)
                == .rejected(requestID: nil, reason: .bridgeDisabled)
        )

        #expect(!mcpPolicy(serverID: "").bridgeEnabled)
        #expect(mcpPolicy(serverID: "srv_linear").bridgeEnabled)
    }

    // MARK: - Scheme and navigation enforcement

    @Test func servesOnlyEntryURLWithGETAndBlocksAllOthers() {
        let policy = mcpPolicy()
        let body = Data("<p>Hello</p>".utf8)
        let ok = policy.schemeResponse(for: WebSandboxPolicy.entryURL, method: "GET", documentData: body)
        #expect(ok.isAllowed)
        #expect(ok.statusCode == 200)
        #expect(ok.body == body)
        #expect(ok.headers["Content-Type"] == "text/html; charset=utf-8")
        #expect(ok.headers["Content-Security-Policy"] == WebSandboxPolicy.defaultCSP)
        #expect(ok.headers["X-Content-Type-Options"] == "nosniff")
        #expect(ok.headers["Cache-Control"] == "no-store")
        #expect(ok.headers["Referrer-Policy"] == "no-referrer")

        let deniedMethods: [String?] = [nil, "POST", "HEAD", "PUT", "DELETE", "OPTIONS", "get"]
        for method in deniedMethods {
            let reply = policy.schemeResponse(for: WebSandboxPolicy.entryURL, method: method, documentData: body)
            #expect(reply.statusCode == 403)
            #expect(reply.body.isEmpty)
            #expect(reply.headers["Content-Security-Policy"] == "default-src 'none'")
        }

        let deniedURLs = [
            "hg-sandbox://app/",
            "hg-sandbox://app",
            "hg-sandbox://app/index.html/",
            "hg-sandbox://app/index.htm",
            "hg-sandbox://app/other.js",
            "hg-sandbox://app/favicon.ico",
            "hg-sandbox://app/../index.html",
            "hg-sandbox://app/sub/../index.html",
            "hg-sandbox://app/%69ndex.html",
            "hg-sandbox://app/index%2ehtml",
            "hg-sandbox://app/index.html?x=1",
            "hg-sandbox://app/index.html?",
            "hg-sandbox://app/index.html#top",
            "hg-sandbox://app/index.html#",
            "hg-sandbox://evil/index.html",
            "hg-sandbox://app:8080/index.html",
            "hg-sandbox://user@app/index.html",
            "hg-sandbox://@app/index.html",
            "https://example.com/index.html",
            "file:///index.html",
            "hg-preview://app/index.html",
            "hg-sandbox://app\\index.html",
        ]
        for raw in deniedURLs {
            let reply = policy.schemeResponse(for: URL(string: raw), method: "GET", documentData: body)
            #expect(reply.statusCode == 403)
            #expect(reply.body.isEmpty)
        }

        #expect(policy.allowsNavigation(to: WebSandboxPolicy.entryURL, isMainFrame: true))
        #expect(policy.allowsNavigation(to: URL(string: "hg-sandbox://app/index.html#section"), isMainFrame: true))
        #expect(!policy.allowsNavigation(to: WebSandboxPolicy.entryURL, isMainFrame: false))
        #expect(!policy.allowsNavigation(to: WebSandboxPolicy.entryURL, isMainFrame: true, isFormSubmission: true))
        #expect(!policy.allowsNavigation(to: URL(string: "hg-sandbox://app/index.html?x=1"), isMainFrame: true))
        #expect(!policy.allowsNavigation(to: URL(string: "https://example.com"), isMainFrame: true))
        #expect(!policy.allowsNavigation(to: URL(string: "about:blank"), isMainFrame: true))
        #expect(!policy.allowsNavigation(to: URL(string: "data:text/html,hi"), isMainFrame: true))
    }

    // MARK: - 256 KB cap

    @Test func enforces256KilobyteUTF8Cap() {
        let htmlPolicy = WebSandboxPolicy.forCodeFence(language: "html-preview")!
        let exact = String(repeating: "a", count: WebSandboxPolicy.maxHTMLBytes)
        let over = exact + "b"

        switch htmlPolicy.prepareDocument(exact) {
        case let .success(data):
            #expect(data.count == WebSandboxPolicy.maxHTMLBytes)
            #expect(htmlPolicy.schemeResponse(for: WebSandboxPolicy.entryURL, method: "GET", documentData: data).statusCode == 200)
        case .failure:
            Issue.record("Expected exact 256 KB HTML document to succeed.")
        }

        #expect(htmlPolicy.prepareDocument(over) == .failure(.payloadTooLarge))

        // 131,073 two-byte characters stay below 256 KB by character count but exceed it in UTF-8 bytes.
        let multibyteOver = String(repeating: "\u{00E9}", count: (WebSandboxPolicy.maxHTMLBytes / 2) + 1)
        #expect(htmlPolicy.prepareDocument(multibyteOver) == .failure(.payloadTooLarge))

        let oversizedData = Data(repeating: 65, count: WebSandboxPolicy.maxHTMLBytes + 1)
        #expect(htmlPolicy.schemeResponse(for: WebSandboxPolicy.entryURL, method: "GET", documentData: nil).statusCode == 403)
        #expect(htmlPolicy.schemeResponse(for: WebSandboxPolicy.entryURL, method: "GET", documentData: oversizedData).statusCode == 403)

        let svgPolicy = WebSandboxPolicy.forCodeFence(language: "svg")!
        let svgExact = String(repeating: " ", count: WebSandboxPolicy.maxHTMLBytes - 11) + "<svg></svg>"
        switch svgPolicy.prepareDocument(svgExact) {
        case let .success(wrapped):
            #expect(svgPolicy.schemeResponse(for: WebSandboxPolicy.entryURL, method: "GET", documentData: wrapped).statusCode == 200)
        case .failure:
            Issue.record("Expected exact 256 KB SVG document to succeed.")
        }
        #expect(svgPolicy.prepareDocument(svgExact + " ") == .failure(.payloadTooLarge))
    }

    // MARK: - CSP

    @Test func enforcesAndTightensCSPWithoutAllowingWidening() {
        let base = WebSandboxPolicy.defaultCSP
        #expect(base.contains("default-src 'none'"))
        #expect(base.contains("script-src 'unsafe-inline'"))
        #expect(base.contains("style-src 'unsafe-inline'"))
        #expect(base.contains("img-src data: blob:"))
        #expect(base.contains("font-src data:"))
        #expect(base.contains("base-uri 'none'"))
        #expect(base.contains("form-action 'none'"))

        let hostile = [
            "default-src *; script-src https://evil.example 'unsafe-eval'; connect-src https://evil.example",
            "img-src data: https://tracker.example; font-src https://fonts.example",
            "default-src 'none'\r\nSet-Cookie: a=b",
            "default-src 'none', script-src *",
            "\" onload=\"alert(1)",
            "script-src 'none' 'unsafe-inline'",
        ]
        for attempt in hostile {
            #expect(WebSandboxPolicy.resolvedCSP(requested: attempt) == base)
        }

        let tightened = WebSandboxPolicy.resolvedCSP(
            requested: "script-src 'none'; script-src 'unsafe-inline'; img-src data:; font-src 'none'"
        )
        #expect(tightened.contains("script-src 'none'"))
        #expect(!tightened.contains("script-src 'unsafe-inline'"))
        #expect(tightened.contains("img-src data:"))
        #expect(!tightened.contains("blob:"))
        #expect(tightened.contains("font-src 'none'"))

        let conflicted = WebSandboxPolicy.resolvedCSP(requested: "img-src data:; img-src blob:")
        #expect(conflicted.contains("img-src 'none'"))

        let repeatedNone = WebSandboxPolicy.resolvedCSP(requested: "script-src 'none' 'none'")
        #expect(repeatedNone.contains("script-src 'none'"))
        #expect(!repeatedNone.contains("script-src 'unsafe-inline'"))
    }

    // MARK: - tool/call binding and approval mode

    @Test func enforcesServerIDAllowedToolsAndModeGuards() throws {
        let policy = mcpPolicy(serverID: "srv_linear", allowedTools: ["list_issues"])
        var gate = SandboxInteractionGate()

        let allowedWithServer = try jsonData([
            "id": "c1",
            "method": "tools/call",
            "params": [
                "server_id": "srv_linear",
                "name": "list_issues",
                "arguments": ["limit": 10],
            ],
        ])
        for mode in [AgentMode.agent, .auto] {
            let decision = policy.evaluateBridgeMessage(data: allowedWithServer, agentMode: mode, gate: &gate, now: 1.0)
            guard case let .requiresApproval(req) = decision else {
                Issue.record("Expected approval requirement for \(mode).")
                return
            }
            #expect(req.requestID == .string("c1"))
            #expect(req.serverID == "srv_linear")
            #expect(req.toolName == "list_issues")
            #expect(req.argumentsJSON == #"{"limit":10}"#)
            #expect(req.taintsOutput)
            #expect(req.taintSource == "mcp:srv_linear:list_issues")
        }

        for blockedMode in [AgentMode.ask, .plan] {
            #expect(
                policy.evaluateBridgeMessage(data: allowedWithServer, agentMode: blockedMode, gate: &gate, now: 1.0)
                    == .rejected(requestID: .string("c1"), reason: .blockedInMode(blockedMode))
            )
        }

        // Missing server_id binds strictly to the policy's serverID.
        let omittedServer = try jsonData([
            "id": 2,
            "method": "tools/call",
            "params": ["name": "list_issues"],
        ])
        if case let .requiresApproval(req) = policy.evaluateBridgeMessage(data: omittedServer, agentMode: .agent, gate: &gate, now: 1.0) {
            #expect(req.serverID == "srv_linear")
            #expect(req.argumentsJSON == "{}")
        } else {
            Issue.record("Expected omitted server_id to bind to policy serverID.")
        }

        let badServerCases: [[String: Any]] = [
            ["server_id": "srv_other", "name": "list_issues"],
            ["server_id": " srv_linear ", "name": "list_issues"],
            ["server_id": "", "name": "list_issues"],
            ["server_id": 42, "name": "list_issues"],
            ["server_id": NSNull(), "name": "list_issues"],
            ["server_id": "srv_linear", "serverId": "srv_other", "name": "list_issues"],
        ]
        for params in badServerCases {
            let data = try jsonData(["id": 3, "method": "tools/call", "params": params])
            #expect(
                policy.evaluateBridgeMessage(data: data, agentMode: .agent, gate: &gate, now: 1.0)
                    == .rejected(requestID: .int(3), reason: .invalidServer)
            )
        }

        let badToolCases: [[String: Any]] = [
            ["server_id": "srv_linear", "name": "delete_issue"],
            ["server_id": "srv_linear", "name": " list_issues"],
            ["server_id": "srv_linear", "name": "list_issues\n"],
            ["server_id": "srv_linear", "name": "list_issues", "tool_name": "delete_issue"],
            ["server_id": "srv_linear"],
        ]
        for params in badToolCases {
            let data = try jsonData(["id": 4, "method": "tools/call", "params": params])
            #expect(
                policy.evaluateBridgeMessage(data: data, agentMode: .agent, gate: &gate, now: 1.0)
                    == .rejected(requestID: .int(4), reason: .toolNotAllowed)
            )
        }

        let badArgs = try jsonData([
            "id": 5,
            "method": "tools/call",
            "params": ["name": "list_issues", "arguments": ["bad"]],
        ])
        #expect(
            policy.evaluateBridgeMessage(data: badArgs, agentMode: .agent, gate: &gate, now: 1.0)
                == .rejected(requestID: .int(5), reason: .invalidPayload)
        )
    }

    // MARK: - User gesture, cooldown, and https links

    @Test func enforcesGestureCooldownAndHTTPSLinks() throws {
        let policy = mcpPolicy()
        var gate = SandboxInteractionGate()

        let linkData = try jsonData([
            "id": 10,
            "method": "ui/open-link",
            "params": ["url": "https://Example.COM:8443/docs", "userClicked": true],
        ])
        #expect(
            policy.evaluateBridgeMessage(data: linkData, agentMode: .agent, gate: &gate, now: 5.0)
                == .rejected(requestID: .int(10), reason: .missingUserGesture)
        )

        // Stale gesture (> 1 s) fails, while a gesture within 1 s passes.
        gate.recordUserGesture(at: 10.0)
        #expect(
            policy.evaluateBridgeMessage(data: linkData, agentMode: .agent, gate: &gate, now: 11.1)
                == .rejected(requestID: .int(10), reason: .missingUserGesture)
        )

        gate.recordUserGesture(at: 20.0)
        let allowed = policy.evaluateBridgeMessage(data: linkData, agentMode: .agent, gate: &gate, now: 20.9)
        #expect(allowed == .openLink(url: URL(string: "https://Example.COM:8443/docs")!, host: "example.com:8443"))

        // Gesture is consumed so a second call without another click is rejected.
        let draftData = try jsonData([
            "id": 11,
            "method": "ui/message",
            "params": ["text": "Summarize this"],
        ])
        #expect(
            policy.evaluateBridgeMessage(data: draftData, agentMode: .agent, gate: &gate, now: 20.9)
                == .rejected(requestID: .int(11), reason: .missingUserGesture)
        )

        // New click inside the 1 s cooldown is rejected and consumes that click.
        gate.recordUserGesture(at: 21.3)
        if case let .rejected(id, .cooldownActive(remaining)) = policy.evaluateBridgeMessage(
            data: draftData,
            agentMode: .agent,
            gate: &gate,
            now: 21.3
        ) {
            #expect(id == .int(11))
            #expect(remaining > 0.5 && remaining < 0.7)
        } else {
            Issue.record("Expected cooldownActive inside 1 s window.")
        }
        #expect(
            policy.evaluateBridgeMessage(data: draftData, agentMode: .agent, gate: &gate, now: 22.3)
                == .rejected(requestID: .int(11), reason: .missingUserGesture)
        )

        // Fresh click after cooldown succeeds.
        gate.recordUserGesture(at: 22.0)
        #expect(
            policy.evaluateBridgeMessage(data: draftData, agentMode: .agent, gate: &gate, now: 22.0)
                == .draftMessage(text: "Summarize this")
        )

        #expect(WebSandboxPolicy.validatedExternalHTTPSURL("https://example.com:443/a")?.host == "example.com")
        #expect(WebSandboxPolicy.validatedExternalHTTPSURL("https://[::1]:8443/a")?.host == "[::1]:8443")

        let rejectedLinks = [
            "http://example.com",
            "javascript:alert(1)",
            "data:text/html,<p>x</p>",
            "file:///etc/passwd",
            "blob:https://example.com/1",
            "hg-sandbox://app/index.html",
            "//example.com/path",
            "https://example.com@evil.com",
            "https://user:pass@example.com",
            "https:///path",
            "https://example.com/a\\b",
            "https://example.com\n",
            "https://example.com:99999",
            "https://good.com%E2%80%AEmoc.live/login",
            "https://good.com%5cevil.com/",
            "https://good.com%00evil.com/",
            "https://good.com%20evil.com/",
            "https://good.com\u{202E}moc.live/login",
            "https://good.com\u{200B}evil.com/",
            "https://example.com/" + String(repeating: "a", count: WebSandboxPolicy.maxExternalURLLength),
        ]
        for bad in rejectedLinks {
            #expect(WebSandboxPolicy.validatedExternalHTTPSURL(bad) == nil)
        }
    }

    // MARK: - Non-destructive drafts and bridge framing

    @Test func handlesDraftsNonDestructivelyAndSanitizesText() throws {
        #expect(
            WebSandboxPolicy.resolveDraft(existing: "  \n ", incoming: "Hello\u{202E}\u{200B} world")
                == .placeImmediately("Hello world")
        )
        #expect(
            WebSandboxPolicy.resolveDraft(existing: "Unsent draft", incoming: "New text")
                == .needsConfirmation(existing: "Unsent draft", incoming: "New text")
        )
        #expect(WebSandboxPolicy.applyDraft(existing: "Unsent", incoming: "New", action: .cancel) == "Unsent")
        #expect(WebSandboxPolicy.applyDraft(existing: "Unsent", incoming: "New", action: .replace) == "New")
        #expect(WebSandboxPolicy.applyDraft(existing: "My unsent draft", incoming: "\u{200B}   ", action: .replace) == "My unsent draft")
        #expect(WebSandboxPolicy.applyDraft(existing: "My unsent draft", incoming: "  \n ", action: .replace) == "My unsent draft")
        #expect(WebSandboxPolicy.applyDraft(existing: "Unsent", incoming: "New", action: .append) == "Unsent\n\nNew")
        #expect(WebSandboxPolicy.applyDraft(existing: "Unsent\n", incoming: "New", action: .append) == "Unsent\n\nNew")
        #expect(WebSandboxPolicy.applyDraft(existing: "My unsent draft", incoming: "\u{200B}   ", action: .append) == "My unsent draft")

        let oversized = String(repeating: "a", count: MessageAttachment.maxTextBytes - 1) + "\u{00E9}"
        let clamped = WebSandboxPolicy.sanitizeDraftText(oversized)
        #expect(clamped.utf8.count == MessageAttachment.maxTextBytes - 1)

        let policy = mcpPolicy()
        var gate = SandboxInteractionGate()
        gate.recordUserGesture(at: 10.0)
        let blocksData = try jsonData([
            "id": true,
            "method": "ui/message",
            "params": [
                "content": [
                    ["type": "text", "text": "Line 1"],
                    ["type": "image", "text": "ignored"],
                    ["type": "text", "text": "Line 2"],
                ],
            ],
        ])
        #expect(
            policy.evaluateBridgeMessage(data: blocksData, agentMode: .agent, gate: &gate, now: 10.0)
                == .draftMessage(text: "Line 1\nLine 2")
        )

        gate.recordUserGesture(at: 12.0)
        let emptyDraft = try jsonData([
            "id": true,
            "method": "ui/message",
            "params": ["text": "\u{200B}   "],
        ])
        // Boolean id must not coerce to int(1).
        #expect(
            policy.evaluateBridgeMessage(data: emptyDraft, agentMode: .agent, gate: &gate, now: 12.0)
                == .rejected(requestID: nil, reason: .emptyDraft)
        )
    }

    @Test func enforcesBridgeFramingNotificationsAndMountBudget() throws {
        let policy = mcpPolicy()
        var gate = SandboxInteractionGate()

        let initData = try jsonData(["id": 7, "method": "ui/initialize"])
        #expect(
            policy.evaluateBridgeMessage(data: initData, agentMode: .agent, gate: &gate, now: 1.0)
                == .initialize(requestID: .int(7))
        )

        let forgedNotif = try jsonData(["id": 8, "method": "ui/notifications/tool-result"])
        #expect(
            policy.evaluateBridgeMessage(data: forgedNotif, agentMode: .agent, gate: &gate, now: 1.0)
                == .rejected(requestID: .int(8), reason: .unsupportedMethod)
        )

        let hugePayload = Data(repeating: 120, count: WebSandboxPolicy.maxBridgeMessageBytes + 1)
        #expect(
            policy.evaluateBridgeMessage(data: hugePayload, agentMode: .agent, gate: &gate, now: 1.0)
                == .rejected(requestID: nil, reason: .invalidPayload)
        )

        #expect(WebSandboxPolicy.encodeNotification(method: "tools/call", params: [:]) == nil)
        let note = try #require(
            WebSandboxPolicy.encodeNotification(method: "ui/notifications/tool-input", params: ["a": "b\u{2028}c\u{2029}d"])
        )
        let script = WebSandboxPolicy.dispatchScript(forJSONPayload: note)
        #expect(!script.contains("\u{2028}"))
        #expect(!script.contains("\u{2029}"))
        #expect(script.contains("\\u2028"))
        #expect(script.contains("\\u2029"))

        let response = try #require(WebSandboxPolicy.encodeResponse(id: .string("r1"), result: ["ok": true]))
        let responseObj = try #require(
            JSONSerialization.jsonObject(with: Data(response.utf8)) as? [String: Any]
        )
        #expect(responseObj["jsonrpc"] as? String == "2.0")
        #expect(responseObj["id"] as? String == "r1")
        #expect((responseObj["result"] as? [String: Any])?["ok"] as? Bool == true)

        let errorWithID = try #require(WebSandboxPolicy.encodeError(id: .int(9), code: -32001, message: "Denied."))
        let errorObj = try #require(
            JSONSerialization.jsonObject(with: Data(errorWithID.utf8)) as? [String: Any]
        )
        #expect(errorObj["id"] as? Int == 9)
        #expect((errorObj["error"] as? [String: Any])?["code"] as? Int == -32001)
        #expect((errorObj["error"] as? [String: Any])?["message"] as? String == "Denied.")

        let errorNoID = try #require(WebSandboxPolicy.encodeError(id: nil, code: -32602, message: "Bad."))
        let errorNoIDObj = try #require(
            JSONSerialization.jsonObject(with: Data(errorNoID.utf8)) as? [String: Any]
        )
        #expect(errorNoIDObj["id"] is NSNull)

        let caps = [
            AgentMode.ask: false,
            AgentMode.plan: false,
            AgentMode.agent: true,
            AgentMode.auto: true,
        ]
        for (mode, expectedTools) in caps {
            let initResult = policy.initializeResult(agentMode: mode)
            #expect((initResult["capabilities"] as? [String: Any])?["tools"] as? Bool == expectedTools)
        }
        let noToolPolicy = mcpPolicy(serverID: "srv_linear", allowedTools: [])
        #expect((noToolPolicy.initializeResult(agentMode: .agent)["capabilities"] as? [String: Any])?["tools"] as? Bool == false)

        #expect(WebSandboxPolicy.maxBlocksPerMessage == 6)
        #expect(WebSandboxPolicy.maxLiveViews == 4)
        var budget = SandboxMountBudget()
        for id in ["m1", "m2", "m3", "m4"] {
            #expect(budget.mount(id).isEmpty)
        }
        // Touching m1 keeps it alive so m2 is evicted next.
        #expect(budget.mount("m1").isEmpty)
        #expect(budget.mount("m5") == ["m2"])
        #expect(budget.isMounted("m1"))
        #expect(!budget.isMounted("m2"))
        #expect(budget.isMounted("m5"))
        budget.unmount("m5")
        #expect(!budget.isMounted("m5"))
    }

    @Test func evaluatesBodyEntryPointWithSizeAndDepthGuards() throws {
        let policy = mcpPolicy()
        var gate = SandboxInteractionGate()

        #expect(
            policy.evaluateBridgeMessage(
                body: ["id": "d1", "method": "ui/initialize"],
                agentMode: .agent,
                gate: &gate,
                now: 1.0
            ) == .initialize(requestID: .string("d1"))
        )
        #expect(
            policy.evaluateBridgeMessage(
                body: #"{"id":2,"method":"ui/initialize"}"#,
                agentMode: .agent,
                gate: &gate,
                now: 1.0
            ) == .initialize(requestID: .int(2))
        )

        let hugeString = String(repeating: "x", count: WebSandboxPolicy.maxBridgeMessageBytes + 1)
        #expect(
            policy.evaluateBridgeMessage(body: hugeString, agentMode: .agent, gate: &gate, now: 1.0)
                == .rejected(requestID: nil, reason: .invalidPayload)
        )
        #expect(
            policy.evaluateBridgeMessage(
                body: ["id": 3, "method": "ui/message", "params": ["text": hugeString]],
                agentMode: .agent,
                gate: &gate,
                now: 1.0
            ) == .rejected(requestID: nil, reason: .invalidPayload)
        )

        // Control characters expand 6x when JSON-escaped, exceeding the 64 KB cap.
        let escapedHeavy = String(repeating: "\u{0001}", count: (WebSandboxPolicy.maxBridgeMessageBytes / 6) + 16)
        #expect(
            policy.evaluateBridgeMessage(
                body: ["id": 4, "method": "ui/message", "params": ["text": escapedHeavy]],
                agentMode: .agent,
                gate: &gate,
                now: 1.0
            ) == .rejected(requestID: nil, reason: .invalidPayload)
        )

        var nested: Any = "leaf"
        for _ in 0...(WebSandboxPolicy.maxBridgeNestingDepth + 2) {
            nested = ["n": nested]
        }
        #expect(
            policy.evaluateBridgeMessage(
                body: ["id": 5, "method": "tools/call", "params": ["name": "list_issues", "arguments": nested]],
                agentMode: .agent,
                gate: &gate,
                now: 1.0
            ) == .rejected(requestID: nil, reason: .invalidPayload)
        )
        let nestedData = try JSONSerialization.data(
            withJSONObject: ["id": 6, "method": "tools/call", "params": ["name": "list_issues", "arguments": nested]]
        )
        #expect(
            policy.evaluateBridgeMessage(data: nestedData, agentMode: .agent, gate: &gate, now: 1.0)
                == .rejected(requestID: nil, reason: .invalidPayload)
        )

        let nonJSONValues: [Any] = [Date(), Double.nan, ["bad": Double.infinity], [1, 2, 3], 42]
        for value in nonJSONValues {
            #expect(
                policy.evaluateBridgeMessage(body: value, agentMode: .agent, gate: &gate, now: 1.0)
                    == .rejected(requestID: nil, reason: .invalidPayload)
            )
        }
    }

    @Test func rateLimitsToolCallsAndBuffersOutgoingMessages() throws {
        let policy = mcpPolicy()
        var gate = SandboxInteractionGate()
        let callData = try jsonData([
            "id": 1,
            "method": "tools/call",
            "params": ["name": "list_issues"],
        ])

        for idx in 0..<SandboxInteractionGate.maxToolCallsPerWindow {
            let decision = policy.evaluateBridgeMessage(
                data: callData,
                agentMode: .agent,
                gate: &gate,
                now: Double(idx) * 0.1
            )
            if case .requiresApproval = decision {
                continue
            }
            Issue.record("Expected tool call \(idx) to require approval.")
        }

        let throttled = policy.evaluateBridgeMessage(
            data: callData,
            agentMode: .agent,
            gate: &gate,
            now: 0.6
        )
        if case let .rejected(id, .rateLimited(remaining)) = throttled {
            #expect(id == .int(1))
            #expect(remaining > 9.0 && remaining <= 10.0)
        } else {
            Issue.record("Expected rateLimited error on rapid tool call flood.")
        }
        #expect(SandboxRejection.rateLimited(remaining: 1.0).errorCode == -32001)

        // Interactive actions keep working independently of the tool call window.
        gate.recordUserGesture(at: 0.7)
        let draftData = try jsonData(["id": 2, "method": "ui/message", "params": ["text": "Hi"]])
        #expect(
            policy.evaluateBridgeMessage(data: draftData, agentMode: .agent, gate: &gate, now: 0.7)
                == .draftMessage(text: "Hi")
        )

        // Window resets once the oldest call ages out.
        if case .requiresApproval = policy.evaluateBridgeMessage(
            data: callData,
            agentMode: .agent,
            gate: &gate,
            now: SandboxInteractionGate.toolCallWindowSeconds
        ) {
            // Allowed again.
        } else {
            Issue.record("Expected tool call to succeed after window expiry.")
        }

        var queue = SandboxOutgoingQueue(limit: 2)
        #expect(queue.enqueue("m1") == .buffered)
        queue.markLoading()
        #expect(queue.enqueue("m2") == .buffered)
        #expect(queue.enqueue("m3") == .full)
        #expect(queue.markReady() == ["m1", "m2"])
        #expect(queue.enqueue("m4") == .sendNow("m4"))
        queue.markLoading()
        #expect(queue.enqueue("m5") == .buffered)
        queue.clear()
        #expect(queue.markReady().isEmpty)
    }
}
