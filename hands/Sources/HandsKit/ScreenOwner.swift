import AppKit
import Carbon.HIToolbox
import IOKit.pwr_mgt

/// The badge, hardware Escape and permissions stay local even when the phone stops reading.
@MainActor protocol ScreenGuard: AnyObject {
    func show(control: Bool, stop: @escaping () -> Void) async throws
    func check() throws
    func hide()
}

struct EscapePresses {
    private var down = false
    private var times: [Double] = []

    mutating func stop(pressed: Bool, now: Double) -> Bool {
        defer { down = pressed }
        guard pressed, !down else { return false }
        times = times.filter { now - $0 < 1.5 } + [now]
        return times.count >= 3
    }
}

@MainActor final class DisplayPower {
    enum Purpose { case wake, stayOn }
    private let take: (Purpose) throws -> IOPMAssertionID
    private let release: (IOPMAssertionID) -> Void
    private var held: [IOPMAssertionID] = []

    init(take: @escaping (Purpose) throws -> IOPMAssertionID = DisplayPower.assertion,
         release: @escaping (IOPMAssertionID) -> Void = { IOPMAssertionRelease($0) }) {
        self.take = take
        self.release = release
    }

    private nonisolated static func assertion(_ purpose: Purpose) throws -> IOPMAssertionID {
        let name = "Viewing this Mac from your phone" as CFString // words: draft
        var id = IOPMAssertionID(0)
        let result: IOReturn
        switch purpose {
        case .wake:
            result = IOPMAssertionDeclareUserActivity(name, kIOPMUserActiveRemote, &id)
        case .stayOn:
            result = IOPMAssertionCreateWithName(kIOPMAssertionTypePreventUserIdleDisplaySleep as CFString,
                                                IOPMAssertionLevel(kIOPMAssertionLevelOn), name, &id)
        }
        guard result == kIOReturnSuccess else { throw ScreenFailure.unavailable }
        return id
    }

    func start(check: () throws -> Void, asleep: () -> Bool) async throws {
        try check()
        do {
            held.append(try take(.wake))
            held.append(try take(.stayOn))
            let limit = ContinuousClock.now + .seconds(2)
            while asleep() {
                guard ContinuousClock.now < limit else { throw ScreenFailure.unavailable }
                try await Task.sleep(for: .milliseconds(40))
                guard !held.isEmpty else { throw ScreenFailure.stopped }
                try check()
            }
            try check()
        } catch {
            stop()
            throw error
        }
    }

    func stop() {
        held.reversed().forEach(release)
        held.removeAll()
    }
}

@MainActor final class ScreenMark: ScreenGuard {
    private let power = DisplayPower()
    private var panel: NSPanel?
    private var action: (() -> Void)?
    private var escapes = EscapePresses()
    private var control = false
    private let bounds = CGDisplayBounds(CGMainDisplayID())
    private let display = CGMainDisplayID()

    func show(control: Bool, stop: @escaping () -> Void) async throws {
        self.control = control
        try await power.start(check: authorize, asleep: { CGDisplayIsAsleep(display) != 0 })
        try check()
        guard let screen = NSScreen.screens.first else { throw ScreenFailure.locked }
        let label = NSTextField(labelWithString: control ? "Your phone controls this Mac" : "Your phone sees this Mac") // words: draft
        label.font = .systemFont(ofSize: 14, weight: .semibold)
        let button = NSButton(title: "Stop", target: self, action: #selector(end)) // words: draft
        button.bezelStyle = .rounded
        let row = NSStackView(views: [label, button])
        row.spacing = 18
        row.edgeInsets = NSEdgeInsets(top: 9, left: 16, bottom: 9, right: 12)
        let size = row.fittingSize
        let rect = NSRect(x: screen.frame.midX - size.width / 2, y: screen.visibleFrame.maxY - size.height - 8,
                          width: size.width, height: size.height)
        let mark = NSPanel(contentRect: rect, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        mark.hidesOnDeactivate = false
        mark.isReleasedWhenClosed = false
        mark.level = .screenSaver
        mark.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        mark.contentView = row
        mark.orderFrontRegardless()
        action = stop
        panel = mark
        guard mark.isVisible else { throw ScreenFailure.unavailable }
    }

    @objc private func end() { action?() }

    private func authorize() throws {
        guard MacCheck.isLocked == false, CGMainDisplayID() == display, CGDisplayBounds(display) == bounds
        else { throw ScreenFailure.locked }
        guard CGPreflightScreenCaptureAccess(), !control || AXIsProcessTrusted() else { throw ScreenFailure.permission }
    }

    func check() throws {
        try authorize()
        guard CGDisplayIsAsleep(display) == 0 else { throw ScreenFailure.locked }
        guard panel?.isVisible != false, !escapes.stop(pressed: RealSenses().isEscapeDown, now: ProcessInfo.processInfo.systemUptime)
        else { throw ScreenFailure.stopped }
    }

    func hide() {
        action = nil
        panel?.orderOut(nil)
        panel = nil
        power.stop()
    }
}

/// This is a separate command set on a private pipe. Agent sessions cannot reach it.
@MainActor public final class ScreenOwner {
    struct Request: Decodable {
        let id: Int
        let `do`: String
        let codec: String?
        let mode: String?
        let level: Int?
        var input: OwnerInput?
    }

    private let guardAtMac: any ScreenGuard
    private let make: (Bool) -> any ScreenSource
    private let voice: Voice
    private let events: (any OwnerInputSink)?
    private var controlling = false
    private var hasPicture = false
    private var source: (any ScreenSource)?
    private var watch: Task<Void, Never>?
    private var ended = false
    private var ready = false
    private var pulling = false
    private var dragUntil: ContinuousClock.Instant?
    private let began = ContinuousClock.now

    public convenience init(write: @escaping @Sendable (Data) -> Void) {
        Layout.current = .read()
        Element.setLimit(0.1)
        self.init(guardAtMac: ScreenMark(), make: { DisplaySource(hevc: $0) }, events: OwnerEvents(), write: write)
    }

    init(guardAtMac: any ScreenGuard, make: @escaping (Bool) -> any ScreenSource,
         events: (any OwnerInputSink)? = nil, write: @escaping @Sendable (Data) -> Void) {
        self.guardAtMac = guardAtMac
        self.make = make
        self.events = events
        voice = Voice(write: write)
    }

    public nonisolated func take(_ data: Data) {
        Task { @MainActor in
            guard let request = try? JSONDecoder().decode(Request.self, from: data) else { return finish(.invalid) }
            await handle(request)
        }
    }

    func handle(_ request: Request) async {
        guard !ended else { return }
        do {
            switch request.do {
            case "start":
                guard source == nil, request.mode == "see" || request.mode == "control", request.codec == "hevc" || request.codec == "h264"
                else { throw ScreenFailure.invalid }
                let capture = make(request.codec == "hevc")
                source = capture
                controlling = request.mode == "control"
                try await guardAtMac.show(control: controlling) { [weak self] in self?.finish(.stopped) }
                watch = Task { [weak self] in
                    while !Task.isCancelled {
                        try? await Task.sleep(for: .milliseconds(20))
                        self?.poll()
                    }
                }
                try await capture.start()
                try check()
                ready = true
                voice.answer(request.id, .success(DoneAnswer()))
            case "next":
                guard ready, !pulling, let source, let level = request.level else { throw ScreenFailure.invalid }
                pulling = true
                defer { pulling = false }
                try check()
                let data = try await source.next(level: level)
                try check()
                if let data {
                    hasPicture = true
                    voice.answer(request.id, .success(["frame": data.base64EncodedString()]))
                } else {
                    voice.answer(request.id, .success(["idle": true]))
                }
            case "input":
                guard ready, controlling, hasPicture, let input = request.input, let events else { throw ScreenFailure.invalid }
                try check()
                let continuing = input.kind == "dragMove" || input.kind == "dragEnd"
                if !continuing { releaseDrag() }
                do {
                    // Moves still in flight after a refusal cannot start another drag.
                    if !continuing || dragUntil != nil {
                        try events.perform(input)
                        if input.kind == "dragStart" || input.kind == "dragMove" {
                            dragUntil = .now + .seconds(4)
                        } else if input.kind == "dragEnd" {
                            releaseDrag()
                        }
                    }
                    voice.answer(request.id, .success(DoneAnswer()))
                } catch ScreenFailure.secure {
                    releaseDrag()
                    voice.answer(request.id, .success(["refused": "secure"]))
                }
            case "cancel":
                releaseDrag()
            default: throw ScreenFailure.invalid
            }
        } catch {
            finish(error as? ScreenFailure ?? .unavailable)
        }
    }

    func poll(now: ContinuousClock.Instant = .now) {
        do { try check(now: now) }
        catch { finish(error as? ScreenFailure ?? .unavailable) }
    }

    private func releaseDrag() {
        guard dragUntil != nil else { return }
        dragUntil = nil
        events?.release()
    }

    private func check(now: ContinuousClock.Instant = .now) throws {
        if let dragUntil, now >= dragUntil { releaseDrag() }
        guard !ended else { throw ScreenFailure.stopped }
        guard now - began < .seconds(3600) else { throw ScreenFailure.hour }
        if let failure = source?.captureFailure { throw failure }
        try guardAtMac.check()
    }

    public func close() { finish(.stopped) }

    func finish(_ reason: ScreenFailure) {
        guard !ended else { return }
        ended = true
        watch?.cancel()
        releaseDrag()
        source?.stop()
        source = nil
        guardAtMac.hide()
        voice.say(["event": "ended", "reason": reason.rawValue])
    }
}
