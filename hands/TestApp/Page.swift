import AppKit

/// Counts from the top, like reading does.
class Page: NSView {
    override var isFlipped: Bool { true }

    @discardableResult
    func label(_ text: String, _ x: CGFloat, _ y: CGFloat, _ width: CGFloat) -> NSTextField {
        let made = NSTextField(labelWithString: text)
        made.frame = NSRect(x: x, y: y, width: width, height: 18)
        addSubview(made)
        return made
    }
}

/// A button that runs a piece of code.
final class Press: NSButton {
    private var run: () -> Void = {}

    convenience init(_ title: String, _ frame: NSRect, _ run: @escaping () -> Void) {
        self.init(frame: frame)
        self.title = title
        self.run = run
        bezelStyle = .rounded
        target = self
        action = #selector(pressed)
    }

    @objc private func pressed() { run() }
}
