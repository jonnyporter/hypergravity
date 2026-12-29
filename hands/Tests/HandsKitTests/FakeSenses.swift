import CoreGraphics
import Foundation
@testable import HandsKit

/// A person who does what a test says.
final class FakeSenses: Senses, @unchecked Sendable {
    private let lock = NSLock()
    private var said = Facts()

    struct Facts {
        var keys: UInt32 = 0
        var clicks: UInt32 = 0
        var moves: UInt32 = 0
        var idle = 100.0
        var sinceClick = 100.0
        var pointer = CGPoint.zero
        var isEscapeDown = false
        var isCommandDown = false
        var isLocked = false
        var isSecureInput = false
        var front: pid_t?
        var focusedApp: pid_t?
        var windows: [ScreenWindow] = []
    }

    func set(_ change: (inout Facts) -> Void) {
        lock.lock()
        defer { lock.unlock() }
        change(&said)
    }

    private var now: Facts {
        lock.lock()
        defer { lock.unlock() }
        return said
    }

    var keys: UInt32 { now.keys }
    var clicks: UInt32 { now.clicks }
    var moves: UInt32 { now.moves }
    var idle: Double { now.idle }
    var sinceClick: Double { now.sinceClick }
    var pointer: CGPoint { now.pointer }
    func app(at point: CGPoint) -> pid_t? { nil }
    var isEscapeDown: Bool { now.isEscapeDown }
    var isCommandDown: Bool { now.isCommandDown }
    var isLocked: Bool { now.isLocked }
    var isSecureInput: Bool { now.isSecureInput }
    var front: pid_t? { now.front }
    var focusedApp: pid_t? { now.focusedApp ?? now.front }
    var windows: [ScreenWindow] { now.windows }
}

/// Collects what is said from any thread.
final class Heard<Said: Sendable>: @unchecked Sendable {
    private let lock = NSLock()
    private var list: [Said] = []

    func add(_ said: Said) {
        lock.lock()
        defer { lock.unlock() }
        list.append(said)
    }

    var all: [Said] {
        lock.lock()
        defer { lock.unlock() }
        return list
    }
}
