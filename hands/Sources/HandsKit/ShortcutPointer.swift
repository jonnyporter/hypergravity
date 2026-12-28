import CoreGraphics

extension Desk {
    /// Takes the pointer there, so that the person sees where the work goes on. It is quick, and slows down at the end.
    func pointForShortcut(to end: CGPoint, _ grip: Grip) throws {
        let start = room.watch.senses.pointer, way = hypot(end.x - start.x, end.y - start.y)
        guard way > 3 else { return }
        let steps = Self.pointerSteps(way)
        grip.deed.moved = true
        for step in 1...steps {
            try grip.watch.check(grip.session)
            guard grip.watch.way(grip.session) == .shortcut else { throw Trouble(.stopped, "The work was stopped.") }
            let left = pow(1 - CGFloat(step) / CGFloat(steps), 3)
            CGWarpMouseCursorPosition(CGPoint(x: end.x + (start.x - end.x) * left, y: end.y + (start.y - end.y) * left))
            // Otherwise macOS does not listen to the mouse of the person for a moment.
            CGAssociateMouseAndMouseCursorPosition(1)
            if step < steps { try grip.pause(Self.pointerPause) }
        }
    }

    static func pointerSteps(_ distance: CGFloat) -> Int { max(3, min(6, Int(distance / 100))) }
    static let pointerPause = 4
}
