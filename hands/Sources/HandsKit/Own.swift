import Foundation
import Security

/// macOS gives a program that another one started the permissions of that other one. Then a yes for the hands would be a
/// yes for Hypergravity and for every command an agent runs in it. So the hands start themselves once more, as a program
/// that answers for itself, with a line of its own in the settings.
public enum Own {
    /// Private, but used by many apps since macOS 10.14.
    private typealias Disclaim = @convention(c) (UnsafeMutablePointer<posix_spawnattr_t?>, Int32) -> Int32
    private typealias Responsible = @convention(c) (pid_t) -> pid_t

    private typealias Confined = @convention(c) (pid_t, UnsafePointer<CChar>?, Int32) -> Int32

    /// Whether this program may work for the one that started it. What macOS allows the hands belongs to them, so whoever
    /// can start them has it too. Commands of an agent run in a sandbox, and what they start is in it as well. Packed in
    /// an app they work only for the helper beside them. The helper is a Python that does whatever somebody gives it, so it
    /// counts only when the app itself started it. A copy of the signed hands somewhere else would have the same
    /// permissions, so with a signature they work nowhere else, and only when the same people signed both of these.
    public static var mayWork: Bool {
        if let ask = find("sandbox_check", Confined.self), ask(getpid(), nil, 0) != 0 { return false }
        let team = team()
        guard let app = app(of: Bundle.main.bundleURL) else { return team == nil }
        let helper = getppid(), starter = parent(of: helper)
        return path(of: helper) == app.appending(path: "Contents/Resources/helper/bin/hypergravity-helper").path
            && path(of: starter).hasPrefix(app.path + "/Contents/MacOS/")
            && team.map { isSigned(helper, by: $0) && isSigned(starter, by: $0) } ?? true
    }

    /// Who signed this program. Nobody, while it is built on this Mac for tests.
    static func team() -> String? {
        var code: SecCode?, fixed: SecStaticCode?, facts: CFDictionary?
        guard SecCodeCopySelf([], &code) == errSecSuccess, let code, SecCodeCopyStaticCode(code, [], &fixed) == errSecSuccess, let fixed,
              SecCodeCopySigningInformation(fixed, SecCSFlags(rawValue: kSecCSSigningInformation), &facts) == errSecSuccess else { return nil }
        return (facts as? [String: Any])?[kSecCodeInfoTeamIdentifier as String] as? String
    }

    static func isSigned(_ pid: pid_t, by team: String) -> Bool {
        var code: SecCode?, wanted: SecRequirement?
        guard team.allSatisfy({ $0.isLetter || $0.isNumber }),
              SecCodeCopyGuestWithAttributes(nil, [kSecGuestAttributePid: pid] as CFDictionary, [], &code) == errSecSuccess, let code,
              SecRequirementCreateWithString("anchor apple generic and certificate leaf[subject.OU] = \"\(team)\"" as CFString, [], &wanted) == errSecSuccess
        else { return false }
        return SecCodeCheckValidity(code, [], wanted) == errSecSuccess
    }

    /// The app that holds the hands, or nothing outside of one.
    static func app(of hands: URL) -> URL? {
        let folder = hands.resolvingSymlinksInPath().deletingLastPathComponent(), contents = folder.deletingLastPathComponent()
        return folder.lastPathComponent == "Helpers" && contents.lastPathComponent == "Contents" ? contents.deletingLastPathComponent() : nil
    }

    private static func parent(of pid: pid_t) -> pid_t {
        var facts = proc_bsdinfo()
        return proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &facts, Int32(MemoryLayout<proc_bsdinfo>.size)) > 0 ? pid_t(facts.pbi_ppid) : 0
    }

    private static func path(of pid: pid_t) -> String {
        var buffer = [CChar](repeating: 0, count: 4 * Int(MAXPATHLEN))
        guard proc_pidpath(pid, &buffer, UInt32(buffer.count)) > 0 else { return "" }
        let path = String(decoding: buffer.prefix { $0 != 0 }.map(UInt8.init(bitPattern:)), as: UTF8.self)
        return URL(fileURLWithPath: path).resolvingSymlinksInPath().path
    }

    private static func find<Call>(_ name: String, _ type: Call.Type) -> Call? {
        dlsym(UnsafeMutableRawPointer(bitPattern: -2), name).map { unsafeBitCast($0, to: type) }
    }

    /// Whether the permissions of this process are its own.
    public static var isResponsible: Bool {
        guard let ask = find("responsibility_get_pid_responsible_for_pid", Responsible.self) else { return false }
        return ask(getpid()) == getpid()
    }

    /// Starts this program again in the same process, with the same input and output. It comes back only if that failed.
    public static func startAgain(_ arguments: [String]) {
        guard let disclaim = find("responsibility_spawnattrs_setdisclaim", Disclaim.self) else { return }
        var attributes: posix_spawnattr_t?
        guard posix_spawnattr_init(&attributes) == 0 else { return }
        defer { posix_spawnattr_destroy(&attributes) }
        posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETEXEC))
        guard disclaim(&attributes, 1) == 0 else { return }

        var size = UInt32(PATH_MAX), path = [CChar](repeating: 0, count: Int(PATH_MAX))
        guard _NSGetExecutablePath(&path, &size) == 0 else { return }
        var words = arguments.map { strdup($0) } + [nil]
        defer { words.forEach { free($0) } }
        var pid: pid_t = 0
        posix_spawn(&pid, path, nil, &attributes, &words, environ)
    }
}
