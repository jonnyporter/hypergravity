import CoreGraphics
import CryptoKit
import Foundation
import Testing
@testable import Shared

struct PreviewWorkTests {
    @Test func phoneConsoleAndSimulatorChoices() {
        var log = PhoneConsole()
        for i in 1...105 { log.record(String(i)) }
        #expect(log.count == 105 && log.recent.count == 100 && log.recent.first == "6")
        #expect(SimulatorInfo(udid: "free", isFree: true).available(to: "s"))
        #expect(!SimulatorInfo(udid: "busy", inUseBySession: "other").available(to: "s"))
    }

    // MARK: - Pins, proofs, preview info, and simulators

    @Test func decodesPinFromContractExampleAndRoundTrips() throws {
        let pin = try Made.decode(PreviewPin.self, [
            "id": "pin_4a",
            "kind": "dom",
            "label": "The button Save, Checkout.tsx:41",
            "source_file": "src/Checkout.tsx",
            "source_line": 41,
            "selector": "footer > button.save",
            "role": "button",
            "text": "Save",
            "rect": [312, 640, 96, 44],
            "image_data_url": NSNull(),
        ])

        #expect(pin.id == "pin_4a")
        #expect(pin.kind == .dom)
        #expect(pin.sourceFile == "src/Checkout.tsx")
        #expect(pin.sourceLine == 41)
        #expect(pin.sourceSpot == "Checkout.tsx:41")
        #expect(pin.rect == [312, 640, 96, 44])
        #expect(pin.imageDataURL == nil)
        #expect(pin.displayLabel == "The button Save, Checkout.tsx:41")
        #expect(pin.truncatedLabel() == "The button Save, Checkout.tsx:41")
        #expect(try JSONDecoder().decode(PreviewPin.self, from: JSONEncoder().encode(pin)) == pin)
    }

    @Test func pinFallbackAndTruncationKeepSourceVisible() throws {
        let unnamed = try Made.decode(PreviewPin.self, [
            "id": "pin_2",
            "kind": "future_kind",
            "role": "button",
            "text": "Save",
            "rect": [10, 20, 96, 44],
            "source_line": 0,
        ])
        #expect(unnamed.kind == .dom)
        #expect(unnamed.sourceLine == nil)
        #expect(unnamed.displayLabel == "The button “Save”, 96 by 44")

        let badRect = try Made.decode(PreviewPin.self, [
            "id": "pin_3",
            "rect": [1, 2],
            "source_file": "src/Checkout.tsx",
            "source_line": 41,
            "label": "The button with an extremely long accessible label inside the checkout footer, Checkout.tsx:41",
        ])
        #expect(badRect.rect == nil)
        let short = badRect.truncatedLabel(limit: 60)
        #expect(short.count <= 60)
        #expect(short.hasSuffix(", Checkout.tsx:41"))
        #expect(short.contains("…"))

        let noSource = PreviewPin(
            id: "pin_4",
            label: "A very long simulator description that keeps going well beyond the sixty character label limit"
        )
        let shortNoSource = noSource.truncatedLabel(limit: 60)
        #expect(shortNoSource.count == 60)
        #expect(shortNoSource.hasSuffix("…"))

        let overflowRect = try Made.decode(PreviewPin.self, [
            "id": "pin_overflow",
            "role": "button",
            "text": "Save",
            "rect": [0, 0, 1e20, 44],
        ])
        #expect(overflowRect.rect == nil)
        #expect(overflowRect.displayLabel == "button “Save”")

        let intMaxRect = PreviewPin(id: "pin_intmax", role: "button", text: "Save", rect: [0, 0, Double(Int.max), 44])
        #expect(intMaxRect.rect == nil)
        #expect(intMaxRect.displayLabel == "button “Save”")

        let negativeRect = try Made.decode(PreviewPin.self, [
            "id": "pin_neg",
            "role": "button",
            "text": "Save",
            "rect": [10, 20, -5, -10],
        ])
        #expect(negativeRect.rect == nil)
        #expect(negativeRect.displayLabel == "button “Save”")

        let zeroRect = PreviewPin(id: "pin_zero", role: "button", text: "Save", rect: [10, 20, 0, 0])
        #expect(zeroRect.rect == [10, 20, 0, 0])
        #expect(zeroRect.displayLabel == "button “Save”")
    }

    @Test func chatMessageDecodesPinsKindly() throws {
        let legacy = try Made.decode(ChatMessage.self, [
            "id": "m1",
            "session_id": "s1",
            "role": "user",
            "content": "Fix this",
        ])
        #expect(legacy.pins.isEmpty)

        let noisy = try Made.decode(ChatMessage.self, [
            "id": "m2",
            "session_id": "s1",
            "role": "user",
            "content": "Make it indigo",
            "pins": [
                ["id": "pin_ok", "kind": "simulator", "label": "Save"],
                ["id": "", "label": "Empty ID dropped"],
                ["label": "Missing ID dropped"],
                "broken",
                NSNull(),
            ],
        ])
        #expect(noisy.pins.count == 1)
        #expect(noisy.pins[0].id == "pin_ok")
        #expect(noisy.pins[0].kind == .simulator)
        #expect(try JSONDecoder().decode(ChatMessage.self, from: JSONEncoder().encode(noisy)) == noisy)
    }

    @Test func workAndChecksDecodeProofFieldsKindly() throws {
        let oldWork = Made.work("checked")
        #expect(oldWork.proof == nil)
        #expect(oldWork.checks?.hasProof == false)
        #expect(oldWork.checks?.proofStale == false)

        let nonGitWithProof = try Made.work("ready", "changed", "2 files changed", [
            "proof": [
                "has_proof": true,
                "proof_stale": false,
                "had_sign_in": true,
            ],
        ])
        #expect(nonGitWithProof.checks == nil)
        #expect(nonGitWithProof.proof == ProofStatus(hasProof: true, proofStale: false, hadSignIn: true))
        #expect(try JSONDecoder().decode(Work.self, from: JSONEncoder().encode(nonGitWithProof)) == nonGitWithProof)

        let checksProof = try Made.work("ready", "checked", "14 passed", [
            "checks": [
                "state": "passed",
                "passed": 14,
                "has_proof": true,
                "proof_stale": true,
            ],
            "proof": "broken",
        ])
        #expect(checksProof.checks?.hasProof == true)
        #expect(checksProof.checks?.proofStale == true)
        #expect(checksProof.proof == nil)
    }

    @Test func checkListAndChecksWordsDecodeProofSummary() throws {
        let proofJSON: [String: Any] = [
            "before_url": "/api/sessions/s1/proof/p_before",
            "after_url": "/api/sessions/s1/proof/p_after",
            "recording_url": NSNull(),
            "before_tree": "1f9a2b",
            "after_tree": "8c4d0e",
            "is_stale": false,
            "captured_at": "2026-12-26T02:14:00Z",
            "had_sign_in": false,
        ]
        let list = try Made.decode(CheckList.self, [
            "checks": [],
            "proof": proofJSON,
        ])
        #expect(list.proof?.beforeURL == "/api/sessions/s1/proof/p_before")
        #expect(list.proof?.afterURL == "/api/sessions/s1/proof/p_after")
        #expect(list.proof?.recordingURL == nil)
        #expect(list.proof?.beforeTree == "1f9a2b")
        #expect(list.proof?.afterTree == "8c4d0e")
        #expect(list.proof?.isStale == false)
        #expect(list.proof?.hadSignIn == false)
        #expect(list.proof?.hasAnyArtifact == true)

        let words = ChecksWords(list, work: nil, project: "harbor-web")
        #expect(words.proof == list.proof)
        #expect(words.hasProof)
        #expect(!words.proofStale)

        let oldList = try Made.decode(CheckList.self, ["checks": []])
        #expect(oldList.proof == nil)
        let pendingChecks = try Made.decode(Work.Checks.self, [
            "state": "passed",
            "has_proof": true,
            "proof_stale": true,
        ])
        let fromWork = ChecksWords(nil, work: pendingChecks, project: "harbor-web")
        #expect(fromWork.proof == nil)
        #expect(fromWork.hasProof)
        #expect(fromWork.proofStale)

        let clearedProof = ChecksWords(
            CheckList(checks: [], proof: ProofSummary(isStale: false)),
            work: Work.Checks(state: .passed, hasProof: true, proofStale: true),
            project: "harbor-web"
        )
        #expect(!clearedProof.hasProof)
        #expect(!clearedProof.proofStale)
    }

    @Test func decodesPreviewInfoAndSimulatorInfoKindly() throws {
        let preview = try Made.decode(PreviewInfo.self, [
            "port": 5173,
            "url": "http://127.0.0.1:5173",
            "project_ports": [5173, 0, 70000, "bad"],
            "allowed_origins": [
                "https://docs.stripe.com",
                "https://*.stripe.com",
                "http://example.com",
                "https://DOCS.STRIPE.COM:443/",
                "http://127.0.0.1:5173/",
                " ",
                42,
            ],
            "simulator_udid": NSNull(),
            "has_mac_view": true,
        ])
        #expect(preview.port == 5173)
        #expect(preview.url == "http://127.0.0.1:5173")
        #expect(preview.projectPorts == [5173])
        #expect(preview.allowsPort(5173))
        #expect(!preview.allowsPort(8765))
        #expect(preview.allowedOrigins == ["https://docs.stripe.com", "https://docs.stripe.com", "http://127.0.0.1:5173"])
        #expect(preview.simulatorUDID == nil)
        #expect(preview.hasMacView)

        let constructed = PreviewInfo(allowedOrigins: ["https://*.stripe.com", "http://example.com", "https://DOCS.STRIPE.COM:443/"])
        #expect(constructed.allowedOrigins == ["https://docs.stripe.com"])

        let emptyPreview = try Made.decode(PreviewInfo.self, [:])
        #expect(emptyPreview == PreviewInfo())

        let sims = try Made.decode(SimulatorsResponse.self, [
            "simulators": [
                [
                    "udid": "ABC-123",
                    "name": "iPhone 16 Pro",
                    "runtime": "iOS 18.2",
                    "state": "Booted",
                    "in_use_by_session": NSNull(),
                    "is_free": true,
                ],
                ["udid": "", "name": "Dropped"],
                ["name": "Missing UDID"],
            ],
        ])
        #expect(sims.simulators.count == 1)
        #expect(sims.simulators[0].isBooted)
        #expect(sims.simulators[0].isFree)
        #expect(sims.simulators[0].inUseBySession == nil)
    }

    @Test func validatesOriginsAndPresets() {
        #expect(PreviewOrigin.normalized("https://DOCS.STRIPE.COM:443/") == "https://docs.stripe.com")
        #expect(PreviewOrigin.normalized("https://app.example.com:8443") == "https://app.example.com:8443")
        #expect(PreviewOrigin.normalized("http://127.0.0.1:5173/") == "http://127.0.0.1:5173")
        #expect(PreviewOrigin.normalized("http://localhost:3000") == "http://localhost:3000")
        #expect(PreviewOrigin.normalized("http://[::1]:5173") == "http://[::1]:5173")
        #expect(PreviewOrigin.normalized("https://*.stripe.com") == nil)
        #expect(PreviewOrigin.normalized("https://evil.com%40good.example") == nil)
        #expect(PreviewOrigin.normalized("https://good.example%2fevil.com") == nil)
        #expect(PreviewOrigin.normalized("https://[::g]") == nil)
        #expect(PreviewOrigin.normalized("http://example.com") == nil)
        #expect(PreviewOrigin.normalized("https://docs.stripe.com/path") == nil)
        #expect(PreviewOrigin.normalized("https://user:pass@docs.stripe.com") == nil)
        #expect(PreviewOrigin.normalized("https://docs.stripe.com?a=1") == nil)
        #expect(PreviewOrigin.normalized("https://docs.stripe.com#top") == nil)
        #expect(PreviewOrigin.normalized("file:///etc/passwd") == nil)
        #expect(PreviewOrigin.isProjectLoopbackOrigin("http://127.0.0.1:5173", ports: [5173]))
        #expect(PreviewOrigin.isProjectLoopbackOrigin("http://127.0.0.1:80", ports: [80]))
        #expect(!PreviewOrigin.isProjectLoopbackOrigin("http://127.0.0.1:80", ports: [5173]))
        #expect(!PreviewOrigin.isProjectLoopbackOrigin("http://127.0.0.1:8765", ports: [5173]))
        #expect(PreviewSize.tablet.viewportSize == CGSize(width: 768, height: 1024))
        #expect(PreviewSize.phone.viewportSize == CGSize(width: 390, height: 844))
        #expect(PreviewZoom.p125.scale == 1.25)
        #expect(PreviewZoom.p125.label == "125%")
    }

    // MARK: - allow_site, ClientEvent, ServerEvent, and SessionSocket dispatch

    @Test func allowSiteMapsDistinctlyFromApproveAndSkipsHooks() {
        #expect(Work.Action.allowSite.rawValue == "allow_site")
        #expect(ApprovalDecision.allowSite.rawValue == "allow_site")
        #expect(Work.Action.allowSite.decision == .allowSite)
        #expect(Work.Action.allow.decision == .approve)
        #expect(WorkSteps.place(of: Work.Step(.allowSite, "Allow site"), in: nil) == nil)
        #expect(WorkSteps.resolvedToolStatus(for: .allowSite) == .running)

        let hook = ApprovalRequest(
            id: "a1",
            sessionID: "s1",
            toolCallID: "t1",
            toolName: "run_command",
            summary: "hook",
            argumentsJSON: "{}",
            hookName: "pre-commit",
            hookSHA256: "deadbeef"
        )
        #expect(WorkSteps.hookPlan(for: .allowSite, approval: hook) == nil)
    }

    @Test func encodesClientEventsWithPinsAndPreviewLifecycle() throws {
        func jsonObject(_ event: ClientEvent) throws -> [String: Any] {
            let data = try JSONEncoder().encode(event)
            return try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
        }

        let pin = PreviewPin(id: "pin_4a", kind: .dom, label: "Save", sourceFile: "src/Checkout.tsx", sourceLine: 41)

        let plainSend = try jsonObject(.sendMessage(content: "Hello", images: []))
        #expect(plainSend["type"] as? String == "send_message")
        #expect(!plainSend.keys.contains("pins"))

        let pinnedSend = try jsonObject(.sendMessage(content: "Make it indigo", images: [], pins: [pin]))
        #expect(pinnedSend["type"] as? String == "send_message")
        let sendPins = try #require(pinnedSend["pins"] as? [[String: Any]])
        #expect(sendPins.count == 1)
        #expect(sendPins[0]["id"] as? String == "pin_4a")
        #expect(sendPins[0]["source_file"] as? String == "src/Checkout.tsx")

        let plainSteer = try jsonObject(.steer(content: "Wait", mode: .queue, images: []))
        #expect(!plainSteer.keys.contains("pins"))

        let pinnedSteer = try jsonObject(.steer(content: "Here", mode: .interrupt, images: [], pins: [pin]))
        #expect(pinnedSteer["type"] as? String == "steer")
        #expect((pinnedSteer["pins"] as? [[String: Any]])?.count == 1)

        #expect(try jsonObject(.previewAttached)["type"] as? String == "preview_attached")
        #expect(try jsonObject(.previewDetached)["type"] as? String == "preview_detached")
    }

    @Test @MainActor func decodesAndDispatchesBrowserCommandOnSessionSocket() throws {
        let payload = try JSONSerialization.data(withJSONObject: [
            "type": "browser_command",
            "request_id": "br_9",
            "tool": "browser_click",
            "args": ["target": "e12", "count": 2],
            "origin": "http://127.0.0.1:5173",
        ])

        let event = try JSONDecoder().decode(ServerEvent.self, from: payload)
        guard case let .browserCommand(command) = event else {
            Issue.record("Expected browserCommand event")
            return
        }
        #expect(command.requestID == "br_9")
        #expect(command.tool == "browser_click")
        #expect(command.args["target"]?.stringValue == "e12")
        #expect(command.args["count"]?.intValue == 2)
        #expect(command.origin == "http://127.0.0.1:5173")

        let malformedArgs = try JSONDecoder().decode(
            ServerEvent.self,
            from: JSONSerialization.data(withJSONObject: [
                "type": "browser_command",
                "request_id": "br_10",
                "tool": "browser_console",
                "args": "bad",
            ])
        )
        guard case let .browserCommand(noArgs) = malformedArgs else {
            Issue.record("Expected browserCommand event")
            return
        }
        #expect(noArgs.args.isEmpty)
        #expect(noArgs.origin == nil)

        #expect(throws: DecodingError.self) {
            try JSONDecoder().decode(
                ServerEvent.self,
                from: JSONSerialization.data(withJSONObject: [
                    "type": "browser_command",
                    "request_id": "",
                    "tool": "browser_click",
                ])
            )
        }

        let client = APIClient(config: ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:8765", token: "tok"))
        let socket = SessionSocket(sessionID: "s1", apiClient: client)
        var received: [BrowserCommand] = []
        socket.onBrowserCommand = { received.append($0) }
        let clockBefore = socket.eventClock
        socket.handleIncomingData(payload)
        #expect(received == [command])
        #expect(socket.eventClock == clockBefore)

        socket.disconnect()
        socket.handleIncomingData(payload)
        #expect(received.count == 1)
    }

    @Test @MainActor func sessionSocketRejectsMoreThanEightPinsWithoutSending() async {
        let client = APIClient(config: ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:8765", token: "tok"))
        let socket = SessionSocket(sessionID: "s1", apiClient: client)
        let ninePins = (1...9).map { PreviewPin(id: "pin_\($0)", label: "Item \($0)") }

        let sentMessage = await socket.sendMessage(content: "Fix these", images: [], pins: ninePins)
        #expect(!sentMessage)
        #expect(socket.lastError == Copy.Preview.pinLimit)

        socket.lastError = nil
        let sentSteer = await socket.sendSteer(content: "Fix these", mode: .queue, images: [], pins: ninePins)
        #expect(!sentSteer)
        #expect(socket.lastError == Copy.Preview.pinLimit)
    }

    // MARK: - PreviewCalls and older helper fallback

    @Test func previewCallsValidatePathsClampTapsAndHandleOlderHelpers() async throws {
        #expect(throws: APIError.self) { try PreviewPath.preview(sessionID: "../s1") }
        #expect(throws: APIError.self) { try PreviewPath.browserResult(sessionID: "a/b") }
        #expect(throws: APIError.self) { try PreviewPath.simulatorTap(udid: "..") }
        #expect(throws: APIError.self) { try PreviewPath.proofArtifact(sessionID: "s1", artifactID: "x\\y") }
        #expect(try PreviewPath.proofArtifact(sessionID: "s1", artifactID: "p_after") == "/api/sessions/s1/proof/p_after")

        let tapData = try JSONEncoder().encode(SimulatorTapRequest(x: 1.8, y: -0.2, text: "hi"))
        let tapJSON = try #require(JSONSerialization.jsonObject(with: tapData) as? [String: Any])
        #expect(tapJSON["x"] as? Double == 1)
        #expect(tapJSON["y"] as? Double == 0)
        #expect(tapJSON["text"] as? String == "hi")

        let nanTapData = try JSONEncoder().encode(SimulatorTapRequest(x: .nan, y: .infinity))
        let nanTapJSON = try #require(JSONSerialization.jsonObject(with: nanTapData) as? [String: Any])
        #expect(nanTapJSON["x"] as? Double == 0)
        #expect(nanTapJSON["y"] as? Double == 0)

        let signInData = try JSONEncoder().encode(
            PreviewSignInRequest(project: "/work/app", sessionID: "s1", origin: "https://app.example.com", active: true)
        )
        let signInJSON = try #require(JSONSerialization.jsonObject(with: signInData) as? [String: Any])
        #expect(Set(signInJSON.keys) == ["project", "session_id", "origin", "active"])

        let fake = FakePreviewSender()
        fake.nextError = APIError.serverError(statusCode: 405, message: "Method Not Allowed")
        #expect(try await fake.fetchPreviewStatus(sessionID: "s1") == PreviewSupportResult(value: nil, isSupported: false))
        #expect(try await fake.fetchSimulatorsStatus() == PreviewSupportResult(value: nil, isSupported: false))
        fake.nextError = APIError.serverError(statusCode: 404, message: "Not Found")
        #expect(try await fake.fetchProofStatus(sessionID: "s1") == PreviewSupportResult(value: nil, isSupported: false))

        fake.nextError = APIError.serverError(statusCode: 404, message: "Session not found")
        await #expect(throws: APIError.self) {
            _ = try await fake.fetchPreviewStatus(sessionID: "missing")
        }

        await #expect(throws: APIError.self) {
            _ = try await fake.updatePreviewSignIn(
                PreviewSignInRequest(project: "/work/app", sessionID: "s1", origin: "https://*.example.com", active: true)
            )
        }

        fake.nextError = nil
        fake.nextJSON = #"{"active":true,"origins":["https://app.example.com"]}"#
        let signInReply = try await fake.updatePreviewSignIn(
            PreviewSignInRequest(project: "/work/app", sessionID: "s1", origin: "https://APP.EXAMPLE.COM:443/", active: true)
        )
        #expect(signInReply == PreviewSignInResponse(active: true, origins: ["https://app.example.com"]))
        #expect(fake.lastMethod == "POST")
        #expect(fake.lastPath == "/api/preview/sign-in")
        let sentSignIn = try #require(
            fake.lastBodyData.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
        )
        #expect(sentSignIn["origin"] as? String == "https://app.example.com")

        fake.nextJSON = #"{"reused":true,"udid":"ABC-123"}"#
        let bootReply = try await fake.bootSimulator(SimulatorBootRequest(udid: "ABC-123", confirmSecond: false))
        #expect(bootReply.reused)
        #expect(bootReply.udid == "ABC-123")

        fake.nextJSON = #"{"ok":true}"#
        let resultReply = try await fake.submitBrowserResult(
            sessionID: "s1",
            BrowserResultRequest(requestID: "br_9", ok: true, payload: .object(["title": .string("Checkout")]))
        )
        #expect(resultReply.ok)
        #expect(fake.lastPath == "/api/sessions/s1/browser/result")

        fake.nextJSON = #"{"before_url":"/api/sessions/s1/proof/p1","is_stale":false,"had_sign_in":false}"#
        let captureReply = try await fake.captureProof(
            sessionID: "s1",
            ProofCaptureRequest(kind: .before, tree: "1f9a2b", dataURL: "data:image/jpeg;base64,AA==", source: "app")
        )
        #expect(captureReply.beforeURL == "/api/sessions/s1/proof/p1")
    }

    // MARK: - MacChannel binary frames, query strings, UTF-8 paths, and multi-value headers

    @Test func macChannelParsesMultiValueHeadersAndEncodesWebSocketOpen() throws {
        let pairHead = try JSONDecoder().decode(
            MacChannel.Head.self,
            from: Data(#"{"status":200,"headers":[["Set-Cookie","a=1; Path=/"],["Set-Cookie","b=2; HttpOnly"],["Content-Type","text/html"]]}"#.utf8)
        )
        #expect(pairHead.status == 200)
        #expect(pairHead.headerPairs == [
            MacChannel.Header(name: "set-cookie", value: "a=1; Path=/"),
            MacChannel.Header(name: "set-cookie", value: "b=2; HttpOnly"),
            MacChannel.Header(name: "content-type", value: "text/html"),
        ])
        #expect(pairHead.headers["set-cookie"] == "b=2; HttpOnly")
        #expect(pairHead.headers["content-type"] == "text/html")

        let legacyHead = try JSONDecoder().decode(
            MacChannel.Head.self,
            from: Data(#"{"status":201,"headers":{"X-Kind":"image/png"}}"#.utf8)
        )
        #expect(legacyHead.headers["x-kind"] == "image/png")
        #expect(legacyHead.headerPairs == [MacChannel.Header(name: "x-kind", value: "image/png")])

        #expect(throws: DecodingError.self) {
            try JSONDecoder().decode(MacChannel.Head.self, from: Data(#"{"status":200,"headers":[["only-one"]]}"#.utf8))
        }

        let split = MacChannel.splitPathAndQuery("/ws/sessions/s1/preview/proxy/5173/café?tab=1&x=a%2Bb")
        #expect(split.path == "/ws/sessions/s1/preview/proxy/5173/café")
        #expect(split.queryString == "tab=1&x=a%2Bb")
        let plainSplit = MacChannel.splitPathAndQuery("/plain")
        #expect(plainSplit.path == "/plain")
        #expect(plainSplit.queryString.isEmpty)

        let rawOpen = try MacChannel.encodeWebSocketOpen(path: "/ws/sessions/s1/preview/proxy/5173/café?token=1")
        #expect(String(decoding: rawOpen, as: UTF8.self) == "/ws/sessions/s1/preview/proxy/5173/café?token=1")

        let jsonOpen = try MacChannel.encodeWebSocketOpen(
            path: "/ws/sessions/s1/preview/proxy/5173/café?token=1",
            headers: [MacChannel.Header(name: "Origin", value: "http://127.0.0.1:5173")],
            subprotocols: ["vite-hmr"]
        )
        let parsedOpen = try #require(JSONSerialization.jsonObject(with: jsonOpen) as? [String: Any])
        #expect(parsedOpen["path"] as? String == "/ws/sessions/s1/preview/proxy/5173/café?token=1")
        #expect(parsedOpen["subprotocols"] as? [String] == ["vite-hmr"])
        #expect((parsedOpen["headers"] as? [[String]]) == [["Origin", "http://127.0.0.1:5173"]])

        #expect(throws: MacChannelError.self) {
            try MacChannel.encodeWebSocketOpen(path: "{not-a-path}")
        }
    }

    @Test func screenReadsTheHelpersBinaryParts() async throws {
        let mac = Noise.PrivateKey(), secret = Data(repeating: 1, count: Noise.keySize)
        let keys = try #require(PhoneKeys(mac: mac.publicKey.rawRepresentation, secret: secret, own: Noise.PrivateKey().rawRepresentation))
        let line = FakeMacLine(macKey: mac, secret: secret)
        let channel = MacChannel(keys: keys, about: ["name": "Test"]) { line }
        try await channel.openChannel(channelID: "screen", path: "/ws/screen", usesBF: true, timeout: 5)
        let collector = await FrameCollector()
        await channel.listen(channelID: "screen", onEvent: { collector.recordText($0) },
                             onBinary: { collector.recordBinary($0) }, onClose: { code, _ in collector.recordClose(code) })
        let changed = Data(repeating: 42, count: 150_000)
        line.injectPicture(changed)
        let deadline = ContinuousClock.now + .seconds(5)
        while await collector.count() == 0, ContinuousClock.now < deadline {
            try await Task.sleep(for: .milliseconds(10))
        }
        #expect(await collector.entries() == [.binary(changed)])
        await channel.disconnect()
    }

    @Test func macChannelStreamsMultiValueHeadersUTF8WSOpenAndBinaryFrames() async throws {
        let macKey = Noise.PrivateKey()
        let secret = Data(repeating: 0x42, count: Noise.keySize)
        let phoneOwn = Noise.PrivateKey().rawRepresentation
        let phoneKeys = try #require(PhoneKeys(mac: macKey.publicKey.rawRepresentation, secret: secret, own: phoneOwn))
        let line = FakeMacLine(macKey: macKey, secret: secret)
        let channel = MacChannel(keys: phoneKeys, about: ["name": "Test"]) { line }

        // HTTP multi-value headers and query string preservation.
        let answer = try await channel.start("GET", "/api/sessions/s1/preview/proxy/5173/café?a=1&b=x%2By", timeout: 5)
        var body = Data()
        for try await chunk in answer { body.append(chunk) }
        #expect(answer.status == 200)
        #expect(answer.headerValues("Set-Cookie") == ["one=1; Path=/", "two=2; HttpOnly"])
        #expect(answer.headerValues("content-type") == ["text/plain"])
        #expect(answer.headers["set-cookie"] == "two=2; HttpOnly")
        #expect(String(decoding: body, as: UTF8.self) == "ok")
        #expect(line.lastHTTPPath == "/api/sessions/s1/preview/proxy/5173/café?a=1&b=x%2By")

        // WebSocket UTF-8 path, query string, headers, subprotocols, and binary frames.
        let wsPath = "/ws/sessions/s1/preview/proxy/5173/café?hmr=1&mode=dev"
        try await channel.openChannel(
            channelID: "proxy",
            path: wsPath,
            headers: [MacChannel.Header(name: "Origin", value: "http://127.0.0.1:5173")],
            subprotocols: ["vite-hmr"],
            timeout: 5
        )
        let openJSON = try #require(JSONSerialization.jsonObject(with: line.lastWSOpenData ?? Data()) as? [String: Any])
        #expect(openJSON["path"] as? String == wsPath)
        #expect(openJSON["subprotocols"] as? [String] == ["vite-hmr"])
        #expect((openJSON["headers"] as? [[String]]) == [["Origin", "http://127.0.0.1:5173"]])

        let collector = await FrameCollector()
        await channel.listen(
            channelID: "proxy",
            onEvent: { collector.recordText($0) },
            onBinary: { collector.recordBinary($0) },
            onClose: { code, _ in collector.recordClose(code) }
        )

        let emptyBinary = Data()
        let largeBinary = Data((0..<150_000).map { UInt8($0 & 0xFF) })
        let textPayload = Data("hello-utf8-café".utf8)
        try await channel.sendChannelEvent(channelID: "proxy", payloadData: textPayload)
        try await channel.sendChannelBinary(channelID: "proxy", payloadData: emptyBinary)
        try await channel.sendChannelBinary(channelID: "proxy", payloadData: largeBinary)

        // On a busy Mac the main thread belongs to other tests for a while. It ends as soon as they are there.
        let deadline = ContinuousClock.now + .seconds(60)
        while await collector.count() < 3, ContinuousClock.now < deadline {
            try await Task.sleep(for: .milliseconds(10))
        }
        let entries = await collector.entries()
        #expect(entries == [
            .text(textPayload),
            .binary(emptyBinary),
            .binary(largeBinary),
        ])

        // Interleaving text continuation and binary final must close the stream.
        try await channel.openChannel(channelID: "bad", path: "/ws/bad", timeout: 5)
        let badCollector = await FrameCollector()
        await channel.listen(
            channelID: "bad",
            onEvent: { badCollector.recordText($0) },
            onBinary: { badCollector.recordBinary($0) },
            onClose: { code, _ in badCollector.recordClose(code) }
        )
        line.injectInterleaved(stream: 3)
        let badDeadline = ContinuousClock.now + .seconds(60)
        while await badCollector.closeCode() == nil, ContinuousClock.now < badDeadline {
            try await Task.sleep(for: .milliseconds(10))
        }
        #expect(await badCollector.closeCode() == 1006)
        await channel.disconnect()
    }

    // MARK: - Section 6 draft strings

    @Test func draftStringsMatchContractSection6() {
        #expect(Copy.Preview.title == "Preview")
        #expect(Copy.Preview.app == "App")
        #expect(Copy.Preview.simulator == "Simulator")
        #expect(Copy.Preview.window == "Window")
        #expect(Copy.Preview.tablet == "Tablet")
        #expect(Copy.Preview.phone == "Phone")
        #expect(Copy.Preview.fit == "Fit")
        #expect(Copy.Preview.desktop == "Desktop")
        #expect(Copy.Preview.point == "Point")
        #expect(Copy.Preview.record == "Record")
        #expect(Copy.Preview.stopRecording == "Stop recording")
        #expect(Copy.Preview.signIn == "Sign-in")
        #expect(Copy.Preview.proof == "Proof")
        #expect(Copy.Preview.reload == "Reload")
        #expect(Copy.Preview.autoReload == "Auto-reload")
        #expect(Copy.Preview.find == "Find")
        #expect(Copy.Preview.noMatches == "No matches")
        #expect(Copy.Preview.empty == "No running app found for this project")
        #expect(Copy.Preview.looking == "Looking for a running app")
        #expect(Copy.Preview.enterAddress == "Enter address")
        #expect(Copy.Preview.runningOn(5173) == "App running on port 5173")
        #expect(Copy.Preview.overRelay(5173) == "127.0.0.1:5173 over relay")
        #expect(Copy.Preview.console(0, 1) == "Console: 0 errors, 1 failed load")
        #expect(Copy.Preview.console(1, 0) == "Console: 1 error, 0 failed loads")
        #expect(Copy.Preview.console(2, 3) == "Console: 2 errors, 3 failed loads")
        #expect(Copy.Preview.pinFallback("button", "Save", 96, 44) == "The button “Save”, 96 by 44")
        #expect(Copy.Preview.pinLimit == "A message can include at most 8 pointed items.")
        #expect(Copy.Preview.signInNote == "Sign-ins stay inside Preview for this project only. Models never see them directly.")
        #expect(Copy.Preview.clearSignIn == "Clear sign-in")
        #expect(Copy.Preview.signInMacOnly == "Sign in inside Preview on your computer.")
        #expect(Copy.Preview.noSimulator == "No iOS simulator is available on this computer.")
        #expect(Copy.Preview.askScreen == "macOS may ask for Screen Recording to show the simulator.")
        #expect(Copy.Preview.askAccessibility == "macOS may ask for Accessibility to tap inside the simulator.")
        #expect(Copy.Preview.portRefused == "Only apps started by this project can open here.")
        #expect(Copy.Preview.openMacView == "Open Preview on your computer to use the browser.")
        #expect(Copy.Preview.updateMac == "Update Hypergravity on your computer to use Preview and Proof.")
        #expect(Copy.Proof.title == "Proof")
        #expect(Copy.Proof.before == "Before")
        #expect(Copy.Proof.after == "After")
        #expect(Copy.Proof.capture == "Capture proof")
        #expect(Copy.Proof.saveBefore == "Save before")
        #expect(Copy.Proof.stale == "Out of date after edits")
        #expect(Copy.Proof.captureAgain == "Capture again")
        #expect(Copy.Proof.signInWarn == "Captured while signed in. Keep private.")
        #expect(Copy.Proof.macOnly == "Captured while signed in. View it on your computer.")
        #expect(Copy.Proof.sliderLabel == "Compare before and after")
    }
}

// MARK: - Test helpers

private final class FakePreviewSender: PreviewSender, PreviewHelper, @unchecked Sendable {
    var nextJSON = "{}"
    var nextError: Error?
    var lastMethod: String?
    var lastPath: String?
    var lastBodyData: Data?

    func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws -> Response {
        lastMethod = method
        lastPath = path
        lastBodyData = nil
        if let nextError { throw nextError }
        return try JSONDecoder().decode(Response.self, from: Data(nextJSON.utf8))
    }

    func send<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        body: Body,
        timeout: TimeInterval
    ) async throws -> Response {
        lastMethod = method
        lastPath = path
        lastBodyData = try JSONEncoder().encode(body)
        if let nextError { throw nextError }
        return try JSONDecoder().decode(Response.self, from: Data(nextJSON.utf8))
    }
}

@MainActor
private final class FrameCollector {
    enum Entry: Equatable, Sendable {
        case text(Data)
        case binary(Data)
    }

    private var recorded: [Entry] = []
    private var closed: Int?

    func recordText(_ data: Data) { recorded.append(.text(data)) }
    func recordBinary(_ data: Data) { recorded.append(.binary(data)) }
    func recordClose(_ code: Int) { closed = code }
    func count() -> Int { recorded.count }
    func entries() -> [Entry] { recorded }
    func closeCode() -> Int? { closed }
}

/// In-memory Noise_IKpsk2 responder implementing the Mac side of `MacChannel` for offline tests.
private final class FakeMacLine: MacLine, @unchecked Sendable {
    private let lock = NSLock()
    private let macKey: Noise.PrivateKey
    private let secret: Data
    private var responder: NoiseChannel?
    private var inbox: [Data] = []
    private var waiters: [CheckedContinuation<Data, Error>] = []
    private var isClosed = false
    private var _lastHTTPPath: String?
    private var _lastWSOpenData: Data?

    var lastHTTPPath: String? { lock.withLock { _lastHTTPPath } }
    var lastWSOpenData: Data? { lock.withLock { _lastWSOpenData } }

    init(macKey: Noise.PrivateKey, secret: Data) {
        self.macKey = macKey
        self.secret = secret
    }

    func open() async throws {}
    func room() async {}

    func read() async throws -> Data {
        try await withCheckedThrowingContinuation { cont in
            lock.lock()
            if !inbox.isEmpty {
                let next = inbox.removeFirst()
                lock.unlock()
                cont.resume(returning: next)
            } else if isClosed {
                lock.unlock()
                cont.resume(throwing: LineEnded())
            } else {
                waiters.append(cont)
                lock.unlock()
            }
        }
    }

    func write(_ packet: Data) {
        lock.lock()
        guard !isClosed else {
            lock.unlock()
            return
        }
        if responder == nil {
            do {
                let (answer, channel) = try finishHandshake(hello: packet)
                responder = channel
                let waiter = enqueueLocked(answer)
                lock.unlock()
                waiter?.resume(returning: answer)
            } catch {
                let waiting = closeLocked()
                lock.unlock()
                waiting.forEach { $0.resume(throwing: LineEnded()) }
            }
            return
        }
        guard let channel = responder, let frame = try? channel.open(packet), frame.count >= 5 else {
            let waiting = closeLocked()
            lock.unlock()
            waiting.forEach { $0.resume(throwing: LineEnded()) }
            return
        }
        let kind = frame[frame.startIndex]
        let number = frame.dropFirst().prefix(4).reduce(UInt32(0)) { $0 << 8 | UInt32($1) }
        let payload = Data(frame.dropFirst(5))
        var toDeliver: [(CheckedContinuation<Data, Error>?, Data)] = []
        switch kind {
        case UInt8(ascii: "P"):
            if let sealed = sealLocked("Q", 0, Data()) { toDeliver.append(sealed) }
        case UInt8(ascii: "H"):
            if let obj = try? JSONSerialization.jsonObject(with: payload) as? [String: Any] {
                _lastHTTPPath = obj["path"] as? String
            }
            let head = Data(#"{"status":200,"headers":[["Set-Cookie","one=1; Path=/"],["Set-Cookie","two=2; HttpOnly"],["Content-Type","text/plain"]]}"#.utf8)
            if let sealed = sealLocked("H", number, head) { toDeliver.append(sealed) }
            if let sealed = sealLocked("E", number, Data("ok".utf8)) { toDeliver.append(sealed) }
        case UInt8(ascii: "W"):
            _lastWSOpenData = payload
            if let sealed = sealLocked("W", number, Data()) { toDeliver.append(sealed) }
        case UInt8(ascii: "M"), UInt8(ascii: "T"), UInt8(ascii: "C"), UInt8(ascii: "B"):
            if let sealed = sealLocked(Character(UnicodeScalar(kind)), number, payload) { toDeliver.append(sealed) }
        default:
            break
        }
        lock.unlock()
        for (waiter, bytes) in toDeliver {
            waiter?.resume(returning: bytes)
        }
    }

    func injectPicture(_ data: Data) {
        lock.lock()
        var packets: [(CheckedContinuation<Data, Error>?, Data)] = []
        for start in stride(from: 0, to: data.count, by: 50000) {
            let end = min(start + 50000, data.count)
            if let packet = sealLocked(end == data.count ? "F" : "B", 1, data[start..<end]) { packets.append(packet) }
        }
        lock.unlock()
        for (waiter, bytes) in packets { waiter?.resume(returning: bytes) }
    }

    func injectInterleaved(stream number: UInt32) {
        lock.lock()
        var toDeliver: [(CheckedContinuation<Data, Error>?, Data)] = []
        if let first = sealLocked("M", number, Data("half".utf8)) { toDeliver.append(first) }
        if let second = sealLocked("B", number, Data([0x01, 0x02])) { toDeliver.append(second) }
        lock.unlock()
        for (waiter, bytes) in toDeliver {
            waiter?.resume(returning: bytes)
        }
    }

    func close() {
        lock.lock()
        let waiting = closeLocked()
        lock.unlock()
        waiting.forEach { $0.resume(throwing: LineEnded()) }
    }

    private func closeLocked() -> [CheckedContinuation<Data, Error>] {
        isClosed = true
        let waiting = waiters
        waiters = []
        return waiting
    }

    private func enqueueLocked(_ bytes: Data) -> CheckedContinuation<Data, Error>? {
        if !waiters.isEmpty {
            return waiters.removeFirst()
        }
        inbox.append(bytes)
        return nil
    }

    private func sealLocked(_ kind: Character, _ number: UInt32, _ data: Data) -> (CheckedContinuation<Data, Error>?, Data)? {
        guard let responder else { return nil }
        var frame = Data(capacity: 5 + data.count)
        frame.append(kind.asciiValue ?? 0)
        withUnsafeBytes(of: number.bigEndian) { frame.append(contentsOf: $0) }
        frame.append(data)
        guard let packet = try? responder.seal(frame) else { return nil }
        return (enqueueLocked(packet), packet)
    }

    private func finishHandshake(hello: Data) throws -> (Data, NoiseChannel) {
        guard hello.count == 115, hello.prefix(3) == PhoneKeys.version else {
            throw NoiseError()
        }
        let body = Data(hello.dropFirst(3))
        let re = body.subdata(in: 0..<32)
        let encRS = body.subdata(in: 32..<80)
        let encPayload = body.subdata(in: 80..<112)

        let macPub = macKey.publicKey.rawRepresentation
        var state = ResponderSymmetric(prologue: PhoneKeys.version, responder: macPub)
        state.mix(hash: re)
        state.mix(key: re)
        try state.mix(own: macKey, other: re)
        let rs = try state.decrypt(encRS)
        try state.mix(own: macKey, other: rs)
        _ = try state.decrypt(encPayload)

        let eph = Noise.PrivateKey()
        let ephPub = eph.publicKey.rawRepresentation
        state.mix(hash: ephPub)
        state.mix(key: ephPub)
        try state.mix(own: eph, other: re)
        try state.mix(own: eph, other: rs)
        state.mix(secret: secret)
        let encMac = try state.encrypt(macPub)
        let keys = state.split()
        return (ephPub + encMac, NoiseChannel(send: keys[1], receive: keys[0]))
    }
}

private struct ResponderSymmetric {
    private var hash = Noise.name
    private var chain = Noise.name
    private var key = SymmetricKey(size: .bits256)

    init(prologue: Data, responder: Data) {
        mix(hash: prologue)
        mix(hash: responder)
    }

    mutating func mix(hash data: Data) {
        hash = Data(SHA256.hash(data: hash + data))
    }

    private func expand(_ material: Data, _ parts: Int) -> [Data] {
        let made = HKDF<SHA256>.deriveKey(
            inputKeyMaterial: SymmetricKey(data: material),
            salt: chain,
            info: Data(),
            outputByteCount: parts * Noise.keySize
        ).withUnsafeBytes { Data($0) }
        return (0..<parts).map { made.subdata(in: $0 * Noise.keySize..<($0 + 1) * Noise.keySize) }
    }

    mutating func mix(key material: Data) {
        let made = expand(material, 2)
        chain = made[0]
        key = SymmetricKey(data: made[1])
    }

    mutating func mix(own: Noise.PrivateKey, other: Data) throws {
        let shared = try own.sharedSecretFromKeyAgreement(with: Noise.PublicKey(rawRepresentation: other))
        mix(key: shared.withUnsafeBytes { Data($0) })
    }

    mutating func mix(secret: Data) {
        let made = expand(secret, 3)
        chain = made[0]
        mix(hash: made[1])
        key = SymmetricKey(data: made[2])
    }

    mutating func encrypt(_ data: Data) throws -> Data {
        let nonce = try AES.GCM.Nonce(data: Data(count: 12))
        let box = try AES.GCM.seal(data, using: key, nonce: nonce, authenticating: hash)
        let combined = box.ciphertext + box.tag
        mix(hash: combined)
        return combined
    }

    mutating func decrypt(_ box: Data) throws -> Data {
        let nonce = try AES.GCM.Nonce(data: Data(count: 12))
        let sealed = try AES.GCM.SealedBox(
            nonce: nonce,
            ciphertext: box.dropLast(Noise.tagSize),
            tag: box.suffix(Noise.tagSize)
        )
        let data = try AES.GCM.open(sealed, using: key, authenticating: hash)
        mix(hash: box)
        return data
    }

    func split() -> [Data] { expand(Data(), 2) }
}
