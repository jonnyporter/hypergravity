import Darwin
import Foundation

struct ProcessStamp: Codable, Equatable, Sendable {
    let pid: pid_t
    let seconds: UInt64
    let micros: UInt64

    static func read(_ pid: pid_t) -> Self? {
        var facts = proc_bsdinfo()
        let count = Int32(MemoryLayout.size(ofValue: facts))
        guard pid > 1, proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &facts, count) == count else { return nil }
        return Self(pid: pid, seconds: facts.pbi_start_tvsec, micros: facts.pbi_start_tvusec)
    }

    static func path(_ pid: pid_t) -> String? {
        var buffer = [CChar](repeating: 0, count: 4 * Int(MAXPATHLEN))
        guard pid > 1, proc_pidpath(pid, &buffer, UInt32(buffer.count)) > 0 else { return nil }
        return String(bytes: buffer.prefix { $0 != 0 }.map(UInt8.init(bitPattern:)), encoding: .utf8)
    }

    func family() throws -> [ProcessStamp] {
        var seen = [self]
        var i = 0
        while i < seen.count {
            let parent = seen[i]
            i += 1
            guard Self.read(parent.pid) == parent else { continue }
            var children = [pid_t](repeating: 0, count: 4096)
            let n = proc_listchildpids(parent.pid, &children, Int32(children.count * MemoryLayout<pid_t>.size))
            try checkUpdate(n >= 0 && n < children.count && seen.count < 8192, .busy)
            for pid in children.prefix(Int(n)) where pid > 1 {
                if let child = Self.read(pid), !seen.contains(child) { seen.append(child) }
            }
        }
        return seen
    }

    static func processes() throws -> [pid_t] {
        let n = proc_listallpids(nil, 0)
        try checkUpdate(n > 0, .busy)
        var ids = [pid_t](repeating: 0, count: Int(n) + 2048)
        let count = proc_listallpids(&ids, Int32(ids.count * MemoryLayout<pid_t>.size))
        try checkUpdate(count > 0 && count < ids.count, .busy)
        return Array(ids.prefix(Int(count)))
    }

    static func ensureFree(_ app: URL, except: Set<pid_t>, list: () throws -> [pid_t] = Self.processes,
                           path: (pid_t) -> String? = Self.path) throws {
        let root = app.path + "/"
        for pid in try list() where !except.contains(pid) {
            if let name = path(pid), name.hasPrefix(root) { throw UpdateFault.bundleBusy }
        }
    }

    static func wait(_ group: [Self], seconds: Int = 60,
                     now: () -> SuspendingClock.Instant = { .now },
                     read: (pid_t) -> Self? = Self.read) throws {
        let deadline = now().advanced(by: .seconds(seconds))
        while group.contains(where: { read($0.pid) == $0 }) {
            try checkUpdate(now() < deadline, .busy)
            Thread.sleep(forTimeInterval: 0.1)
        }
    }
}
