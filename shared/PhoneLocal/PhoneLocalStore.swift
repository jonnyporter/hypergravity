import Foundation

enum PhoneLocalStoreError: LocalizedError, Equatable, Sendable {
    case sessionNotFound
    case invalidEndpointID
    case invalidEndpointName
    case invalidEndpointURL
    case invalidModelID
    case corruptStore
    case writeFailed

    var errorDescription: String? {
        switch self {
        case .sessionNotFound:
            return "That conversation isn’t on this iPhone anymore."
        case .invalidEndpointID:
            return "Couldn’t save this address because its identifier isn’t valid."
        case .invalidEndpointName:
            return "Enter a name for this address before saving."
        case .invalidEndpointURL:
            return Copy.PhoneLocal.addressURLError
        case .invalidModelID:
            return "Enter a valid model name before saving."
        case .corruptStore:
            return "Couldn’t read conversations on this iPhone. Existing file was left untouched."
        case .writeFailed:
            return "Couldn’t save conversations on this iPhone."
        }
    }
}

actor PhoneLocalStore {
    let fileURL: URL

    private var document = PhoneLocalDocument()
    private var hasLoaded = false
    private let encoder: JSONEncoder = {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        return encoder
    }()
    private let decoder = JSONDecoder()

    init(fileURL: URL = PhoneLocalStore.defaultFileURL()) {
        self.fileURL = fileURL
    }

    static func defaultFileURL() -> URL {
        let appSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        return appSupport
            .appendingPathComponent("PhoneLocal", isDirectory: true)
            .appendingPathComponent("sessions.json", isDirectory: false)
    }

    @discardableResult
    func load() throws -> PhoneLocalDocument {
        if !FileManager.default.fileExists(atPath: fileURL.path) {
            document = PhoneLocalDocument()
            hasLoaded = true
            return document
        }
        let data: Data
        do {
            data = try Data(contentsOf: fileURL)
        } catch {
            throw PhoneLocalStoreError.corruptStore
        }
        guard let decoded = try? decoder.decode(PhoneLocalDocument.self, from: data) else {
            throw PhoneLocalStoreError.corruptStore
        }
        document = decoded
        hasLoaded = true
        return document
    }

    private func ensureLoaded() throws {
        if !hasLoaded {
            _ = try load()
        }
    }

    func allSessions() throws -> [PhoneLocalSession] {
        try ensureLoaded()
        return document.sessions.sorted { lhs, rhs in
            if lhs.updatedAt != rhs.updatedAt { return lhs.updatedAt > rhs.updatedAt }
            return lhs.createdAt > rhs.createdAt
        }
    }

    func session(id: String) throws -> PhoneLocalSession? {
        try ensureLoaded()
        return document.sessions.first { $0.clientSessionID == id }
    }

    func pendingSessions() throws -> [PhoneLocalSession] {
        try allSessions().filter(\.isPendingCopy)
    }

    func createSession(
        title: String,
        backendID: String = PhoneLocalBackendID.appleFoundation,
        modelID: String = PhoneLocalBackendID.appleFoundation,
        modelLabel: String? = Copy.PhoneLocal.appleModelName,
        clientSessionID: String = UUID().uuidString,
        createdAt: String = TimestampFormatter.iso()
    ) throws -> PhoneLocalSession {
        try ensureLoaded()
        if let existing = document.sessions.first(where: { $0.clientSessionID == clientSessionID }) {
            return existing
        }
        let cleanModel: String
        if PhoneLocalBackendID.isAppleFoundation(backendID) {
            cleanModel = PhoneLocalBackendID.sanitizedModelID(modelID) ?? PhoneLocalBackendID.appleFoundation
        } else {
            guard let validated = PhoneLocalBackendID.sanitizedModelID(modelID) else {
                throw PhoneLocalStoreError.invalidModelID
            }
            cleanModel = validated
        }
        let session = PhoneLocalSession(
            clientSessionID: clientSessionID,
            title: title,
            backendID: backendID,
            modelID: cleanModel,
            modelLabel: modelLabel,
            createdAt: createdAt,
            updatedAt: createdAt,
            messages: [],
            syncState: .localOnly
        )
        var next = document
        next.sessions.append(session)
        try persist(next)
        document = next
        return session
    }

    @discardableResult
    func appendMessage(
        sessionID: String,
        role: PhoneLocalRole,
        content: String,
        createdAt: String = TimestampFormatter.iso(),
        clientMessageID: String = UUID().uuidString,
        calendar: Calendar = .current
    ) throws -> PhoneLocalSession {
        try ensureLoaded()
        var next = document
        guard let index = next.sessions.firstIndex(where: { $0.clientSessionID == sessionID }) else {
            throw PhoneLocalStoreError.sessionNotFound
        }
        let alreadyExists = next.sessions[index].messages.contains { $0.clientMessageID == clientMessageID }
        let message = PhoneLocalMessage(
            clientMessageID: clientMessageID,
            role: role,
            content: content,
            createdAt: createdAt,
            synced: false
        )
        next.sessions[index].appendMessage(message)
        if !alreadyExists && role == .user {
            let dayDate = TimestampFormatter.parse(createdAt) ?? Date()
            incrementDailyUsage(for: dayDate, calendar: calendar, in: &next)
        }
        try persist(next)
        document = next
        return next.sessions[index]
    }

    @discardableResult
    func updateTitle(sessionID: String, title: String) throws -> PhoneLocalSession {
        try ensureLoaded()
        var next = document
        guard let index = next.sessions.firstIndex(where: { $0.clientSessionID == sessionID }) else {
            throw PhoneLocalStoreError.sessionNotFound
        }
        next.sessions[index].title = title.trimmingCharacters(in: .whitespacesAndNewlines)
        try persist(next)
        document = next
        return next.sessions[index]
    }

    func deleteSession(id: String) throws {
        try ensureLoaded()
        var next = document
        next.sessions.removeAll { $0.clientSessionID == id }
        try persist(next)
        document = next
    }

    // MARK: - Keyed endpoints metadata (never stores API keys)

    func endpoints() throws -> [PhoneLocalEndpoint] {
        try ensureLoaded()
        return document.endpoints
    }

    @discardableResult
    func saveEndpoint(_ endpoint: PhoneLocalEndpoint) throws -> PhoneLocalEndpoint {
        try ensureLoaded()
        guard PhoneLocalBackendID.isValidEndpointID(endpoint.id) else {
            throw PhoneLocalStoreError.invalidEndpointID
        }
        let cleanName = endpoint.name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanName.isEmpty else {
            throw PhoneLocalStoreError.invalidEndpointName
        }
        guard let normalizedURL = PhoneEndpointURL.validate(endpoint.baseURL) else {
            throw PhoneLocalStoreError.invalidEndpointURL
        }
        guard let cleanModelID = PhoneLocalBackendID.sanitizedModelID(endpoint.modelID) else {
            throw PhoneLocalStoreError.invalidModelID
        }
        var sanitized = endpoint
        sanitized.name = cleanName
        sanitized.baseURL = normalizedURL
        sanitized.modelID = cleanModelID
        if sanitized.modelLabel.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            sanitized.modelLabel = "\(cleanName), \(cleanModelID)"
        }
        var next = document
        if let index = next.endpoints.firstIndex(where: { $0.id == sanitized.id }) {
            next.endpoints[index] = sanitized
        } else {
            next.endpoints.append(sanitized)
        }
        try persist(next)
        document = next
        return sanitized
    }

    func deleteEndpoint(id: String) throws {
        try ensureLoaded()
        var next = document
        next.endpoints.removeAll { $0.id == id }
        try persist(next)
        document = next
    }

    // MARK: - Preferences and usage

    func autoCopy() throws -> Bool {
        try ensureLoaded()
        return document.autoCopy
    }

    func setAutoCopy(_ enabled: Bool) throws {
        try ensureLoaded()
        var next = document
        next.autoCopy = enabled
        try persist(next)
        document = next
    }

    func dailyUsage(for date: Date = Date(), calendar: Calendar = .current) throws -> Int {
        try ensureLoaded()
        let key = PhoneLocalDailyUsage.dayKey(for: date, calendar: calendar)
        return document.dailyUsage.first { $0.day == key }?.messageCount ?? 0
    }

    // MARK: - Copy to Mac

    /// Builds an import batch containing only unsynced messages from non-tombstoned sessions.
    func buildImportBatch() throws -> PhoneImportBatch? {
        try ensureLoaded()
        var payloads: [PhoneImportSessionPayload] = []
        var sentMessageIDs: [String: Set<String>] = [:]

        for session in document.sessions where session.isPendingCopy {
            let unsynced = session.messages.filter { !$0.synced }
            guard !unsynced.isEmpty else { continue }

            let modelID: String
            if PhoneLocalBackendID.isAppleFoundation(session.backendID) {
                modelID = PhoneLocalBackendID.sanitizedModelID(session.modelID) ?? PhoneLocalBackendID.appleFoundation
            } else if let clean = PhoneLocalBackendID.sanitizedModelID(session.modelID) {
                modelID = clean
            } else if let endpointModel = document.endpoints.first(where: { $0.id == session.backendID })?.modelID,
                      let clean = PhoneLocalBackendID.sanitizedModelID(endpointModel) {
                modelID = clean
            } else {
                continue
            }
            let modelLabel = resolvedModelLabel(for: session)
            let messagePayloads = unsynced.map {
                PhoneImportMessagePayload(
                    clientMessageID: $0.clientMessageID,
                    role: $0.role,
                    content: $0.content,
                    createdAt: $0.createdAt
                )
            }
            payloads.append(
                PhoneImportSessionPayload(
                    clientSessionID: session.clientSessionID,
                    title: session.title.isEmpty ? PhoneLocalSession.fallbackTitle(from: unsynced[0].content) : session.title,
                    modelID: modelID,
                    modelLabel: modelLabel,
                    createdAt: session.createdAt,
                    updatedAt: session.updatedAt,
                    messages: messagePayloads
                )
            )
            sentMessageIDs[session.clientSessionID] = Set(unsynced.map(\.clientMessageID))
        }

        guard !payloads.isEmpty else { return nil }
        return PhoneImportBatch(request: PhoneImportRequest(sessions: payloads), sentMessageIDs: sentMessageIDs)
    }

    /// Applies import results without marking messages appended while the request was in flight.
    func applyImportResponse(_ response: PhoneImportResponse, sentMessageIDs: [String: Set<String>]) throws {
        try ensureLoaded()
        var next = document
        var changed = false

        for result in response.imported {
            guard let index = next.sessions.firstIndex(where: { $0.clientSessionID == result.clientSessionID }) else {
                continue
            }
            switch result.status {
            case .deleted:
                next.sessions[index].deletedOnMac = true
                next.sessions[index].remoteSessionID = nil
                next.sessions[index].syncState = .synced
                changed = true
            case .created, .existing, .updated:
                // Never let a late response from an earlier request undo a tombstone.
                guard !next.sessions[index].deletedOnMac else { continue }
                let acknowledged = sentMessageIDs[result.clientSessionID] ?? []
                for messageIndex in next.sessions[index].messages.indices {
                    let messageID = next.sessions[index].messages[messageIndex].clientMessageID
                    if acknowledged.contains(messageID) {
                        next.sessions[index].messages[messageIndex].synced = true
                    }
                }
                if let remoteID = result.sessionID, !remoteID.isEmpty {
                    next.sessions[index].remoteSessionID = remoteID
                }
                let allSynced = next.sessions[index].messages.allSatisfy(\.synced)
                next.sessions[index].syncState = allSynced ? .synced : .pendingSync
                changed = true
            case .unknown:
                continue
            }
        }

        if changed {
            try persist(next)
            document = next
        }
    }

    // MARK: - Helpers

    private func resolvedModelLabel(for session: PhoneLocalSession) -> String {
        if let label = session.modelLabel?.trimmingCharacters(in: .whitespacesAndNewlines), !label.isEmpty {
            return label
        }
        if PhoneLocalBackendID.isAppleFoundation(session.backendID) {
            return Copy.PhoneLocal.appleModelName
        }
        if let endpoint = document.endpoints.first(where: { $0.id == session.backendID }) {
            return endpoint.modelLabel
        }
        return session.modelID
    }

    private func incrementDailyUsage(for date: Date, calendar: Calendar, in snapshot: inout PhoneLocalDocument) {
        let key = PhoneLocalDailyUsage.dayKey(for: date, calendar: calendar)
        if let index = snapshot.dailyUsage.firstIndex(where: { $0.day == key }) {
            snapshot.dailyUsage[index].messageCount += 1
        } else {
            snapshot.dailyUsage.append(PhoneLocalDailyUsage(day: key, messageCount: 1))
        }
        // Keep the last 30 days to bound local metadata size.
        if snapshot.dailyUsage.count > 30 {
            snapshot.dailyUsage.sort { $0.day > $1.day }
            snapshot.dailyUsage = Array(snapshot.dailyUsage.prefix(30))
        }
    }

    private func persist(_ snapshot: PhoneLocalDocument) throws {
        do {
            try Self.ensureDirectory(for: fileURL)
            let data = try encoder.encode(snapshot)
            #if os(iOS)
            try data.write(to: fileURL, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
            try FileManager.default.setAttributes(
                [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication],
                ofItemAtPath: fileURL.path
            )
            #else
            try data.write(to: fileURL, options: [.atomic])
            try FileManager.default.setAttributes(
                [.posixPermissions: 0o600],
                ofItemAtPath: fileURL.path
            )
            #endif
        } catch {
            throw PhoneLocalStoreError.writeFailed
        }
    }

    private static func ensureDirectory(for fileURL: URL) throws {
        let directory = fileURL.deletingLastPathComponent()
        let manager = FileManager.default
        if !manager.fileExists(atPath: directory.path) {
            #if os(iOS)
            try manager.createDirectory(
                at: directory,
                withIntermediateDirectories: true,
                attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication]
            )
            #else
            try manager.createDirectory(
                at: directory,
                withIntermediateDirectories: true,
                attributes: [.posixPermissions: 0o700]
            )
            #endif
        } else {
            #if os(iOS)
            try manager.setAttributes(
                [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication],
                ofItemAtPath: directory.path
            )
            #endif
        }
    }
}
