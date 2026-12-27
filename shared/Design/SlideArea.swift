import SwiftUI

/// Says that a finger holds a slider, so that what is around it can stay where it is until then.
@MainActor
final class SlideHold: ObservableObject {
    @Published var isHeld = false
}

private struct SlideHoldKey: EnvironmentKey {
    static let defaultValue: SlideHold? = nil
}

extension EnvironmentValues {
    var slideHold: SlideHold? {
        get { self[SlideHoldKey.self] }
        set { self[SlideHoldKey.self] = newValue }
    }
}

/// Turns a finger or the pointer into a place along a line, 0...1.
///
/// On the phone it is a control like the system's slider: a page that scrolls, a sheet that can
/// be pulled down and the swipe back leave a finger alone that has taken the knob or moves along the line.
struct SlideArea {
    /// Which fingers stay with the line whichever way they go. A thumb moves in an arc, and what
    /// it does first is often more up or down than sideways.
    enum Grip: Equatable, Sendable {
        /// Every one. For a line where nothing scrolls, such as the foot of a sheet.
        case line
        /// One that takes the knob, which is here, 0...1. Any other belongs to the page when it goes up or down.
        case knob(Double)
    }

    /// From the edge to where the line begins.
    let inset: CGFloat
    let grip: Grip
    let onMove: (Double) -> Void
    /// `false` if the touch was taken away, and nothing was chosen.
    let onEnd: (Bool) -> Void

    init(inset: CGFloat, grip: Grip, onMove: @escaping (Double) -> Void, onEnd: @escaping (Bool) -> Void) {
        self.inset = inset
        self.grip = grip
        self.onMove = onMove
        self.onEnd = onEnd
    }

    /// The place under a point, held inside the line.
    static func place(x: CGFloat, width: CGFloat, inset: CGFloat) -> Double {
        let length = width - 2 * inset
        guard length > 0 else { return 0 }
        return min(max(Double((x - inset) / length), 0), 1)
    }

    /// Whether a fingertip that came down at `x` means the knob.
    static func isOnKnob(_ x: CGFloat, place: Double, width: CGFloat, inset: CGFloat) -> Bool {
        abs(x - (inset + (width - 2 * inset) * place)) <= 28
    }

    /// Whether a finger stays with the line that came down at `start` and now moves with `speed`.
    static func keeps(from start: CGFloat, speed: CGPoint, width: CGFloat, inset: CGFloat, grip: Grip) -> Bool {
        switch grip {
        case .line: return true
        case let .knob(place):
            return isOnKnob(start, place: place, width: width, inset: inset) || abs(speed.x) >= abs(speed.y)
        }
    }
}

#if canImport(UIKit)
import UIKit

extension SlideArea: UIViewRepresentable {
    func makeUIView(context: Context) -> SlideControl {
        let control = SlideControl()
        control.backgroundColor = .clear
        control.isAccessibilityElement = false
        return control
    }

    func updateUIView(_ control: SlideControl, context: Context) {
        control.inset = inset
        // While it is held the knob is wherever the finger is. What counts is where it was taken.
        if !control.isTracking { control.grip = grip }
        control.onMove = onMove
        control.onEnd = onEnd
        control.hold = context.environment.slideHold
    }

    static func dismantleUIView(_ control: SlideControl, coordinator: ()) { control.hold?.isHeld = false }

    final class SlideControl: UIControl {
        weak var hold: SlideHold?
        var inset: CGFloat = 0
        var grip = Grip.line
        var onMove: ((Double) -> Void)?
        var onEnd: ((Bool) -> Void)?

        private func move(_ touch: UITouch) {
            onMove?(SlideArea.place(x: touch.location(in: self).x, width: bounds.width, inset: inset))
        }

        override func beginTracking(_ touch: UITouch, with event: UIEvent?) -> Bool {
            hold?.isHeld = true
            move(touch)
            return true
        }

        override func continueTracking(_ touch: UITouch, with event: UIEvent?) -> Bool {
            move(touch)
            return true
        }

        override func endTracking(_ touch: UITouch?, with event: UIEvent?) {
            if let touch { move(touch) }
            onEnd?(touch != nil)
            hold?.isHeld = false
        }

        override func cancelTracking(with event: UIEvent?) {
            onEnd?(false)
            hold?.isHeld = false
        }

        /// Asked for every gesture around it, too: a page that wants to scroll, a sheet that is pulled.
        override func gestureRecognizerShouldBegin(_ recognizer: UIGestureRecognizer) -> Bool {
            guard let pan = recognizer as? UIPanGestureRecognizer else { return super.gestureRecognizerShouldBegin(recognizer) }
            let start = pan.location(in: self).x - pan.translation(in: self).x
            return !SlideArea.keeps(from: start, speed: pan.velocity(in: self), width: bounds.width, inset: inset, grip: grip)
        }
    }
}
#else
extension SlideArea: View {
    var body: some View {
        GeometryReader { proxy in
            Color.clear
                .contentShape(Rectangle())
                .gesture(
                    DragGesture(minimumDistance: 0)
                        .onChanged { onMove(Self.place(x: $0.location.x, width: proxy.size.width, inset: inset)) }
                        .onEnded { _ in onEnd(true) }
                )
        }
    }
}
#endif
