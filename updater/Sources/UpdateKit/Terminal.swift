import Darwin
import Foundation

extension UpdateSession {
    private struct Report: Encodable {
        let running: UpdateVersion
        let ready: UpdateRelease?
    }

    private struct Review: Decodable {
        let pid: pid_t
        let build: String
    }

    /// A terminal can bring a verified offer to the screen. It cannot accept it.
    public func report(_ ready: UpdateRelease?) throws {
        try storage.folder.store(Report(running: source.running, ready: ready), "terminal")
    }

    public func terminalRequest() throws -> String? {
        let folder = storage.folder
        guard try folder.identity("review") != nil else { return nil }
        defer { try? folder.discard("review") }
        guard let review = try folder.read(Review.self, "review"),
              review.build == "check" || review.build == (try? storage.offered(source))?.build,
              ProcessStamp.path(review.pid) == source.location.appending(path: "Contents/Resources/helper/bin/hypergravity-helper").path
        else { return nil }
        var info = proc_bsdinfo()
        let count = Int32(MemoryLayout.size(ofValue: info))
        return proc_pidinfo(review.pid, PROC_PIDTBSDINFO, 0, &info, count) == count
            && info.pbi_uid == getuid() && info.e_tpgid == info.pbi_pgid && info.pbi_pgid > 1 ? review.build : nil
    }
}

/// A rename into the private directory wakes the app even when automatic checks are off.
public final class UpdateRequests {
    private let source: any DispatchSourceFileSystemObject

    public init(_ storage: UpdateStorage, changed: @escaping @Sendable () -> Void) throws {
        let fd = openat(storage.folder.fd, ".", O_EVTONLY | O_DIRECTORY | O_CLOEXEC)
        try checkUpdate(fd >= 0)
        source = DispatchSource.makeFileSystemObjectSource(fileDescriptor: fd, eventMask: .write)
        source.setEventHandler(handler: changed)
        source.setCancelHandler { close(fd) }
        source.resume()
    }

    deinit { source.cancel() }
}
