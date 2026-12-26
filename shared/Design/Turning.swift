import SwiftUI

#if canImport(UIKit)
import UIKit
private typealias NativeView = UIView
private typealias NativeColor = UIColor
private typealias NativeRepresentable = UIViewRepresentable
#else
import AppKit
private typealias NativeView = NSView
private typealias NativeColor = NSColor
private typealias NativeRepresentable = NSViewRepresentable
#endif

/// A quarter of a ring, or a dot on it, that goes round while something is working.
///
/// The system turns it, without the app. With a timeline the app would draw its window thirty
/// times a second for as long as an agent works.
struct Turning: View {
    enum Part: Equatable {
        case arc
        /// With its width.
        case dot(CGFloat)
    }

    let part: Part
    /// The ring's outer edge.
    let size: CGFloat
    let lineWidth: CGFloat
    let color: Color
    /// Seconds for one turn.
    let period: Double
    /// Where it stands without motion, in degrees from the top.
    var stillAngle = 0.0

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        TurningPart(
            part: part, size: size, lineWidth: lineWidth, color: color, period: period, stillAngle: stillAngle,
            turns: !reduceMotion && scenePhase == .active
        )
        .frame(width: size, height: size)
        .allowsHitTesting(false)
    }
}

private struct TurningPart: NativeRepresentable, Equatable {
    let part: Turning.Part
    let size: CGFloat
    let lineWidth: CGFloat
    let color: Color
    let period: Double
    let stillAngle: Double
    let turns: Bool

    #if canImport(UIKit)
    func makeUIView(context: Context) -> TurningView { TurningView() }
    func updateUIView(_ view: TurningView, context: Context) { view.show(self) }
    #else
    func makeNSView(context: Context) -> TurningView { TurningView() }
    func updateNSView(_ view: TurningView, context: Context) { view.show(self) }
    #endif
}

private final class TurningView: NativeView {
    private let shape = CAShapeLayer()
    private var shown: TurningPart?
    private static let turning = "turning"

    init() {
        super.init(frame: .zero)
        #if canImport(UIKit)
        isUserInteractionEnabled = false
        layer.addSublayer(shape)
        #else
        wantsLayer = true
        layer?.addSublayer(shape)
        #endif
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    func show(_ part: TurningPart) {
        guard part != shown else { return }
        shown = part
        draw()
    }

    #if canImport(UIKit)
    private var scale: CGFloat { traitCollection.displayScale }
    /// 1 where y grows downwards, -1 where it grows upwards.
    private var down: CGFloat { 1 }

    override func didMoveToWindow() {
        super.didMoveToWindow()
        draw()
    }
    #else
    private var scale: CGFloat { window?.backingScaleFactor ?? 2 }
    private var down: CGFloat { shape.contentsAreFlipped() ? 1 : -1 }

    override var isFlipped: Bool { true }
    override func hitTest(_ point: NSPoint) -> NSView? { nil }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        draw()
    }

    override func viewDidChangeBackingProperties() {
        super.viewDidChangeBackingProperties()
        draw()
    }

    override func layout() {
        super.layout()
        draw()
    }
    #endif

    private func draw() {
        guard let shown else { return }
        let down = down, size = shown.size, radius = (size - shown.lineWidth) / 2
        let center = CGPoint(x: size / 2, y: size / 2), color = NativeColor(shown.color).cgColor
        let path = CGMutablePath()
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        switch shown.part {
        case .arc:
            // From the top to the right.
            path.addArc(center: center, radius: radius, startAngle: -.pi / 2 * down, endAngle: 0, clockwise: down < 0)
            shape.fillColor = nil
            shape.strokeColor = color
            shape.lineWidth = shown.lineWidth
            shape.lineCap = .round
        case .dot(let width):
            path.addEllipse(in: CGRect(x: center.x - width / 2, y: center.y - radius * down - width / 2, width: width, height: width))
            shape.fillColor = color
            shape.strokeColor = nil
        }
        shape.contentsScale = scale
        shape.bounds = CGRect(x: 0, y: 0, width: size, height: size)
        shape.position = center
        shape.transform = CATransform3DMakeRotation(CGFloat(shown.stillAngle) * .pi / 180 * down, 0, 0, 1)
        shape.path = path
        turn(shown, down)
        CATransaction.commit()
    }

    private func turn(_ shown: TurningPart, _ down: CGFloat) {
        guard shown.turns, window != nil else { return shape.removeAnimation(forKey: Self.turning) }
        let angle = Double.pi * 2 * Double(down)
        if let running = shape.animation(forKey: Self.turning) as? CABasicAnimation,
           running.duration == shown.period, running.toValue as? Double == angle { return }
        let turn = CABasicAnimation(keyPath: "transform.rotation.z")
        turn.fromValue = 0.0
        turn.toValue = angle
        turn.duration = shown.period
        turn.repeatCount = .infinity
        turn.isRemovedOnCompletion = false
        // By the clock, so that all of them go round together.
        turn.timeOffset = CACurrentMediaTime().truncatingRemainder(dividingBy: shown.period)
        turn.preferredFrameRateRange = CAFrameRateRange(minimum: 10, maximum: 30, preferred: 30)
        shape.add(turn, forKey: Self.turning)
    }
}
