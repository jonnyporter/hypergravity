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
        let sandbox = find("sandbox_check", Confined.self)?(getpid(), nil, 0)
        guard sandbox == 0 else { return false }
        let helper = getppid(), starter = parent(of: helper)
        do {
            return try allows(path(of: getpid()), sandbox: sandbox, team: team(),
                              helper: Caller(pid: helper, path: path(of: helper)),
                              starter: Caller(pid: starter, path: path(of: starter)), signed: isSigned)
        } catch {
            return false
        }
    }

    public static var mayShareScreen: Bool {
        mayWork && isResponsible && (try? team()) != nil
    }

    struct Caller {
        let pid: pid_t
        let path: String
    }

    /// Use the executable path. Looking up a bundle can register a folder with macOS.
    static func allows(
        _ executable: String, sandbox: Int32?, team: String?, helper: Caller, starter: Caller,
        signed: (pid_t, String) -> Bool
    ) -> Bool {
        guard sandbox == 0, executable.hasPrefix("/") else { return false }
        let bin = URL(filePath: executable).deletingLastPathComponent()
        guard bin.lastPathComponent == "MacOS" else { return team == nil }
        let inside = bin.deletingLastPathComponent()
        let helpers = inside.deletingLastPathComponent().deletingLastPathComponent()
        let contents = helpers.deletingLastPathComponent()
        guard inside.lastPathComponent == "Contents", helpers.lastPathComponent == "Helpers",
              contents.lastPathComponent == "Contents",
              helper.pid > 1, starter.pid > 1, starter.pid != helper.pid,
              helper.path == contents.appending(path: "Resources/helper/bin/hypergravity-helper").path,
              starter.path == contents.appending(path: "MacOS/Hypergravity").path else { return false }
        guard let team else { return true }
        return !team.isEmpty && signed(helper.pid, team) && signed(starter.pid, team)
    }

    /// No team on a local build. Failure to read a signature is a refusal.
    static func team() throws -> String? {
        var code: SecCode?, fixed: SecStaticCode?, facts: CFDictionary?
        guard SecCodeCopySelf([], &code) == errSecSuccess, let code else { throw CocoaError(.fileReadUnknown) }
        let status = SecCodeCheckValidity(code, [], nil)
        if status == errSecCSUnsigned { return nil }
        guard status == errSecSuccess, SecCodeCopyStaticCode(code, [], &fixed) == errSecSuccess, let fixed,
              SecCodeCopySigningInformation(fixed, SecCSFlags(rawValue: kSecCSSigningInformation), &facts) == errSecSuccess,
              let info = facts as? [String: Any], info[kSecCodeInfoIdentifier as String] != nil
        else { throw CocoaError(.fileReadCorruptFile) }
        if let flags = info[kSecCodeInfoFlags as String] as? NSNumber,
           SecCodeSignatureFlags(rawValue: flags.uint32Value).contains(.adhoc) { return nil }
        guard let team = info[kSecCodeInfoTeamIdentifier as String] as? String, !team.isEmpty
        else { throw CocoaError(.fileReadCorruptFile) }
        return team
    }

    static func isSigned(_ pid: pid_t, by team: String) -> Bool {
        var code: SecCode?, wanted: SecRequirement?
        guard !team.isEmpty, team.allSatisfy({ $0.isLetter || $0.isNumber }),
              SecCodeCopyGuestWithAttributes(nil, [kSecGuestAttributePid: pid] as CFDictionary, [], &code) == errSecSuccess, let code,
              SecRequirementCreateWithString("anchor apple generic and certificate leaf[subject.OU] = \"\(team)\"" as CFString, [], &wanted) == errSecSuccess, let wanted
        else { return false }
        return SecCodeCheckValidity(code, [], wanted) == errSecSuccess
    }

    private static func parent(of pid: pid_t) -> pid_t {
        var facts = proc_bsdinfo()
        let bytes = Int32(MemoryLayout<proc_bsdinfo>.size)
        guard pid > 1, proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &facts, bytes) == bytes else { return 0 }
        return pid_t(facts.pbi_ppid)
    }

    private static func path(of pid: pid_t) -> String {
        guard pid > 1 else { return "" }
        var buffer = [CChar](repeating: 0, count: 4 * Int(MAXPATHLEN))
        guard proc_pidpath(pid, &buffer, UInt32(buffer.count)) > 0 else { return "" }
        guard let path = String(bytes: buffer.prefix { $0 != 0 }.map(UInt8.init(bitPattern:)), encoding: .utf8),
              path.hasPrefix("/") else { return "" }
        return URL(fileURLWithPath: path).resolvingSymlinksInPath().path
    }

    private static func find<Call>(_ name: String, _ type: Call.Type) -> Call? {
        dlsym(UnsafeMutableRawPointer(bitPattern: -2), name).map { unsafeBitCast($0, to: type) }
    }

    /// Only the isolated test program may share permissions with the parent.
    public enum Start { case work, restart, refuse }

    public static func start(only: String?, withParent: Bool, again: Bool, responsible: Bool) -> Start {
        if withParent { return only == Rules.testApp ? .work : .refuse }
        if responsible { return .work }
        return again ? .refuse : .restart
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
        guard posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETEXEC)) == 0 else { return }
        guard disclaim(&attributes, 1) == 0 else { return }

        var size = UInt32(PATH_MAX), path = [CChar](repeating: 0, count: Int(PATH_MAX))
        guard _NSGetExecutablePath(&path, &size) == 0 else { return }
        var words = arguments.map { strdup($0) } + [nil]
        defer { words.forEach { free($0) } }
        var pid: pid_t = 0
        posix_spawn(&pid, path, nil, &attributes, &words, environ)
    }
}
