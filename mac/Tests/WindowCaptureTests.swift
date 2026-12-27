import AppKit
import SwiftUI
import XCTest

@MainActor
final class WindowCaptureTests: XCTestCase {
    private final class FakeSystem {
        var permissions = CapturePermissions(screenRecording: false, accessibility: false)
        var grantScreenOnRequest = false
        var grantAccessibilityOnRequest = false
        var screenRequests = 0
        var accessibilityRequests = 0
        var cursorPushes = 0
        var cursorPops = 0
        var monitorStarts = 0
        var monitorStops = 0
        var captureCalls = 0
        var ocrCalls = 0
        var window: CapturedWindowInfo? = CapturedWindowInfo(
            windowID: 42,
            pid: 999,
            bundleID: "com.apple.Safari",
            appName: "Safari",
            windowTitle: "Pricing",
            frame: CGRect(x: 0, y: 0, width: 800, height: 600)
        )
        var axOutcome: AXTextOutcome = .text("Hello from Safari")
        var ocrReply: String? = "OCR text"
        var capturedData = Data([0x89, 0x50, 0x4E, 0x47])
        var emitEvent: (@MainActor (WindowCaptureEventAction, CGPoint?) -> Void)?
        var selfPID: Int32 = 12_345
        var captureHook: (() async -> Void)?

        var system: WindowCapture.System {
            WindowCapture.System(
                checkPermissions: { self.permissions },
                requestScreenRecording: {
                    self.screenRequests += 1
                    if self.grantScreenOnRequest { self.permissions.screenRecording = true }
                    return self.permissions.screenRecording
                },
                requestAccessibility: {
                    self.accessibilityRequests += 1
                    if self.grantAccessibilityOnRequest { self.permissions.accessibility = true }
                    return self.permissions.accessibility
                },
                windowAtPoint: { _ in self.window },
                readAXText: { _ in self.axOutcome },
                captureImage: { _ in
                    self.captureCalls += 1
                    if let hook = self.captureHook {
                        await hook()
                    }
                    return self.capturedData
                },
                ocrImage: { _ in
                    self.ocrCalls += 1
                    return self.ocrReply
                },
                startMonitoring: { onEvent in
                    self.monitorStarts += 1
                    self.emitEvent = onEvent
                    return {
                        self.monitorStops += 1
                        self.emitEvent = nil
                    }
                },
                pushCursor: { self.cursorPushes += 1 },
                popCursor: { self.cursorPops += 1 },
                selfPID: selfPID
            )
        }
    }

    // MARK: - Privacy block list

    func testBlockedAppsAndSystemSettingsPrivacyPanes() {
        let blocked: [(String?, String?, String?)] = [
            ("com.apple.keychainaccess", "Keychain Access", "login"),
            ("com.apple.Passwords", "Passwords", "Passwords"),
            ("com.apple.SecurityAgent", "SecurityAgent", nil),
            ("com.apple.CoreAuthUI", "CoreAuthUI", nil),
            ("com.1password.1password", "1Password", "Vault"),
            ("com.agilebits.onepassword7", "1Password 7", "Vault"),
            ("com.bitwarden.desktop", "Bitwarden", "All items"),
            ("org.keepassxc.keepassxc", "KeePassXC", "Passwords.kdbx"),
            ("com.dashlane.dashlane", "Dashlane", nil),
            ("com.lastpass.lastpass", "LastPass", nil),
            ("in.sinew.enpass-desktop", "Enpass", nil),
            ("com.markmcguill.strongbox.mac", "Strongbox", nil),
            ("com.outercorner.secrets.mac", "Secrets", nil),
            ("me.proton.pass.electron", "Proton Pass", nil),
            ("com.yubico.yubioath", "Yubico Authenticator", nil),
            ("net.oovra.hypergravity.mac", "Hypergravity", "Main"),
            ("com.apple.systempreferences", "System Settings", "Privacy & Security"),
            ("com.apple.systempreferences", "System Settings", "Touch ID & Password"),
            ("com.apple.systempreferences", "System Settings", "Passwords"),
            ("com.apple.systempreferences", "System Settings", "System Settings"),
            ("com.apple.systempreferences", "System Settings", "System Preferences"),
            ("com.apple.systempreferences", "System Settings", "Settings"),
            ("com.apple.systempreferences", "System Settings", nil),
            ("com.apple.systempreferences", "System Settings", "   "),
            ("com.thirdparty.wrapper", "1Password", "Vault"),
            ("com.thirdparty.wrapper", "1Password 8", "Vault"),
            ("com.thirdparty.wrapper", "Passwords", "Items"),
            ("com.thirdparty.wrapper", "Keychain Access", "login"),
            (nil, "1Password", "Vault"),
            (nil, "Keychain Access", "login"),
        ]
        for (bundleID, name, title) in blocked {
            XCTAssertTrue(
                WindowCapturePolicy.isBlockedApp(bundleID: bundleID, appName: name, windowTitle: title),
                "Expected \(bundleID ?? "nil") / \(name ?? "nil") / \(title ?? "nil") to be blocked"
            )
        }

        let allowed: [(String?, String?, String?)] = [
            ("com.apple.Safari", "Safari", "Pricing"),
            ("com.apple.Notes", "Notes", "Passwords to rotate"),
            ("com.example.books", "Bookkeeper", "Ledger"),
            ("com.example.demo", "SecretsDemo", "Main"),
            ("com.apple.dt.Xcode", "Xcode", "WindowCapture.swift"),
            ("com.apple.systempreferences", "System Settings", "Displays"),
            ("com.apple.systempreferences", "System Settings", "Sound"),
        ]
        for (bundleID, name, title) in allowed {
            XCTAssertFalse(
                WindowCapturePolicy.isBlockedApp(bundleID: bundleID, appName: name, windowTitle: title),
                "Expected \(bundleID ?? "nil") / \(name ?? "nil") / \(title ?? "nil") to be allowed"
            )
        }

        XCTAssertTrue(
            WindowCapturePolicy.isBlockedApp(
                bundleID: "com.example.devbinary",
                appName: "DevApp",
                windowTitle: "Main",
                pid: 777,
                selfPID: 777
            )
        )
    }

    func testSelectTopWindowReturnsSelfHitAndSkipsTransparentWindows() {
        let bounds: [String: Any] = ["X": 0, "Y": 0, "Width": 500, "Height": 400]
        let entries: [[String: Any]] = [
            [
                kCGWindowLayer as String: 0,
                kCGWindowAlpha as String: 0.0,
                kCGWindowBounds as String: bounds,
                kCGWindowOwnerPID as String: 100,
                kCGWindowNumber as String: 1,
                kCGWindowOwnerName as String: "Overlay",
            ],
            [
                kCGWindowLayer as String: 0,
                kCGWindowAlpha as String: 1.0,
                kCGWindowBounds as String: bounds,
                kCGWindowOwnerPID as String: 777,
                kCGWindowNumber as String: 2,
                kCGWindowOwnerName as String: "Hypergravity",
                kCGWindowName as String: "Main",
            ],
            [
                kCGWindowLayer as String: 0,
                kCGWindowAlpha as String: 1.0,
                kCGWindowBounds as String: bounds,
                kCGWindowOwnerPID as String: 888,
                kCGWindowNumber as String: 3,
                kCGWindowOwnerName as String: "Safari",
                kCGWindowName as String: "Pricing",
            ],
        ]
        let selected = WindowCapturePolicy.selectTopWindow(from: entries, at: CGPoint(x: 100, y: 100)) { pid in
            if pid == 777 { return ("net.oovra.hypergravity.mac", "Hypergravity") }
            if pid == 888 { return ("com.apple.Safari", "Safari") }
            return (nil, nil)
        }
        XCTAssertEqual(selected?.pid, 777)
        XCTAssertEqual(selected?.windowID, 2)
        XCTAssertTrue(
            WindowCapturePolicy.isBlockedApp(
                bundleID: selected?.bundleID,
                appName: selected?.appName,
                windowTitle: selected?.windowTitle,
                pid: selected?.pid,
                selfPID: 777
            )
        )
    }

    // MARK: - Permissions flow

    func testPermissionsAreRequestedOnlyAfterReasonSheet() {
        let fake = FakeSystem()
        let capture = WindowCapture(system: fake.system)

        // Nothing requested before trigger.
        XCTAssertEqual(fake.screenRequests, 0)
        XCTAssertEqual(fake.accessibilityRequests, 0)

        capture.trigger()
        XCTAssertTrue(capture.showsPermissionSheet)
        XCTAssertFalse(capture.isArmed)
        XCTAssertEqual(fake.screenRequests, 0)
        XCTAssertEqual(fake.accessibilityRequests, 0)

        capture.dismissPermissionSheet()
        XCTAssertFalse(capture.showsPermissionSheet)
        XCTAssertEqual(fake.screenRequests, 0)
        XCTAssertEqual(fake.accessibilityRequests, 0)

        // Allowing without Screen Recording granted stays disarmed with a plain note.
        capture.trigger()
        capture.allowPermissions()
        XCTAssertEqual(fake.screenRequests, 1)
        XCTAssertEqual(fake.accessibilityRequests, 1)
        XCTAssertFalse(capture.isArmed)
        XCTAssertEqual(capture.problem, Copy.Docs.capturePermissionNeeded)

        // With Screen Recording granted and Accessibility denied, still shows permission sheet and refuses capture.
        fake.permissions.screenRecording = true
        capture.trigger()
        XCTAssertTrue(capture.showsPermissionSheet)
        XCTAssertFalse(capture.isArmed)
        capture.allowPermissions()
        XCTAssertFalse(capture.isArmed)
        XCTAssertEqual(capture.problem, Copy.Docs.captureAccessibilityNeeded)
        XCTAssertEqual(fake.cursorPushes, 0)
    }

    func testGrantedPermissionsArmImmediately() {
        let fake = FakeSystem()
        fake.permissions = CapturePermissions(screenRecording: true, accessibility: true)
        let capture = WindowCapture(system: fake.system)

        capture.trigger()
        XCTAssertFalse(capture.showsPermissionSheet)
        XCTAssertTrue(capture.isArmed)
        XCTAssertEqual(fake.monitorStarts, 1)
        XCTAssertEqual(fake.cursorPushes, 1)

        capture.cancel()
        capture.cancel()
        XCTAssertFalse(capture.isArmed)
        XCTAssertEqual(fake.monitorStops, 1)
        XCTAssertEqual(fake.cursorPops, 1)
    }

    // MARK: - Event gating

    func testArmEventClassificationAndCoordinateConversion() {
        XCTAssertEqual(WindowCapturePolicy.classifyKeyDown(keyCode: 53), .cancel)
        XCTAssertEqual(WindowCapturePolicy.classifyKeyDown(keyCode: 36), .ignore)

        XCTAssertEqual(WindowCapturePolicy.classifyMouseDown(modifierFlags: [.command, .shift], buttonNumber: 0), .capture)
        XCTAssertEqual(WindowCapturePolicy.classifyMouseDown(modifierFlags: [.command, .shift], buttonNumber: 1), .ignore)
        XCTAssertEqual(WindowCapturePolicy.classifyMouseDown(modifierFlags: [.command], buttonNumber: 0), .ignore)
        XCTAssertEqual(WindowCapturePolicy.classifyMouseDown(modifierFlags: [.shift], buttonNumber: 0), .ignore)
        XCTAssertEqual(WindowCapturePolicy.classifyMouseDown(modifierFlags: [], buttonNumber: 0), .ignore)
        XCTAssertEqual(WindowCapturePolicy.classifyMouseDown(modifierFlags: [.command, .shift, .option], buttonNumber: 0), .ignore)
        XCTAssertEqual(WindowCapturePolicy.classifyMouseDown(modifierFlags: [.command, .shift, .control], buttonNumber: 0), .ignore)

        XCTAssertEqual(
            WindowCapturePolicy.appKitToCGPoint(CGPoint(x: 100, y: 200), primaryScreenHeight: 1000),
            CGPoint(x: 100, y: 800)
        )
    }

    // MARK: - Capture refusals and OCR fallback

    func testBlockedAppAndSecureFieldRefuseCapture() async {
        let fake = FakeSystem()
        fake.permissions = CapturePermissions(screenRecording: true, accessibility: true)
        fake.window = CapturedWindowInfo(
            windowID: 1,
            pid: 500,
            bundleID: "com.apple.keychainaccess",
            appName: "Keychain Access",
            windowTitle: "login",
            frame: .zero
        )
        let capture = WindowCapture(system: fake.system)
        let blockedResult = await capture.captureWindow(at: CGPoint(x: 10, y: 10))
        XCTAssertNil(blockedResult)
        XCTAssertEqual(capture.problem, Copy.Docs.captureBlockedApp)
        XCTAssertEqual(fake.captureCalls, 0)
        XCTAssertEqual(fake.ocrCalls, 0)

        fake.window = CapturedWindowInfo(
            windowID: 2,
            pid: 501,
            bundleID: "com.apple.Safari",
            appName: "Safari",
            windowTitle: "Sign in",
            frame: .zero
        )
        fake.axOutcome = .secureField
        let secureResult = await capture.captureWindow(at: CGPoint(x: 10, y: 10))
        XCTAssertNil(secureResult)
        XCTAssertEqual(capture.problem, Copy.Docs.captureSecureField)
        XCTAssertEqual(fake.captureCalls, 0)
        XCTAssertEqual(fake.ocrCalls, 0)
    }

    func testUsesAXTextAndFallsBackSafelyWhenOCRAbsent() async {
        let fake = FakeSystem()
        fake.permissions = CapturePermissions(screenRecording: true, accessibility: true)
        let capture = WindowCapture(system: fake.system)
        var received: WindowCaptureResult?
        capture.onCaptured = { received = $0 }

        let axResult = await capture.captureWindow(at: CGPoint(x: 20, y: 20))
        XCTAssertEqual(axResult?.attachment.source, "window:Safari")
        XCTAssertEqual(axResult?.attachment.title, "Pricing")
        XCTAssertEqual(axResult?.attachment.text, "Hello from Safari")
        XCTAssertEqual(received, axResult)
        XCTAssertEqual(fake.ocrCalls, 0)

        // When AX is empty on a fully verified window and OCR helper returns text.
        fake.axOutcome = .empty
        let ocrResult = await capture.captureWindow(at: CGPoint(x: 20, y: 20))
        XCTAssertEqual(ocrResult?.attachment.text, "OCR text")
        XCTAssertEqual(fake.ocrCalls, 1)

        // When d6-1a OCR helper is not installed yet, capture still succeeds with empty text.
        fake.ocrReply = nil
        let noOCRResult = await capture.captureWindow(at: CGPoint(x: 20, y: 20))
        XCTAssertNotNil(noOCRResult)
        XCTAssertEqual(noOCRResult?.attachment.text, "")
        XCTAssertNil(capture.problem)

        // Unverified or truncated AX checks fail closed without calling captureImage or ocrImage.
        let callsBefore = fake.captureCalls
        let ocrBefore = fake.ocrCalls
        for outcome in [AXTextOutcome.unavailable, .incomplete] {
            fake.axOutcome = outcome
            let refused = await capture.captureWindow(at: CGPoint(x: 20, y: 20))
            XCTAssertNil(refused)
            XCTAssertEqual(capture.problem, Copy.Docs.captureUnverified)
        }
        XCTAssertEqual(fake.captureCalls, callsBefore)
        XCTAssertEqual(fake.ocrCalls, ocrBefore)

        // Clicking Hypergravity itself is refused by selfPID even with an unlisted bundle ID.
        fake.axOutcome = .text("Self window")
        fake.window = CapturedWindowInfo(
            windowID: 9,
            pid: fake.selfPID,
            bundleID: "com.example.dev",
            appName: "Dev",
            windowTitle: "Main",
            frame: .zero
        )
        let selfRefused = await capture.captureWindow(at: CGPoint(x: 20, y: 20))
        XCTAssertNil(selfRefused)
        XCTAssertEqual(capture.problem, Copy.Docs.captureBlockedApp)
        XCTAssertEqual(fake.captureCalls, callsBefore)
    }

    func testWindowCaptureWaitsForColdRecognition() {
        XCTAssertGreaterThan(WindowCapture.ocrTimeoutSeconds, 180)
    }


    func testOCRReplyParserAndLineReader() {
        let ok = Data(#"{"id": 1, "ok": {"text": "Line 1\nLine 2"}}"#.utf8)
        XCTAssertEqual(WindowCapture.parseOCRReply(ok, expectedID: 1), "Line 1\nLine 2")
        XCTAssertNil(WindowCapture.parseOCRReply(ok, expectedID: 2))

        let err = Data(#"{"id": 1, "error": "failed"}"#.utf8)
        XCTAssertNil(WindowCapture.parseOCRReply(err, expectedID: 1))
        XCTAssertNil(WindowCapture.parseOCRReply(Data("not json".utf8), expectedID: 1))

        // Stops at first newline even when trailing output would exceed the cap.
        var reads = 0
        let firstLineWithNoise = WindowCapture.readFirstLine(
            readChunk: { _ in
                reads += 1
                if reads == 1 { return Data("{\"id\": 1, \"ok\": {\"text\": \"ok\"}}\n".utf8) }
                return Data(repeating: 0x41, count: 65_536)
            },
            maxBytes: 128
        )
        XCTAssertFalse(firstLineWithNoise.hitLimit)
        XCTAssertEqual(reads, 1)
        XCTAssertEqual(WindowCapture.parseOCRReply(firstLineWithNoise.line ?? Data(), expectedID: 1), "ok")

        // Fails with hitLimit when the cap is reached without a newline.
        let unbounded = WindowCapture.readFirstLine(
            readChunk: { count in Data(repeating: 0x41, count: count) },
            maxBytes: 128
        )
        XCTAssertTrue(unbounded.hitLimit)
        XCTAssertNil(unbounded.line)
    }

    func testCancelAndDoubleClickRaceGuards() async {
        let fake = FakeSystem()
        fake.permissions = CapturePermissions(screenRecording: true, accessibility: true)
        let capture = WindowCapture(system: fake.system)
        var captured = 0
        capture.onCaptured = { _ in captured += 1 }

        // Clicking then pressing Esc before the queued capture Task executes cancels the capture.
        capture.trigger()
        fake.emitEvent?(.capture, CGPoint(x: 10, y: 10))
        XCTAssertEqual(capture.phase, .capturing)
        XCTAssertEqual(fake.monitorStops, 1)
        capture.cancel()
        await Task.yield()
        await Task.yield()
        XCTAssertEqual(fake.captureCalls, 0)
        XCTAssertEqual(captured, 0)
        XCTAssertEqual(capture.phase, .idle)

        // Rapid double-click starts only one capture.
        capture.trigger()
        let emit = fake.emitEvent
        emit?(.capture, CGPoint(x: 10, y: 10))
        emit?(.capture, CGPoint(x: 10, y: 10))
        for _ in 0..<10 where capture.phase == .capturing {
            await Task.yield()
        }
        XCTAssertEqual(fake.captureCalls, 1)
        XCTAssertEqual(captured, 1)
        XCTAssertEqual(capture.phase, .idle)

        // Direct concurrent captureWindow calls ignore the second call while the first is in flight.
        var releaseFirst: CheckedContinuation<Void, Never>?
        var didEnterFirst = false
        fake.captureHook = {
            didEnterFirst = true
            await withCheckedContinuation { continuation in
                releaseFirst = continuation
            }
        }
        let firstTask = Task { @MainActor in
            await capture.captureWindow(at: CGPoint(x: 10, y: 10))
        }
        for _ in 0..<20 where !didEnterFirst {
            await Task.yield()
        }
        XCTAssertTrue(didEnterFirst)
        XCTAssertEqual(capture.phase, .capturing)
        let second = await capture.captureWindow(at: CGPoint(x: 10, y: 10))
        XCTAssertNil(second)
        XCTAssertEqual(capture.phase, .capturing)
        releaseFirst?.resume()
        let first = await firstTask.value
        XCTAssertNotNil(first)
        XCTAssertEqual(capture.phase, .idle)
        XCTAssertEqual(fake.captureCalls, 2)
        XCTAssertEqual(captured, 2)
    }

    func testTriggerWhileArmedCancelsEvenAtLimit() {
        let fake = FakeSystem()
        fake.permissions = CapturePermissions(screenRecording: true, accessibility: true)
        let capture = WindowCapture(system: fake.system)

        capture.trigger()
        XCTAssertTrue(capture.isArmed)
        capture.trigger(pictureCount: 20, attachmentCount: 0)
        XCTAssertFalse(capture.isArmed)
        XCTAssertEqual(fake.cursorPops, 1)
        XCTAssertNil(capture.problem)
    }

    func testStaleCapturePolicyAndStableChipIDs() {
        let att = MessageAttachment(kind: .window, title: "Pricing", source: "window:Safari", text: "Hi")
        XCTAssertTrue(
            WindowCapturePolicy.shouldApplyCapture(
                startGeneration: 1,
                currentGeneration: 1,
                startedText: "Draft",
                currentText: "Draft",
                startedPictures: ["p1"],
                currentPictures: ["p1"],
                startedAttachments: [att],
                currentAttachments: [att]
            )
        )
        XCTAssertFalse(
            WindowCapturePolicy.shouldApplyCapture(
                startGeneration: 1,
                currentGeneration: 2,
                startedText: "Draft",
                currentText: "Draft",
                startedPictures: [],
                currentPictures: [],
                startedAttachments: [],
                currentAttachments: []
            )
        )
        XCTAssertFalse(
            WindowCapturePolicy.shouldApplyCapture(
                startGeneration: 1,
                currentGeneration: 1,
                startedText: "Draft",
                currentText: "",
                startedPictures: ["p1"],
                currentPictures: [],
                startedAttachments: [],
                currentAttachments: []
            )
        )

        var chipIDs = AttachmentChipIDs()
        let first = chipIDs.append()
        let second = chipIDs.append()
        chipIDs.remove(at: 0)
        XCTAssertEqual(chipIDs.ids, [second])
        XCTAssertNil(chipIDs.index(of: first))
        XCTAssertEqual(chipIDs.index(of: second), 0)
        chipIDs.sync(count: 2)
        XCTAssertEqual(chipIDs.ids.first, second)
        XCTAssertEqual(chipIDs.ids.count, 2)
        chipIDs.sync(count: 0)
        XCTAssertTrue(chipIDs.ids.isEmpty)
    }

    // MARK: - Sanitization, limits, and command metadata

    func testSanitizesTextClampsAt16KBAndFormatsChip() {
        let dirty = "Safe\u{202E} text\u{200B}\u{FEFF}\u{00AD} ok"
        let attachment = WindowCapturePolicy.makeAttachment(
            appName: "Safari\u{202E}",
            windowTitle: "Tab\nTitle\u{200B}",
            text: dirty
        )
        XCTAssertEqual(attachment.source, "window:Safari")
        XCTAssertEqual(attachment.title, "Tab Title")
        XCTAssertEqual(attachment.text, "Safe text ok")

        let oversized = String(repeating: "a", count: MessageAttachment.maxTextBytes - 1) + "\u{00E9}"
        let clamped = WindowCapturePolicy.makeAttachment(appName: "Safari", windowTitle: nil, text: oversized)
        XCTAssertEqual(clamped.text.utf8.count, MessageAttachment.maxTextBytes - 1)

        XCTAssertEqual(WindowCapturePolicy.formatByteCount(0), "0 B")
        XCTAssertEqual(WindowCapturePolicy.formatByteCount(840), "840 B")
        XCTAssertEqual(WindowCapturePolicy.formatByteCount(4_200), "4.2 KB")
        let chip = MessageAttachment(kind: .window, title: "Pricing", source: "window:Safari", text: String(repeating: "x", count: 4_200))
        XCTAssertEqual(WindowCapturePolicy.chipTitle(for: chip), "Window: Safari, text 4.2 KB")
    }

    func testLimitsEnforceMostPicturesAndMaxAttachments() {
        let fake = FakeSystem()
        fake.permissions = CapturePermissions(screenRecording: true, accessibility: true)
        let capture = WindowCapture(system: fake.system)

        capture.trigger(pictureCount: 20, attachmentCount: 0)
        XCTAssertFalse(capture.isArmed)
        XCTAssertEqual(capture.problem, "A message can include at most 20 images.")

        capture.trigger(pictureCount: 0, attachmentCount: 4)
        XCTAssertFalse(capture.isArmed)
        XCTAssertEqual(capture.problem, Copy.Docs.captureLimitReached)

        XCTAssertEqual(WindowCapturePolicy.mostPictures, MessageBox<EmptyView, EmptyView>.mostPictures)
        XCTAssertNil(WindowCapturePolicy.canAttach(pictureCount: 19, attachmentCount: 3))
    }

    func testUnboundWindowCaptureCommandLeavesShortcutListUnchanged() {
        XCTAssertEqual(AppCommand.windowCapture.id, "windowCapture")
        XCTAssertEqual(AppCommand.windowCapture.title, Copy.Docs.captureWindow)
        XCTAssertFalse(AppCommand.windowCapture.keys.isEmpty)
        XCTAssertFalse(AppCommand.allCases.map(\.rawValue).contains("windowCapture"))
    }
}
