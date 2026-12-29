import Foundation

/// App version and build number from the bundle's Info.plist (`Version.xcconfig`).
public enum AppVersion {
    public static var short: String {
        value(for: "CFBundleShortVersionString", in: .main)
    }

    public static var build: String {
        value(for: "CFBundleVersion", in: .main)
    }

    public static var display: String {
        format(short: short, build: build)
    }

    public static func format(short: String?, build: String?) -> String {
        let short = short?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let build = build?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !short.isEmpty else { return build }
        guard !build.isEmpty else { return short }
        return "\(short) (\(build))"
    }

    private static func value(for key: String, in bundle: Bundle) -> String {
        (bundle.object(forInfoDictionaryKey: key) as? String)?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    }
}
