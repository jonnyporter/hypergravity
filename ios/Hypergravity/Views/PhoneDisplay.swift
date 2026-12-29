import SwiftUI
import UIKit

/// Gestures are measured inside the zoomed image. Empty space around it is never a target.
struct PhoneDisplay: UIViewRepresentable {
    let image: CGImage
    let control: Bool
    let trackpad: Bool
    let send: (PhoneInput) -> Void

    func makeUIView(context: Context) -> Display { Display(control: control, trackpad: trackpad, send: send) }
    func updateUIView(_ display: Display, context: Context) {
        display.send = send
        display.show(image)
    }

    static func dismantleUIView(_ display: Display, coordinator: ()) { display.cancelHold() }

    final class Display: UIScrollView, UIScrollViewDelegate {
        private let picture = UIImageView()
        var send: (PhoneInput) -> Void
        private var press: PhoneHold?
        private var following: Task<Void, Never>?
        private var lastSize = CGSize.zero
        private var ratio = 1.0
        private let trackpad: Bool
        private var pointer = RemotePointer()
        private var previous = CGPoint.zero
        private let target = UIImageView(image: UIImage(systemName: "scope"))

        init(control: Bool, trackpad: Bool, send: @escaping (PhoneInput) -> Void) {
            self.send = send
            self.trackpad = trackpad && control
            super.init(frame: .zero)
            delegate = self
            maximumZoomScale = 8
            contentInsetAdjustmentBehavior = .never
            showsHorizontalScrollIndicator = false
            showsVerticalScrollIndicator = false
            addSubview(picture)
            guard control else { return }
            panGestureRecognizer.minimumNumberOfTouches = 2
            picture.isUserInteractionEnabled = true
            let tap = UITapGestureRecognizer(target: self, action: #selector(tap(_:)))
            let double = UITapGestureRecognizer(target: self, action: #selector(tap(_:)))
            double.numberOfTapsRequired = 2
            tap.require(toFail: double)
            let hold = UILongPressGestureRecognizer(target: self, action: #selector(hold(_:)))
            let pan = UIPanGestureRecognizer(target: self, action: #selector(scroll(_:)))
            if trackpad {
                panGestureRecognizer.isEnabled = false
                pinchGestureRecognizer?.isEnabled = false
                pan.minimumNumberOfTouches = 2
                pan.maximumNumberOfTouches = 2
                target.tintColor = .white
                target.bounds.size = CGSize(width: 28, height: 28)
                target.layer.shadowOpacity = 1
                target.layer.shadowRadius = 2
                target.layer.shadowOffset = .zero
                addSubview(target)
                let aim = UIPanGestureRecognizer(target: self, action: #selector(aim(_:)))
                aim.maximumNumberOfTouches = 1
                aim.require(toFail: hold)
                addGestureRecognizer(aim)
            } else {
                pan.maximumNumberOfTouches = 1
            }
            pan.require(toFail: hold)
            tap.require(toFail: hold)
            for gesture in [tap, double, hold, pan] { (trackpad ? self : picture).addGestureRecognizer(gesture) }
        }

        required init?(coder: NSCoder) { nil }

        func show(_ image: CGImage) {
            picture.image = UIImage(cgImage: image)
            let next = Double(image.width) / Double(image.height)
            if abs(next - ratio) > 0.005 { lastSize = .zero }
            ratio = next
            setNeedsLayout()
        }

        override func layoutSubviews() {
            super.layoutSubviews()
            guard bounds.width > 0, bounds.height > 0 else { return }
            if lastSize != bounds.size {
                lastSize = bounds.size
                zoomScale = 1
                let width = min(bounds.width, bounds.height * ratio)
                picture.frame = CGRect(x: 0, y: 0, width: width, height: width / ratio)
                contentSize = picture.bounds.size
            }
            picture.center = CGPoint(x: max(bounds.width, contentSize.width) / 2, y: max(bounds.height, contentSize.height) / 2)
            if trackpad { positionTarget() }
        }

        private func positionTarget() {
            target.center = CGPoint(x: picture.frame.minX + pointer.x * picture.frame.width,
                                    y: picture.frame.minY + pointer.y * picture.frame.height)
        }

        private func move(_ delta: CGPoint) {
            pointer.move(dx: delta.x, dy: delta.y, width: picture.bounds.width, height: picture.bounds.height)
            positionTarget()
        }

        @objc private func aim(_ gesture: UIPanGestureRecognizer) {
            guard gesture.state == .began || gesture.state == .changed else { return }
            move(gesture.translation(in: self))
            gesture.setTranslation(.zero, in: self)
        }

        func viewForZooming(in scrollView: UIScrollView) -> UIView? { picture }

        private func location(_ point: CGPoint) -> [Double]? {
            if trackpad { return pointer.point }
            guard picture.bounds.contains(point) else { return nil }
            return [point.x / picture.bounds.width, point.y / picture.bounds.height]
        }

        @objc private func tap(_ gesture: UITapGestureRecognizer) {
            guard let at = location(gesture.location(in: picture)) else { return }
            send(PhoneInput(kind: gesture.numberOfTapsRequired == 2 ? "double" : "tap", at: at))
        }

        @objc private func hold(_ gesture: UILongPressGestureRecognizer) {
            let point = gesture.location(in: picture)
            if trackpad, gesture.state == .changed || gesture.state == .ended {
                move(CGPoint(x: point.x - previous.x, y: point.y - previous.y))
            }
            previous = point
            let at = location(point)
            switch gesture.state {
            case .began:
                if let at { press = PhoneHold(start: at) }
            case .changed:
                guard let at, let start = press?.start else { return }
                let distance = hypot((at[0] - start[0]) * picture.bounds.width, (at[1] - start[1]) * picture.bounds.height)
                guard let down = press?.change(at, moved: distance * zoomScale > 8) else { return }
                send(down)
                following = Task { [weak self] in
                    var ticks = 0
                    while !Task.isCancelled, let self, self.press != nil {
                        if let move = self.press?.tick(keepAlive: ticks.isMultiple(of: 25)) { self.send(move) }
                        ticks += 1
                        try? await Task.sleep(for: .milliseconds(40))
                    }
                }
            case .ended: cancelHold(endingAt: at, cancelled: false)
            case .cancelled, .failed: cancelHold()
            default: break
            }
        }

        func cancelHold(endingAt at: [Double]? = nil, cancelled: Bool = true) {
            following?.cancel()
            following = nil
            if let up = press?.finish(at: at, cancelled: cancelled) { send(up) }
            press = nil
        }

        @objc private func scroll(_ gesture: UIPanGestureRecognizer) {
            guard gesture.state == .changed, let at = location(gesture.location(in: picture)) else { return }
            let dy = Int(gesture.translation(in: self).y * 2)
            guard abs(dy) >= 8 else { return }
            gesture.setTranslation(.zero, in: self)
            send(PhoneInput(kind: "scroll", at: at, dy: min(2000, max(-2000, dy))))
        }
    }
}

/// No text buffer or predictive typing on the phone. Modifiers apply to the next key only.
struct PhoneKeyboard: UIViewRepresentable {
    let send: (String, Bool) -> Void

    final class Keys: UIView, UIKeyInput {
        var send: ((String, Bool) -> Void)?
        var hasText: Bool { true }
        var isSecureTextEntry = true
        var autocorrectionType: UITextAutocorrectionType = .no
        var autocapitalizationType: UITextAutocapitalizationType = .none
        override var canBecomeFirstResponder: Bool { true }
        override func didMoveToWindow() {
            super.didMoveToWindow()
            if window != nil { becomeFirstResponder() }
        }
        func deleteBackward() { send?("delete", true) }
        func insertText(_ text: String) { send?(text == "\n" ? "return" : text, text == "\n") }
    }

    func makeUIView(context: Context) -> Keys { Keys() }
    func updateUIView(_ keys: Keys, context: Context) { keys.send = send }
    static func dismantleUIView(_ keys: Keys, coordinator: ()) { keys.resignFirstResponder() }
}

struct OwnerKeyboard: View {
    let send: (PhoneInput) -> Void
    @State private var modifiers: Set<String> = []

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            ScreenKeys(modifiers: $modifiers, key: key)
        }
        .background {
            PhoneKeyboard { text, special in
                if special || !modifiers.isEmpty {
                    key(text == " " ? "space" : text)
                } else if !text.isEmpty && text.utf16.count <= 64 {
                    send(PhoneInput(kind: "text", text: text))
                }
            }
        }
    }

    private func key(_ name: String) {
        let chord = (ScreenKeys.choices.filter { modifiers.contains($0) } + [name]).joined(separator: "+")
        modifiers = []
        send(PhoneInput(kind: "key", key: chord))
    }
}
