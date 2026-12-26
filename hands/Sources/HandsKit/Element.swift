import ApplicationServices

/// One thing in another app, as macOS describes it to programs that assist people. Two of them are equal when they
/// stand for the same thing.
struct Element: Hashable, @unchecked Sendable {
    let ref: AXUIElement

    static func app(_ pid: pid_t) -> Element { Element(ref: AXUIElementCreateApplication(pid)) }

    static func == (one: Element, other: Element) -> Bool { CFEqual(one.ref, other.ref) }
    func hash(into hasher: inout Hasher) { hasher.combine(CFHash(ref)) }

    /// How long any app may take for one answer. Without it a hanging app would hold up everything for six seconds.
    static func setLimit(_ seconds: Float) { AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), seconds) }

    /// Several facts with one question to the app. What it does not have is missing.
    func read(_ names: [String]) -> Facts {
        var values: CFArray?
        let result = AXUIElementCopyMultipleAttributeValues(ref, names as CFArray, [], &values)
        guard result == .success, let list = values as? [AnyObject], list.count == names.count else {
            return Facts(values: [:], error: result)
        }
        var found: [String: AnyObject] = [:]
        for (name, value) in zip(names, list) where !Self.isMissing(value) { found[name] = value }
        return Facts(values: found, error: .success)
    }

    func value(_ name: String) -> AnyObject? {
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(ref, name as CFString, &value) == .success else { return nil }
        return value
    }

    func element(_ name: String) -> Element? { value(name).flatMap(Self.from) }
    func elements(_ name: String) -> [Element] { (value(name) as? [AnyObject])?.compactMap(Self.from) ?? [] }
    func text(_ name: String) -> String { (value(name) as? String) ?? "" }
    func flag(_ name: String) -> Bool { (value(name) as? Bool) ?? false }
    var role: String { text(kAXRoleAttribute) }
    /// Never all of them when there are thousands: that could take longer than an app may take for one answer.
    var children: [Element] { elements(kAXChildrenAttribute, most: 3_000) }

    func elements(_ name: String, most: Int) -> [Element] {
        var values: CFArray?
        guard AXUIElementCopyAttributeValues(ref, name as CFString, 0, most, &values) == .success else { return [] }
        return (values as? [AnyObject])?.compactMap(Self.from) ?? []
    }

    /// How many there are, without asking for them.
    func count(_ name: String) -> Int {
        var count: CFIndex = 0
        return AXUIElementGetAttributeValueCount(ref, name as CFString, &count) == .success ? count : 0
    }

    /// The process that it belongs to. Panels for files and pages come from others than the app they are in.
    var pid: pid_t? {
        var pid: pid_t = 0
        return AXUIElementGetPid(ref, &pid) == .success ? pid : nil
    }

    var actions: [String] {
        var names: CFArray?
        guard AXUIElementCopyActionNames(ref, &names) == .success else { return [] }
        return names as? [String] ?? []
    }

    func canSet(_ name: String) -> Bool {
        var answer: DarwinBoolean = false
        return AXUIElementIsAttributeSettable(ref, name as CFString, &answer) == .success && answer.boolValue
    }

    @discardableResult
    func set(_ name: String, _ value: Any) -> AXError { AXUIElementSetAttributeValue(ref, name as CFString, value as CFTypeRef) }

    @discardableResult
    func perform(_ action: String) -> AXError { AXUIElementPerformAction(ref, action as CFString) }

    /// The number that the window server has for a window. macOS has no public way to ask for it.
    var windowID: CGWindowID? {
        typealias Ask = @convention(c) (AXUIElement, UnsafeMutablePointer<CGWindowID>) -> AXError
        struct Way: @unchecked Sendable { let ask: Ask? }
        enum Private {
            static let way = Way(ask: dlsym(UnsafeMutableRawPointer(bitPattern: -2), "_AXUIElementGetWindow").map { unsafeBitCast($0, to: Ask.self) })
        }
        var id: CGWindowID = 0
        guard let ask = Private.way.ask, ask(ref, &id) == .success, id != 0 else { return nil }
        return id
    }

    static func from(_ value: AnyObject) -> Element? {
        CFGetTypeID(value) == AXUIElementGetTypeID() ? Element(ref: value as! AXUIElement) : nil
    }

    private static func isMissing(_ value: AnyObject) -> Bool {
        value is NSNull || (CFGetTypeID(value) == AXValueGetTypeID() && AXValueGetType(value as! AXValue) == .axError)
    }
}

/// What one element said about itself.
struct Facts {
    var values: [String: AnyObject]
    var error: AXError

    func text(_ name: String) -> String {
        switch values[name] {
        case let text as String: text
        case let number as NSNumber: CFGetTypeID(number) == CFBooleanGetTypeID() ? "" : number.stringValue
        default: ""
        }
    }

    func number(_ name: String) -> Double? { (values[name] as? NSNumber)?.doubleValue }
    func flag(_ name: String) -> Bool? { (values[name] as? NSNumber)?.boolValue }
    func element(_ name: String) -> Element? { values[name].flatMap(Element.from) }
    func elements(_ name: String) -> [Element]? { (values[name] as? [AnyObject])?.compactMap(Element.from) }

    /// Where it is on the screen, counted from the top left.
    var frame: CGRect? {
        guard let position = values[kAXPositionAttribute], let size = values[kAXSizeAttribute] else { return nil }
        var frame = CGRect.zero
        guard CFGetTypeID(position) == AXValueGetTypeID(), CFGetTypeID(size) == AXValueGetTypeID(),
              AXValueGetValue(position as! AXValue, .cgPoint, &frame.origin),
              AXValueGetValue(size as! AXValue, .cgSize, &frame.size) else { return nil }
        return frame
    }
}
