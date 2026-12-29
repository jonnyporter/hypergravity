import ApplicationServices
import Foundation

/// Looks for words in the whole window, also in what is scrolled out of sight.
struct Search {
    static let maxFound = 30
    static let maxSeconds = 3.0
    static let maxVisits = 12_000
    /// The app makes rows that are out of sight only when somebody asks for them, and that takes 5 ms and more for each.
    /// Longer tables are better gone through page by page.
    static let maxRows = 60

    private(set) var found: [Reader.Found] = []
    private(set) var longTables: [Element] = []
    private(set) var isComplete = true
    private let words: [String]
    private var visits = 0
    private let end = ContinuousClock.now + .seconds(Search.maxSeconds)

    init(_ top: Element, frame: CGRect, words: String) {
        self.words = Self.words(words)
        guard !self.words.isEmpty else { return }
        look(into: top, isWeb: false)
    }

    static func words(_ text: String) -> [String] { text.lowercased().split(whereSeparator: \.isWhitespace).map(String.init) }

    /// Whether a text has all the words, in any order.
    static func fits(_ text: String, _ words: [String]) -> Bool {
        let text = text.lowercased()
        return words.allSatisfy(text.contains)
    }

    private func fits(_ text: String) -> Bool { Self.fits(text, words) }

    private static let shape = [
        kAXRoleAttribute, kAXSubroleAttribute, kAXRoleDescriptionAttribute, kAXTitleAttribute, kAXDescriptionAttribute,
        kAXPositionAttribute, kAXSizeAttribute, kAXHiddenAttribute, kAXIdentifierAttribute,
    ]
    private static let texts: Set = [kAXStaticTextRole, "AXHeading"]
    private static let fields: Set = [kAXTextFieldRole, kAXTextAreaRole, kAXComboBoxRole]
    /// Parts that are never of use, or that belong to the window itself.
    private static let ignored: Set = ["AXMenuBar", "AXColumn", kAXScrollBarRole, kAXSheetRole]

    private mutating func look(into element: Element, isWeb: Bool) {
        var before = ""
        for child in element.children {
            visits += 1
            guard visits < Self.maxVisits, found.count < Self.maxFound, ContinuousClock.now < end else { isComplete = false; return }
            let facts = child.read(Self.shape)
            let role = facts.text(kAXRoleAttribute)
            guard facts.error == .success, facts.flag(kAXHiddenAttribute) != true, !Self.ignored.contains(role) else { continue }
            let name = [facts.text(kAXTitleAttribute), facts.text(kAXDescriptionAttribute)].first { !$0.isEmpty } ?? ""
            let secretName = [
                facts.text(kAXTitleAttribute), facts.text(kAXDescriptionAttribute), facts.text(kAXIdentifierAttribute),
            ].joined(separator: " ")
            guard !Rules.isSecret(
                role: role, subrole: facts.text(kAXSubroleAttribute), name: secretName,
                roleDescription: facts.text(kAXRoleDescriptionAttribute)
            ) else { continue }
            let frame = facts.frame ?? .zero

            if role == kAXRowRole {
                let text = Reader.words(inside: child, limit: 20).joined(separator: " | ")
                if !Rules.isSecretValue(text), fits(text) { add(child, "row", text, frame, isWeb) }
            } else if Self.texts.contains(role) {
                let text = [child.text(kAXValueAttribute), name].first { !$0.isEmpty } ?? "", isHidden = Rules.isSecretLabel(before) || Rules.isSecretValue(text)
                before = text
                if !isHidden, fits(text) { add(child, role == "AXHeading" ? "heading" : "text", text, frame, isWeb) }
                if role == "AXHeading" { look(into: child, isWeb: isWeb) }
            } else if Self.fields.contains(role) {
                // Only by its name. Whether what is in it may be told is known only when it is seen together with what stands
                // beside it, and answers to many small questions would spell out a password.
                let more = child.read([kAXPlaceholderValueAttribute, kAXHelpAttribute])
                let names = [name, facts.text(kAXIdentifierAttribute), more.text(kAXPlaceholderValueAttribute), more.text(kAXHelpAttribute)]
                guard !names.contains(where: Rules.isSecretName), let name = [name, more.text(kAXPlaceholderValueAttribute), more.text(kAXHelpAttribute)].first(where: { !$0.isEmpty }) else { continue }
                if fits(name) { add(child, role == kAXTextAreaRole ? "textarea" : "field", name, frame, isWeb) }
            } else if let kind = Reader.pressable[role] {
                let text = name.isEmpty ? Reader.words(inside: child, limit: 8).joined(separator: " ") : name
                if fits(text) { add(child, kind, text, frame, isWeb) }
            } else if role == kAXTableRole || role == kAXOutlineRole, child.count(kAXRowsAttribute) > Self.maxRows {
                longTables.append(child)
            } else {
                look(into: child, isWeb: isWeb || role == "AXWebArea")
            }
        }
    }

    private mutating func add(_ element: Element, _ role: String, _ name: String, _ frame: CGRect, _ isWeb: Bool) {
        found.append(Reader.Found(element: element, role: role, name: String(name.prefix(Reader.maxText)), frame: frame, isWeb: isWeb))
    }
}
