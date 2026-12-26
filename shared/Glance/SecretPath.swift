import Foundation

/// Matches secret file paths using the same rules as `server/hypergravity_server/files/hiding.py`.
enum SecretPath {
    static let exampleWords = ["example", "sample", "template", "dist", "defaults", "schema"]

    private static let examplePattern = "(?!([^/]*\\.)?(\(exampleWords.joined(separator: "|")))(\\.|$))"
    private static let envRegex = try! NSRegularExpression(
        pattern: "(^|/)(\\.envrc|\\.env(\\.\(examplePattern)[^/]*)?|\(examplePattern)[^/]+\\.env)$",
        options: [.caseInsensitive]
    )
    private static let secretRegex = try! NSRegularExpression(
        pattern: "(^|/)(id_(rsa|dsa|ecdsa|ed25519)|[^/]*\\.(pem|p12|pfx|key|keystore|jks|kdbx)|\\.netrc|\\.npmrc|\\.pypirc|\\.git-credentials|credentials(\\.json)?|secrets?\\.(json|ya?ml|toml))$",
        options: [.caseInsensitive]
    )

    static func looksLikeEnv(_ path: String) -> Bool {
        matches(envRegex, path)
    }

    static func isSecret(_ path: String) -> Bool {
        looksLikeEnv(path) || matches(secretRegex, path)
    }

    private static func matches(_ regex: NSRegularExpression, _ path: String) -> Bool {
        let range = NSRange(path.startIndex..<path.endIndex, in: path)
        return regex.firstMatch(in: path, range: range) != nil
    }
}
