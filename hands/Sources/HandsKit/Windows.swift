import ApplicationServices

/// The windows of one running app, each with a number that stays.
struct Windows {
    let app: Element
    let pid: pid_t
    private let counter: Counter
    private var known: [Element: Int] = [:]

    init(pid: pid_t, counter: Counter) {
        self.pid = pid
        self.counter = counter
        app = .app(pid)
    }

    struct Window {
        var number: Int
        var element: Element
        var title: String
        var frame: CGRect
        var isModal: Bool
        var isMinimised: Bool
        var isMain: Bool
        var file: String?
        var id: CGWindowID?
    }

    private static let shape = [
        kAXTitleAttribute, kAXSubroleAttribute, kAXPositionAttribute, kAXSizeAttribute, kAXModalAttribute,
        kAXMinimizedAttribute, kAXMainAttribute, kAXRoleAttribute, kAXDocumentAttribute,
    ]

    /// From the front to the back. Those on another Space come last: macOS leaves them out of the list, but the one that
    /// the app uses can still be asked for, and those we know already still answer.
    mutating func all() -> [Window] {
        var elements = app.elements(kAXWindowsAttribute)
        for name in [kAXFocusedWindowAttribute, kAXMainWindowAttribute] {
            if let window = app.element(name), window.role == kAXWindowRole, !elements.contains(window) { elements.append(window) }
        }
        elements += known.keys.filter { !elements.contains($0) }.sorted { (known[$0] ?? 0) < (known[$1] ?? 0) }
        return elements.compactMap { element in
            let facts = element.read(Self.shape)
            guard facts.error == .success, let frame = facts.frame, frame.width > 20, frame.height > 20 else {
                if facts.error == .invalidUIElement { known[element] = nil }
                return nil
            }
            let number = known[element] ?? counter.next()
            known[element] = number
            return Window(
                number: number, element: element, title: facts.text(kAXTitleAttribute), frame: frame,
                isModal: facts.flag(kAXModalAttribute) ?? false, isMinimised: facts.flag(kAXMinimizedAttribute) ?? false,
                isMain: facts.flag(kAXMainAttribute) ?? false,
                file: URL(string: facts.text(kAXDocumentAttribute)).flatMap { $0.isFileURL ? $0.path : nil }, id: element.windowID
            )
        }
    }
}
