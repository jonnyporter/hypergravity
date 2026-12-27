import Foundation
import Security

/// A first install must be a copy of the running code, even if another release is signed by the same team.
public struct InstallIdentity: Sendable {
    private let hash: Data
    private let requirement: String

    public static func running() throws -> Self {
        var current: SecCode?
        var fixed: SecStaticCode?
        guard SecCodeCopySelf([], &current) == errSecSuccess, let current,
              SecCodeCheckValidity(current, .noNetworkAccess, nil) == errSecSuccess,
              SecCodeCopyStaticCode(current, [], &fixed) == errSecSuccess, let fixed,
              let team = try info(fixed)[kSecCodeInfoTeamIdentifier as String] as? String else {
            throw Applications.Problem.changed
        }
        return try Self(code: fixed, requirement: UpdateRequirement.text(team: team, bundleID: "net.oovra.hypergravity.mac"))
    }

    init(code: SecStaticCode, requirement: String) throws {
        self.requirement = requirement
        hash = try Self.digest(code)
    }

    private static func info(_ code: SecStaticCode) throws -> [String: Any] {
        var value: CFDictionary?
        guard SecCodeCopySigningInformation(code, SecCSFlags(rawValue: kSecCSSigningInformation), &value) == errSecSuccess,
              let dictionary = value as? [String: Any] else { throw Applications.Problem.changed }
        return dictionary
    }

    private static func digest(_ code: SecStaticCode) throws -> Data {
        guard let hash = try info(code)[kSecCodeInfoUnique as String] as? Data, !hash.isEmpty else {
            throw Applications.Problem.changed
        }
        return hash
    }

    public func verify(_ app: URL) throws {
        guard try Self.digest(checked(app)) == hash else { throw Applications.Problem.changed }
    }

    public func verifiedBuild(_ app: URL) throws -> String {
        let code = try checked(app)
        guard let plist = try Self.info(code)[kSecCodeInfoPList as String] as? [String: Any],
              let build = plist["CFBundleVersion"] as? String else { throw Applications.Problem.changed }
        return build
    }

    private func checked(_ app: URL) throws -> SecStaticCode {
        let flags = SecCSFlags(rawValue: kSecCSCheckNestedCode | kSecCSCheckAllArchitectures | kSecCSStrictValidate).union(.noNetworkAccess)
        var code: SecStaticCode?
        var expected: SecRequirement?
        guard SecRequirementCreateWithString(requirement as CFString, [], &expected) == errSecSuccess, let expected,
              SecStaticCodeCreateWithPath(app as CFURL, [], &code) == errSecSuccess, let code,
              SecStaticCodeCheckValidity(code, flags, expected) == errSecSuccess else { throw Applications.Problem.changed }
        let root = app.resolvingSymlinksInPath().path + "/"
        let files = FileManager.default
        var failed = false
        guard let entries = files.enumerator(at: app, includingPropertiesForKeys: [.isSymbolicLinkKey],
                                             errorHandler: { _, _ in failed = true; return false }) else {
            throw Applications.Problem.changed
        }
        for case let url as URL in entries where try url.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink == true {
            let target = try files.destinationOfSymbolicLink(atPath: url.path)
            guard !target.hasPrefix("/"), files.fileExists(atPath: url.path),
                  url.resolvingSymlinksInPath().path.hasPrefix(root) else { throw Applications.Problem.changed }
        }
        if failed { throw Applications.Problem.changed }
        return code
    }
}
