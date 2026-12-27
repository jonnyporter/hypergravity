import XCTest
import JavaScriptCore
import WebKit

@MainActor
final class PreviewTests: XCTestCase {
    // MARK: - Navigation gating and subresource content rules

    func testNavigationPolicyAllowlistsProjectPortsAndExactOriginsOnly() throws {
        let policy = PreviewNavigationPolicy(
            projectPorts: [5173, 8765, 1234, 9123],
            allowedOrigins: ["https://docs.stripe.com"],
            helperPort: 8765,
            lmStudioPort: 1234,
            permissionBridgePorts: [9123]
        )

        // Allowed project loopback ports and exact external origin.
        XCTAssertTrue(policy.allowsNavigation(to: "http://127.0.0.1:5173/checkout"))
        XCTAssertTrue(policy.allowsNavigation(to: "http://localhost:5173/"))
        XCTAssertTrue(policy.allowsNavigation(to: "http://[::1]:5173/app"))
        XCTAssertTrue(policy.allowsNavigation(to: "https://docs.stripe.com/api"))
        XCTAssertTrue(policy.allows(url: URL(string: "https://docs.stripe.com/iframe")!, isMainFrame: false))
        XCTAssertTrue(policy.allows(url: URL(string: "about:blank")!, isMainFrame: false))

        // Helper, LM Studio, and PermissionBridge ports rejected across loopback aliases even if listed in projectPorts.
        for blockedPort in [8765, 1234, 9123] {
            XCTAssertFalse(policy.allowsNavigation(to: "http://127.0.0.1:\(blockedPort)/api/status"))
            XCTAssertFalse(policy.allowsNavigation(to: "http://localhost:\(blockedPort)/v1/models"))
            XCTAssertFalse(policy.allowsNavigation(to: "http://[::1]:\(blockedPort)/mcp"))
            XCTAssertFalse(policy.allowsNavigation(to: "http://127.0.0.2:\(blockedPort)/"))
            XCTAssertFalse(policy.allowsNavigation(to: "http://[::ffff:127.0.0.1]:\(blockedPort)/"))
            XCTAssertFalse(policy.allowsNavigation(to: "http://0.0.0.0:\(blockedPort)/"))
            XCTAssertFalse(policy.allows(url: URL(string: "http://127.0.0.1:\(blockedPort)/frame")!, isMainFrame: false))
        }

        // Unapproved ports, subdomains, HTTP external, userinfo, and non-HTTP schemes rejected.
        XCTAssertFalse(policy.allowsNavigation(to: "http://127.0.0.1:3000/"))
        XCTAssertFalse(policy.allowsNavigation(to: "https://api.stripe.com/v1"))
        XCTAssertFalse(policy.allowsNavigation(to: "http://docs.stripe.com/api"))
        XCTAssertFalse(policy.allowsNavigation(to: "https://user:pass@docs.stripe.com/"))
        XCTAssertFalse(policy.allowsNavigation(to: "file:///etc/passwd"))
        XCTAssertFalse(policy.allowsNavigation(to: "javascript:alert(1)"))

        // Content rule list defaults to deny and omits blocked ports from ignore-previous-rules.
        let rulesData = try XCTUnwrap(policy.contentRuleListJSON().data(using: .utf8))
        let rules = try XCTUnwrap(JSONSerialization.jsonObject(with: rulesData) as? [[String: Any]])
        let allowFilters = rules.compactMap { rule -> String? in
            guard (rule["action"] as? [String: Any])?["type"] as? String == "ignore-previous-rules" else { return nil }
            return (rule["trigger"] as? [String: Any])?["url-filter"] as? String
        }
        let blockFilters = rules.compactMap { rule -> String? in
            guard (rule["action"] as? [String: Any])?["type"] as? String == "block" else { return nil }
            return (rule["trigger"] as? [String: Any])?["url-filter"] as? String
        }
        XCTAssertTrue(blockFilters.contains(".*"))
        XCTAssertTrue(allowFilters.contains { $0.contains(":5173") })
        XCTAssertTrue(allowFilters.contains { $0.contains("docs\\.stripe\\.com") })
        for blockedPort in [8765, 1234, 9123] {
            XCTAssertFalse(allowFilters.contains { $0.contains(":\(blockedPort)") })
            XCTAssertTrue(blockFilters.contains { $0.contains(":\(blockedPort)") })
        }
    }

    func testContentRuleListUsesExactSchemeAndPort() async throws {
        let filters = PreviewNavigationPolicy.contentRuleFilters
        XCTAssertEqual(filters("https://docs.stripe.com", [8765, 1234]), [
            "^https://docs\\.stripe\\.com(:443)?/", "^wss://docs\\.stripe\\.com(:443)?/"
        ])
        for origin in ["http://127.0.0.1:8765", "https://*.stripe.com", "https://example.org:8765",
                       "https://127.0.0.1", "https://localhost:5173"] {
            XCTAssertTrue(filters(origin, [8765]).isEmpty)
        }
        let policy = PreviewNavigationPolicy(projectPorts: [5173, 8765], allowedOrigins: ["https://docs.stripe.com"])
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = try XCTUnwrap(WKContentRuleListStore(url: folder))
        _ = try await store.compileContentRuleList(forIdentifier: "test", encodedContentRuleList: policy.contentRuleListJSON())
    }

    // MARK: - Per-project store isolation and origin-only cookie sync

    func testStoreIdentifiersAreDeterministicAndIsolatedPerProject() {
        let idA1 = PreviewCookieOriginSync.storeIdentifier(for: "/Users/me/work/app-a")
        let idA2 = PreviewCookieOriginSync.storeIdentifier(for: "/Users/me/work/app-a/")
        let idB = PreviewCookieOriginSync.storeIdentifier(for: "/Users/me/work/app-b")
        XCTAssertEqual(idA1, idA2)
        XCTAssertNotEqual(idA1, idB)
    }

    func testCookieOriginSyncExtractsOriginsOnlyWithoutCookieValues() {
        let cookies = [
            PreviewCookieRecord(domain: ".stripe.com", isSecure: true),
            PreviewCookieRecord(domain: "app.example.com", isSecure: false),
            PreviewCookieRecord(domain: "127.0.0.1", isSecure: false),
            PreviewCookieRecord(domain: "localhost", isSecure: false, ports: [4173]),
            PreviewCookieRecord(domain: "*.wildcard.com", isSecure: true),
        ]
        let origins = PreviewCookieOriginSync.origins(from: cookies, projectPorts: [5173])
        XCTAssertEqual(origins, [
            "https://stripe.com",
            "https://app.example.com",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
        ])
        XCTAssertTrue(PreviewCookieOriginSync.cookieMatches(cookies[0], origin: "https://docs.stripe.com"))
        XCTAssertFalse(PreviewCookieOriginSync.cookieMatches(cookies[0], origin: "https://evil.com"))
        XCTAssertTrue(PreviewCookieOriginSync.recordMatches("stripe.com", origin: "https://dashboard.stripe.com"))
        XCTAssertFalse(PreviewCookieOriginSync.recordMatches("com", origin: "https://dashboard.stripe.com"))
    }

    func testClearSignInClearsHelperFlagOnlyAfterDeletingStoreData() async {
        let helper = FakePreviewHelper()
        let macApp = FakeMacAppClient()
        let store = FakeDataStore(initialOrigins: ["https://app.example.com"])
        let controller = PreviewController(
            sessionID: "s1",
            projectPath: "/work/app",
            previewHelper: helper,
            macAppClient: macApp,
            dataStore: store
        )

        await controller.syncCookieOrigins()
        XCTAssertEqual(controller.activeSignInOrigins, ["https://app.example.com"])
        XCTAssertTrue(controller.proofHadSignIn)
        XCTAssertEqual(macApp.signInCalls.count, 1)
        XCTAssertEqual(macApp.signInCalls[0].origin, "https://app.example.com")
        XCTAssertTrue(macApp.signInCalls[0].active)

        // When store deletion fails, the helper flag must NOT be cleared.
        store.failDelete = true
        let blocked = await controller.clearSignIn(origin: "https://app.example.com")
        XCTAssertFalse(blocked)
        XCTAssertEqual(macApp.signInCalls.count, 1)
        XCTAssertEqual(controller.signInProblem, Copy.Preview.signInBlocked)
        XCTAssertEqual(controller.activeSignInOrigins, ["https://app.example.com"])

        // When store deletion succeeds, delete runs before the helper active:false call.
        store.failDelete = false
        var events: [String] = []
        store.onDelete = { events.append("delete:\($0)") }
        macApp.onSignIn = { events.append("helper:\($0.origin):\($0.active)") }
        let cleared = await controller.clearSignIn(origin: "https://app.example.com")
        XCTAssertTrue(cleared)
        XCTAssertEqual(events, ["delete:https://app.example.com", "helper:https://app.example.com:false"])
        XCTAssertFalse(controller.hasActiveSignIn)
    }

    func testClearSignInKeepsLocalGuardIfHelperRejectsClear() async {
        let helper = FakePreviewHelper()
        let macApp = FakeMacAppClient()
        let store = FakeDataStore(initialOrigins: ["https://app.example.com"])
        let controller = PreviewController(
            sessionID: "s1",
            projectPath: "/work/app",
            previewHelper: helper,
            macAppClient: macApp,
            dataStore: store
        )
        await controller.syncCookieOrigins()
        macApp.signInError = APIError.forbidden("Missing X-HG-Mac-App")
        let cleared = await controller.clearSignIn(origin: "https://app.example.com")
        XCTAssertFalse(cleared)
        XCTAssertTrue(controller.hasActiveSignIn)
        XCTAssertEqual(controller.signInProblem, Copy.Preview.signInMacAppMissing)
    }

    func testStartupSyncReportsCookieOriginsOnly() async {
        let store = FakeDataStore(initialOrigins: ["https://auth.example.com", "http://127.0.0.1:5173"])
        let macApp = FakeMacAppClient()
        let synced = await PreviewController.syncOnStartup(
            projectPath: "/work/app",
            sessionID: "s1",
            projectPorts: [5173],
            dataStore: store,
            macAppClient: macApp
        )
        XCTAssertEqual(synced, ["https://auth.example.com", "http://127.0.0.1:5173"])
        XCTAssertEqual(macApp.signInCalls.map(\.origin), ["http://127.0.0.1:5173", "https://auth.example.com"])
        XCTAssertTrue(macApp.signInCalls.allSatisfy(\.active))
    }

    // MARK: - X-HG-Mac-App header

    func testMacAppRequestBuilderAttachesSecretOnlyWhenPresent() throws {
        let withSecret = try MacAppRequestBuilder.makeRequest(
            baseURL: "http://127.0.0.1:8765",
            bearerToken: "tok",
            macAppSecret: "ephemeral-secret",
            method: "POST",
            path: "/api/preview/sign-in",
            body: Data("{}".utf8)
        )
        XCTAssertEqual(withSecret.value(forHTTPHeaderField: "X-Hypergravity-Sure"), "1")
        XCTAssertEqual(withSecret.value(forHTTPHeaderField: "Authorization"), "Bearer tok")
        XCTAssertEqual(withSecret.value(forHTTPHeaderField: MacAppRequestBuilder.headerName), "ephemeral-secret")

        let withoutSecret = try MacAppRequestBuilder.makeRequest(
            baseURL: "http://127.0.0.1:8765",
            bearerToken: "tok",
            macAppSecret: nil,
            method: "POST",
            path: "/api/sessions/s1/browser/result",
            body: Data("{}".utf8)
        )
        XCTAssertNil(withoutSecret.value(forHTTPHeaderField: MacAppRequestBuilder.headerName))

        XCTAssertThrowsError(try MacAppRequestBuilder.makeRequest(
            baseURL: "https://example.com",
            bearerToken: "tok",
            macAppSecret: "ephemeral-secret",
            method: "POST",
            path: "/api/preview/sign-in"
        ))
    }

    // MARK: - Buffers, header scrubbing, and 200-entry cap

    func testEntryBufferCapsDefaultDisplayAt200AndRetains1000() {
        var buffer = PreviewEntryBuffer<PreviewConsoleEntry>()
        for i in 1...1050 {
            buffer.append(PreviewConsoleEntry(level: i % 10 == 0 ? "error" : "log", text: "line \(i)"))
        }
        XCTAssertEqual(buffer.totalCount, 1000)
        XCTAssertEqual(buffer.visible.count, 200)
        XCTAssertEqual(buffer.visible.first?.text, "line 851")
        XCTAssertEqual(buffer.visible.last?.text, "line 1050")
        XCTAssertEqual(buffer.hiddenOlderCount, 800)
        buffer.showOlder = true
        XCTAssertEqual(buffer.visible.count, 1000)
        XCTAssertEqual(buffer.visible.first?.text, "line 51")
        buffer.clear()
        XCTAssertEqual(buffer.totalCount, 0)
    }

    func testHeaderScrubberRemovesCookieAndAuthorizationWithInvisibleChars() {
        let cleaned = PreviewHeaderScrubber.stripHeaders([
            "Co\u{200B}okie": "sid=secret",
            "Set-Cookie": "sid=secret",
            "Authorization": "Bearer secret",
            "Proxy-Authorization": "Basic secret",
            "Content-Type": "application/json",
        ])
        XCTAssertEqual(cleaned, ["Content-Type": "application/json"])

        let scrubbedJSON = PreviewHeaderScrubber.stripJSONValue(.object([
            "headers": .object([
                "Cookie": .string("a=b"),
                "Accept": .string("application/json"),
            ]),
            "text": .string("Authorization: Bearer abc\nok"),
        ]))
        guard case let .object(dict) = scrubbedJSON,
              case let .object(headers) = dict["headers"] else {
            XCTFail("Expected object payload")
            return
        }
        XCTAssertEqual(headers, ["Accept": .string("application/json")])
        XCTAssertEqual(dict["text"], .string("ok"))
    }

    // MARK: - Pointer script, pins, and sensitive field redaction

    func testPageCannotForgeAPinOrChangeTheTargetAfterLook() throws {
        let context = try XCTUnwrap(JSContext())
        context.exceptionHandler = { _, error in XCTFail(error?.toString() ?? "Script error") }
        context.evaluateScript("""
            function Navigator() {} function Document() {}
            var window = this, document = {addEventListener(){}}, seen = [], events = {}, clicks = 0;
            var location = {href:"https://example.org/", origin:"https://example.org"};
            var webkit = {messageHandlers: {hgPreview: {postMessage(m){seen.push(m)}}}};
            function addEventListener(name, callback) {events[name] = callback}
            var target = { tagName:"button",nodeType:1, isConnected:true, innerText:"Open", id:"button",
                getAttribute(){return null}, click(){clicks++},
                getBoundingClientRect(){return {width:5,height:3,left:2,top:2}} };
            document.querySelectorAll = function(){return [target]};
            document.elementFromPoint = function(){return target};
            """)
        context.evaluateScript(PreviewPointerScript.restrictPage)
        context.evaluateScript(PreviewPointerScript.source(accentHex: "#9297ff"))
        context.evaluateScript("""
            __hgPreview.setPointing(true);
            events.click({isTrusted:false,target});
            if(seen.length) throw Error("forged pin");
            __hgPreview.pointAt(2,3);
            if(seen.length!==1 || seen[0].text!=="Open" || clicks) throw Error("point did not isolate the click");
            let ref = __hgPreview.execute("browser_look",{}).payload.elements[0].ref;
            __hgPreview.execute("browser_click",{target:ref});
            if(clicks!==1) throw Error("valid click failed");
            target.innerText="Changed";
            __hgPreview.execute("browser_click",{target:ref});
            __hgPreview.execute("browser_click",{target:"#button"});
            if(clicks!==1) throw Error("stale reference");
            """)
    }

    func testProofLoaderRejectsOtherSessionsBeforeAnyDownload() async {
        let api = APIClient(config: ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:9", token: "test"))
        let loader = ProofMediaLoader.mac(client: api, sessionID: "only")
        for path in ["/api/sessions/other/proof/abc", "/api/sessions/only/proof/..", "/api/sessions/only/proof/abc?extra"] {
            do {
                _ = try await loader.fetch(path)
                XCTFail("Unrelated path accepted")
            } catch { XCTAssertEqual(error as? ProofMedia.MediaError, .invalidFormat) }
        }
    }

    func testPointerScriptParsesPinsAndRedactsSensitiveFields() throws {
        let script = PreviewPointerScript.source(accentHex: "#9297ff")
        XCTAssertTrue(script.contains("__hgPreview"))
        XCTAssertTrue(script.contains("_debugSource"))
        XCTAssertTrue(script.contains("__svelte_meta"))

        let withSource = try XCTUnwrap(PreviewPointerScript.parseMessage([
            "kind": "pin",
            "role": "button",
            "text": "Save",
            "selector": "footer > button.save",
            "rect": [10, 20, 96, 44],
            "sourceFile": "src/Checkout.tsx",
            "sourceLine": 41,
            "isSensitive": false,
        ]))
        guard case let .pin(payload) = withSource else {
            XCTFail("Expected pin message")
            return
        }
        let pin = PreviewPointerScript.makePin(from: payload, id: "pin_1")
        XCTAssertEqual(pin.label, "The button Save, Checkout.tsx:41")
        XCTAssertEqual(pin.sourceFile, "src/Checkout.tsx")
        XCTAssertEqual(pin.sourceLine, 41)

        let fallback = PreviewPointerScript.makePin(
            from: PreviewScriptMessage.PinPayload(
                role: "button",
                text: "Save",
                selector: "button.save",
                rect: [0, 0, 96, 44],
                sourceFile: nil,
                sourceLine: nil,
                isSensitive: false
            ),
            id: "pin_2"
        )
        XCTAssertEqual(fallback.displayLabel, "The button “Save”, 96 by 44")

        let sensitive = PreviewPointerScript.makePin(
            from: PreviewScriptMessage.PinPayload(
                role: "input",
                text: "hunter2",
                selector: "input[type=password]",
                rect: [0, 0, 120, 32],
                sourceFile: nil,
                sourceLine: nil,
                isSensitive: true
            ),
            imageDataURL: "data:image/jpeg;base64,AA==",
            id: "pin_3"
        )
        XCTAssertNil(sensitive.text)
        XCTAssertNil(sensitive.imageDataURL)

        XCTAssertEqual(PreviewPointerScript.convertJSON(NSNumber(value: true)), .bool(true))
        XCTAssertEqual(PreviewPointerScript.convertJSON(NSNumber(value: 1)), .int(1))
        XCTAssertEqual(PreviewPointerScript.convertJSON(NSNumber(value: 1e25)), .double(1e25))
    }

    func testControllerCapsPinsAtEightAndSuppressesCropsWhenSignedIn() async {
        let helper = FakePreviewHelper()
        let macApp = FakeMacAppClient()
        let store = FakeDataStore(initialOrigins: ["https://app.example.com"])
        let bridge = FakeWebViewBridge()
        let controller = PreviewController(
            sessionID: "s1",
            projectPath: "/work/app",
            previewHelper: helper,
            macAppClient: macApp,
            dataStore: store
        )
        controller.bindBridge(bridge)
        await controller.syncCookieOrigins()

        for index in 1...9 {
            await controller.appendPin(from: PreviewScriptMessage.PinPayload(
                role: "button",
                text: "Btn \(index)",
                selector: "button.\(index)",
                rect: [0, 0, 60, 30],
                sourceFile: nil,
                sourceLine: nil,
                isSensitive: false
            ))
        }
        XCTAssertEqual(controller.draftPins.count, 8)
        XCTAssertEqual(controller.pinProblem, Copy.Preview.pinLimit)
        XCTAssertTrue(controller.draftPins.allSatisfy { $0.imageDataURL == nil })
        XCTAssertEqual(bridge.snapshotCount, 0)
    }

    // MARK: - Debounced auto-reload and HMR skip

    func testAutoReloadDebouncesAgentAndManualSavesAndSkipsAfterHMR() async {
        var reloads = 0
        let scheduler = PreviewReloadScheduler(
            agentDelay: .milliseconds(10),
            manualDelay: .milliseconds(40),
            sleep: { duration in try? await Task.sleep(for: duration) }
        )
        scheduler.onReload = { reloads += 1 }

        // Agent write reloads after debounce.
        scheduler.noteFileChanged(source: .agent)
        try? await Task.sleep(for: .milliseconds(35))
        XCTAssertEqual(reloads, 1)

        // HMR arriving after file change skips reload.
        scheduler.noteFileChanged(source: .manual)
        scheduler.noteHMRUpdate()
        try? await Task.sleep(for: .milliseconds(60))
        XCTAssertEqual(reloads, 1)

        // Turning auto-reload off cancels pending reload.
        scheduler.noteFileChanged(source: .agent)
        scheduler.autoReload = false
        try? await Task.sleep(for: .milliseconds(35))
        XCTAssertEqual(reloads, 1)
    }

    // MARK: - Viewport sizing and recording limits

    func testViewportLayoutAndRecordingLimits() {
        let tablet = PreviewViewportLayout.compute(size: .tablet, available: CGSize(width: 440, height: 700))
        XCTAssertEqual(tablet.contentSize, CGSize(width: 768, height: 1024))
        XCTAssertLessThan(tablet.scale, 1)
        XCTAssertLessThanOrEqual(tablet.frameSize.width, 440)

        let phone = PreviewViewportLayout.compute(size: .phone, available: CGSize(width: 500, height: 900))
        XCTAssertEqual(phone.contentSize, CGSize(width: 390, height: 844))
        XCTAssertEqual(phone.scale, 1)

        let window = PreviewViewportLayout.compute(size: .window, available: CGSize(width: 440, height: 700))
        XCTAssertEqual(window.contentSize, CGSize(width: 440, height: 700))
        XCTAssertEqual(window.scale, 1)

        XCTAssertEqual(PreviewRecordingLimits.evenDimension(391), 390)
        XCTAssertNil(PreviewRecordingLimits.shouldStop(elapsed: 59, byteCount: 1_000))
        XCTAssertEqual(PreviewRecordingLimits.shouldStop(elapsed: 60, byteCount: 1_000), Copy.Preview.recordingLimit)
        XCTAssertEqual(PreviewRecordingLimits.shouldStop(elapsed: 10, byteCount: 20 * 1024 * 1024), Copy.Preview.recordingTooLarge)
    }

    // MARK: - Older helper 404/405 guards and browserCommand handling

    func testOlderHelperFallbackKeepsManualLocalURLWorkingAndProofOpens() async {
        let helper = FakePreviewHelper()
        helper.previewError = APIError.serverError(statusCode: 404, message: "Not Found")
        helper.proofError = APIError.serverError(statusCode: 405, message: "Method Not Allowed")
        let macApp = FakeMacAppClient()
        let store = FakeDataStore()
        let bridge = FakeWebViewBridge()
        let controller = PreviewController(
            sessionID: "s1",
            projectPath: "/work/app",
            previewHelper: helper,
            macAppClient: macApp,
            dataStore: store
        )
        controller.bindBridge(bridge)

        await controller.loadPreviewAndProof()
        XCTAssertTrue(controller.isPreviewUnsupported)
        XCTAssertTrue(controller.isProofUnsupported)

        // Manual local port works, while helper port stays blocked.
        controller.navigate(to: "http://127.0.0.1:5173")
        XCTAssertEqual(bridge.loadedURLs.last?.absoluteString, "http://127.0.0.1:5173")
        controller.navigate(to: "http://127.0.0.1:8765")
        XCTAssertEqual(controller.problem, Copy.Preview.portRefused)
        XCTAssertEqual(bridge.loadedURLs.count, 1)

        // Proof screen still opens even with no checks / unsupported route.
        await controller.openProof()
        XCTAssertTrue(controller.showsProof)
    }

    func testBrowserCommandsReturnCappedBuffersAndRejectBlockedURL() async {
        let helper = FakePreviewHelper()
        helper.previewInfo = PreviewInfo(port: 5173, url: "http://127.0.0.1:5173", projectPorts: [5173])
        let macApp = FakeMacAppClient()
        let store = FakeDataStore()
        let bridge = FakeWebViewBridge()
        let controller = PreviewController(
            sessionID: "s1",
            projectPath: "/work/app",
            previewHelper: helper,
            macAppClient: macApp,
            dataStore: store
        )
        controller.bindBridge(bridge)
        await controller.loadPreviewAndProof()

        let context = await controller.executeBrowserCommand(.init(requestID: "context", tool: "preview_context"))
        XCTAssertTrue(context.ok)
        guard case let .object(fields) = context.payload else { return XCTFail("Missing Preview context") }
        XCTAssertEqual(fields["mode"], .string("app"))
        XCTAssertEqual(fields["origin"], .string("http://127.0.0.1:5173"))

        for i in 1...250 {
            controller.consoleBuffer.append(PreviewConsoleEntry(level: "error", text: "err \(i)"))
            controller.networkBuffer.append(PreviewNetworkEntry(
                method: "GET",
                url: "http://127.0.0.1:5173/api/\(i)",
                status: 500,
                ok: false,
                headers: ["Cookie": "secret=\(i)", "Accept": "application/json"]
            ))
        }
        XCTAssertEqual(controller.consoleErrorCount, 200)
        XCTAssertEqual(controller.failedRequestCount, 200)

        await controller.handleBrowserCommand(BrowserCommand(requestID: "br_1", tool: "browser_console"))
        await controller.handleBrowserCommand(BrowserCommand(requestID: "br_2", tool: "browser_network"))
        await controller.handleBrowserCommand(BrowserCommand(
            requestID: "br_3",
            tool: "browser_look",
            args: ["url": .string("http://127.0.0.1:8765/api/status")]
        ))

        XCTAssertEqual(macApp.browserResults.count, 3)
        if case let .object(consolePayload) = macApp.browserResults[0].payload,
           case let .array(consoleEntries) = consolePayload["entries"] {
            XCTAssertEqual(consoleEntries.count, 200)
        } else {
            XCTFail("Expected 200 console entries")
        }
        if case let .object(netPayload) = macApp.browserResults[1].payload,
           case let .array(netEntries) = netPayload["entries"],
           case let .object(lastEntry) = netEntries.last,
           case let .object(headers) = lastEntry["headers"] {
            XCTAssertEqual(netEntries.count, 200)
            XCTAssertNil(headers["Cookie"])
            XCTAssertEqual(headers["Accept"], .string("application/json"))
        } else {
            XCTFail("Expected 200 stripped network entries")
        }
        XCTAssertFalse(macApp.browserResults[2].ok)
    }

    func testBindBridgeLoadsQueuedURLAndDismissesProblem() {
        let helper = FakePreviewHelper()
        helper.previewInfo = PreviewInfo(port: 5173, url: "http://127.0.0.1:5173", projectPorts: [5173])
        let macApp = FakeMacAppClient()
        let store = FakeDataStore()
        let bridge = FakeWebViewBridge()
        let controller = PreviewController(
            sessionID: "s1",
            projectPath: "/work/app",
            previewHelper: helper,
            macAppClient: macApp,
            dataStore: store
        )

        controller.acceptStatus(helper.previewInfo)
        controller.navigate(to: "http://127.0.0.1:8765")
        XCTAssertNotNil(controller.problem)
        controller.dismissProblem()
        XCTAssertNil(controller.problem)

        controller.navigate(to: "http://127.0.0.1:5173/home")
        XCTAssertTrue(bridge.loadedURLs.isEmpty)
        controller.bindBridge(bridge)
        XCTAssertEqual(bridge.loadedURLs.map(\.absoluteString), ["http://127.0.0.1:5173/home"])
    }

    func testPhonePreviewOnlyKeepsASelectedServerWhileItRuns() {
        XCTAssertEqual(PreviewPhoneState.running([3000, 5173]).selection(keeping: 5173), 5173)
        XCTAssertEqual(PreviewPhoneState.running([3000]).selection(keeping: 5173), 3000)
        for state in [PreviewPhoneState.nothing, .unreachable, .updateMac] {
            XCTAssertNil(state.selection(keeping: 5173))
            XCTAssertTrue(state.ports.isEmpty)
        }
    }

    func testRemovedProjectPortDropsPageAndRejectsMessages() async {
        let controller = PreviewController(sessionID: "test", projectPath: "/project",
            previewHelper: FakePreviewHelper(), macAppClient: FakeMacAppClient(), dataStore: FakeDataStore())
        let url = "http://127.0.0.1:5173/page"
        controller.acceptStatus(PreviewInfo(port: 5173, url: url, projectPorts: [5173]))
        controller.navigate(to: url)
        XCTAssertEqual(controller.currentURL, url)
        let pin = ["kind": "pin", "role": "button", "text": "Example"]
        await controller.handleScriptMessage(pin, isMainFrame: false, sourceURL: URL(string: url))
        XCTAssertTrue(controller.draftPins.isEmpty)
        controller.acceptStatus(nil)
        XCTAssertNil(controller.currentURL)
        await controller.handleScriptMessage(pin, isMainFrame: true, sourceURL: URL(string: url))
        XCTAssertTrue(controller.draftPins.isEmpty)
    }

    func testSimulatorMapsOnlyTheVisibleDevice() {
        let bounds = CGSize(width: 400, height: 400)
        let phone = CGSize(width: 1170, height: 2532)
        let landscape = CGSize(width: phone.height, height: phone.width)
        for size in [phone, landscape] {
            XCTAssertEqual(SimulatorGeometry.point(CGPoint(x: 200, y: 200), in: bounds, image: size),
                           CGPoint(x: 0.5, y: 0.5))
        }
        for size in [phone, landscape] {
            let target = CGPoint(x: 0.12, y: 0.85)
            guard let marker = SimulatorGeometry.marker(target, in: bounds, image: size),
                  let back = SimulatorGeometry.point(marker, in: bounds, image: size) else {
                return XCTFail("Keyboard target missed the device")
            }
            XCTAssertEqual(back.x, target.x, accuracy: 0.0001)
            XCTAssertEqual(back.y, target.y, accuracy: 0.0001)
        }
        XCTAssertNil(SimulatorGeometry.marker(.zero, in: bounds, image: .zero))
        let left = CGPoint(x: 100, y: 200)
        XCTAssertNil(SimulatorGeometry.point(left, in: bounds, image: phone))
        XCTAssertEqual(SimulatorGeometry.point(left, in: bounds, image: landscape), CGPoint(x: 0.25, y: 0.5))
        XCTAssertFalse(SimulatorGeometry.matches("Phone Pro", name: "Phone", runtime: "iOS 19"))
        XCTAssertTrue(SimulatorGeometry.matches("Phone (iOS 19)", name: "Phone", runtime: "iOS 19"))
        XCTAssertFalse(MacSimulatorFrames.checkedJPEG(Data([255, 216, 255])))
    }

    func testSimulatorProofKeepsTreesAndPrivatePins() async throws {
        let mac = FakeMacAppClient()
        let controller = PreviewController(sessionID: "session", projectPath: "/app", previewHelper: FakePreviewHelper(),
            macAppClient: mac, dataStore: FakeDataStore(initialOrigins: ["https://example.com"]))
        controller.mode = .simulator
        controller.updateCurrentTree("before")
        await controller.captureProof(kind: .before)
        XCTAssertTrue(mac.uploads.isEmpty)
        let context = try XCTUnwrap(CGContext(data: nil, width: 160, height: 320, bitsPerComponent: 8,
            bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue))
        controller.simulatorImage = NSImage(cgImage: try XCTUnwrap(context.makeImage()), size: .zero)
        await controller.captureProof(kind: .before)
        controller.updateCurrentTree("after")
        await controller.captureProof(kind: .after)
        XCTAssertEqual(mac.uploads.map(\.tree), ["before", "after"])
        XCTAssertEqual(mac.uploads.map(\.kind), [.before, .after])
        XCTAssertTrue(mac.uploads.allSatisfy { $0.hadSignIn && $0.source == "simulator" })
        let url = try XCTUnwrap(mac.uploads.first?.dataURL)
        XCTAssertTrue(MacSimulatorFrames.checkedJPEG(try XCTUnwrap(Data(base64Encoded: String(url.dropFirst(23))))))
        controller.pinSimulator(CGPoint(x: 0.25, y: 0.5))
        XCTAssertEqual(controller.draftPins.first?.kind, .simulator)
        XCTAssertNil(controller.draftPins.first?.imageDataURL)
        controller.mode = .app
        XCTAssertNil(controller.simulatorImage)
    }

    func testPreviewOpensOncePerNewPortAndKeepsTabs() {
        let client = APIClient(config: ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:9", token: "test"))
        let conversation = Conversation(id: "s", client: client, startedAt: nil)
        XCTAssertNil(conversation.newPreviewPort(.init()))
        let info = PreviewInfo(port: 5173, projectPorts: [5173])
        XCTAssertEqual(conversation.newPreviewPort(info), 5173)
        XCTAssertNil(conversation.newPreviewPort(info))
        XCTAssertEqual(conversation.newPreviewPort(.init(port: 5173, projectPorts: [5173, 3000])), 3000)
        XCTAssertNil(conversation.newPreviewPort(info))
        XCTAssertEqual(WindowModel.Side.tabs(open: .preview, hasPlan: false, hasChecks: true, hasPreview: true),
                       [.changes, .checks, .preview, .files, .env])
        XCTAssertTrue(WindowModel.Side.tabs(open: .checks, hasPlan: false, hasChecks: false).contains(.checks))
        XCTAssertEqual(AppCommand.preview.shortcut.key, "7")
        XCTAssertEqual(AppCommand.preview.shortcut.modifiers, [.command, .option])
    }

    func testQueuedMessageRetainsPinsForSendNow() throws {
        let raw = #"{"id":"s","content":"Change","pins":[{"id":"pin_1","kind":"dom","label":"Save"}]}"#
        let steer = try JSONDecoder().decode(QueuedSteer.self, from: Data(raw.utf8))
        XCTAssertEqual(steer.pins.first?.label, "Save")
        let old = try JSONDecoder().decode(QueuedSteer.self, from: Data(#"{"id":"s"}"#.utf8))
        XCTAssertTrue(old.pins.isEmpty)
    }

    func testUnsentPinsStayInTheConversation() async {
        let client = APIClient(config: ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:9", token: "test"))
        let conversation = Conversation(id: "s", client: client, startedAt: nil)
        for i in 0...8 { conversation.addPin(PreviewPin(id: "pin_\(i)", kind: .dom, label: "Save")) }
        XCTAssertEqual(conversation.pins.count, 8)
        XCTAssertTrue(conversation.hasDraft)
        let original = conversation.pins
        conversation.draft = "Move these"
        await conversation.send()
        XCTAssertEqual(conversation.draft, "Move these")
        XCTAssertEqual(conversation.pins, original)
    }

    func testAttachAndDetachWireAndClearSocketHandler() async {
        let helper = FakePreviewHelper()
        helper.previewInfo = PreviewInfo(port: 5173, url: "http://127.0.0.1:5173", projectPorts: [5173])
        let macApp = FakeMacAppClient()
        let store = FakeDataStore()
        let controller = PreviewController(
            sessionID: "s1",
            projectPath: "/work/app",
            previewHelper: helper,
            macAppClient: macApp,
            dataStore: store
        )
        let client = APIClient(config: ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:9", token: "tok"))
        let socket = SessionSocket(sessionID: "s1", apiClient: client)

        await controller.attach(socket: socket)
        XCTAssertNotNil(socket.onBrowserCommand)
        await controller.detach()
        XCTAssertNil(socket.onBrowserCommand)
    }
}

// MARK: - Test doubles

@MainActor
private final class FakeDataStore: PreviewDataStoreManaging {
    let identifier = UUID()
    var storedOrigins: Set<String>
    var failDelete = false
    var onDelete: ((String) -> Void)?

    init(initialOrigins: Set<String> = []) {
        self.storedOrigins = initialOrigins
    }

    func cookieOrigins(projectPorts: Set<Int>, knownOrigins: Set<String>) async -> Set<String> {
        storedOrigins
    }

    func deleteData(forOrigin origin: String) async throws {
        if failDelete { throw PreviewStoreError.dataStillPresent }
        onDelete?(origin)
        storedOrigins.remove(origin)
    }
}

private final class FakePreviewHelper: PreviewHelper, @unchecked Sendable {
    var previewInfo = PreviewInfo()
    var previewError: Error?
    var proofSummary = ProofSummary()
    var proofError: Error?

    func fetchPreview(sessionID: String) async throws -> PreviewInfo {
        if let previewError { throw previewError }
        return previewInfo
    }

    func submitBrowserResult(sessionID: String, _ request: BrowserResultRequest) async throws -> PreviewAckResponse {
        PreviewAckResponse(ok: true)
    }

    func fetchSimulators() async throws -> [SimulatorInfo] { [] }
    func bootSimulator(_ request: SimulatorBootRequest) async throws -> SimulatorBootResponse { SimulatorBootResponse() }
    func tapSimulator(udid: String, _ request: SimulatorTapRequest) async throws -> PreviewAckResponse { PreviewAckResponse() }
    func updatePreviewSignIn(_ request: PreviewSignInRequest) async throws -> PreviewSignInResponse { PreviewSignInResponse() }

    func fetchProof(sessionID: String) async throws -> ProofSummary {
        if let proofError { throw proofError }
        return proofSummary
    }

    func captureProof(sessionID: String, _ request: ProofCaptureRequest) async throws -> ProofSummary {
        proofSummary
    }
}

private final class FakeMacAppClient: PreviewMacAppTransport, @unchecked Sendable {
    var uploads: [ProofCaptureRequest] = []
    var browserResults: [BrowserResultRequest] = []
    var signInCalls: [PreviewSignInRequest] = []
    var signInOrigins: Set<String> = []
    var signInError: Error?
    var onSignIn: ((PreviewSignInRequest) -> Void)?

    func submitBrowserResult(sessionID: String, _ request: BrowserResultRequest) async throws -> PreviewAckResponse {
        browserResults.append(request)
        return PreviewAckResponse(ok: true)
    }

    func updateSignIn(_ request: PreviewSignInRequest) async throws -> PreviewSignInResponse {
        if let signInError { throw signInError }
        signInCalls.append(request)
        onSignIn?(request)
        if request.active {
            signInOrigins.insert(request.origin)
        } else {
            signInOrigins.remove(request.origin)
        }
        return PreviewSignInResponse(active: request.active, origins: signInOrigins.sorted())
    }

    func captureProof(sessionID: String, _ request: ProofCaptureRequest) async throws -> ProofSummary {
        uploads.append(request)
        return ProofSummary(isStale: false, hadSignIn: request.hadSignIn)
    }

    func fetchProofMedia(path: String) async throws -> Data {
        Data()
    }
}

@MainActor
private final class FakeWebViewBridge: PreviewWebViewBridge {
    var boundsSize = CGSize(width: 440, height: 700)
    var loadedURLs: [URL] = []
    var snapshotCount = 0

    func load(url: URL) { loadedURLs.append(url) }
    func reload() {}
    func goBack() {}
    func goForward() {}
    func applyZoom(_ zoom: PreviewZoom) {}
    func setPointing(_ isOn: Bool) {}
    func setOptionHeld(_ isOn: Bool) {}
    func find(_ query: String, backwards: Bool, completion: @escaping @MainActor (Bool) -> Void) { completion(false) }
    func clearFind() {}
    func evaluateJavaScript(_ script: String) async throws -> Any? { ["ok": true, "payload": [:]] }
    func takeSnapshot(rect: CGRect?, maxWidth: CGFloat?) async -> NSImage? {
        snapshotCount += 1
        return nil
    }
    func applyContentRules(json: String, identifier: String) {}
}
