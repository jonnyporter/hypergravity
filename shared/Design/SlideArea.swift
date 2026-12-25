import SwiftUI

/// Turns a finger or the pointer into a place along a line, 0...1.
///
/// On the phone it is a control like the system's slider: a page that scrolls, a sheet that can
/// be pulled down and the swipe back leave a finger alone that moves along the line.
struct SlideArea {
    /// From the edge to where the line begins.
    let inset: CGFloat
    let onMove: (Double) -> Void
    /// `false` if the touch was taken away, and nothing was chosen.
    let onEnd: (Bool) -> Void

    init(inset: CGFloat, onMove: @escaping (Double) -> Void, onEnd: @escaping (Bool) -> Void) {
        self.inset = inset
        self.onMove = onMove
        self.onEnd = onEnd
    }

    /// The place under a point, held inside the line.
    static func place(x: CGFloat, width: CGFloat, inset: CGFloat) -> Double {
        let length = width - 2 * inset
        guard length > 0 else { return 0 }
        return min(max(Double((x - inset) / length), 0), 1)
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
        control.onMove = onMove
        control.onEnd = onEnd
    }

    final class SlideControl: UIControl {
        var inset: CGFloat = 0
        var onMove: ((Double) -> Void)?
        var onEnd: ((Bool) -> Void)?

        private func move(_ touch: UITouch) {
            onMove?(SlideArea.place(x: touch.location(in: self).x, width: bounds.width, inset: inset))
        }

        override func beginTracking(_ touch: UITouch, with event: UIEvent?) -> Bool {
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
        }

        override func cancelTracking(with event: UIEvent?) { onEnd?(false) }

        /// Asked for every gesture around it, too. One that goes along the line is this
        /// control's own, up and down belongs to the page.
        override func gestureRecognizerShouldBegin(_ recognizer: UIGestureRecognizer) -> Bool {
            guard let pan = recognizer as? UIPanGestureRecognizer else { return super.gestureRecognizerShouldBegin(recognizer) }
            let speed = pan.velocity(in: self)
            return abs(speed.y) > abs(speed.x)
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
