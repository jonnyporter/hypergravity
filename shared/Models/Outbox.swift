import Foundation
import Observation

struct DeliveryAddress: Codable, Equatable, Sendable {
    let serverID: String
    let stamp: String

    enum CodingKeys: String, CodingKey {
        case serverID = "server_id", stamp
    }
}

struct WaitingMessage: Codable, Equatable, Identifiable, Sendable {
    enum State: String, Codable, Sendable {
        case waiting, checking, old, changed, gone, blocked
    }

    let id: String
    let sessionID: String
    let title: String
    var address: DeliveryAddress
    var lastID: String?
    var afterID: String?
    var writtenAt: Date
    var text: String
    var images: [String]?
    var worker: TurnWorker?
    var state = State.waiting

    func needsConfirmation(at now: Date) -> Bool { now.timeIntervalSince(writtenAt) > 3600 }

    var automatic: Bool { state == .waiting || state == .checking }

    struct WorkerMessage: Encodable, Sendable {
        let worker: TurnWorker
        let content: String
        let images: [String]
    }

    struct PictureMessage: Encodable, Sendable {
        let caption: String
        let images: [String]
    }

    /// Its documents have arrived before it. An older helper sees no content here and sends nothing without them.
    struct FileMessage: Encodable, Sendable {
        struct Named: Encodable, Sendable { let id: String, title: String }

        let content: String
        let images: [String]
        let worker: TurnWorker?
        let files: [Named]
    }

    struct Request: Encodable, Sendable {
        let id: String
        let serverID: String
        let stamp: String
        let lastID: String?
        let afterID: String?
        let writtenAt: Double
        let content: String?
        var pictureMessage: PictureMessage?
        var workerMessage: WorkerMessage?
        var fileMessage: FileMessage?

        enum CodingKeys: String, CodingKey {
            case id, stamp, content
            case fileMessage = "file_message"
            case workerMessage = "worker_message"
            case pictureMessage = "picture_message"
            case serverID = "server_id", lastID = "last_id", afterID = "after_id", writtenAt = "written_at"
        }
    }

    struct Reply: Decodable, Sendable {
        enum State: String, Decodable, Sendable {
            case ready, busy, sent, old, changed, gone, blocked, wrong
        }
        let state: State
        var blocked: String?
    }

    func request(checkOnly: Bool, files: [MessageAttachment] = []) -> Request {
        // Older helpers see a probe, so they cannot deliver a caption without its pictures.
        let said = PastedDraft(text).said
        let named = files.compactMap { file in file.id.map { FileMessage.Named(id: $0, title: file.title) } }
        let withFiles = checkOnly || named.isEmpty ? nil
            : FileMessage(content: said, images: images ?? [], worker: worker, files: named)
        let directed = checkOnly || withFiles != nil ? nil
            : worker.map { WorkerMessage(worker: $0, content: said, images: images ?? []) }
        let picture = checkOnly || directed != nil || withFiles != nil ? nil : images.map { PictureMessage(caption: said, images: $0) }
        return Request(id: id, serverID: address.serverID, stamp: address.stamp, lastID: lastID,
                       afterID: afterID, writtenAt: writtenAt.timeIntervalSince1970,
                       content: checkOnly || directed != nil || picture != nil || withFiles != nil ? nil : said,
                       pictureMessage: picture, workerMessage: directed, fileMessage: withFiles)
    }
}

@MainActor @Observable
final class Outbox {
    static let shared = Outbox(folder: URL.applicationSupportDirectory
        .appendingPathComponent(Bundle.main.bundleIdentifier ?? "Hypergravity")
        .appendingPathComponent("WaitingMessages"))

    private let folder: URL
    private(set) var messages: [WaitingMessage] = []
    private(set) var saveFailed = false
    private var unreadable = false
    private var running: Set<String> = []
    private(set) var editing: Set<String> = []

    init(folder: URL) {
        self.folder = folder
        load()
    }

    private func load() {
        let file = folder.appendingPathComponent("outbox")
        do {
            messages = try JSONDecoder().decode([WaitingMessage].self, from: Data(contentsOf: file))
        } catch CocoaError.fileReadNoSuchFile {
            messages = []
        } catch {
            // Never replace a queue that could not be read, including while the phone is locked.
            unreadable = true
            saveFailed = true
            return
        }
        unreadable = false
        saveFailed = false
    }

    func waiting(on serverID: String?, in sessionID: String? = nil) -> [WaitingMessage] {
        messages.filter { $0.address.serverID == serverID && (sessionID == nil || $0.sessionID == sessionID) }
    }

    private func accepts(_ text: String, _ images: [String]) -> Bool {
        guard text.unicodeScalars.count <= 1_000_000, images.count <= ImageEncodingHelper.mostPictures,
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !images.isEmpty,
              KeyFinder.keys(in: text).isEmpty else { return false }
        let event = ClientEvent.sendMessage(content: text, images: images, attachments: [], pins: [], audio: nil)
        return (try? SessionSocket.encodeValidatedEvent(event)) != nil
    }

    /// The draft can be cleared only once its replacement is on disk.
    func enqueue(_ text: String, images: [String] = [], in sessionID: String, title: String, address: DeliveryAddress,
                 lastID: String?, worker: TurnWorker? = nil, now: Date = Date()) -> Bool {
        if unreadable { load() }
        guard !address.serverID.isEmpty, accepts(text, images) else { return false }
        let previous = waiting(on: address.serverID, in: sessionID).last
        let row = WaitingMessage(id: UUID().uuidString, sessionID: sessionID, title: title, address: address,
                                 lastID: lastID, afterID: previous?.id, writtenAt: now, text: text,
                                 images: images.isEmpty ? nil : images, worker: worker)
        return save(messages + [row])
    }

    func edit(_ row: WaitingMessage, text: String) -> Bool {
        guard row.state != .checking, accepts(text, row.images ?? []) else { return false }
        var new = row
        new.text = text
        return replace(row, with: new)
    }

    func pause(_ row: WaitingMessage) { editing.insert(row.id) }
    func resume(_ row: WaitingMessage) { editing.remove(row.id) }

    func withdraw(_ row: WaitingMessage) -> Bool {
        guard row.state != .checking, messages.contains(row) else { return false }
        var remaining = messages.filter { $0.id != row.id }
        if let index = remaining.firstIndex(where: { $0.afterID == row.id }) {
            remaining[index].afterID = row.afterID
        }
        return save(remaining)
    }

    func approve(_ row: WaitingMessage, address: DeliveryAddress, lastID: String?, now: Date = Date()) -> Bool {
        guard !row.automatic, address.serverID == row.address.serverID,
              waiting(on: address.serverID, in: row.sessionID).first == row else { return false }
        var new = row
        new.address = address
        new.lastID = lastID
        new.afterID = nil
        new.writtenAt = now
        new.state = .waiting
        new.worker?.blocked = nil
        return replace(row, with: new)
    }

    /// A new pairing must never resume deliveries from the previous one.
    func forget(serverID: String?) {
        guard let serverID else { return }
        if unreadable { load() }
        let remaining = messages.filter { $0.address.serverID != serverID }
        guard remaining.count != messages.count else { return }
        editing.formIntersection(remaining.map(\.id))
        if !save(remaining) {
            // A delivery check may already be in flight.
            messages = remaining
            if remaining.isEmpty { try? FileManager.default.removeItem(at: folder.appendingPathComponent("outbox")) }
        }
    }

    func connected(_ client: APIClient?) {
        if unreadable { load() }
        guard let client, messages.contains(where: \.automatic) else { return }
        Task {
            guard let server = await client.currentConfig().serverID else { return }
            await deliver(on: server, bring: { try await GivenFiles.shared.arrived($0, through: client) }) { sessionID, request in
                try await client.deliver(sessionID: sessionID, request: request)
            }
        }
    }

    /// Only the first unacknowledged message of each session can go next. `bring` takes its documents to the Mac.
    func deliver(
        on server: String, bring: ([GivenFile]) async throws -> [MessageAttachment] = { _ in [] },
        send: (String, WaitingMessage.Request) async throws -> WaitingMessage.Reply
    ) async {
        guard running.insert(server).inserted else { return }
        defer { running.remove(server) }
        // Words are there at once, a document can take its time.
        let isLong = { (sid: String) in self.waiting(on: server, in: sid).contains { !PastedDraft($0.text).given.isEmpty } }
        let sessions = Set(waiting(on: server).map(\.sessionID)).map { ($0, isLong($0)) }.sorted { !$0.1 && $1.1 }
        for (sid, _) in sessions {
            while var row = waiting(on: server, in: sid).first, row.automatic,
                  !editing.contains(row.id), !Task.isCancelled {
                do {
                    // Its documents go first. Until they are there it can still be changed or taken back.
                    let files = PastedDraft(row.text).given
                    let named = files.isEmpty ? [] : try await bring(files)
                    guard messages.contains(row), !editing.contains(row.id) else { break }
                    // Check the receipt first, even when the message is old or the session disappeared.
                    let initial = row.state
                    var reply = try await send(sid, row.request(checkOnly: true))
                    guard messages.contains(row), !editing.contains(row.id) else { break }
                    if reply.state == .ready {
                        if row.needsConfirmation(at: Date()) {
                            reply = .init(state: .old)
                        } else {
                            var checking = row
                            checking.state = .checking
                            guard replace(row, with: checking) else { break }
                            row = checking
                            reply = try await send(sid, row.request(checkOnly: false, files: named))
                            if reply.state == .ready && (row.images != nil || row.worker != nil || !named.isEmpty) {
                                reply = .init(state: .blocked, blocked: row.worker == nil ? nil : Copy.Screen.workerGone)
                            }
                        }
                    }
                    guard messages.contains(row) else { break }
                    var updated = row
                    switch reply.state {
                    case .sent:
                        guard save(messages.filter { $0.id != row.id }) else { return }
                        GivenFiles.shared.sent(files)
                        continue
                    case .busy, .ready:
                        // A refusal is safe to edit unless an earlier attempt still lacks a reply.
                        updated.state = initial
                    case .changed: updated.state = .changed
                    case .old: updated.state = .old
                    case .gone: updated.state = .gone
                    case .wrong, .blocked:
                        updated.state = .blocked
                        updated.worker?.blocked = reply.blocked
                    }
                    _ = replace(row, with: updated)
                    break
                } catch let error where Self.isForGood(error) {
                    if row.state == .waiting {
                        var blocked = row
                        blocked.state = .blocked
                        _ = replace(row, with: blocked)
                    }
                    break
                } catch {
                    // A reply may have been lost. Keep the same ID.
                    break
                }
            }
        }
    }

    private static func isForGood(_ error: Error) -> Bool {
        if let error = error as? APIError { return error.isTerminalAuthOrNotFound || error.statusCode == 422 }
        return (error as? GivenFiles.Problem)?.isForGood == true
    }

    private func replace(_ row: WaitingMessage, with new: WaitingMessage) -> Bool {
        guard let index = messages.firstIndex(of: row) else { return false }
        if row == new { return true }
        var all = messages
        all[index] = new
        return save(all)
    }

    private func save(_ all: [WaitingMessage]) -> Bool {
        guard !unreadable else { return false }
        do {
            var directory = folder
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            var flags = URLResourceValues()
            flags.isExcludedFromBackup = true
            try directory.setResourceValues(flags)
            let data = try JSONEncoder().encode(all)
            let file = directory.appendingPathComponent("outbox")
            #if os(iOS)
            try data.write(to: file, options: [.atomic, .completeFileProtection])
            #else
            try data.write(to: file, options: .atomic)
            #endif
            messages = all
            saveFailed = false
            return true
        } catch {
            saveFailed = true
            return false
        }
    }
}
