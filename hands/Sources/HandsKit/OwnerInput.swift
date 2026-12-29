import AppKit
import Carbon.HIToolbox

/// Keys and clicks are complete. Only an active drag can hold a button down.
struct OwnerInput: Decodable {
    let kind: String
    var at: [Double]?
    var to: [Double]?
    var dy: Int?
    var text: String?
    var key: String?
    var modifiers: [String]?

    enum Action: Equatable {
        case tap(CGPoint, right: Bool, count: Int64 = 1, flags: CGEventFlags = [])
        case dragStart(CGPoint)
        case dragMove(CGPoint)
        case dragEnd(CGPoint)
        case drag(CGPoint, CGPoint)
        case scroll(CGPoint, Int32)
        case key(Key)
        case type(String)
    }

    func action(in bounds: CGRect) throws -> Action {
        func point(_ pair: [Double]?) throws -> CGPoint {
            guard let pair, pair.count == 2, pair.allSatisfy({ (0...1).contains($0) }),
                  bounds.width > 1, bounds.height > 1 else { throw ScreenFailure.invalid }
            return CGPoint(x: bounds.minX + pair[0] * (bounds.width - 1), y: bounds.minY + pair[1] * (bounds.height - 1))
        }
        var flags: CGEventFlags = []
        if let modifiers {
            guard ["tap", "right", "double"].contains(kind), (1...2).contains(modifiers.count),
                  Set(modifiers).count == modifiers.count, Set(modifiers).isSubset(of: ["cmd", "shift"])
            else { throw ScreenFailure.invalid }
            if modifiers.contains("cmd") { flags.insert(.maskCommand) }
            if modifiers.contains("shift") { flags.insert(.maskShift) }
        }
        switch kind {
        case "tap", "right", "double":
            return try .tap(point(at), right: kind == "right", count: kind == "double" ? 2 : 1, flags: flags)
        case "dragStart": return try .dragStart(point(at))
        case "dragMove": return try .dragMove(point(at))
        case "dragEnd": return try .dragEnd(point(at))
        case "drag": return try .drag(point(at), point(to))
        case "scroll":
            guard let dy, (-2000...2000).contains(dy), dy != 0 else { throw ScreenFailure.invalid }
            return try .scroll(point(at), Int32(dy))
        case "key":
            guard let key, key.utf8.count <= 64, !key.contains(where: \.isWhitespace),
                  let press = try? Key(name: key) else { throw ScreenFailure.invalid }
            return .key(press)
        case "text":
            guard let text, !text.isEmpty, text.count <= 64, text.utf16.count <= 128,
                  text.rangeOfCharacter(from: .controlCharacters.union(.newlines)) == nil,
                  text.allSatisfy({ String($0).utf16.count <= 20 }) else { throw ScreenFailure.invalid }
            return .type(text)
        default: throw ScreenFailure.invalid
        }
    }
}

@MainActor protocol OwnerInputSink {
    func perform(_ input: OwnerInput) throws
    func release()
}

@MainActor final class OwnerEvents: OwnerInputSink {
    static let marker: Int64 = 0x4847_5048_4F4E_45
    private var held: CGEvent?
    private let source = CGEventSource(stateID: .privateState)

    static func protected(secureInput: Bool, app: String?, subrole: String?) -> Bool {
        secureInput || subrole == kAXSecureTextFieldSubrole || app.map(MacCheck.prompts.contains) == true
    }

    private func check(targets: [CGPoint] = []) throws {
        guard MacCheck.isLocked == false else { throw ScreenFailure.locked }
        guard AXIsProcessTrusted(), CGPreflightScreenCaptureAccess(), source != nil else { throw ScreenFailure.permission }
        let system = AXUIElementCreateSystemWide()
        let focus = Element(ref: system).element(kAXFocusedUIElementAttribute)
        guard !Self.protected(secureInput: IsSecureEventInputEnabled(), app: NSWorkspace.shared.frontmostApplication?.bundleIdentifier,
                              subrole: focus?.text(kAXSubroleAttribute)) else { throw ScreenFailure.secure }
        for point in targets {
            var target: AXUIElement?
            // A drawing surface may have no Accessibility element at all.
            guard AXUIElementCopyElementAtPosition(system, Float(point.x), Float(point.y), &target) == .success,
                  let target else { continue }
            let element = Element(ref: target)
            let app = element.pid.flatMap { NSRunningApplication(processIdentifier: $0)?.bundleIdentifier }
            guard !Self.protected(secureInput: false, app: app, subrole: element.text(kAXSubroleAttribute))
            else { throw ScreenFailure.secure }
        }
        // Accessibility calls can wait for the other application.
        guard MacCheck.isLocked == false else { throw ScreenFailure.locked }
        guard AXIsProcessTrusted(), CGPreflightScreenCaptureAccess() else { throw ScreenFailure.permission }
        guard !Self.protected(secureInput: IsSecureEventInputEnabled(),
                              app: NSWorkspace.shared.frontmostApplication?.bundleIdentifier, subrole: nil)
        else { throw ScreenFailure.secure }
    }

    private func send(_ event: CGEvent) {
        event.setIntegerValueField(.eventSourceUserData, value: Self.marker)
        event.post(tap: .cghidEventTap)
    }

    private func press(_ key: Key, text: String? = nil) throws {
        guard let down = CGEvent(keyboardEventSource: source, virtualKey: key.code, keyDown: true),
              let up = CGEvent(keyboardEventSource: source, virtualKey: key.code, keyDown: false)
        else { throw ScreenFailure.unavailable }
        for event in [down, up] {
            event.flags = key.flags
            if let text {
                let units = Array(text.utf16)
                event.keyboardSetUnicodeString(stringLength: units.count, unicodeString: units)
            }
        }
        guard MacCheck.isLocked == false else { throw ScreenFailure.locked }
        guard !IsSecureEventInputEnabled() else { throw ScreenFailure.secure }
        send(down)
        send(up)
    }

    private func pressMouse(_ at: CGPoint, right: Bool = false, count: Int64 = 1, flags: CGEventFlags = []) throws {
        let button: CGMouseButton = right ? .right : .left
        guard let down = CGEvent(mouseEventSource: source, mouseType: right ? .rightMouseDown : .leftMouseDown,
                                 mouseCursorPosition: at, mouseButton: button),
              let up = CGEvent(mouseEventSource: source, mouseType: right ? .rightMouseUp : .leftMouseUp,
                               mouseCursorPosition: at, mouseButton: button) else { throw ScreenFailure.unavailable }
        for event in [down, up] {
            event.flags = flags
            event.setIntegerValueField(.mouseEventClickState, value: count)
        }
        held = up
        send(down)
    }

    private func move(_ point: CGPoint) throws {
        guard let held, held.location != point else { return }
        guard let move = CGEvent(mouseEventSource: source, mouseType: .leftMouseDragged,
                                 mouseCursorPosition: point, mouseButton: .left) else { throw ScreenFailure.unavailable }
        held.location = point
        send(move)
    }

    func release() {
        guard let held else { return }
        self.held = nil
        send(held)
    }

    static func type(_ text: String, checking: () throws -> Void, send: (String) throws -> Void) rethrows {
        for (index, letter) in text.enumerated() {
            if index.isMultiple(of: 8) { try checking() }
            try send(String(letter))
        }
    }

    func perform(_ input: OwnerInput) throws {
        switch try input.action(in: CGDisplayBounds(CGMainDisplayID())) {
        case let .tap(at, right, count, flags):
            try check(targets: [at])
            for click in 1...count {
                if click > 1 {
                    guard MacCheck.isLocked == false else { throw ScreenFailure.locked }
                    guard !IsSecureEventInputEnabled() else { throw ScreenFailure.secure }
                }
                try pressMouse(at, right: right, count: click, flags: flags)
                release()
            }
        case let .dragStart(at):
            try check(targets: [at])
            try pressMouse(at)
        case let .dragMove(at), let .dragEnd(at):
            try check(targets: [at])
            try move(at)
        case let .drag(at, to):
            try check(targets: [at, to])
            try pressMouse(at)
            defer { release() }
            for step in 1...12 {
                guard MacCheck.isLocked == false else { throw ScreenFailure.locked }
                try move(CGPoint(x: at.x + (to.x - at.x) * CGFloat(step) / 12,
                                 y: at.y + (to.y - at.y) * CGFloat(step) / 12))
            }
        case let .scroll(at, dy):
            guard let wheel = CGEvent(scrollWheelEvent2Source: source, units: .pixel, wheelCount: 1,
                                      wheel1: dy, wheel2: 0, wheel3: 0) else { throw ScreenFailure.unavailable }
            wheel.location = at
            try check(targets: [at])
            send(wheel)
        case let .key(key):
            try check()
            try press(key)
        case let .type(text):
            try Self.type(text, checking: { try check() }) { try press(Key(code: 0), text: $0) }
        }
    }
}
