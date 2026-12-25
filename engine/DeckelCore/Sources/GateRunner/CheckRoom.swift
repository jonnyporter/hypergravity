import Darwin
import Foundation

/// Lets two checks run at a time on the whole Mac, and one when it is busy. The others wait in the order they came.
/// A place is a lock on a file, so it also counts for other programs, and nobody keeps it after a crash.
actor CheckRoom {
    /// One check that may run. The place is free again when nobody holds this any more.
    final class Place: Sendable {
        private let file: Int32
        fileprivate init(file: Int32) { self.file = file }
        deinit { Darwin.close(file) }
    }

    private let folder: URL
    private let isBusy: @Sendable () -> Bool
    private var line: [UUID] = []

    init(folder: URL, isBusy: @escaping @Sendable () -> Bool) {
        (self.folder, self.isBusy) = (folder, isBusy)
    }

    func enter(isOver: @Sendable () -> Bool = { false }, onWait: @Sendable () -> Void) async throws -> Place {
        let number = UUID()
        line.append(number)
        defer { line.removeAll { $0 == number } }
        var hasSaidIt = false
        while true {
            try Task.checkCancellation()
            guard !isOver() else { throw CancellationError() }
            if line.first == number, let place = try freePlace() { return place }
            if !hasSaidIt { onWait() }
            hasSaidIt = true
            try await Task.sleep(for: .milliseconds(250))
        }
    }

    private func freePlace() throws -> Place? {
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let free = try ["first", "second"].compactMap { name -> Place? in
            let path = folder.appendingPathComponent(name).path
            let file = open(path, O_CREAT | O_RDWR | O_CLOEXEC, 0o600)
            guard file >= 0 else { throw CocoaError(.fileWriteUnknown, userInfo: [NSFilePathErrorKey: path]) }
            let place = Place(file: file)
            return flock(file, LOCK_EX | LOCK_NB) == 0 ? place : nil
        }
        return free.count == 2 || !isBusy() ? free.first : nil
    }
}
