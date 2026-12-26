import Foundation

/// Which site a web address belongs to.
public enum Site {
    static let maxAddress = Reader.maxText

    /// The site of an address, or `around` when the address has none of its own (`about:` and `data:`).
    public static func of(_ address: String?, around: String? = nil) -> String? {
        guard var raw = address?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { return nil }
        var inherited = around
        while raw.count >= 5, raw.prefix(5).lowercased() == "blob:" {
            // A blob belongs only to the address inside it, never to the page around it.
            inherited = nil
            raw = String(raw.dropFirst(5)).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        guard !raw.isEmpty else { return nil }
        let lower = raw.lowercased()
        if lower.hasPrefix("about:") || lower.hasPrefix("data:") {
            return inherited.flatMap { $0.isEmpty ? nil : $0 }
        }
        if lower.hasPrefix("file:") { return "file:" }
        guard let parts = parse(raw), let scheme = parts.scheme?.lowercased(), !scheme.isEmpty else { return nil }
        var host = (parts.host ?? "").lowercased()
        if host.hasSuffix(".") { host.removeLast() }
        if scheme == "http" || scheme == "https" {
            guard !host.isEmpty else { return nil }
            if host.hasPrefix("www.") {
                let rest = host.dropFirst(4)
                if rest.contains("."), !rest.hasPrefix(".") { host = String(rest) }
            }
            if host.contains(":"), !host.hasPrefix("[") { host = "[\(host)]" }
            let usual = scheme == "https" ? 443 : 80
            return parts.port.map { $0 == usual ? host : "\(host):\($0)" } ?? host
        }
        if host.isEmpty { return "\(scheme):" }
        if host.contains(":"), !host.hasPrefix("[") { host = "[\(host)]" }
        return "\(scheme)://\(host)"
    }

    /// Resolves nested frames from outermost to innermost.
    static func nested(_ addresses: [String?]) -> String? {
        var site: String?
        for address in addresses { site = of(address, around: site) }
        return site
    }

    /// An address as macOS gives it for `AXURL`: either a `URL` or a string, without credentials or `data:` bodies.
    static func address(of value: AnyObject?) -> String? {
        guard let value else { return nil }
        let text: String
        if let url = value as? URL {
            text = url.absoluteString
        } else if let string = value as? String {
            text = string
        } else {
            return nil
        }
        return clean(text)
    }

    /// Removes credentials and `data:` bodies so passwords and huge payloads never leave the hands.
    static func clean(_ raw: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let cleaned = strip(trimmed)
        guard !cleaned.isEmpty else { return nil }
        return cleaned.count > maxAddress ? String(cleaned.prefix(maxAddress)) : cleaned
    }

    private static func strip(_ text: String) -> String {
        var prefix = ""
        var current = text
        while current.count >= 5, current.prefix(5).lowercased() == "blob:" {
            prefix += "blob:"
            current = String(current.dropFirst(5)).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        guard !current.isEmpty else { return prefix }
        if current.lowercased().hasPrefix("data:") {
            return prefix + (current.firstIndex(of: ",").map { String(current[..<$0]) } ?? current)
        }
        if var parts = parse(current), parts.user != nil || parts.password != nil {
            parts.user = nil
            parts.password = nil
            return prefix + (parts.string ?? current)
        }
        return prefix + current
    }

    private static func parse(_ text: String) -> URLComponents? {
        URLComponents(string: text) ?? URL(string: text).flatMap { URLComponents(url: $0, resolvingAgainstBaseURL: false) }
    }
}
