import AppKit
import QuartzCore

/// The window server counts down from the top left of the first screen. Layers count up from the bottom left.
struct PointerScreen: Sendable {
    let frame: CGRect
    let visible: CGRect

    init(frame: CGRect, visible: CGRect, top: CGFloat) {
        func flipped(_ rect: CGRect) -> CGRect {
            CGRect(x: rect.minX, y: top - rect.maxY, width: rect.width, height: rect.height)
        }
        self.frame = flipped(frame)
        self.visible = flipped(visible)
    }

    func local(_ point: CGPoint) -> CGPoint { CGPoint(x: point.x - frame.minX, y: frame.maxY - point.y) }

    func beside(_ window: CGRect?) -> CGPoint {
        let part = window?.intersection(visible) ?? visible
        let rect = part.isEmpty ? visible : part
        let right = rect.maxX + 12
        let x = right + 35 < visible.maxX ? right : rect.minX - 35 > visible.minX ? rect.minX - 35 : visible.maxX - 42
        return CGPoint(x: x, y: min(visible.maxY - 42, max(visible.minY + 18, rect.minY + 55)))
    }
}

/// The tip is at the origin. The same layers draw the pictures in the tests.
@MainActor final class PointerArt {
    let arrow = CALayer()
    let glow = CAGradientLayer()
    let ring = CAShapeLayer()
    let writing = CAShapeLayer()

    init(on canvas: CALayer, scale: CGFloat) {
        let accent = CGColor(srgbRed: 146 / 255, green: 151 / 255, blue: 1, alpha: 1)
        let edge = CGColor(gray: 1, alpha: 0.98)
        let ink = CGColor(srgbRed: 0.13, green: 0.13, blue: 0.29, alpha: 1)
        let path = CGMutablePath()
        path.move(to: .zero)
        path.addLine(to: CGPoint(x: 2.5, y: -21))
        path.addLine(to: CGPoint(x: 8, y: -15.6))
        path.addLine(to: CGPoint(x: 12.6, y: -24.5))
        path.addQuadCurve(to: CGPoint(x: 13.9, y: -25), control: CGPoint(x: 13, y: -25.4))
        path.addLine(to: CGPoint(x: 16.5, y: -23.7))
        path.addQuadCurve(to: CGPoint(x: 17, y: -22.3), control: CGPoint(x: 17.5, y: -23.3))
        path.addLine(to: CGPoint(x: 12.4, y: -13.5))
        path.addLine(to: CGPoint(x: 20.3, y: -13.2))
        path.closeSubpath()

        let face = CAShapeLayer(), beam = CAShapeLayer()
        for layer in [arrow, glow, face, ring, writing, beam] {
            layer.contentsScale = scale
            layer.bounds = CGRect(x: -40, y: -40, width: 80, height: 80)
        }
        ring.path = CGPath(ellipseIn: CGRect(x: -19, y: -19, width: 38, height: 38), transform: nil)
        ring.strokeColor = accent
        ring.fillColor = nil
        ring.lineWidth = 1.8
        ring.opacity = 0
        canvas.addSublayer(ring)
        canvas.addSublayer(arrow)

        glow.type = .radial
        glow.position = CGPoint(x: 9, y: -12)
        glow.startPoint = CGPoint(x: 0.5, y: 0.5)
        glow.endPoint = CGPoint(x: 0.86, y: 0.86)
        glow.colors = [0.62, 0.24, 0.0].compactMap { accent.copy(alpha: $0) }
        glow.opacity = 0.22
        arrow.addSublayer(glow)

        face.path = path
        face.fillColor = accent
        face.strokeColor = edge
        face.lineWidth = 1.5
        face.lineJoin = .round
        face.shadowPath = path
        face.shadowColor = ink
        face.shadowRadius = 2.4
        face.shadowOffset = CGSize(width: 0, height: -1.2)
        face.shadowOpacity = 0.55
        arrow.addSublayer(face)

        writing.position = CGPoint(x: 20, y: -2)
        writing.path = CGPath(ellipseIn: CGRect(x: -7, y: -7, width: 14, height: 14), transform: nil)
        writing.fillColor = ink
        writing.strokeColor = edge
        writing.lineWidth = 1
        writing.isHidden = true
        let symbol = CGMutablePath()
        for y in [-3.5, 3.5] {
            symbol.move(to: CGPoint(x: -2, y: y))
            symbol.addQuadCurve(to: CGPoint(x: 2, y: y), control: CGPoint(x: 0, y: y * 0.66))
        }
        symbol.move(to: CGPoint(x: 0, y: -3))
        symbol.addLine(to: CGPoint(x: 0, y: 3))
        beam.path = symbol
        beam.lineCap = .round
        beam.strokeColor = edge
        beam.lineWidth = 1.25
        writing.addSublayer(beam)
        arrow.addSublayer(writing)
    }

    func work(reduced: Bool) {
        glow.opacity = 1
        writing.isHidden = true
        guard !reduced else { return }
        guard glow.animation(forKey: "breath") == nil else { return }
        let breath = CABasicAnimation(keyPath: "opacity")
        breath.fromValue = 1
        breath.toValue = 0.48
        breath.duration = 1.35
        breath.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
        breath.autoreverses = true
        breath.repeatCount = .infinity
        glow.add(breath, forKey: "breath")
    }

    func rest() {
        arrow.removeAnimation(forKey: "move")
        glow.removeAnimation(forKey: "breath")
        glow.opacity = 0.22
        writing.isHidden = true
    }

    func press(reduced: Bool) {
        ring.position = arrow.position
        let fade = CABasicAnimation(keyPath: "opacity")
        fade.fromValue = 1
        fade.toValue = 0
        fade.duration = reduced ? 0.16 : 0.36
        ring.add(fade, forKey: "fade")
        if !reduced {
            let expand = CABasicAnimation(keyPath: "transform.scale")
            expand.fromValue = 0.28
            expand.toValue = 1
            expand.duration = fade.duration
            expand.timingFunction = CAMediaTimingFunction(name: .easeOut)
            ring.add(expand, forKey: "expand")
        }
    }

    func move(to end: CGPoint, seconds: Double) {
        let start = arrow.position
        arrow.position = end
        arrow.removeAnimation(forKey: "move")
        guard seconds > 0 else { return }
        let dx = end.x - start.x, dy = end.y - start.y
        let bend = min(0.12, 45 / max(1, hypot(dx, dy)))
        let path = CGMutablePath()
        path.move(to: start)
        path.addQuadCurve(to: end, control: CGPoint(x: start.x + dx / 2 - dy * bend, y: start.y + dy / 2 + dx * bend))
        let travel = CAKeyframeAnimation(keyPath: "position")
        travel.path = path
        travel.duration = seconds
        travel.timingFunction = CAMediaTimingFunction(controlPoints: 0.22, 0.1, 0.18, 1)
        arrow.add(travel, forKey: "move")
    }
}

private final class PointerPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

/// There is one layer tree per display, all following the same path. The display edges clip it.
@MainActor final class Pointer: NSObject {
    struct Surface {
        let screen: PointerScreen
        let art: PointerArt
        let panel: NSPanel?
    }

    nonisolated static let level = NSWindow.Level.modalPanel.rawValue - 1
    private let senses: any Senses
    private var surfaces: [Surface] = []
    private var sessions: Set<String> = []
    private var owner: String?
    private var position: CGPoint?
    private var observing = false
    private var isResting = true
    private var reduced = false

    /// Tests supply a layer tree without a panel.
    init(senses: any Senses, surfaces: [Surface] = [], reduced: Bool = false) {
        self.senses = senses
        self.surfaces = surfaces
        self.reduced = reduced
    }

    func show(_ session: String, idle: Bool) {
        if sessions.isEmpty, surfaces.isEmpty {
            observing = true
            NotificationCenter.default.addObserver(self, selector: #selector(rebuild), name: NSApplication.didChangeScreenParametersNotification, object: nil)
            let center = NSWorkspace.shared.notificationCenter
            center.addObserver(self, selector: #selector(rebuild), name: NSWorkspace.activeSpaceDidChangeNotification, object: nil)
            center.addObserver(self, selector: #selector(rebuild), name: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification, object: nil)
            center.addObserver(self, selector: #selector(appChanged), name: NSWorkspace.didActivateApplicationNotification, object: nil)
            rebuild()
        }
        sessions.insert(session)
        if idle, owner == session || owner == nil {
            rest(session)
            isResting = true
            park()
        }
    }

    func hide(_ session: String) {
        guard sessions.remove(session) != nil else { return }
        if owner == session { rest(session) }
        guard sessions.isEmpty else { return }
        if observing {
            NotificationCenter.default.removeObserver(self)
            NSWorkspace.shared.notificationCenter.removeObserver(self)
            observing = false
        }
        for surface in surfaces { surface.panel?.orderOut(nil) }
        surfaces.removeAll()
        position = nil
        owner = nil
        isResting = true
    }

    @objc private func appChanged() {
        if isResting { park() }
    }

    @objc private func rebuild() {
        reduced = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        let top = NSScreen.screens.first?.frame.maxY ?? 0
        replaceScreens(NSScreen.screens.map { screen in
            let panel = PointerPanel(contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false, screen: screen)
            panel.isOpaque = false
            panel.backgroundColor = .clear
            panel.hasShadow = false
            panel.hidesOnDeactivate = false
            panel.isReleasedWhenClosed = false
            panel.ignoresMouseEvents = true
            panel.sharingType = .none
            panel.animationBehavior = .none
            panel.level = NSWindow.Level(rawValue: Self.level)
            panel.collectionBehavior = [.canJoinAllSpaces, .canJoinAllApplications, .fullScreenAuxiliary, .stationary, .ignoresCycle]
            panel.setFrame(screen.frame, display: false)
            let canvas = CALayer()
            canvas.frame = panel.contentView?.bounds ?? .zero
            canvas.contentsScale = screen.backingScaleFactor
            canvas.masksToBounds = true
            panel.contentView?.layer = canvas
            panel.contentView?.wantsLayer = true
            let space = PointerScreen(frame: screen.frame, visible: screen.visibleFrame, top: top)
            return Surface(screen: space, art: PointerArt(on: canvas, scale: screen.backingScaleFactor), panel: panel)
        })
    }

    func replaceScreens(_ displays: [Surface]) {
        for surface in surfaces { surface.panel?.orderOut(nil) }
        surfaces = displays
        if !isResting, let position, contains(position) {
            move(to: position, seconds: 0)
        } else {
            park()
        }
        for surface in surfaces { surface.panel?.orderFrontRegardless() }
    }

    private func contains(_ point: CGPoint) -> Bool { surfaces.contains { $0.screen.frame.contains(point) } }

    private func park() {
        let front = senses.front
        let window = senses.windows.first { $0.pid == front && $0.level == 0 && $0.frame.width > 80 }?.frame
        let screen = surfaces.map(\.screen).max { a, b in
            func area(_ screen: PointerScreen) -> CGFloat {
                guard let window else { return 0 }
                let rect = window.intersection(screen.visible)
                return rect.width * rect.height
            }
            return area(a) < area(b)
        }
        guard let screen else { return }
        move(to: screen.beside(window), seconds: 0)
    }

    private func draw(_ change: (PointerArt, PointerScreen) -> Void) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        for surface in surfaces { change(surface.art, surface.screen) }
        CATransaction.commit()
    }

    private func move(to point: CGPoint, seconds: Double) {
        position = point
        draw { art, screen in art.move(to: screen.local(point), seconds: seconds) }
    }

    nonisolated static func milliseconds(_ distance: CGFloat, batch: Bool, reduced: Bool) -> Int {
        if reduced || distance < 1 { return 0 }
        return batch ? 22 : 120 + Int(min(160, distance / 6))
    }

    /// The desk waits off the main thread. Stop and a locked screen can cut this short.
    nonisolated func travel(to point: CGPoint, batch: Bool, session: String, watch: Watch) throws {
        try watch.checkLive(session)
        let duration = try DispatchQueue.main.sync {
            guard sessions.contains(session), contains(point) else { throw Trouble(.gone, "The point is off the screen.") }
            guard owner == nil || owner == session else { throw Trouble(.changed, "Another step is using the pointer.") }
            owner = session
            isResting = false
            let from = position ?? point
            let time = Self.milliseconds(hypot(point.x - from.x, point.y - from.y), batch: batch, reduced: reduced)
            draw { art, _ in art.work(reduced: reduced) }
            move(to: point, seconds: Double(time) / 1000)
            CATransaction.flush()
            return time
        }
        try watch.pause(duration, for: session)
        try DispatchQueue.main.sync {
            try require(point, session: session)
            move(to: point, seconds: 0)
            CATransaction.flush()
        }
        try watch.checkLive(session)
    }

    private func require(_ point: CGPoint, session: String) throws {
        guard sessions.contains(session), owner == session, position == point, contains(point) else {
            throw Trouble(.changed, "The pointer lost its place.")
        }
    }

    func action(_ name: String, at point: CGPoint, session: String) throws {
        try require(point, session: session)
        draw { art, _ in
            if name == "press" || name == "choose" || name == "drag" { art.press(reduced: reduced) }
            if name == "write" { art.writing.isHidden = false }
        }
    }

    func drag(to point: CGPoint, session: String) throws {
        guard owner == session, contains(point) else { throw Trouble(.stopped, "The pointer lost its place.") }
        move(to: point, seconds: 0)
    }

    func rest(_ session: String) {
        guard owner == session else { return }
        draw { art, _ in art.rest() }
        owner = nil
    }
}
