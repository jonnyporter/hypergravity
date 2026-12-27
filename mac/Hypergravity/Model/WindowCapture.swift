import AppKit
import ApplicationServices
import CoreGraphics
import Darwin
import Foundation
import ImageIO
import Observation
import ScreenCaptureKit
import UniformTypeIdentifiers

/// Snapshot of macOS permissions required for window capture.
struct CapturePermissions: Equatable, Sendable {
    var screenRecording: Bool
    var accessibility: Bool

    /// Both permissions are required so privacy guards can verify the clicked window.
    var canCapture: Bool { screenRecording && accessibility }
}

/// Metadata for a candidate target window returned by hit-testing.
struct CapturedWindowInfo: Equatable, Sendable {
    var windowID: UInt32
    var pid: Int32
    var bundleID: String?
    var appName: String
    var windowTitle: String?
    var frame: CGRect
}

/// Image bytes plus sanitized text metadata produced by a capture.
struct WindowCaptureResult: Equatable, Sendable {
    var imageData: Data
    var attachment: MessageAttachment
}

/// Result of reading text from a window through Accessibility.
enum AXTextOutcome: Equatable, Sendable {
    case text(String)
    case empty
    case secureField
    case blockedApp
    case incomplete
    case unavailable
}

/// Action mapped from a key or mouse event while capture is armed.
enum WindowCaptureEventAction: Equatable, Sendable {
    case ignore
    case cancel
    case capture
}

/// Pure rules for privacy blocking, event gating, text sanitization, limits, and chip formatting.
enum WindowCapturePolicy {
    static let systemSettingsBundleID = "com.apple.systempreferences"
    static let escapeKeyCode: UInt16 = 53
    static let mostPictures = ImageEncodingHelper.mostPictures

    private static let blockedBundleIDs: Set<String> = [
        "com.apple.keychainaccess",
        "com.apple.passwords",
        "com.apple.securityagent",
        "com.apple.coreauthui",
        "com.apple.userauthenticationagent",
        "com.apple.authkitui",
        "com.apple.localauthentication",
        "com.apple.passbook",
        "com.apple.wallet",
        "com.apple.icloud.passwords",
        "com.hicknhacksoftware.macpass",
        "com.authy.authy-mac",
        "com.twilio.authy",
        "com.yubico.yubioath",
        "com.yubico.authenticator",
    ]

    private static let blockedBundlePrefixes: [String] = [
        "com.1password.",
        "com.agilebits.",
        "com.bitwarden.",
        "com.dashlane.",
        "com.lastpass.",
        "org.keepassxc.",
        "in.sinew.enpass",
        "com.markmcguill.strongbox",
        "com.outercorner.secrets",
        "com.siber.roboform",
        "com.keepersecurity.",
        "com.nordsec.nordpass",
        "me.proton.pass",
        "net.oovra.hypergravity",
    ]

    private static let privacySettingsKeywords: [String] = [
        "privacy",
        "security",
        "password",
        "passkey",
        "touch id",
        "login",
        "wallet",
        "apple pay",
        "keychain",
    ]

    private static let genericSettingsTitles: Set<String> = [
        "system settings",
        "system preferences",
        "settings",
        "preferences",
    ]

    private static let blockedAppNames: [String] = [
        "keychain access",
        "passwords",
        "1password",
        "bitwarden",
        "dashlane",
        "lastpass",
        "keepassxc",
        "keepass",
        "enpass",
        "strongbox",
        "proton pass",
        "nordpass",
        "keeper",
        "secrets",
        "roboform",
        "authy",
        "yubico authenticator",
        "hypergravity",
        "icloud passwords",
        "apple passwords",
    ]

    static func isBlockedApp(
        bundleID: String?,
        appName: String?,
        windowTitle: String?,
        pid: Int32? = nil,
        selfPID: Int32? = nil,
        selfBundleID: String? = Bundle.main.bundleIdentifier
    ) -> Bool {
        if let pid, let selfPID, pid == selfPID {
            return true
        }
        let lowerBundle = bundleID?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() ?? ""
        let lowerSelf = selfBundleID?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() ?? ""

        if !lowerBundle.isEmpty {
            if !lowerSelf.isEmpty, lowerBundle == lowerSelf {
                return true
            }
            if blockedBundleIDs.contains(lowerBundle) {
                return true
            }
            if blockedBundlePrefixes.contains(where: { lowerBundle.hasPrefix($0) }) {
                return true
            }
            if lowerBundle == systemSettingsBundleID {
                let lowerTitle = windowTitle?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() ?? ""
                // Fail closed when the active System Settings pane cannot be verified.
                if lowerTitle.isEmpty || genericSettingsTitles.contains(lowerTitle) { return true }
                return privacySettingsKeywords.contains(where: { lowerTitle.contains($0) })
            }
        }

        let lowerName = appName?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() ?? ""
        if !lowerName.isEmpty {
            return blockedAppNames.contains { lowerName == $0 || lowerName.hasPrefix($0 + " ") }
        }
        return false
    }

    /// Selects the topmost visible layer-0 window at `cgPoint` without skipping our own app,
    /// so self-clicks are rejected by `isBlockedApp` instead of capturing the window behind it.
    static func selectTopWindow(
        from entries: [[String: Any]],
        at cgPoint: CGPoint,
        appInfo: (Int32) -> (bundleID: String?, localizedName: String?)
    ) -> CapturedWindowInfo? {
        for entry in entries {
            let alpha = (entry[kCGWindowAlpha as String] as? NSNumber)?.doubleValue ?? 1.0
            guard alpha > 0,
                  (entry[kCGWindowLayer as String] as? NSNumber)?.intValue == 0,
                  let boundsDict = entry[kCGWindowBounds as String] as? NSDictionary,
                  let bounds = CGRect(dictionaryRepresentation: boundsDict as CFDictionary),
                  bounds.contains(cgPoint),
                  let pid = (entry[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value,
                  pid > 0,
                  let windowID = (entry[kCGWindowNumber as String] as? NSNumber)?.uint32Value,
                  windowID > 0 else {
                continue
            }
            let info = appInfo(pid)
            let ownerName = (entry[kCGWindowOwnerName as String] as? String)
                ?? info.localizedName
                ?? ""
            let windowTitle = entry[kCGWindowName as String] as? String
            return CapturedWindowInfo(
                windowID: windowID,
                pid: pid,
                bundleID: info.bundleID,
                appName: ownerName,
                windowTitle: windowTitle,
                frame: bounds
            )
        }
        return nil
    }

    static func shouldApplyCapture(
        startGeneration: Int,
        currentGeneration: Int,
        startedText: String,
        currentText: String,
        startedPictures: [String],
        currentPictures: [String],
        startedAttachments: [MessageAttachment],
        currentAttachments: [MessageAttachment]
    ) -> Bool {
        guard startGeneration == currentGeneration else { return false }
        if !startedText.isEmpty, currentText.isEmpty { return false }
        if !startedPictures.isEmpty, currentPictures.isEmpty { return false }
        if !startedAttachments.isEmpty, currentAttachments.isEmpty { return false }
        return true
    }

    static func isSecureSubrole(_ subrole: String?) -> Bool {
        subrole == kAXSecureTextFieldSubrole
    }

    static func classifyKeyDown(keyCode: UInt16) -> WindowCaptureEventAction {
        keyCode == escapeKeyCode ? .cancel : .ignore
    }

    static func classifyMouseDown(
        modifierFlags: NSEvent.ModifierFlags,
        buttonNumber: Int
    ) -> WindowCaptureEventAction {
        guard buttonNumber == 0 else { return .ignore }
        let relevant = modifierFlags.intersection([.command, .shift, .option, .control])
        return relevant == [.command, .shift] ? .capture : .ignore
    }

    static func appKitToCGPoint(_ point: CGPoint, primaryScreenHeight: CGFloat) -> CGPoint {
        CGPoint(x: point.x, y: primaryScreenHeight - point.y)
    }

    static func canAttach(
        pictureCount: Int,
        attachmentCount: Int,
        mostPictures: Int = mostPictures,
        maxAttachments: Int = MessageAttachment.maxCount
    ) -> String? {
        if attachmentCount >= maxAttachments {
            return Copy.Docs.captureLimitReached
        }
        if pictureCount >= mostPictures {
            return Copy.Screen.labelAMessageCanIncludeAtMostImages("\(mostPictures)")
        }
        return nil
    }

    static func sanitizeText(_ raw: String) -> String {
        let stripped = stripInvisibleScalars(raw)
        return MessageAttachment.clampedText(stripped)
    }

    static func sanitizeLabel(_ raw: String, fallback: String, maxLength: Int = 120) -> String {
        let stripped = stripInvisibleScalars(raw)
        let singleLine = stripped
            .components(separatedBy: .whitespacesAndNewlines)
            .filter { !$0.isEmpty }
            .joined(separator: " ")
        guard !singleLine.isEmpty else { return fallback }
        return singleLine.count > maxLength ? String(singleLine.prefix(maxLength)) : singleLine
    }

    private static func stripInvisibleScalars(_ raw: String) -> String {
        var result = String.UnicodeScalarView()
        result.reserveCapacity(raw.unicodeScalars.count)
        for scalar in raw.unicodeScalars where !isInvisibleControl(scalar.value) {
            result.append(scalar)
        }
        return String(result)
    }

    private static func isInvisibleControl(_ value: UInt32) -> Bool {
        switch value {
        case 0x00AD, 0x061C, 0xFEFF:
            return true
        case 0x200B...0x200F, 0x202A...0x202E, 0x2060...0x206F:
            return true
        default:
            return false
        }
    }

    static func makeAttachment(appName: String, windowTitle: String?, text: String) -> MessageAttachment {
        let cleanApp = sanitizeLabel(appName, fallback: "App", maxLength: 80)
        let cleanTitle = sanitizeLabel(windowTitle ?? "", fallback: cleanApp, maxLength: 160)
        let cleanText = sanitizeText(text)
        return MessageAttachment(
            kind: .window,
            title: cleanTitle,
            source: "window:\(cleanApp)",
            text: cleanText
        )
    }

    static func displayAppName(for attachment: MessageAttachment) -> String {
        let source = attachment.source.trimmingCharacters(in: .whitespacesAndNewlines)
        if source.hasPrefix("window:") {
            let suffix = String(source.dropFirst("window:".count)).trimmingCharacters(in: .whitespacesAndNewlines)
            if !suffix.isEmpty { return suffix }
        }
        if !source.isEmpty { return source }
        let title = attachment.title.trimmingCharacters(in: .whitespacesAndNewlines)
        return title.isEmpty ? "Window" : title
    }

    static func formatByteCount(_ bytes: Int) -> String {
        let clamped = max(0, bytes)
        if clamped < 1_000 {
            return Copy.Screen.labelB("\(clamped)")
        }
        if clamped < 1_000_000 {
            let kb = Double(clamped) / 1_000.0
            let formatted = kb.formatted(.number.precision(.fractionLength(0...1)).locale(AppLanguage.locale))
            return Copy.Screen.labelKb("\(formatted)")
        }
        let mb = Double(clamped) / 1_000_000.0
        let formatted = mb.formatted(.number.precision(.fractionLength(0...1)).locale(AppLanguage.locale))
        return Copy.Screen.labelMb("\(formatted)")
    }

    static func chipTitle(for attachment: MessageAttachment) -> String {
        Copy.Docs.windowChip(
            app: displayAppName(for: attachment),
            size: formatByteCount(attachment.text.utf8.count)
        )
    }
}

/// Stable view identities for attached window-capture chips, kept alongside the wire array.
struct AttachmentChipIDs: Equatable, Sendable {
    private(set) var ids: [String] = []

    @discardableResult
    mutating func append() -> String {
        let id = UUID().uuidString
        ids.append(id)
        return id
    }

    mutating func remove(at index: Int) {
        guard ids.indices.contains(index) else { return }
        ids.remove(at: index)
    }

    func index(of id: String) -> Int? {
        ids.firstIndex(of: id)
    }

    mutating func sync(count: Int) {
        let target = max(0, count)
        if ids.count > target {
            ids.removeLast(ids.count - target)
        } else {
            while ids.count < target {
                ids.append(UUID().uuidString)
            }
        }
    }

    func items(for attachments: [MessageAttachment]) -> [(id: String, index: Int, attachment: MessageAttachment)] {
        attachments.enumerated().map { index, attachment in
            let id = ids.indices.contains(index) ? ids[index] : "pending-\(index)"
            return (id: id, index: index, attachment: attachment)
        }
    }
}

/// Coordinates permission prompting, armed `⌘⇧`-click selection, privacy guards, AX text extraction,
/// and the optional `hypergravity-docs` OCR fallback.
@MainActor
@Observable
final class WindowCapture {
    struct System {
        var checkPermissions: @Sendable () -> CapturePermissions
        var requestScreenRecording: @Sendable () -> Bool
        var requestAccessibility: @Sendable () -> Bool
        var windowAtPoint: @Sendable (CGPoint) -> CapturedWindowInfo?
        var readAXText: @Sendable (CapturedWindowInfo) async -> AXTextOutcome
        var captureImage: @Sendable (CapturedWindowInfo) async throws -> Data
        var ocrImage: @Sendable (Data) async -> String?
        var startMonitoring: @MainActor (
            _ onEvent: @escaping @MainActor (WindowCaptureEventAction, CGPoint?) -> Void
        ) -> (@MainActor () -> Void)
        var pushCursor: @MainActor () -> Void
        var popCursor: @MainActor () -> Void
        var selfPID: Int32 = ProcessInfo.processInfo.processIdentifier
    }

    enum Phase: Equatable, Sendable {
        case idle
        case armed
        case capturing
    }

    private(set) var phase: Phase = .idle
    var showsPermissionSheet = false
    private(set) var problem: String?
    @ObservationIgnored private var armGeneration: UInt64 = 0
    @ObservationIgnored private var activeCaptureToken: UInt64?
    @ObservationIgnored private var stopMonitoring: (@MainActor () -> Void)?
    @ObservationIgnored private var hasPushedCursor = false
    @ObservationIgnored private let system: System
    @ObservationIgnored var onCaptured: ((WindowCaptureResult) -> Void)?

    var isArmed: Bool { phase == .armed }

    init(system: System = .live()) {
        self.system = system
    }

    func trigger(pictureCount: Int = 0, attachmentCount: Int = 0) {
        problem = nil
        if isArmed {
            cancel()
            return
        }
        guard phase == .idle else { return }
        if let limitProblem = WindowCapturePolicy.canAttach(pictureCount: pictureCount, attachmentCount: attachmentCount) {
            problem = limitProblem
            return
        }
        let permissions = system.checkPermissions()
        if !permissions.canCapture {
            showsPermissionSheet = true
            return
        }
        arm()
    }

    func dismissPermissionSheet() {
        showsPermissionSheet = false
    }

    func allowPermissions() {
        showsPermissionSheet = false
        problem = nil
        let before = system.checkPermissions()
        var hasScreen = before.screenRecording
        var hasAccessibility = before.accessibility
        if !hasScreen {
            hasScreen = system.requestScreenRecording()
        }
        if !hasAccessibility {
            hasAccessibility = system.requestAccessibility()
        }
        let after = system.checkPermissions()
        let screenOK = hasScreen || after.screenRecording
        let accessibilityOK = hasAccessibility || after.accessibility
        if screenOK && accessibilityOK {
            arm()
        } else if !screenOK {
            problem = Copy.Docs.capturePermissionNeeded
        } else {
            problem = Copy.Docs.captureAccessibilityNeeded
        }
    }

    func arm() {
        guard phase == .idle else { return }
        problem = nil
        phase = .armed
        armGeneration &+= 1
        let token = armGeneration
        if !hasPushedCursor {
            system.pushCursor()
            hasPushedCursor = true
        }
        stopMonitoring = system.startMonitoring { [weak self] action, point in
            guard let self, self.isArmed, self.armGeneration == token else { return }
            switch action {
            case .ignore:
                break
            case .cancel:
                self.cancel()
            case .capture:
                guard let point else {
                    self.cancel()
                    return
                }
                // Stop monitors and claim the capturing state synchronously before spawning async work.
                self.releaseMonitoringAndCursor()
                self.phase = .capturing
                self.activeCaptureToken = token
                Task { @MainActor [weak self] in
                    _ = await self?.captureWindow(at: point, captureToken: token)
                }
            }
        }
    }

    func cancel() {
        disarm()
    }

    func disarm() {
        armGeneration &+= 1
        activeCaptureToken = nil
        releaseMonitoringAndCursor()
        if phase != .idle {
            phase = .idle
        }
    }

    private func releaseMonitoringAndCursor() {
        stopMonitoring?()
        stopMonitoring = nil
        if hasPushedCursor {
            system.popCursor()
            hasPushedCursor = false
        }
    }

    func clearProblem() {
        problem = nil
    }

    @discardableResult
    func captureWindow(at cgPoint: CGPoint, captureToken: UInt64? = nil) async -> WindowCaptureResult? {
        let token: UInt64
        if let captureToken {
            guard phase == .capturing, activeCaptureToken == captureToken else { return nil }
            token = captureToken
        } else {
            guard phase != .capturing else { return nil }
            releaseMonitoringAndCursor()
            armGeneration &+= 1
            token = armGeneration
            activeCaptureToken = token
            phase = .capturing
        }
        defer {
            if activeCaptureToken == token {
                activeCaptureToken = nil
                phase = .idle
            }
        }

        guard let target = system.windowAtPoint(cgPoint) else {
            problem = Copy.Docs.captureFailed
            return nil
        }
        if WindowCapturePolicy.isBlockedApp(
            bundleID: target.bundleID,
            appName: target.appName,
            windowTitle: target.windowTitle,
            pid: target.pid,
            selfPID: system.selfPID
        ) {
            problem = Copy.Docs.captureBlockedApp
            return nil
        }
        let permissions = system.checkPermissions()
        guard permissions.screenRecording else {
            problem = Copy.Docs.capturePermissionNeeded
            return nil
        }
        guard permissions.accessibility else {
            problem = Copy.Docs.captureAccessibilityNeeded
            return nil
        }

        let axOutcome = await system.readAXText(target)
        guard activeCaptureToken == token else { return nil }

        let extractedAXText: String?
        switch axOutcome {
        case .blockedApp:
            problem = Copy.Docs.captureBlockedApp
            return nil
        case .secureField:
            problem = Copy.Docs.captureSecureField
            return nil
        case .incomplete, .unavailable:
            // Fail closed whenever the target window cannot be fully checked for password fields.
            problem = Copy.Docs.captureUnverified
            return nil
        case .empty:
            extractedAXText = nil
        case let .text(text):
            extractedAXText = text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : text
        }

        let imageData: Data
        do {
            imageData = try await system.captureImage(target)
        } catch let error as CaptureFailure {
            guard activeCaptureToken == token else { return nil }
            problem = error.message
            return nil
        } catch {
            guard activeCaptureToken == token else { return nil }
            problem = Copy.Docs.captureFailed
            return nil
        }
        guard activeCaptureToken == token else { return nil }

        // Guarded fallback until d6-1a bundles `hypergravity-docs`.
        let finalText: String
        if let extractedAXText {
            finalText = extractedAXText
        } else {
            let ocrText = await system.ocrImage(imageData)
            guard activeCaptureToken == token else { return nil }
            finalText = ocrText ?? ""
        }

        let attachment = WindowCapturePolicy.makeAttachment(
            appName: target.appName,
            windowTitle: target.windowTitle,
            text: finalText
        )
        let result = WindowCaptureResult(imageData: imageData, attachment: attachment)
        problem = nil
        onCaptured?(result)
        return result
    }

    enum CaptureFailure: Error, Equatable, Sendable {
        case blockedApp
        case captureFailed

        var message: String {
            switch self {
            case .blockedApp: return Copy.Docs.captureBlockedApp
            case .captureFailed: return Copy.Docs.captureFailed
            }
        }
    }

    // MARK: - Optional `hypergravity-docs` OCR helper (d6-1a)

    nonisolated private static let maxOCRReplyBytes = 1_048_576
    nonisolated static let ocrTimeoutSeconds: TimeInterval = 180 + 15  // Cold Vision start plus process overhead.

    nonisolated static func docsHelperURL(bundle: Bundle = .main) -> URL? {
        bundle.resourceURL?.appendingPathComponent("helper/bin/hypergravity-docs")
    }

    nonisolated static func parseOCRReply(_ data: Data, expectedID: Int = 1) -> String? {
        guard let line = String(data: data, encoding: .utf8)?
            .split(whereSeparator: \.isNewline)
            .first,
              let lineData = line.data(using: .utf8),
              let json = try? JSONSerialization.jsonObject(with: lineData) as? [String: Any],
              json["id"] as? Int == expectedID,
              let ok = json["ok"] as? [String: Any],
              let text = ok["text"] as? String else {
            return nil
        }
        return text
    }

    nonisolated private static func ocrWithDocsHelper(imageData: Data) async -> String? {
        guard let executableURL = docsHelperURL(),
              FileManager.default.isExecutableFile(atPath: executableURL.path) else {
            return nil
        }
        return await withCheckedContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async {
                let text = runDocsOCRProcess(imageData: imageData, executableURL: executableURL)
                continuation.resume(returning: text)
            }
        }
    }

    nonisolated static func readFirstLine(
        readChunk: (Int) -> Data?,
        maxBytes: Int = maxOCRReplyBytes
    ) -> (line: Data?, hitLimit: Bool) {
        var collected = Data()
        while collected.count < maxBytes {
            let requestCount = min(65_536, maxBytes - collected.count)
            guard let chunk = readChunk(requestCount), !chunk.isEmpty else {
                return (collected.isEmpty ? nil : collected, false)
            }
            if let newlineIndex = chunk.firstIndex(of: 0x0A) {
                collected.append(chunk[..<newlineIndex])
                return (collected, false)
            }
            collected.append(chunk)
        }
        return (nil, true)
    }

    nonisolated private static func runDocsOCRProcess(imageData: Data, executableURL: URL) -> String? {
        let tempURL = FileManager.default.temporaryDirectory
            .appendingPathComponent("hg-capture-\(UUID().uuidString).png")
        let created = FileManager.default.createFile(
            atPath: tempURL.path,
            contents: imageData,
            attributes: [.posixPermissions: 0o600]
        )
        guard created else { return nil }
        defer { try? FileManager.default.removeItem(at: tempURL) }

        let payload: [String: Any] = ["id": 1, "do": "ocr_image", "path": tempURL.path]
        guard var requestData = try? JSONSerialization.data(withJSONObject: payload) else { return nil }
        requestData.append(0x0A)

        let process = Process()
        process.executableURL = executableURL
        let inputPipe = Pipe()
        let outputPipe = Pipe()
        process.standardInput = inputPipe
        process.standardOutput = outputPipe
        process.standardError = FileHandle.nullDevice

        _ = fcntl(inputPipe.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)

        let timeout = DispatchWorkItem {
            if process.isRunning { process.terminate() }
        }
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + ocrTimeoutSeconds, execute: timeout)
        defer { timeout.cancel() }

        do {
            try process.run()
        } catch {
            return nil
        }

        try? inputPipe.fileHandleForWriting.write(contentsOf: requestData)
        try? inputPipe.fileHandleForWriting.close()

        let reader = outputPipe.fileHandleForReading
        let readResult = readFirstLine(
            readChunk: { count in try? reader.read(upToCount: count) },
            maxBytes: maxOCRReplyBytes
        )
        // Close immediately so excess output after the first line or past the cap never stalls on pipe backpressure.
        try? reader.close()

        if readResult.hitLimit {
            if process.isRunning { process.terminate() }
            process.waitUntilExit()
            return nil
        }

        let exitGrace = DispatchWorkItem {
            if process.isRunning { process.terminate() }
        }
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 0.5, execute: exitGrace)
        process.waitUntilExit()
        exitGrace.cancel()

        guard let line = readResult.line else { return nil }
        return parseOCRReply(line, expectedID: 1)
    }
}

// MARK: - Live macOS implementation

extension WindowCapture.System {
    static func live() -> WindowCapture.System {
        WindowCapture.System(
            checkPermissions: {
                CapturePermissions(
                    screenRecording: CGPreflightScreenCaptureAccess(),
                    accessibility: AXIsProcessTrusted()
                )
            },
            requestScreenRecording: {
                CGRequestScreenCaptureAccess()
            },
            requestAccessibility: {
                let options = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
                return AXIsProcessTrustedWithOptions(options)
            },
            windowAtPoint: { cgPoint in
                LiveWindowInspector.window(at: cgPoint)
            },
            readAXText: { target in
                await Task.detached(priority: .userInitiated) {
                    LiveWindowInspector.readAXText(for: target)
                }.value
            },
            captureImage: { target in
                try await LiveWindowInspector.captureImage(for: target)
            },
            ocrImage: { data in
                await WindowCapture.ocrWithDocsHelper(imageData: data)
            },
            startMonitoring: { onEvent in
                let globalMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .keyDown]) { event in
                    let action: WindowCaptureEventAction
                    let point: CGPoint?
                    if event.type == .keyDown {
                        action = WindowCapturePolicy.classifyKeyDown(keyCode: event.keyCode)
                        point = nil
                    } else {
                        action = WindowCapturePolicy.classifyMouseDown(
                            modifierFlags: event.modifierFlags,
                            buttonNumber: event.buttonNumber
                        )
                        point = action == .capture ? LiveWindowInspector.currentCGMouseLocation() : nil
                    }
                    guard action != .ignore else { return }
                    Task { @MainActor in onEvent(action, point) }
                }
                let localMonitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .keyDown]) { event in
                    let action: WindowCaptureEventAction
                    let point: CGPoint?
                    if event.type == .keyDown {
                        action = WindowCapturePolicy.classifyKeyDown(keyCode: event.keyCode)
                        point = nil
                    } else {
                        action = WindowCapturePolicy.classifyMouseDown(
                            modifierFlags: event.modifierFlags,
                            buttonNumber: event.buttonNumber
                        )
                        point = action == .capture ? LiveWindowInspector.currentCGMouseLocation() : nil
                    }
                    guard action != .ignore else { return event }
                    Task { @MainActor in onEvent(action, point) }
                    return nil
                }
                return {
                    if let globalMonitor { NSEvent.removeMonitor(globalMonitor) }
                    if let localMonitor { NSEvent.removeMonitor(localMonitor) }
                }
            },
            pushCursor: { NSCursor.crosshair.push() },
            popCursor: { NSCursor.pop() }
        )
    }
}

private enum LiveWindowInspector {
    private static let maxAXNodes = 2_000
    private static let maxAXDepth = 24
    private static let maxAXSeconds: TimeInterval = 2.0
    private static let axMessagingTimeout: Float = 0.25
    private static let maxCaptureEdge: CGFloat = 2_560

    private enum AXFetch<Value> {
        case value(Value)
        case absent
        case failed
    }

    private enum MatchWindowOutcome {
        case found(AXUIElement)
        case unavailable
        case incomplete
    }

    static func currentCGMouseLocation() -> CGPoint {
        let primaryHeight = NSScreen.screens.first(where: { $0.frame.origin == .zero })?.frame.height
            ?? NSScreen.screens.first?.frame.height
            ?? 0
        return WindowCapturePolicy.appKitToCGPoint(NSEvent.mouseLocation, primaryScreenHeight: primaryHeight)
    }

    static func window(at cgPoint: CGPoint) -> CapturedWindowInfo? {
        guard let list = CGWindowListCopyWindowInfo(
            [.optionOnScreenOnly, .excludeDesktopElements],
            kCGNullWindowID
        ) as? [[String: Any]] else {
            return nil
        }
        return WindowCapturePolicy.selectTopWindow(from: list, at: cgPoint) { pid in
            let runningApp = NSRunningApplication(processIdentifier: pid)
            return (bundleID: runningApp?.bundleIdentifier, localizedName: runningApp?.localizedName)
        }
    }

    static func captureImage(for target: CapturedWindowInfo) async throws -> Data {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let scWindow = content.windows.first(where: { $0.windowID == target.windowID }) else {
            throw WindowCapture.CaptureFailure.captureFailed
        }
        if let owner = scWindow.owningApplication,
           WindowCapturePolicy.isBlockedApp(
               bundleID: owner.bundleIdentifier,
               appName: owner.applicationName,
               windowTitle: scWindow.title,
               pid: owner.processID,
               selfPID: ProcessInfo.processInfo.processIdentifier
           ) {
            throw WindowCapture.CaptureFailure.blockedApp
        }
        let scale = await MainActor.run { () -> CGFloat in
            let primaryHeight = NSScreen.screens.first(where: { $0.frame.origin == .zero })?.frame.height
                ?? NSScreen.screens.first?.frame.height
                ?? 0
            let appKitCenter = CGPoint(x: scWindow.frame.midX, y: primaryHeight - scWindow.frame.midY)
            let screen = NSScreen.screens.first(where: { $0.frame.contains(appKitCenter) }) ?? NSScreen.main
            return min(max(screen?.backingScaleFactor ?? 2.0, 1.0), 2.0)
        }
        let rawWidth = max(1, scWindow.frame.width * scale)
        let rawHeight = max(1, scWindow.frame.height * scale)
        let fit = min(1.0, maxCaptureEdge / max(rawWidth, rawHeight))
        let config = SCStreamConfiguration()
        config.width = max(1, Int((rawWidth * fit).rounded()))
        config.height = max(1, Int((rawHeight * fit).rounded()))
        config.showsCursor = false
        config.scalesToFit = true

        let filter = SCContentFilter(desktopIndependentWindow: scWindow)
        let cgImage = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
        guard let png = encodePNG(from: cgImage) else {
            throw WindowCapture.CaptureFailure.captureFailed
        }
        return png
    }

    private static func encodePNG(from cgImage: CGImage) -> Data? {
        let mutableData = NSMutableData()
        guard let destination = CGImageDestinationCreateWithData(
            mutableData,
            UTType.png.identifier as CFString,
            1,
            nil
        ) else {
            return nil
        }
        CGImageDestinationAddImage(destination, cgImage, nil)
        guard CGImageDestinationFinalize(destination) else { return nil }
        return mutableData as Data
    }

    static func readAXText(for target: CapturedWindowInfo) -> AXTextOutcome {
        guard AXIsProcessTrusted() else { return .unavailable }
        let deadline = Date().addingTimeInterval(maxAXSeconds)

        let appElement = AXUIElementCreateApplication(target.pid)
        AXUIElementSetMessagingTimeout(appElement, axMessagingTimeout)

        let axWindow: AXUIElement
        switch matchingWindow(in: appElement, target: target, deadline: deadline) {
        case let .found(window): axWindow = window
        case .incomplete: return .incomplete
        case .unavailable: return .unavailable
        }

        // Only inspect the focused element when it belongs to the clicked window.
        if case let .value(focused) = copyAXElement(appElement, attribute: kAXFocusedUIElementAttribute) {
            AXUIElementSetMessagingTimeout(focused, axMessagingTimeout)
            if case let .value(focusedWindow) = copyAXElement(focused, attribute: kAXWindowAttribute),
               CFEqual(focusedWindow, axWindow) {
                switch isSecureElement(focused) {
                case .value(true): return .secureField
                case .value(false), .absent: break
                case .failed: return .incomplete
                }
            }
        }

        if target.bundleID?.lowercased() == WindowCapturePolicy.systemSettingsBundleID {
            let axTitle: String?
            switch copyAXString(axWindow, attribute: kAXTitleAttribute) {
            case let .value(title): axTitle = title
            case .absent: axTitle = nil
            case .failed: return .blockedApp
            }
            if WindowCapturePolicy.isBlockedApp(
                bundleID: target.bundleID,
                appName: target.appName,
                windowTitle: axTitle
            ) {
                return .blockedApp
            }
        }

        var stack: [(element: AXUIElement, depth: Int)] = [(axWindow, 0)]
        var visitedNodes = 0
        var chunks: [String] = []
        var collectedBytes = 0
        var lastChunk = ""

        while let (node, depth) = stack.popLast() {
            if Date() >= deadline || visitedNodes >= maxAXNodes {
                return .incomplete
            }
            visitedNodes += 1
            AXUIElementSetMessagingTimeout(node, axMessagingTimeout)

            switch isSecureElement(node) {
            case .value(true): return .secureField
            case .value(false), .absent: break
            case .failed: return .incomplete
            }

            if collectedBytes < MessageAttachment.maxTextBytes,
               let text = extractReadableText(from: node),
               text != lastChunk {
                chunks.append(text)
                lastChunk = text
                collectedBytes += text.utf8.count + 1
            }

            if depth >= maxAXDepth {
                var childCount: CFIndex = 0
                let countStatus = AXUIElementGetAttributeValueCount(
                    node,
                    kAXChildrenAttribute as CFString,
                    &childCount
                )
                if countStatus == .success, childCount > 0 {
                    return .incomplete
                }
                if countStatus != .success, countStatus != .noValue, countStatus != .attributeUnsupported {
                    return .incomplete
                }
                continue
            }

            switch copyAXElements(node, attribute: kAXChildrenAttribute) {
            case let .value(children):
                for child in children.reversed() {
                    stack.append((child, depth + 1))
                }
            case .absent:
                break
            case .failed:
                return .incomplete
            }
        }

        return chunks.isEmpty ? .empty : .text(chunks.joined(separator: "\n"))
    }

    private static func matchingWindow(
        in appElement: AXUIElement,
        target: CapturedWindowInfo,
        deadline: Date
    ) -> MatchWindowOutcome {
        guard Date() < deadline else { return .incomplete }
        let windows: [AXUIElement]
        switch copyAXElements(appElement, attribute: kAXWindowsAttribute) {
        case let .value(list): windows = list
        case .absent: return .unavailable
        case .failed: return .incomplete
        }
        guard !windows.isEmpty else { return .unavailable }

        var bestWindow: AXUIElement?
        var bestDistance: CGFloat = .greatestFiniteMagnitude
        for window in windows {
            guard Date() < deadline else { return .incomplete }
            AXUIElementSetMessagingTimeout(window, axMessagingTimeout)
            let distance = frameDistance(of: window, to: target.frame)
            if distance < bestDistance {
                bestDistance = distance
                bestWindow = window
            }
        }
        if let bestWindow, bestDistance < 80 {
            return .found(bestWindow)
        }
        if let title = target.windowTitle, !title.isEmpty {
            for window in windows {
                guard Date() < deadline else { return .incomplete }
                if case let .value(candidate) = copyAXString(window, attribute: kAXTitleAttribute),
                   candidate == title {
                    return .found(window)
                }
            }
        }
        return .unavailable
    }

    private static func frameDistance(of element: AXUIElement, to frame: CGRect) -> CGFloat {
        guard case let .value(origin) = copyAXPoint(element, attribute: kAXPositionAttribute),
              case let .value(size) = copyAXSize(element, attribute: kAXSizeAttribute) else {
            return .greatestFiniteMagnitude
        }
        return abs(origin.x - frame.origin.x)
            + abs(origin.y - frame.origin.y)
            + abs(size.width - frame.width)
            + abs(size.height - frame.height)
    }

    private static func isSecureElement(_ element: AXUIElement) -> AXFetch<Bool> {
        switch copyAXString(element, attribute: kAXSubroleAttribute) {
        case let .value(subrole): return .value(WindowCapturePolicy.isSecureSubrole(subrole))
        case .absent: return .value(false)
        case .failed: return .failed
        }
    }

    private static func extractReadableText(from element: AXUIElement) -> String? {
        guard case let .value(role) = copyAXString(element, attribute: kAXRoleAttribute) else { return nil }
        let candidate: String?
        switch role {
        case kAXStaticTextRole, kAXTextFieldRole, kAXTextAreaRole:
            if case let .value(value) = copyAXString(element, attribute: kAXValueAttribute) {
                candidate = value
            } else {
                candidate = nil
            }
        case "AXHeading", "AXWebArea":
            if case let .value(title) = copyAXString(element, attribute: kAXTitleAttribute) {
                candidate = title
            } else if case let .value(value) = copyAXString(element, attribute: kAXValueAttribute) {
                candidate = value
            } else {
                candidate = nil
            }
        case "AXLink", "AXCell", kAXButtonRole, kAXCheckBoxRole, kAXRadioButtonRole, kAXMenuButtonRole:
            if case let .value(title) = copyAXString(element, attribute: kAXTitleAttribute) {
                candidate = title
            } else {
                candidate = nil
            }
        default:
            candidate = nil
        }
        let trimmed = candidate?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return trimmed.isEmpty ? nil : trimmed
    }

    private static func copyAXAttribute(_ element: AXUIElement, attribute: String) -> AXFetch<CFTypeRef> {
        var value: CFTypeRef?
        let status = AXUIElementCopyAttributeValue(element, attribute as CFString, &value)
        switch status {
        case .success:
            guard let value else { return .absent }
            return .value(value)
        case .noValue, .attributeUnsupported:
            return .absent
        default:
            return .failed
        }
    }

    private static func copyAXString(_ element: AXUIElement, attribute: String) -> AXFetch<String> {
        switch copyAXAttribute(element, attribute: attribute) {
        case let .value(ref):
            guard let text = ref as? String else { return .absent }
            return .value(text)
        case .absent:
            return .absent
        case .failed:
            return .failed
        }
    }

    private static func copyAXElement(_ element: AXUIElement, attribute: String) -> AXFetch<AXUIElement> {
        switch copyAXAttribute(element, attribute: attribute) {
        case let .value(ref):
            guard CFGetTypeID(ref) == AXUIElementGetTypeID() else { return .failed }
            return .value(unsafeBitCast(ref, to: AXUIElement.self))
        case .absent:
            return .absent
        case .failed:
            return .failed
        }
    }

    private static func copyAXElements(_ element: AXUIElement, attribute: String) -> AXFetch<[AXUIElement]> {
        switch copyAXAttribute(element, attribute: attribute) {
        case let .value(ref):
            guard let raw = ref as? [AnyObject] else { return .failed }
            let elements = raw.compactMap { item -> AXUIElement? in
                let itemRef = item as CFTypeRef
                guard CFGetTypeID(itemRef) == AXUIElementGetTypeID() else { return nil }
                return unsafeBitCast(itemRef, to: AXUIElement.self)
            }
            return .value(elements)
        case .absent:
            return .absent
        case .failed:
            return .failed
        }
    }

    private static func copyAXPoint(_ element: AXUIElement, attribute: String) -> AXFetch<CGPoint> {
        switch copyAXAttribute(element, attribute: attribute) {
        case let .value(ref):
            guard CFGetTypeID(ref) == AXValueGetTypeID() else { return .failed }
            let axValue = unsafeBitCast(ref, to: AXValue.self)
            var point = CGPoint.zero
            return AXValueGetValue(axValue, .cgPoint, &point) ? .value(point) : .failed
        case .absent:
            return .absent
        case .failed:
            return .failed
        }
    }

    private static func copyAXSize(_ element: AXUIElement, attribute: String) -> AXFetch<CGSize> {
        switch copyAXAttribute(element, attribute: attribute) {
        case let .value(ref):
            guard CFGetTypeID(ref) == AXValueGetTypeID() else { return .failed }
            let axValue = unsafeBitCast(ref, to: AXValue.self)
            var size = CGSize.zero
            return AXValueGetValue(axValue, .cgSize, &size) ? .value(size) : .failed
        case .absent:
            return .absent
        case .failed:
            return .failed
        }
    }
}
