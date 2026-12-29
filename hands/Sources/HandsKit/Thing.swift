import CryptoKit
import Foundation

/// One line of what can be read or pressed in a window.
public struct Thing: Codable, Sendable, Equatable {
    /// Stays the same as long as the thing is there.
    public var n: Int
    public var role: String
    public var name: String
    public var value: String?
    /// How long the whole value is, when only its beginning is here.
    public var length: Int?
    /// Only what is out of the ordinary: disabled, selected, on, off, mixed, open, closed.
    public var states: [String]
    public var section: String?
    /// The row that it belongs to.
    public var row: Int?
    /// Left, top, width and height inside the window.
    public var frame: [Int]
    /// The app's own name for it. It is the same tomorrow, but many things have none.
    public var identifier: String?
    /// Part of a web page, so somebody else wrote it.
    public var isWeb: Bool
    /// A password or the like. What is in it never leaves the hands.
    public var isSecret: Bool
    /// Which site the web page or frame belongs to. Only in pages.
    public var site: String?
    /// Where a link leads. Only for links.
    public var address: String?

    enum CodingKeys: String, CodingKey {
        case n, role, name, value, length, states, section, row, frame, identifier
        case isWeb = "is_web", isSecret = "is_secret", site, address
    }
}

/// A window at one moment.
public struct WindowState: Codable, Sendable, Equatable {
    public var app: AppName
    public var window: Int
    public var title: String
    /// The file that it shows, if the app says so.
    public var file: String?
    /// The site and address of the largest web page in the window, if there is one.
    public var site: String?
    public var address: String?
    public var size: [Int]
    /// front, minimised, hidden, elsewhere (another Space), modal (it has to be answered before anything else in this app),
    /// loading (a web page that is not complete yet), incomplete (the app did not say everything in time)
    public var states: [String]
    /// A sheet or an alert that lies over the window. Then only this part can be used, and only it is listed.
    public var over: String?
    public var things: [Thing]
    /// Things that were left out because there were too many.
    public var more: Int
    public var focused: Int?
    /// The thing under the person's pointer in this window, if any. Never counted in `mark`.
    public var hovered: Int? = nil
    /// Where the person's pointer sits inside this window, in window-relative points. Never counted in `mark`.
    public var pointer: [Int]? = nil
    /// What Return would press, and what Escape would press.
    public var `default`: Int?
    public var cancel: Int?
    /// How far the largest list or text is scrolled, in percent.
    public var scroll: Int?
    public var others: [OtherWindow]
    /// Changes when something changes that a person would want to know before they say yes. Whoever asked them gives it
    /// back with the step, and nothing happens if the window has another one by then.
    public var mark = ""

    /// Counts: the title, the site, what lies over the window, what is in the fields, what is chosen, the headings, what
    /// Return and Escape press, every text that says how much or to whom, and in a sheet, an alert or a window that has to
    /// be answered every word. Other texts, new lines in a list and the place it is scrolled to don't count, or a yes would
    /// never hold. Neither does what never rests, such as a clock, unless it says how much or to whom.
    func makeMark(besides restless: Set<Int> = []) -> String {
        var hash = SHA256()
        func add(_ words: String?...) { for word in words { hash.update(data: Data(((word ?? "\u{1}") + "\u{1f}").utf8)) } }
        let isQuestion = over != nil || states.contains("modal")
        add(app.id, String(window), title, file, site, over, isQuestion ? "modal" : nil, focused.map(String.init))
        for number in [`default`, cancel] {
            let button = things.first { $0.n == number }
            add(number.map(String.init), button?.name, button?.site)
        }
        for thing in things {
            if restless.contains(thing.n), thing.role == "text", !Self.isWeighty(thing.name) { continue }
            switch thing.role {
            case "link", "button", "menu":
                add(String(thing.n), thing.role, thing.site, thing.name, thing.address)
            case "field", "search", "textarea", "date", "combobox", "popup", "slider", "stepper", "color":
                add(String(thing.n), thing.site, thing.name, thing.value, thing.length.map(String.init))
            case "checkbox", "switch", "radio": add(String(thing.n), thing.site, thing.name, thing.states.joined(separator: " "))
            case "tab", "row", "item": if isQuestion || thing.states.contains("selected") || Self.isWeighty(thing.name) { add(String(thing.n), thing.site, thing.name) }
            case "heading": add(thing.site, thing.name)
            default: if isQuestion || Self.isWeighty(thing.name) { add(thing.site, thing.name) }
            }
        }
        return hash.finalize().prefix(6).map { String(format: "%02x", $0) }.joined()
    }

    /// Whether a text says how much or to whom.
    static func isWeighty(_ text: String) -> Bool {
        if text.contains("@") { return true }
        guard text.contains(where: \.isNumber) else { return false }
        return text.contains(where: \.isCurrencySymbol) || text.split { !$0.isLetter }.contains { currencies.contains($0.uppercased()) }
    }

    private static let currencies: Set = [
        "USD", "EUR", "GBP", "CHF", "JPY", "CNY", "CAD", "AUD", "NZD", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "INR", "BRL", "MXN", "KR", "ZŁ",
        "FR", "BTC", "ETH",
    ]

    /// Whether everything is as in the other look, besides what never rests and where the pointer happens to sit.
    func isLike(_ other: WindowState, besides restless: Set<Int>) -> Bool {
        func calm(_ state: WindowState) -> WindowState {
            var state = state
            if !restless.isEmpty { state.mark = "" }
            state.hovered = nil
            state.pointer = nil
            for index in state.things.indices where restless.contains(state.things[index].n) {
                state.things[index].name = ""
                state.things[index].value = nil
                state.things[index].length = nil
                state.things[index].frame = []
            }
            return state
        }
        return self == other || calm(self) == calm(other)
    }
}

public struct AppName: Codable, Sendable, Equatable {
    public var id: String
    public var name: String
}

public struct OtherWindow: Codable, Sendable, Equatable {
    public var window: Int
    public var title: String
    public var states: [String]
    /// It has to be answered before anything else in this app can go on.
    public var isModal: Bool

    enum CodingKeys: String, CodingKey { case window, title, states, isModal = "is_modal" }
}
