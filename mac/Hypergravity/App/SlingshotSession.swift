import Foundation
import Observation

@MainActor
protocol SlingshotService: AnyObject {
    var startsLive: Bool { get }
    func startLive(_ request: NewSession, readyID: String, ticket: UUID, times: LiveTimes) async throws -> String
    func cancelStart(_ ticket: UUID) async
    func create(_ request: NewSession, readyID: String) async throws -> String
    func front(_ id: String, app: String?) async throws -> Bool
    func setStrict(_ id: String, strict: Bool) async throws
    func post(_ text: String, to id: String, interrupt: Bool, times: LiveTimes) async throws
    func stopRun(_ id: String) async
}

struct SlingshotProblem: LocalizedError {
    let line: String
    var errorDescription: String? { line }
}

extension AppModel: SlingshotService {
    var startsLive: Bool { status?.startsLive == true }

    func startLive(_ request: NewSession, readyID: String, ticket: UUID, times: LiveTimes) async throws -> String {
        guard let id = await startSession(request, isQuick: true, readyID: readyID, liveStart: (ticket, times)) else {
            throw SlingshotProblem(line: problem ?? Copy.Slingshot.disconnected)
        }
        return id
    }

    func cancelStart(_ ticket: UUID) async {
        try? await client?.cancelLiveStart(ticket)
    }

    func create(_ request: NewSession, readyID: String) async throws -> String {
        guard let id = await startSession(request, isQuick: true, readyID: readyID, sendFirst: false) else {
            throw SlingshotProblem(line: problem ?? Copy.Slingshot.disconnected)
        }
        return id
    }

    func front(_ id: String, app: String?) async throws -> Bool {
        guard let client else { throw SlingshotProblem(line: Copy.Slingshot.disconnected) }
        return try await client.takeOver(id, front: app, live: app != nil, strict: app != nil ? preferences.slingshotStrict : nil).live == true
    }

    func setStrict(_ id: String, strict: Bool) async throws {
        guard let client else { throw SlingshotProblem(line: Copy.Slingshot.disconnected) }
        let state = try await client.setComputer(sessionID: id, strict: strict)
        guard state.live == true, state.strict == strict else { throw SlingshotProblem(line: Copy.Slingshot.needsUpdate) }
    }

    /// A side chat has no attachments or offline outbox. Leave any main window draft alone.
    func post(_ text: String, to id: String, interrupt: Bool, times: LiveTimes) async throws {
        guard let socket = conversation(id)?.socket, isConnected, !Task.isCancelled else {
            throw SlingshotProblem(line: Copy.Slingshot.disconnected)
        }
        let sent: Bool
        // A correction can arrive before the first snapshot. An interrupt on an idle session starts a message.
        if interrupt || socket.agentState.canSteer || !socket.connectionState.isConnected {
            sent = await socket.sendSteer(content: text, mode: .interrupt, times: times)
        } else {
            sent = await socket.sendMessage(content: text, images: [], times: times)
        }
        if !sent { throw SlingshotProblem(line: socket.problem ?? Copy.Slingshot.disconnected) }
    }

    func stopRun(_ id: String) async {
        if let socket = conversation(id)?.socket, socket.connectionState.isConnected {
            await socket.stopGeneration()
        } else {
            _ = try? await client?.carryOut(.stop, sessionID: id, shown: nil)
        }
    }
}

extension ChatMessage {
    /// Words said while the agent works come as a correction, not as a new message.
    var isFromPerson: Bool { role == .user || role == .steer }
}

/// A spoken correction can arrive during creation, or Stop during the front request.
@Observable @MainActor
final class SlingshotSession {
    private let service: SlingshotService
    private(set) var id: String?
    private(set) var live = false
    private(set) var sending = false
    /// What was said last, until the conversation shows it itself.
    private(set) var pending = ""
    var problem: String?
    @ObservationIgnored var attached: (String) -> Void = { _ in }
    @ObservationIgnored var willSend: () -> Void = {}
    @ObservationIgnored var unsent: (_ words: String, _ typed: Bool) -> Void = { _, _ in }
    @ObservationIgnored private var before: String?
    @ObservationIgnored private var turns: [Int: Task<Void, Never>] = [:]
    @ObservationIgnored private var starting: UUID?
    @ObservationIgnored private var cleanup: Task<Void, Never>?
    @ObservationIgnored private var permissions: Task<Void, Never>?
    private(set) var changingPermissions = false
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private var sequence = 0

    init(service: SlingshotService) {
        self.service = service
    }

    func submit(_ request: NewSession, readyID: String, front: String, working: Bool, speech: TimeInterval? = nil, after message: String? = nil) {
        let submitted = LiveTimes(speech: speech)
        let earlier = turns[sequence]
        let mode = permissions
        let cleanup = cleanup
        let ticket = generation
        sequence &+= 1
        let number = sequence
        let interrupt = working || sending
        sending = true
        pending = request.text
        before = message
        problem = nil
        turns[number] = Task { [weak self] in
            await earlier?.value
            await mode?.value
            await cleanup?.value
            guard let self, generation == ticket else { return }
            defer {
                turns[number] = nil
                if sequence == number, generation == ticket {
                    sending = false
                    if problem != nil { pending = "" }
                }
            }
            do {
                if id == nil, service.startsLive, PastedDraft(request.text).given.isEmpty {
                    let launch = UUID()
                    starting = launch
                    let created = try await service.startLive(request, readyID: readyID, ticket: launch, times: submitted)
                    guard generation == ticket else { return }
                    starting = nil
                    id = created
                    live = true
                    willSend()
                    attached(created)
                    return
                }
                var times = submitted
                if id == nil {
                    let created = try await service.create(request, readyID: readyID)
                    guard generation == ticket else { return }
                    times.session = Date().timeIntervalSince1970
                    id = created
                    attached(created)
                }
                guard let id, generation == ticket else { return }
                if !live {
                    let granted = try await service.front(id, app: front)
                    guard generation == ticket else { return }
                    guard granted else {
                        problem = Copy.Slingshot.needsUpdate
                        unsent(request.text, speech == nil)
                        _ = try? await service.front(id, app: nil)
                        return
                    }
                    live = true
                }
                willSend()
                try await service.post(request.text, to: id, interrupt: interrupt, times: times)
            } catch {
                guard generation == ticket else { return }
                problem = error.localizedDescription
                unsent(request.text, speech == nil)
                if let starting {
                    self.starting = nil
                    await service.cancelStart(starting)
                }
            }
        }
    }

    func shown(_ messages: [ChatMessage]) {
        guard !pending.isEmpty, let last = messages.last(where: \.isFromPerson), last.id != before else { return }
        if last.content == pending || !sending { pending = "" }
    }

    /// A task cancellation keeps the conversation. Returning to the host also gives up
    /// the screen. Ending Slingshot closes the session and invalidates pending turns.
    func halt(release: Bool, close: Bool = false) {
        let release = release || changingPermissions
        generation &+= 1
        permissions?.cancel()
        permissions = nil
        changingPermissions = false
        let unfinished = turns[sequence]
        for task in turns.values { task.cancel() }
        turns.removeAll()
        let requestingAccess = !live && sending
        pending = ""
        sending = false
        if release { live = false }
        if let starting {
            self.starting = nil
            cleanup = Task { [service] in await service.cancelStart(starting) }
        }
        guard let id else { return }
        if close { self.id = nil }
        let last = cleanup
        cleanup = Task { [service] in
            await last?.value
            await service.stopRun(id)
            if release && !requestingAccess { _ = try? await service.front(id, app: nil) }
            await unfinished?.value
            if requestingAccess { _ = try? await service.front(id, app: nil) }
        }
    }

    func updateStrict(_ strict: Bool) {
        guard live || sending else { return }
        let ticket = generation
        let previous = permissions
        let launching = live ? nil : turns[sequence]
        changingPermissions = true
        permissions = Task { [weak self] in
            await previous?.value
            await launching?.value
            guard let self, generation == ticket, !Task.isCancelled else { return }
            defer { if generation == ticket { changingPermissions = false } }
            guard let id, live else { return }
            do {
                try await service.setStrict(id, strict: strict)
            } catch {
                guard generation == ticket else { return }
                problem = error.localizedDescription
                halt(release: true)
            }
        }
    }

    func settled() async {
        await permissions?.value
        await cleanup?.value
        await turns[sequence]?.value
    }
}
