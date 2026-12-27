import Foundation
import Observation

/// Where a document has got to on its way to the Mac, as the helper says it.
struct GivenAnswer: Decodable, Equatable, Sendable {
    let id: String
    let size: Int
    /// So much has arrived.
    let has: Int
    /// It has keys or passwords in it, so the agent gets a copy without them.
    var hidesValues = false

    enum CodingKeys: String, CodingKey { case id, size, has, hidesValues = "hides_values" }
}

extension GivenAnswer {
    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        self.init(id: try values.decode(String.self, forKey: .id), size: try values.decode(Int.self, forKey: .size),
                  has: try values.decode(Int.self, forKey: .has),
                  hidesValues: try values.decodeIfPresent(Bool.self, forKey: .hidesValues) ?? false)
    }
}

/// The four calls of `docs/plan/files-contract.md`.
protocol GivenService: AnyObject, Sendable {
    func givenServer() async -> String
    func beginGiven(name: String, size: Int) async throws -> GivenAnswer
    func given(_ id: String) async throws -> GivenAnswer
    func addGiven(_ id: String, at: Int, _ part: Data) async throws -> GivenAnswer
    func dropGiven(_ id: String) async throws
}

extension APIClient: GivenService {
    private struct NewGiven: Encodable { let name: String, size: Int }
    private struct DroppedGiven: Decodable { let deleted: Bool }

    func givenServer() -> String { currentConfig().serverID ?? "" }

    func beginGiven(name: String, size: Int) async throws -> GivenAnswer {
        try await send(method: "POST", path: "/api/given", body: NewGiven(name: name, size: size), timeout: 20)
    }

    func given(_ id: String) async throws -> GivenAnswer {
        let path = try Self.safePathSegment(id, under: "/api/given")
        return try await send(method: "GET", path: path, timeout: 12)
    }

    func addGiven(_ id: String, at: Int, _ part: Data) async throws -> GivenAnswer {
        let path = try Self.safePathSegment(id, under: "/api/given")
        return try await send(method: "PUT", path: path, queryItems: [URLQueryItem(name: "at", value: "\(at)")], bytes: part, timeout: 60)
    }

    func dropGiven(_ id: String) async throws {
        let path = try Self.safePathSegment(id, under: "/api/given")
        let _: DroppedGiven = try await send(method: "DELETE", path: path, timeout: 12)
    }
}

/// Copies of the documents that go along with messages, and their way to the Mac. It begins as soon as somebody has picked one,
/// so it has often arrived when the message is sent. A lost connection costs nothing that has arrived already.
@MainActor @Observable
final class GivenFiles {
    enum State: Equatable, Sendable {
        case sending(Double), arrived(hidesValues: Bool)
        /// It never gets there, and why. A lost connection is none of these: it goes on with the message.
        case failed(String)
    }

    struct Problem: LocalizedError, Equatable {
        let words: String
        /// Trying again changes nothing: it can't be read, or the Mac doesn't take it.
        var isForGood = true
        var errorDescription: String? { words }
    }

    #if HG_TESTING
    /// A test leaves nothing with the person.
    static let shared = GivenFiles(folder: URL.temporaryDirectory
        .appendingPathComponent("GivenFiles-\(ProcessInfo.processInfo.processIdentifier)"))
    #else
    static let shared = GivenFiles(folder: URL.applicationSupportDirectory
        .appendingPathComponent(Bundle.main.bundleIdentifier ?? "Hypergravity")
        .appendingPathComponent("GivenFiles"))
    #endif

    private(set) var states: [UUID: State] = [:]
    @ObservationIgnored private var ways: [UUID: Way] = [:]
    @ObservationIgnored private var copies: [UUID: Task<Bool, Never>] = [:]
    @ObservationIgnored private weak var last: (any GivenService)?
    private let folder: URL
    /// Longer than a draft lies around somewhere.
    private static let kept: TimeInterval = 60 * 86_400
    /// So long nothing may arrive before it says so.
    @ObservationIgnored var patience: [Duration] = [.seconds(1), .seconds(2), .seconds(4), .seconds(8), .seconds(15), .seconds(15), .seconds(15)]

    /// One upload to one Mac.
    private struct Way {
        let server: String
        let task: Task<GivenAnswer, Error>
    }

    /// Kept beside the copy, so a new start of the app goes on with it.
    private struct Ticket: Codable { let server: String, id: String }

    init(folder: URL) {
        self.folder = folder
        let kept = Self.kept
        Task.detached(priority: .utility) { Self.sweep(folder, olderThan: kept) }
    }

    // MARK: - Copies

    private nonisolated func copy(_ file: GivenFile) -> URL { place(file).appendingPathComponent("file") }
    private nonisolated func place(_ file: GivenFile) -> URL { folder.appendingPathComponent(file.id.uuidString) }

    /// A copy, so that the file can be moved, changed or thrown away while its message waits. It is there to be seen at once,
    /// also when it still has to come from iCloud.
    func keep(_ url: URL) -> GivenFile {
        let isScoped = url.startAccessingSecurityScopedResource()
        let about = try? url.resourceValues(forKeys: [.fileSizeKey, .isDirectoryKey])
        // Some documents are folders, and go as one file.
        let isFolder = about?.isDirectory == true
        let file = GivenFile(name: url.lastPathComponent + (isFolder ? ".zip" : ""), size: about?.fileSize ?? 0)
        let place = place(file), copy = copy(file)
        copies[file.id] = Task.detached(priority: .userInitiated) {
            defer { if isScoped { url.stopAccessingSecurityScopedResource() } }
            var problem: NSError?
            var failure: Error?
            NSFileCoordinator().coordinate(readingItemAt: url, options: isFolder ? .forUploading : [], error: &problem) { found in
                do {
                    try Self.makePrivate(place)
                    try FileManager.default.copyItem(at: found, to: copy)
                } catch { failure = error }
            }
            return problem == nil && failure == nil
        }
        return file
    }

    /// A picture that was chosen among the files, also when it still has to come from iCloud.
    nonisolated static func data(of url: URL) async -> Data? {
        await Task.detached(priority: .userInitiated) {
            let isScoped = url.startAccessingSecurityScopedResource()
            defer { if isScoped { url.stopAccessingSecurityScopedResource() } }
            var data: Data?
            NSFileCoordinator().coordinate(readingItemAt: url, error: nil) { data = try? Data(contentsOf: $0) }
            return data
        }.value
    }

    private nonisolated static func makePrivate(_ place: URL) throws {
        var place = place
        try FileManager.default.createDirectory(at: place, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        var flags = URLResourceValues()
        flags.isExcludedFromBackup = true
        try place.setResourceValues(flags)
    }

    private nonisolated static func sweep(_ folder: URL, olderThan age: TimeInterval) {
        let found = try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: [.contentModificationDateKey])
        for place in found ?? [] {
            let used = try? place.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate
            if let used, Date().timeIntervalSince(used) > age { try? FileManager.default.removeItem(at: place) }
        }
    }

    // MARK: - On their way

    func begin(_ files: [GivenFile], through service: (any GivenService)?) {
        guard let service else { return }
        // One after the other, so that the way to the Mac stays open for the rest.
        Task { for file in files where copies[file.id] != nil { _ = try? await arrival(of: file, through: service) } }
    }

    /// Waits until all of them are on the Mac, and says how the message names them.
    func arrived(_ files: [GivenFile], through service: any GivenService) async throws -> [MessageAttachment] {
        var named: [MessageAttachment] = []
        for file in files {
            let answer = try await arrival(of: file, through: service)
            named.append(MessageAttachment(given: answer.id, name: file.name, size: answer.size))
        }
        return named
    }

    /// Somebody has taken it off the message.
    func remove(_ file: GivenFile) {
        ways.removeValue(forKey: file.id)?.task.cancel()
        (states[file.id], copies[file.id]) = (nil, nil)
        let ticket = ticket(of: file)
        try? FileManager.default.removeItem(at: place(file))
        // Without a connection the Mac clears it away itself after some days.
        guard let last, let ticket else { return }
        Task { if await last.givenServer() == ticket.server { try? await last.dropGiven(ticket.id) } }
    }

    /// The Mac has them, with their message.
    func sent(_ files: [GivenFile]) {
        for file in files {
            (states[file.id], copies[file.id]) = (nil, nil)
            try? FileManager.default.removeItem(at: place(file))
        }
    }

    /// A message with a document was taken back, so it goes into the box again. The Mac still has it.
    func again(_ attachment: MessageAttachment, on server: String) -> GivenFile? {
        guard attachment.knownKind == .file, let id = attachment.id, !id.isEmpty else { return nil }
        let file = GivenFile(name: attachment.title, size: attachment.size ?? 0)
        guard (try? Self.makePrivate(place(file))) != nil, write(Ticket(server: server, id: id), for: file) else { return nil }
        return file
    }

    private func arrival(of file: GivenFile, through service: any GivenService) async throws -> GivenAnswer {
        last = service
        let server = await service.givenServer(), way: Way
        if let going = ways[file.id], going.server == server {
            way = going
        } else {
            ways[file.id]?.task.cancel()
            way = Way(server: server, task: Task { try await send(file, to: server, through: service) })
            ways[file.id] = way
            // One that has arrived already is only looked for.
            if case .arrived = states[file.id] {} else { states[file.id] = .sending(0) }
        }
        do {
            let answer = try await way.task.value
            if ways[file.id]?.task == way.task { (ways[file.id], states[file.id]) = (nil, .arrived(hidesValues: answer.hidesValues)) }
            return answer
        } catch {
            guard !(error is CancellationError) else { throw error }
            let words = Self.words(for: error, file), passes = Self.passes(error)
            // The next try goes on with what has arrived.
            if ways[file.id]?.task == way.task { (ways[file.id], states[file.id]) = (nil, passes ? nil : .failed(words)) }
            throw Problem(words: words, isForGood: !passes)
        }
    }

    /// Why one of them never gets there.
    func problem(of files: [GivenFile]) -> String? {
        files.lazy.compactMap { if case let .failed(words) = self.states[$0.id] { words } else { nil } }.first
    }

    private static func words(for error: Error, _ file: GivenFile) -> String {
        switch error {
        case let problem as Problem: problem.words
        case let APIError.serverError(_, message) where !message.isEmpty: message
        case APIError.networkError, APIError.relay, APIError.untrustedServer, APIError.notConfigured: Copy.Given.notSent(file.name)
        default: error.localizedDescription
        }
    }

    // MARK: - In parts

    private static let smallest = 64 << 10, first = 256 << 10, largest = 4 << 20

    private func send(_ file: GivenFile, to server: String, through service: any GivenService) async throws -> GivenAnswer {
        guard await copies[file.id]?.value != false else { throw Problem(words: Copy.Given.cantRead(file.name)) }
        var answer = try await opened(file, on: server, through: service)
        guard answer.has < answer.size else { return answer }
        guard let handle = try? FileHandle(forReadingFrom: copy(file)) else { throw Problem(words: Copy.Given.cantRead(file.name)) }
        defer { try? handle.close() }
        try? FileManager.default.setAttributes([.modificationDate: Date()], ofItemAtPath: place(file).path)

        var size = Self.first, waits = patience[...]
        while answer.has < answer.size {
            try Task.checkCancellation()
            states[file.id] = .sending(Double(answer.has) / Double(answer.size))
            do {
                try handle.seek(toOffset: UInt64(answer.has))
                let part = try handle.read(upToCount: size) ?? Data()
                guard !part.isEmpty else { throw Problem(words: Copy.Given.cantRead(file.name)) }
                let began = ContinuousClock.now, before = answer.has
                answer = try await service.addGiven(answer.id, at: before, part)
                if answer.has > before { waits = patience[...] }
                // As much as goes through in a second, so the number moves and little is lost with the line.
                if ContinuousClock.now - began < .seconds(1) { size = min(size * 2, Self.largest) }
            } catch {
                guard Self.passes(error), let wait = waits.popFirst() else { throw error }
                size = max(size / 2, Self.smallest)
                try await Task.sleep(for: wait)
                // Perhaps only the answer was lost.
                if let known = try? await service.given(answer.id) { answer = known }
            }
        }
        return answer
    }

    /// Where it was before, or a new beginning.
    private func opened(_ file: GivenFile, on server: String, through service: any GivenService) async throws -> GivenAnswer {
        var waits = patience[...]
        while true {
            do {
                if let ticket = ticket(of: file), ticket.server == server {
                    do { return try await service.given(ticket.id) } catch let error as APIError where error.statusCode == 404 {}
                }
                guard let size = try? FileManager.default.attributesOfItem(atPath: copy(file).path)[.size] as? Int
                else { throw Problem(words: Copy.Given.cantRead(file.name)) }
                let answer = try await service.beginGiven(name: file.name, size: size)
                _ = write(Ticket(server: server, id: answer.id), for: file)
                return answer
            } catch {
                guard Self.passes(error), let wait = waits.popFirst() else { throw error }
                try await Task.sleep(for: wait)
            }
        }
    }

    private func write(_ ticket: Ticket, for file: GivenFile) -> Bool {
        guard let data = try? JSONEncoder().encode(ticket) else { return false }
        return (try? data.write(to: place(file).appendingPathComponent("ticket"), options: .atomic)) != nil
    }

    private func ticket(of file: GivenFile) -> Ticket? {
        (try? Data(contentsOf: place(file).appendingPathComponent("ticket"))).flatMap { try? JSONDecoder().decode(Ticket.self, from: $0) }
    }

    /// What a moment later may be over.
    private static func passes(_ error: Error) -> Bool {
        switch error {
        case APIError.networkError, APIError.relay, APIError.untrustedServer, APIError.notConfigured: true
        case let APIError.serverError(status, _): [408, 429, 502, 503, 504].contains(status)
        default: false
        }
    }
}
