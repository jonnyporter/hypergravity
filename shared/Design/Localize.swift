import Foundation
import Observation

/// An extension process may outlive a change in the app. Read the preference per render.
@Observable final class AppLanguage: Sendable {
    static let tags = ["en", "de", "es", "fr", "ja", "ko", "pl", "pt-BR", "ru", "sv", "zh"]
    static let changed = Notification.Name("AppLanguageChanged")
    static let shared = AppLanguage(defaults: storage, available: Bundle.main.localizations)
    private static let key = "AppLanguage"
    private static var storage: UserDefaults {
        #if os(macOS)
        let group = "group.net.oovra.hypergravity.mac"
        guard FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group) != nil else {
            return .standard
        }
        #else
        let group = "group.net.oovra.hypergravity"
        #endif
        return UserDefaults(suiteName: group) ?? .standard
    }

    // UserDefaults supports concurrent reads. Only the main actor changes the choice.
    nonisolated(unsafe) private let defaults: UserDefaults
    let available: [String]
    let system: String

    init(defaults: UserDefaults, available: [String], preferred: [String] = Locale.preferredLanguages) {
        self.defaults = defaults
        let supported = Self.tags.filter { $0 == "en" || available.contains($0) }
        self.available = supported
        system = preferred.lazy.compactMap { name -> String? in
            let base = name.split(whereSeparator: { $0 == "-" || $0 == "_" }).first.map(String.init)
            return supported.first { $0 == base || ($0 == "pt-BR" && base == "pt") }
        }.first ?? "en"
    }

    var choice: String? {
        access(keyPath: \.choice)
        guard let tag = defaults.string(forKey: Self.key), available.contains(tag) else { return nil }
        return tag
    }

    @MainActor func select(_ tag: String?) {
        guard tag != choice, tag.map(available.contains) ?? true else { return }
        withMutation(keyPath: \.choice) { defaults.set(tag, forKey: Self.key) }
        NotificationCenter.default.post(name: Self.changed, object: self)
    }

    var tag: String { choice ?? system }
    static var current: String { override?.tag ?? shared.tag }
    static var locale: Locale { Locale(identifier: current == "en" ? "en_US" : current) }

    /// SwiftPM has no compiled catalogues. Scope test translations to the calling task.
    @TaskLocal static var override: (tag: String, strings: [String: String])?

    private static let bundles = Dictionary(uniqueKeysWithValues: tags.compactMap { tag -> (String, Bundle)? in
        guard let url = Bundle.main.url(forResource: tag, withExtension: "lproj"),
              let bundle = Bundle(url: url) else { return nil }
        return (tag, bundle)
    })

    static func lookup(_ key: String, in tag: String) -> String? {
        if let override { return override.strings[key] }
        guard tag != "en", let bundle = bundles[tag] else { return nil }
        let table = key.hasPrefix("NotificationCopy.") || key.hasPrefix("GlanceCopy.")
            ? "NotificationStrings" : "Localizable"
        return bundle.localizedString(forKey: key, value: nil, table: table)
    }

    static func form(_ count: Int, in tag: String) -> String {
        let n = count.magnitude
        switch tag {
        case "ja", "ko", "zh": return "other"
        case "pl", "ru":
            if n == 1 || (tag == "ru" && n % 10 == 1 && n % 100 != 11) { return "one" }
            return (2...4).contains(n % 10) && !(12...14).contains(n % 100) ? "few" : "many"
        case "fr", "pt-BR": return n <= 1 ? "one" : "other"
        default: return n == 1 ? "one" : "other"
        }
    }
}

/// Insert once so paths containing "{2}" stay exactly as typed.
private func render(_ template: String, _ values: [String]) -> String? {
    guard template.contains("{") || template.contains("}") || !values.isEmpty else { return template }
    var remaining = Set(values.indices)
    var output = ""
    var tail = template[...]
    while let open = tail.firstIndex(of: "{") {
        guard !tail[..<open].contains("}"), let close = tail[open...].firstIndex(of: "}"),
              let slot = Int(tail[tail.index(after: open)..<close]), slot > 0,
              remaining.remove(slot - 1) != nil else { return nil }
        output += tail[..<open] + values[slot - 1]
        tail = tail[tail.index(after: close)...]
    }
    guard remaining.isEmpty, !tail.contains("}") else { return nil }
    return output + tail
}

private func translated(_ key: String, _ english: String, _ values: [String], in tag: String) -> String {
    if let text = AppLanguage.lookup(key, in: tag), text != key,
       !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
       let result = render(text, values) { return result }
    return render(english, values) ?? english
}

func tr(_ key: String, _ english: String, _ values: String...) -> String {
    translated(key, english, values, in: AppLanguage.current)
}

func trPlural(_ key: String, _ count: Int, _ one: String, _ other: String, _ values: String...) -> String {
    let tag = AppLanguage.current
    return translated(key + "." + AppLanguage.form(count, in: tag), count == 1 ? one : other, values, in: tag)
}

extension AppLanguage {
    static func format(_ formatter: DateFormatter, english: String, template: String) {
        if current == "en" {
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.dateFormat = english
        } else {
            formatter.locale = locale
            formatter.setLocalizedDateFormatFromTemplate(template)
        }
    }

    static func bytes(_ count: Int64, style: ByteCountFormatter.CountStyle) -> String {
        if current == "en" { return ByteCountFormatter.string(fromByteCount: count, countStyle: style) }
        return count.formatted(.byteCount(style: style == .memory ? .memory : .file).locale(locale))
    }
}
