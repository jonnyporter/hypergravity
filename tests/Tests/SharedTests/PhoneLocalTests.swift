import Foundation
import Security
import Testing
@testable import Shared

struct PhoneLocalStoreTests {
    private func makeTempFileURL() -> URL {
        FileManager.default.temporaryDirectory
            .appendingPathComponent("PhoneLocalTests-\(UUID().uuidString)", isDirectory: true)
            .appendingPathComponent("sessions.json", isDirectory: false)
    }

    private func cleanup(_ fileURL: URL) {
        try? FileManager.default.removeItem(at: fileURL.deletingLastPathComponent())
    }

    @Test func appendingMessageFlipsSyncedBackToPendingSyncAndPersists() async throws {
        let url = makeTempFileURL()
        defer { cleanup(url) }

        let store = PhoneLocalStore(fileURL: url)
        let created = try await store.createSession(
            title: "Timeout summary",
            clientSessionID: "sess-1",
            createdAt: "2026-12-26T08:00:00Z"
        )
        #expect(created.syncState == .localOnly)
        #expect(created.messages.isEmpty)

        let withFirst = try await store.appendMessage(
            sessionID: "sess-1",
            role: .user,
            content: "Summarize these three error lines.",
            createdAt: "2026-12-26T08:01:00Z",
            clientMessageID: "msg-1"
        )
        #expect(withFirst.syncState == .pendingSync)
        #expect(withFirst.isPendingCopy)
        #expect(withFirst.messages.count == 1)
        #expect(!withFirst.messages[0].synced)

        // Duplicate client_message_id is ignored without double-counting usage.
        let deduped = try await store.appendMessage(
            sessionID: "sess-1",
            role: .user,
            content: "Summarize these three error lines.",
            createdAt: "2026-12-26T08:01:00Z",
            clientMessageID: "msg-1"
        )
        #expect(deduped.messages.count == 1)

        // Copy succeeds and marks the session synced.
        let batch = try await store.buildImportBatch()
        #expect(batch != nil)
        try await store.applyImportResponse(
            PhoneImportResponse(imported: [
                PhoneImportResult(
                    clientSessionID: "sess-1",
                    sessionID: "s-phone-91a2",
                    status: .created,
                    messagesAdded: 1
                ),
            ]),
            sentMessageIDs: batch!.sentMessageIDs
        )
        let synced = try await store.session(id: "sess-1")
        #expect(synced?.syncState == .synced)
        #expect(synced?.remoteSessionID == "s-phone-91a2")
        #expect(synced?.messages[0].synced == true)
        let pendingAfterSync = try await store.pendingSessions()
        #expect(pendingAfterSync.isEmpty)

        // Appending a follow-up flips sync_state from synced back to pending_sync.
        let followUp = try await store.appendMessage(
            sessionID: "sess-1",
            role: .user,
            content: "Which retry delay fits best?",
            createdAt: "2026-12-26T08:05:00Z",
            clientMessageID: "msg-2"
        )
        #expect(followUp.syncState == .pendingSync)
        #expect(followUp.messages.map(\.synced) == [true, false])

        // Reopening from disk preserves pending_sync and exact JSON key names.
        let reloaded = PhoneLocalStore(fileURL: url)
        let persisted = try await reloaded.session(id: "sess-1")
        #expect(persisted?.syncState == .pendingSync)
        #expect(persisted?.messages.count == 2)
        let autoCopyEnabled = try await reloaded.autoCopy()
        #expect(autoCopyEnabled == false)

        let persistedData = try Data(contentsOf: url)
        let docJSON = try #require(JSONSerialization.jsonObject(with: persistedData) as? [String: Any])
        #expect(docJSON["auto_copy"] as? Bool == false)
        let sessionsJSON = try #require(docJSON["sessions"] as? [[String: Any]])
        #expect(sessionsJSON.count == 1)
        #expect(sessionsJSON[0]["client_session_id"] as? String == "sess-1")
        #expect(sessionsJSON[0]["sync_state"] as? String == "pending_sync")
        let messagesJSON = try #require(sessionsJSON[0]["messages"] as? [[String: Any]])
        #expect(messagesJSON[1]["client_message_id"] as? String == "msg-2")
        #expect(messagesJSON[1]["synced"] as? Bool == false)

        // Second import batch contains only the unsynced follow-up message.
        let secondBatch = try await reloaded.buildImportBatch()
        #expect(secondBatch?.request.sessions.count == 1)
        #expect(secondBatch?.request.sessions[0].messages.map(\.clientMessageID) == ["msg-2"])
    }

    @Test func deletedTombstonePreventsResurrectingSessionOnMac() async throws {
        let url = makeTempFileURL()
        defer { cleanup(url) }

        let store = PhoneLocalStore(fileURL: url)
        _ = try await store.createSession(title: "Old note", clientSessionID: "sess-del")
        _ = try await store.appendMessage(
            sessionID: "sess-del",
            role: .user,
            content: "Keep this brief.",
            clientMessageID: "m-1"
        )

        let batch = try await store.buildImportBatch()
        try await store.applyImportResponse(
            PhoneImportResponse(imported: [
                PhoneImportResult(clientSessionID: "sess-del", sessionID: nil, status: .deleted, messagesAdded: 0),
            ]),
            sentMessageIDs: batch!.sentMessageIDs
        )

        var session = try await store.session(id: "sess-del")
        #expect(session?.deletedOnMac == true)
        #expect(session?.remoteSessionID == nil)
        #expect(session?.isPendingCopy == false)
        let deletedBatch = try await store.buildImportBatch()
        #expect(deletedBatch == nil)

        // Appending locally after deletion on Mac keeps the tombstone intact.
        session = try await store.appendMessage(
            sessionID: "sess-del",
            role: .user,
            content: "One more thought.",
            clientMessageID: "m-2"
        )
        #expect(session?.deletedOnMac == true)
        #expect(session?.isPendingCopy == false)
        let batchAfterLocalAppend = try await store.buildImportBatch()
        #expect(batchAfterLocalAppend == nil)
    }

    @Test func inFlightMessageStaysPendingSyncAfterEarlierBatchSucceeds() async throws {
        let url = makeTempFileURL()
        defer { cleanup(url) }

        let store = PhoneLocalStore(fileURL: url)
        _ = try await store.createSession(title: "Race check", clientSessionID: "sess-race")
        _ = try await store.appendMessage(sessionID: "sess-race", role: .user, content: "First", clientMessageID: "m-1")
        let batch = try await store.buildImportBatch()!

        // User sends a second message before the first copy finishes.
        _ = try await store.appendMessage(sessionID: "sess-race", role: .user, content: "Second", clientMessageID: "m-2")

        try await store.applyImportResponse(
            PhoneImportResponse(imported: [
                PhoneImportResult(clientSessionID: "sess-race", sessionID: "s-1", status: .created, messagesAdded: 1),
            ]),
            sentMessageIDs: batch.sentMessageIDs
        )

        let after = try await store.session(id: "sess-race")
        #expect(after?.syncState == .pendingSync)
        #expect(after?.messages.map(\.synced) == [true, false])
    }

    @Test func importRequestContainsOnlyContractFieldsAndNeverEndpointKeys() async throws {
        let url = makeTempFileURL()
        defer { cleanup(url) }

        let store = PhoneLocalStore(fileURL: url)
        let endpoint = try await store.saveEndpoint(
            PhoneLocalEndpoint(
                id: "endpoint:openrouter",
                name: "OpenRouter",
                endpointProtocol: .openai,
                baseURL: "https://openrouter.ai/api/v1",
                modelID: "anthropic/claude-sonnet-4"
            )
        )
        _ = try await store.createSession(
            title: "Error summary",
            backendID: endpoint.id,
            modelID: endpoint.modelID,
            modelLabel: endpoint.modelLabel,
            clientSessionID: "sess-ep",
            createdAt: "2026-12-26T08:02:11Z"
        )
        _ = try await store.appendMessage(
            sessionID: "sess-ep",
            role: .user,
            content: "Summarize error.",
            createdAt: "2026-12-26T08:02:11Z",
            clientMessageID: "m-1"
        )

        let batch = try await store.buildImportBatch()!
        let data = try JSONEncoder().encode(batch.request)
        let root = try #require(JSONSerialization.jsonObject(with: data) as? [String: Any])
        #expect(Set(root.keys) == ["sessions"])

        let sessions = try #require(root["sessions"] as? [[String: Any]])
        #expect(sessions.count == 1)
        #expect(
            Set(sessions[0].keys)
                == ["client_session_id", "title", "model_id", "model_label", "created_at", "updated_at", "messages"]
        )

        let messages = try #require(sessions[0]["messages"] as? [[String: Any]])
        #expect(Set(messages[0].keys) == ["client_message_id", "role", "content", "created_at"])

        // Endpoint metadata rejects HTTP and stores no API key field.
        await #expect(throws: PhoneLocalStoreError.invalidEndpointURL) {
            _ = try await store.saveEndpoint(
                PhoneLocalEndpoint(
                    id: "endpoint:bad",
                    name: "Bad",
                    endpointProtocol: .openai,
                    baseURL: "http://example.com/v1",
                    modelID: "gpt-4o"
                )
            )
        }
    }

    @Test func dailyUsageCountsOnlyUserMessages() async throws {
        let url = makeTempFileURL()
        defer { cleanup(url) }

        let store = PhoneLocalStore(fileURL: url)
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        let now = TimestampFormatter.parse("2026-12-26T10:00:00Z")!

        _ = try await store.createSession(title: "Usage", clientSessionID: "sess-u")
        _ = try await store.appendMessage(
            sessionID: "sess-u",
            role: .user,
            content: "Hello",
            createdAt: "2026-12-26T10:00:00Z",
            clientMessageID: "u-1",
            calendar: calendar
        )
        _ = try await store.appendMessage(
            sessionID: "sess-u",
            role: .assistant,
            content: "Hi",
            createdAt: "2026-12-26T10:00:05Z",
            clientMessageID: "a-1",
            calendar: calendar
        )
        _ = try await store.appendMessage(
            sessionID: "sess-u",
            role: .user,
            content: "Next question",
            createdAt: "2026-12-26T10:01:00Z",
            clientMessageID: "u-2",
            calendar: calendar
        )

        let usageCount = try await store.dailyUsage(for: now, calendar: calendar)
        #expect(usageCount == 2)
    }

    @Test func decodesRawSessionArrayAndLegacySyncDefaults() throws {
        let raw = Data("""
        [{"client_session_id":"s1","title":"Draft","messages":[{"client_message_id":"m1","role":"user","content":"Hi"}]}]
        """.utf8)
        let doc = try JSONDecoder().decode(PhoneLocalDocument.self, from: raw)
        #expect(doc.autoCopy == false)
        #expect(doc.sessions.count == 1)
        #expect(doc.sessions[0].syncState == .localOnly)
        #expect(doc.sessions[0].deletedOnMac == false)
        #expect(doc.sessions[0].messages[0].synced == false)
        #expect(doc.sessions[0].isPendingCopy)
    }

    @Test func corruptDocumentsThrowCorruptStoreAndLeaveFileUntouched() async throws {
        let payloads = [
            #"{"sessions":"corrupt"}"#,
            #"{"broken":true}"#,
            #"{}"#,
            #"{"sessions":[{"client_session_id":"s1","title":"Ok"},{"title":"Missing id"}]}"#,
            #"{"sessions":[{"client_session_id":"s1","messages":[{"role":"user","content":"Missing id"}]}]}"#,
            #"{"endpoints":[{"name":"No id","protocol":"openai","base_url":"https://api.openai.com/v1","model_id":"gpt-4o"}]}"#,
            #"[{"title":"Missing id"}]"#,
        ]

        for payload in payloads {
            let url = makeTempFileURL()
            defer { cleanup(url) }
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            let original = Data(payload.utf8)
            try original.write(to: url)

            let store = PhoneLocalStore(fileURL: url)
            await #expect(throws: PhoneLocalStoreError.corruptStore) {
                _ = try await store.load()
            }
            #expect(try Data(contentsOf: url) == original)
        }
    }

    @Test func failedPersistLeavesInMemoryStateUnchanged() async throws {
        let url = makeTempFileURL()
        defer { cleanup(url) }

        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        let now = TimestampFormatter.parse("2026-12-26T10:00:00Z")!

        let store = PhoneLocalStore(fileURL: url)
        _ = try await store.createSession(title: "Persist check", clientSessionID: "sess-1", createdAt: "2026-12-26T10:00:00Z")
        _ = try await store.appendMessage(
            sessionID: "sess-1",
            role: .user,
            content: "Saved",
            createdAt: "2026-12-26T10:00:00Z",
            clientMessageID: "m-1",
            calendar: calendar
        )

        // Replace sessions.json with a non-empty directory so atomic writes fail reliably.
        try FileManager.default.removeItem(at: url)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        try Data("block".utf8).write(to: url.appendingPathComponent("keep"))

        await #expect(throws: PhoneLocalStoreError.writeFailed) {
            _ = try await store.appendMessage(
                sessionID: "sess-1",
                role: .user,
                content: "Unsaved",
                createdAt: "2026-12-26T10:05:00Z",
                clientMessageID: "m-2",
                calendar: calendar
            )
        }

        let sessionAfterFail = try await store.session(id: "sess-1")
        let allAfterFail = try await store.allSessions()
        let usageAfterFail = try await store.dailyUsage(for: now, calendar: calendar)
        #expect(sessionAfterFail?.messages.map(\.clientMessageID) == ["m-1"])
        #expect(allAfterFail.count == 1)
        #expect(usageAfterFail == 1)

        // Once writable again, retrying the same clientMessageID succeeds and increments usage.
        try FileManager.default.removeItem(at: url)
        let retried = try await store.appendMessage(
            sessionID: "sess-1",
            role: .user,
            content: "Unsaved",
            createdAt: "2026-12-26T10:05:00Z",
            clientMessageID: "m-2",
            calendar: calendar
        )
        let usageAfterRetry = try await store.dailyUsage(for: now, calendar: calendar)
        #expect(retried.messages.map(\.clientMessageID) == ["m-1", "m-2"])
        #expect(usageAfterRetry == 2)
    }

    @Test func lateCreatedResponseDoesNotOverwriteDeletedTombstone() async throws {
        let url = makeTempFileURL()
        defer { cleanup(url) }

        let store = PhoneLocalStore(fileURL: url)
        _ = try await store.createSession(title: "Overlap", clientSessionID: "sess-tomb")
        _ = try await store.appendMessage(
            sessionID: "sess-tomb",
            role: .user,
            content: "First",
            clientMessageID: "m-1"
        )
        let batchA = try await store.buildImportBatch()!

        try await store.applyImportResponse(
            PhoneImportResponse(imported: [
                PhoneImportResult(clientSessionID: "sess-tomb", sessionID: nil, status: .deleted, messagesAdded: 0),
            ]),
            sentMessageIDs: batchA.sentMessageIDs
        )
        try await store.applyImportResponse(
            PhoneImportResponse(imported: [
                PhoneImportResult(clientSessionID: "sess-tomb", sessionID: "s-mac-1", status: .created, messagesAdded: 1),
            ]),
            sentMessageIDs: batchA.sentMessageIDs
        )

        let session = try await store.session(id: "sess-tomb")
        #expect(session?.deletedOnMac == true)
        #expect(session?.remoteSessionID == nil)
        #expect(session?.messages[0].synced == false)
    }

    @Test func validatesEndpointIDNameAndModelIDWithoutSilentTruncationOrSubstitution() async throws {
        let url = makeTempFileURL()
        defer { cleanup(url) }

        let store = PhoneLocalStore(fileURL: url)
        let tooLongModel = String(repeating: "m", count: 140)
        #expect(PhoneLocalBackendID.sanitizedModelID(tooLongModel) == nil)

        await #expect(throws: PhoneLocalStoreError.invalidModelID) {
            _ = try await store.saveEndpoint(
                PhoneLocalEndpoint(
                    id: "endpoint:long",
                    name: "Long",
                    endpointProtocol: .openai,
                    baseURL: "https://api.openai.com/v1",
                    modelID: tooLongModel
                )
            )
        }
        await #expect(throws: PhoneLocalStoreError.invalidEndpointID) {
            _ = try await store.saveEndpoint(
                PhoneLocalEndpoint(
                    id: "",
                    name: "Empty",
                    endpointProtocol: .openai,
                    baseURL: "https://api.openai.com/v1",
                    modelID: "gpt-4o"
                )
            )
        }
        await #expect(throws: PhoneLocalStoreError.invalidEndpointID) {
            _ = try await store.saveEndpoint(
                PhoneLocalEndpoint(
                    id: "apple-foundation",
                    name: "Collision",
                    endpointProtocol: .openai,
                    baseURL: "https://api.openai.com/v1",
                    modelID: "gpt-4o"
                )
            )
        }
        await #expect(throws: PhoneLocalStoreError.invalidEndpointID) {
            _ = try await store.saveEndpoint(
                PhoneLocalEndpoint(
                    id: "endpoint:",
                    name: "Blank suffix",
                    endpointProtocol: .openai,
                    baseURL: "https://api.openai.com/v1",
                    modelID: "gpt-4o"
                )
            )
        }
        await #expect(throws: PhoneLocalStoreError.invalidEndpointName) {
            _ = try await store.saveEndpoint(
                PhoneLocalEndpoint(
                    id: "endpoint:noname",
                    name: "   ",
                    endpointProtocol: .openai,
                    baseURL: "https://api.openai.com/v1",
                    modelID: "gpt-4o"
                )
            )
        }
        await #expect(throws: PhoneLocalStoreError.invalidModelID) {
            _ = try await store.createSession(
                title: "Bad remote",
                backendID: "endpoint:openrouter",
                modelID: "",
                modelLabel: "OpenRouter"
            )
        }
        let nonApple = PhoneLocalSession(
            clientSessionID: "s-bad",
            title: "Bad",
            backendID: "endpoint:openrouter",
            modelID: ""
        )
        #expect(nonApple.modelID == "")
    }
}

private final class RecordingPhoneEndpointKeychainClient: PhoneEndpointKeychainClient, @unchecked Sendable {
    private let lock = NSLock()
    private(set) var copyQueries: [[String: Any]] = []
    private(set) var addCalls: [[String: Any]] = []
    private(set) var updateCalls: [(query: [String: Any], attributes: [String: Any])] = []
    private(set) var deleteQueries: [[String: Any]] = []
    var updateStatuses: [OSStatus]
    var addStatus: OSStatus

    init(updateStatuses: [OSStatus], addStatus: OSStatus = errSecSuccess) {
        self.updateStatuses = updateStatuses
        self.addStatus = addStatus
    }

    func copyMatching(_ query: [String: Any]) -> (status: OSStatus, result: AnyObject?) {
        lock.lock()
        copyQueries.append(query)
        lock.unlock()
        return (errSecItemNotFound, nil)
    }

    func add(_ attributes: [String: Any]) -> OSStatus {
        lock.lock()
        addCalls.append(attributes)
        let status = addStatus
        lock.unlock()
        return status
    }

    func update(_ query: [String: Any], attributes: [String: Any]) -> OSStatus {
        lock.lock()
        updateCalls.append((query, attributes))
        let status = updateStatuses.isEmpty ? errSecSuccess : updateStatuses.removeFirst()
        lock.unlock()
        return status
    }

    func delete(_ query: [String: Any]) -> OSStatus {
        lock.lock()
        deleteQueries.append(query)
        lock.unlock()
        return errSecSuccess
    }
}

struct PhoneEndpointKeychainAndClientTests {
    @Test func saveKeyUsesThisDeviceOnlyDisableSyncAndRetriesDuplicateAdd() throws {
        #expect(PhoneEndpointKeychain.service == "net.oovra.hypergravity.phone-endpoints")

        let client = RecordingPhoneEndpointKeychainClient(
            updateStatuses: [errSecItemNotFound, errSecSuccess],
            addStatus: errSecDuplicateItem
        )
        let keychain = PhoneEndpointKeychain(client: client)
        try keychain.saveKey("sk-test", for: "endpoint:1")
        _ = try keychain.loadKey(for: "endpoint:1")
        _ = keychain.hasKey(for: "endpoint:1")
        try keychain.deleteKey(for: "endpoint:1")

        #expect(client.updateCalls.count == 2)
        #expect(client.addCalls.count == 1)

        let addAttrs = client.addCalls[0]
        #expect((addAttrs[kSecAttrService as String] as? String) == PhoneEndpointKeychain.service)
        #expect((addAttrs[kSecAttrAccount as String] as? String) == "endpoint:1")
        #expect((addAttrs[kSecAttrAccessible as String] as? String) == (kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String))
        #expect((addAttrs[kSecAttrSynchronizable as String] as? Bool) == false)

        for call in client.updateCalls {
            #expect((call.query[kSecAttrSynchronizable as String] as? Bool) == false)
            #expect((call.attributes[kSecAttrAccessible as String] as? String) == (kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String))
        }
        for query in client.copyQueries + client.deleteQueries {
            #expect((query[kSecAttrSynchronizable as String] as? Bool) == false)
        }
    }

    @Test func urlValidatorEnforcesHTTPSNoCredentialsQueryFragmentAndV1Prefix() {
        #expect(PhoneEndpointURL.validate("https://api.openai.com/v1") == "https://api.openai.com/v1")
        #expect(PhoneEndpointURL.validate("https://openrouter.ai/api/v1/") == "https://openrouter.ai/api/v1")
        #expect(PhoneEndpointURL.validate("https://api.anthropic.com") == "https://api.anthropic.com/v1")
        #expect(PhoneEndpointURL.validate("http://api.openai.com/v1") == nil)
        #expect(PhoneEndpointURL.validate("http://127.0.0.1:8080/v1") == nil)
        #expect(PhoneEndpointURL.validate("https://user:pass@api.openai.com/v1") == nil)
        #expect(PhoneEndpointURL.validate("https://api.openai.com/v1?api_key=abc") == nil)
        #expect(PhoneEndpointURL.validate("https://api.openai.com/v1#frag") == nil)
        #expect(PhoneEndpointURL.validate("https://api.openai.com/foo%3Fapi_key=sk-123/v1") == nil)
        #expect(PhoneEndpointURL.validate("https://api.openai.com/foo%23frag/v1") == nil)
        #expect(PhoneEndpointURL.validate("https://api.openai.com/foo%5cbar/v1") == nil)
        #expect(PhoneEndpointURL.validate("https://api.openai.com/foo%0D%0Abar/v1") == nil)
        #expect(PhoneEndpointURL.validate("https://api.openai.com/foo%20bar/v1") == nil)
        #expect(PhoneEndpointURL.validate("https://api.openai.com/foo\\bar/v1") == nil)
        #expect(PhoneEndpointURL.validate("https://api.openai.com/v2") == nil)
        #expect(PhoneEndpointURL.validate("https://api.openai.com/v1/chat/completions") == nil)
        #expect(PhoneEndpointURL.validate("https://api.openai.com/v1/../v2") == nil)
        #expect(PhoneEndpointURL.validate("ftp://api.openai.com/v1") == nil)
        #expect(PhoneEndpointURL.validate("api.openai.com/v1") == nil)
    }

    @Test func scrubRedactsRawPercentEncodedAndShortSecrets() {
        let key = "sk-abc/def+ghi=="
        let upper = "sk-abc%2Fdef%2Bghi%3D%3D"
        let lower = "sk-abc%2fdef%2bghi%3d%3d"
        let escapedSlash = "sk-abc\\/def+ghi=="
        let reply = "raw=\(key) upper=\(upper) lower=\(lower) slash=\(escapedSlash)"
        #expect(
            PhoneEndpointClient.scrub(reply, secret: key)
                == "raw=[redacted] upper=[redacted] lower=[redacted] slash=[redacted]"
        )
        #expect(PhoneEndpointClient.scrub("bad xyz value", secret: "xyz") == "bad [redacted] value")
    }

    @Test func clientBlocksHTTPBeforeReadingKeyAndHandlesOpenAIAndAnthropic() async throws {
        let keyStore = InMemoryPhoneEndpointKeyStore()
        try keyStore.saveKey("sk-secret-key-9876", for: "endpoint:openai")
        try keyStore.saveKey("sk-ant-secret-5432", for: "endpoint:anthropic")

        let httpEndpoint = PhoneLocalEndpoint(
            id: "endpoint:openai",
            name: "Insecure",
            endpointProtocol: .openai,
            baseURL: "http://api.example.com/v1",
            modelID: "gpt-4o"
        )
        let neverCalled = PhoneEndpointClient(keyStore: keyStore) { _ in
            Issue.record("HTTP request must never reach transport")
            throw URLError(.badURL)
        }
        await #expect(throws: PhoneEndpointError.invalidURL) {
            _ = try await neverCalled.send(
                endpoint: httpEndpoint,
                messages: [PhoneLocalMessage(role: .user, content: "Hello")]
            )
        }

        let openAIEndpoint = PhoneLocalEndpoint(
            id: "endpoint:openai",
            name: "OpenAI",
            endpointProtocol: .openai,
            baseURL: "https://api.openai.com/v1",
            modelID: "gpt-4o-mini"
        )
        let openAIClient = PhoneEndpointClient(keyStore: keyStore) { request in
            #expect(request.url?.absoluteString == "https://api.openai.com/v1/chat/completions")
            #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer sk-secret-key-9876")
            let body = Data(#"{"choices":[{"message":{"content":"Short answer containing sk-secret-key-9876."}}]}"#.utf8)
            let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
            return (body, response)
        }
        let openAIReply = try await openAIClient.send(
            endpoint: openAIEndpoint,
            messages: [PhoneLocalMessage(role: .user, content: "Hi")],
            systemPrompt: "Be brief."
        )
        #expect(openAIReply == "Short answer containing [redacted].")
        #expect(!openAIReply.contains("sk-secret-key-9876"))

        let anthropicEndpoint = PhoneLocalEndpoint(
            id: "endpoint:anthropic",
            name: "Anthropic",
            endpointProtocol: .anthropic,
            baseURL: "https://api.anthropic.com/v1",
            modelID: "claude-sonnet-4"
        )
        let anthropicClient = PhoneEndpointClient(keyStore: keyStore) { request in
            #expect(request.url?.absoluteString == "https://api.anthropic.com/v1/messages")
            #expect(request.value(forHTTPHeaderField: "x-api-key") == "sk-ant-secret-5432")
            #expect(request.value(forHTTPHeaderField: "anthropic-version") == PhoneEndpointClient.anthropicVersion)
            let body = Data(#"{"content":[{"type":"text","text":"Plain reply."}]}"#.utf8)
            let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
            return (body, response)
        }
        let anthropicReply = try await anthropicClient.send(
            endpoint: anthropicEndpoint,
            messages: [PhoneLocalMessage(role: .user, content: "Hi")]
        )
        #expect(anthropicReply == "Plain reply.")
    }

    @Test func clientNeverEchoesKeyInHTTPErrorsAndBlocksRedirects() async throws {
        let keyStore = InMemoryPhoneEndpointKeyStore()
        try keyStore.saveKey("sk-never-echo-1234", for: "endpoint:err")
        let endpoint = PhoneLocalEndpoint(
            id: "endpoint:err",
            name: "Test",
            endpointProtocol: .openai,
            baseURL: "https://example.com/v1",
            modelID: "model-x"
        )

        let errorClient = PhoneEndpointClient(keyStore: keyStore) { request in
            let body = Data("Invalid key sk-never-echo-1234".utf8)
            let response = HTTPURLResponse(url: request.url!, statusCode: 401, httpVersion: nil, headerFields: nil)!
            return (body, response)
        }
        do {
            _ = try await errorClient.send(
                endpoint: endpoint,
                messages: [PhoneLocalMessage(role: .user, content: "Hi")]
            )
            Issue.record("expected HTTP 401 error")
        } catch let error as PhoneEndpointError {
            #expect(error == .httpStatus(401))
            #expect(error.errorDescription?.contains("sk-never-echo-1234") == false)
        }

        let redirectClient = PhoneEndpointClient(keyStore: keyStore) { request in
            let response = HTTPURLResponse(
                url: request.url!,
                statusCode: 302,
                httpVersion: nil,
                headerFields: ["Location": "https://other.example.com/v1/chat/completions"]
            )!
            return (Data(), response)
        }
        await #expect(throws: PhoneEndpointError.redirectBlocked) {
            _ = try await redirectClient.send(
                endpoint: endpoint,
                messages: [PhoneLocalMessage(role: .user, content: "Hi")]
            )
        }

        let missingKeyClient = PhoneEndpointClient(keyStore: InMemoryPhoneEndpointKeyStore()) { _ in
            Issue.record("missing key must fail before transport")
            throw URLError(.badURL)
        }
        await #expect(throws: PhoneEndpointError.missingKey) {
            _ = try await missingKeyClient.send(
                endpoint: endpoint,
                messages: [PhoneLocalMessage(role: .user, content: "Hi")]
            )
        }
    }
}

struct AppleModelAndViewStateTests {
    @Test func appleModelFormattingAndAvailabilityMessagesAreSafe() {
        let messages = [
            PhoneLocalMessage(role: .user, content: "First question"),
            PhoneLocalMessage(role: .assistant, content: "First answer"),
            PhoneLocalMessage(role: .user, content: "   "),
            PhoneLocalMessage(role: .user, content: "Second question"),
        ]
        #expect(
            AppleModelRunner.formatPrompt(from: messages)
                == "User: First question\nAssistant: First answer\nUser: Second question"
        )
        #expect(
            AppleModelRunner.cleanTitle("“Retry timeout summary.”\nExtra line")
                == "Retry timeout summary"
        )
        #expect(AppleModelAvailability.available.isAvailable)
        #expect(AppleModelAvailability.available.message == nil)
        #expect(!AppleModelAvailability.unavailable(reason: .deviceNotEligible).isAvailable)
        #expect(
            AppleModelAvailability.unavailable(reason: .unsupportedOS).message
                == Copy.PhoneLocal.appleModelUnavailable
        )
    }

    @Test func viewStateCoversUnpairedOfflineAndCopyBannerTransitions() {
        let unpaired = PhoneLocalViewState(isPaired: false, isConnectedToMac: false)
        #expect(unpaired.showsStandaloneEntry)
        #expect(unpaired.standaloneEntryTitle == "Talk on this iPhone")
        #expect(unpaired.standaloneEntryIsOutlined)
        #expect(unpaired.copyBanner == .hidden)
        #expect(unpaired.isEmpty)
        #expect(unpaired.emptyMessage == Copy.PhoneLocal.empty)
        #expect(!unpaired.autoCopyEnabled)

        var pendingA = PhoneLocalSession(clientSessionID: "a", title: "One", updatedAt: "2026-12-26T09:00:00Z")
        pendingA.appendMessage(PhoneLocalMessage(role: .user, content: "Hi"))
        var pendingB = PhoneLocalSession(clientSessionID: "b", title: "Two", updatedAt: "2026-12-26T09:05:00Z")
        pendingB.appendMessage(PhoneLocalMessage(role: .user, content: "Hello"))
        let deleted = PhoneLocalSession(
            clientSessionID: "c",
            title: "Gone",
            updatedAt: "2026-12-26T09:10:00Z",
            messages: [PhoneLocalMessage(role: .user, content: "Removed")],
            syncState: .synced,
            deletedOnMac: true
        )

        let offline = PhoneLocalViewState(
            sessions: [pendingA, pendingB, deleted],
            isPaired: true,
            isConnectedToMac: false
        )
        #expect(offline.showsStandaloneEntry)
        #expect(offline.pendingCopyCount == 2)
        #expect(offline.copyBanner == .hidden)
        #expect(!offline.shouldAutoCopy)

        let ready = PhoneLocalViewState(
            sessions: [pendingA, pendingB, deleted],
            isPaired: true,
            isConnectedToMac: true
        )
        #expect(!ready.showsStandaloneEntry)
        #expect(
            ready.copyBanner
                == .ready(
                    count: 2,
                    message: "2 iPhone conversations ready to copy to your computer",
                    buttonTitle: "Copy to computer"
                )
        )
        #expect(!ready.shouldAutoCopy)

        let autoCopy = PhoneLocalViewState(
            sessions: [pendingA, pendingB, deleted],
            isPaired: true,
            isConnectedToMac: true,
            autoCopyEnabled: true
        )
        #expect(autoCopy.shouldAutoCopy)

        let copying = PhoneLocalViewState(
            sessions: [pendingA, pendingB],
            isPaired: true,
            isConnectedToMac: true,
            isCopying: true
        )
        #expect(copying.copyBanner == .copying(count: 2, message: "Copying 2 conversations"))

        let olderMac = PhoneLocalViewState(
            sessions: [pendingA],
            isPaired: true,
            isConnectedToMac: true,
            autoCopyEnabled: true,
            macImportUnsupported: true
        )
        #expect(olderMac.copyBanner == .olderMac(count: 1, message: Copy.PhoneLocal.olderMacCopyError))
        #expect(olderMac.statusLabel(for: pendingA) == Copy.PhoneLocal.waitingForUpdatedMac)
        #expect(!olderMac.shouldAutoCopy)

        let failed = PhoneLocalViewState(
            sessions: [pendingA],
            isPaired: true,
            isConnectedToMac: true,
            autoCopyEnabled: true,
            lastCopyError: Copy.PhoneLocal.copyFailedNote
        )
        #expect(
            failed.copyBanner
                == .failed(count: 1, message: Copy.PhoneLocal.copyFailedNote, buttonTitle: "Copy to computer")
        )
        #expect(!failed.shouldAutoCopy)
        #expect(failed.statusLabel(for: deleted) == Copy.PhoneLocal.deletedOnMac)

        // All messages synced with stale pending_sync must not show a stuck copy banner.
        let stalePending = PhoneLocalSession(
            clientSessionID: "stale",
            title: "Stale",
            messages: [PhoneLocalMessage(role: .user, content: "Done", synced: true)],
            syncState: .pendingSync
        )
        let staleState = PhoneLocalViewState(
            sessions: [stalePending],
            isPaired: true,
            isConnectedToMac: true,
            autoCopyEnabled: true
        )
        #expect(!stalePending.isPendingCopy)
        #expect(staleState.pendingCopyCount == 0)
        #expect(staleState.copyBanner == .hidden)
        #expect(!staleState.shouldAutoCopy)
        #expect(staleState.statusLabel(for: stalePending) == Copy.PhoneLocal.syncedStatus)

        // Unsynced message under local_only still displays Ready to copy.
        let localUnsynced = PhoneLocalSession(
            clientSessionID: "local-u",
            title: "Draft",
            messages: [PhoneLocalMessage(role: .user, content: "Hi", synced: false)],
            syncState: .localOnly
        )
        let localUnsyncedState = PhoneLocalViewState(
            sessions: [localUnsynced],
            isPaired: true,
            isConnectedToMac: true,
            autoCopyEnabled: true,
            lastCopyError: "   "
        )
        #expect(localUnsyncedState.statusLabel(for: localUnsynced) == Copy.PhoneLocal.pendingSyncStatus)
        #expect(
            localUnsyncedState.copyBanner
                == .ready(
                    count: 1,
                    message: "1 iPhone conversation ready to copy to your computer",
                    buttonTitle: "Copy to computer"
                )
        )
        #expect(localUnsyncedState.shouldAutoCopy)
    }

    @Test func viewStateValidatesBackendChoicesAndSendReadiness() {
        let endpointReady = PhoneLocalEndpoint(
            id: "endpoint:ok",
            name: "OpenRouter",
            endpointProtocol: .openai,
            baseURL: "https://openrouter.ai/api/v1",
            modelID: "anthropic/claude-sonnet-4"
        )
        let endpointNoKey = PhoneLocalEndpoint(
            id: "endpoint:nokey",
            name: "Anthropic",
            endpointProtocol: .anthropic,
            baseURL: "https://api.anthropic.com/v1",
            modelID: "claude-sonnet-4"
        )
        let state = PhoneLocalViewState(
            endpoints: [endpointReady, endpointNoKey],
            endpointKeyPresence: ["endpoint:ok": true, "endpoint:nokey": false],
            appleAvailability: .unavailable(reason: .deviceNotEligible),
            dailyUsageCount: 3
        )

        #expect(state.backendChoices.count == 3)
        #expect(!state.backendChoices[0].isAvailable)
        #expect(state.backendChoices[0].limitNote == Copy.PhoneLocal.appleModelLimitNote)
        #expect(state.backendChoices[1].isAvailable)
        #expect(state.backendChoices[1].subtitle == Copy.PhoneLocal.keySaved)
        #expect(state.backendChoices[1].host == "openrouter.ai")
        #expect(!state.backendChoices[2].isAvailable)
        #expect(state.backendChoices[2].subtitle == Copy.PhoneLocal.keyMissing)

        #expect(!state.canSend(draft: "Hello", selectedBackendID: PhoneLocalBackendID.appleFoundation, isGenerating: false))
        #expect(state.canSend(draft: "Hello", selectedBackendID: "endpoint:ok", isGenerating: false))
        #expect(!state.canSend(draft: "   ", selectedBackendID: "endpoint:ok", isGenerating: false))
        #expect(!state.canSend(draft: "Hello", selectedBackendID: "endpoint:ok", isGenerating: true))
        #expect(!state.canSend(draft: "Hello", selectedBackendID: "endpoint:nokey", isGenerating: false))
        #expect(state.dailyUsageLabel == "3 messages today")
    }

    @Test func phoneLocalCopyFollowsVoiceRules() {
        let samples = [
            Copy.PhoneLocal.entry,
            Copy.PhoneLocal.screenTitle,
            Copy.PhoneLocal.empty,
            Copy.PhoneLocal.appleModelName,
            Copy.PhoneLocal.appleModelShortName,
            Copy.PhoneLocal.appleModelLimitNote,
            Copy.PhoneLocal.appleModelUnavailable,
            Copy.PhoneLocal.appleModelNotEligible,
            Copy.PhoneLocal.appleModelDisabled,
            Copy.PhoneLocal.appleModelPreparing,
            Copy.PhoneLocal.appleModelEmptyReply,
            Copy.PhoneLocal.appleModelFailed,
            Copy.PhoneLocal.keyedAddressFormNote,
            Copy.PhoneLocal.keySaved,
            Copy.PhoneLocal.keyMissing,
            Copy.PhoneLocal.addressURLError,
            Copy.PhoneLocal.endpointKeyMissingError,
            Copy.PhoneLocal.endpointEmptyKeyError,
            Copy.PhoneLocal.endpointKeychainError(-25300),
            Copy.PhoneLocal.endpointEmptyReply,
            Copy.PhoneLocal.endpointBadResponse,
            Copy.PhoneLocal.endpointNetworkError,
            Copy.PhoneLocal.endpointRedirectBlocked,
            Copy.PhoneLocal.endpointHTTPStatus(401),
            Copy.PhoneLocal.endpointHTTPStatus(404),
            Copy.PhoneLocal.endpointHTTPStatus(429),
            Copy.PhoneLocal.endpointHTTPStatus(500),
            Copy.PhoneLocal.endpointUnavailable,
            Copy.PhoneLocal.copyToMacButton,
            Copy.PhoneLocal.copyToMacBanner(1),
            Copy.PhoneLocal.copyToMacBanner(2),
            Copy.PhoneLocal.copying(1),
            Copy.PhoneLocal.copying(2),
            Copy.PhoneLocal.autoCopySwitch,
            Copy.PhoneLocal.olderMacCopyError,
            Copy.PhoneLocal.waitingForUpdatedMac,
            Copy.PhoneLocal.deletedOnMac,
            Copy.PhoneLocal.syncedStatus,
            Copy.PhoneLocal.pendingSyncStatus,
            Copy.PhoneLocal.localOnlyStatus,
            Copy.PhoneLocal.copyFailedNote,
            Copy.PhoneLocal.dailyUsage(1),
            Copy.PhoneLocal.dailyUsage(3),
            Copy.PhoneLocal.importNote,
        ]

        let banned = [
            "on-device", "worker", "chat", "thread", "job", "llm", "context", "token",
            "quota", "conflict", "worktree", "helper", "server", "syncing", "land",
            "rebase", "diff", "repo", "workspace", "picture", "please", "oops", "successfully",
        ]

        for text in samples {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.contains("\u{00B7}"))
            #expect(!text.contains("|"))
            for word in banned {
                #expect(!text.localizedCaseInsensitiveContains(word), "Found banned word \(word) in: \(text)")
            }
        }
    }
}

struct PhoneLocalCopyCoordinatorAndDraftTests {
    private func makeTempFileURL() -> URL {
        FileManager.default.temporaryDirectory
            .appendingPathComponent("PhoneLocalCopyTests-\(UUID().uuidString)", isDirectory: true)
            .appendingPathComponent("sessions.json", isDirectory: false)
    }

    private func cleanup(_ fileURL: URL) {
        try? FileManager.default.removeItem(at: fileURL.deletingLastPathComponent())
    }

    @Test func copyCoordinatorGuardsMissingImportRoute404And405() async throws {
        let codes = [404, 405]
        for statusCode in codes {
            let url = makeTempFileURL()
            defer { cleanup(url) }

            let store = PhoneLocalStore(fileURL: url)
            _ = try await store.createSession(title: "Offline note", clientSessionID: "sess-1")
            _ = try await store.appendMessage(
                sessionID: "sess-1",
                role: .user,
                content: "Summarize error.",
                clientMessageID: "m-1"
            )

            let outcome = await PhoneLocalCopyCoordinator.copyPending(
                from: store,
                isPaired: true,
                isConnectedToMac: true,
                macImportUnsupported: false
            ) { _ in
                throw APIError.serverError(statusCode: statusCode, message: "Not Found")
            }

            #expect(outcome == .unsupported)
            let session = try await store.session(id: "sess-1")
            #expect(session?.syncState == .pendingSync)
            #expect(session?.messages[0].synced == false)

            let state = PhoneLocalViewState(
                sessions: session.map { [$0] } ?? [],
                isPaired: true,
                isConnectedToMac: true,
                autoCopyEnabled: true,
                macImportUnsupported: true
            )
            #expect(state.copyBanner == .olderMac(count: 1, message: Copy.PhoneLocal.olderMacCopyError))
            #expect(state.statusLabel(for: session!) == Copy.PhoneLocal.waitingForUpdatedMac)
            #expect(!state.shouldAutoCopy)
        }
    }

    @Test func copyCoordinatorHandlesTombstonesFollowUpsAndUnacknowledgedResults() async throws {
        let url = makeTempFileURL()
        defer { cleanup(url) }

        let store = PhoneLocalStore(fileURL: url)
        _ = try await store.createSession(title: "Removed", clientSessionID: "sess-del")
        _ = try await store.appendMessage(sessionID: "sess-del", role: .user, content: "One", clientMessageID: "d-1")
        _ = try await store.createSession(title: "Active", clientSessionID: "sess-ok")
        _ = try await store.appendMessage(sessionID: "sess-ok", role: .user, content: "Two", clientMessageID: "o-1")
        _ = try await store.createSession(title: "Unknown", clientSessionID: "sess-unk")
        _ = try await store.appendMessage(sessionID: "sess-unk", role: .user, content: "Three", clientMessageID: "u-1")

        let outcome = await PhoneLocalCopyCoordinator.copyPending(
            from: store,
            isPaired: true,
            isConnectedToMac: true,
            macImportUnsupported: false
        ) { _ in
            // Follow-up appended while the import request is in flight stays pending_sync.
            _ = try await store.appendMessage(
                sessionID: "sess-ok",
                role: .user,
                content: "Follow-up",
                clientMessageID: "o-2"
            )
            return PhoneImportResponse(imported: [
                PhoneImportResult(clientSessionID: "sess-del", sessionID: nil, status: .deleted, messagesAdded: 0),
                PhoneImportResult(clientSessionID: "sess-ok", sessionID: "mac-ok", status: .created, messagesAdded: 1),
                PhoneImportResult(clientSessionID: "sess-unk", sessionID: nil, status: .unknown, messagesAdded: 0),
            ])
        }

        #expect(
            outcome
                == .copied(
                    addedSessions: 1,
                    updatedSessions: 0,
                    deletedTombstones: 1,
                    partialError: Copy.PhoneLocal.copyFailedNote
                )
        )

        let deleted = try await store.session(id: "sess-del")
        #expect(deleted?.deletedOnMac == true)
        #expect(deleted?.isPendingCopy == false)

        let active = try await store.session(id: "sess-ok")
        #expect(active?.remoteSessionID == "mac-ok")
        #expect(active?.syncState == .pendingSync)
        #expect(active?.messages.map(\.synced) == [true, false])

        let unknown = try await store.session(id: "sess-unk")
        #expect(unknown?.syncState == .pendingSync)
        #expect(unknown?.messages[0].synced == false)

        let all = try await store.allSessions()
        let viewState = PhoneLocalViewState(
            sessions: all,
            isPaired: true,
            isConnectedToMac: true,
            autoCopyEnabled: true,
            lastCopyError: Copy.PhoneLocal.copyFailedNote
        )
        #expect(!viewState.shouldAutoCopy)
    }

    @Test func copyCoordinatorDropsResponseWhenPairingChangesInFlight() async throws {
        let url = makeTempFileURL()
        defer { cleanup(url) }

        let store = PhoneLocalStore(fileURL: url)
        _ = try await store.createSession(title: "Switch", clientSessionID: "sess-switch")
        _ = try await store.appendMessage(sessionID: "sess-switch", role: .user, content: "Keep", clientMessageID: "m-1")

        let outcome = await PhoneLocalCopyCoordinator.copyPending(
            from: store,
            isPaired: true,
            isConnectedToMac: true,
            macImportUnsupported: false,
            isStillCurrent: { false }
        ) { _ in
            PhoneImportResponse(imported: [
                PhoneImportResult(clientSessionID: "sess-switch", sessionID: nil, status: .deleted, messagesAdded: 0),
            ])
        }

        #expect(outcome == .cancelled)
        let after = try await store.session(id: "sess-switch")
        #expect(after?.deletedOnMac == false)
        #expect(after?.syncState == .pendingSync)
        #expect(after?.messages[0].synced == false)
    }

    @Test func copyCoordinatorSkipsWhenOfflineUnpairedOrUnsupported() async throws {
        let url = makeTempFileURL()
        defer { cleanup(url) }

        let store = PhoneLocalStore(fileURL: url)
        _ = try await store.createSession(title: "Pending", clientSessionID: "sess-p")
        _ = try await store.appendMessage(sessionID: "sess-p", role: .user, content: "Hi", clientMessageID: "m-1")

        let checks: [(Bool, Bool, Bool)] = [
            (false, false, false),
            (true, false, false),
            (true, true, true),
        ]
        for (paired, connected, unsupported) in checks {
            let outcome = await PhoneLocalCopyCoordinator.copyPending(
                from: store,
                isPaired: paired,
                isConnectedToMac: connected,
                macImportUnsupported: unsupported
            ) { _ in
                Issue.record("Must not hit import-phone when guarded")
                throw URLError(.badURL)
            }
            #expect(outcome == .nothingPending)
        }
    }

    @Test func endpointDraftValidatesFieldsAndRedactsKey() {
        let secret = "sk-draft-secret-9999"
        let newDraft = PhoneEndpointDraft(
            name: "  OpenRouter  ",
            endpointProtocol: .openai,
            baseURL: "https://openrouter.ai/api/v1/",
            modelID: "  anthropic/claude-sonnet-4  ",
            apiKey: "  \(secret)  ",
            hasExistingKey: false
        )
        #expect(!newDraft.description.contains(secret))
        #expect(!newDraft.debugDescription.contains(secret))

        let validated = newDraft.validate(newID: "endpoint:fixed")
        guard case let .success(ok) = validated else {
            Issue.record("Expected valid draft")
            return
        }
        #expect(ok.endpoint.id == "endpoint:fixed")
        #expect(ok.endpoint.name == "OpenRouter")
        #expect(ok.endpoint.baseURL == "https://openrouter.ai/api/v1")
        #expect(ok.endpoint.modelID == "anthropic/claude-sonnet-4")
        #expect(ok.newKey == secret)

        #expect(PhoneEndpointDraft(name: " ", endpointProtocol: .openai, baseURL: "https://example.com/v1", modelID: "m", apiKey: secret).validate() == .failure(.emptyName))
        #expect(PhoneEndpointDraft(name: "Bad", endpointProtocol: .openai, baseURL: "http://example.com/v1", modelID: "m", apiKey: secret).validate() == .failure(.invalidURL))
        #expect(PhoneEndpointDraft(name: "Bad", endpointProtocol: .openai, baseURL: "https://example.com/v1?api_key=\(secret)", modelID: "m", apiKey: secret).validate() == .failure(.invalidURL))
        #expect(PhoneEndpointDraft(name: "Bad", endpointProtocol: .openai, baseURL: "https://example.com/v1", modelID: " ", apiKey: secret).validate() == .failure(.emptyModel))
        #expect(PhoneEndpointDraft(name: "New", endpointProtocol: .openai, baseURL: "https://example.com/v1", modelID: "m", apiKey: " ").validate() == .failure(.missingKey))

        let editKeepKey = PhoneEndpointDraft(
            id: "endpoint:keep",
            name: "Anthropic",
            endpointProtocol: .anthropic,
            baseURL: "https://api.anthropic.com/v1",
            modelID: "claude-sonnet-4",
            apiKey: "",
            hasExistingKey: true
        )
        guard case let .success(edited) = editKeepKey.validate() else {
            Issue.record("Expected editing with existing key and blank input to succeed")
            return
        }
        #expect(edited.endpoint.id == "endpoint:keep")
        #expect(edited.newKey == nil)

        let fallbackApple = PhoneLocalCopyCoordinator.defaultBackendID(
            appleAvailability: .unavailable(reason: .unsupportedOS),
            endpoints: [ok.endpoint],
            keyPresence: [ok.endpoint.id: false]
        )
        #expect(fallbackApple == PhoneLocalBackendID.appleFoundation)

        let fallbackEndpoint = PhoneLocalCopyCoordinator.defaultBackendID(
            appleAvailability: .unavailable(reason: .unsupportedOS),
            endpoints: [ok.endpoint],
            keyPresence: [ok.endpoint.id: true]
        )
        #expect(fallbackEndpoint == ok.endpoint.id)
    }

    @Test func phoneLocalExtraCopyFollowsVoiceRules() {
        let samples = [
            PhoneLocalExtraCopy.start,
            PhoneLocalExtraCopy.newConversation,
            PhoneLocalExtraCopy.askPrompt,
            PhoneLocalExtraCopy.send,
            PhoneLocalExtraCopy.stop,
            PhoneLocalExtraCopy.thinking,
            PhoneLocalExtraCopy.you,
            PhoneLocalExtraCopy.addresses,
            PhoneLocalExtraCopy.manageAddresses,
            PhoneLocalExtraCopy.addAddress,
            PhoneLocalExtraCopy.editAddress,
            PhoneLocalExtraCopy.save,
            PhoneLocalExtraCopy.saving,
            PhoneLocalExtraCopy.cancel,
            PhoneLocalExtraCopy.done,
            PhoneLocalExtraCopy.delete,
            PhoneLocalExtraCopy.deleteConversationTitle,
            PhoneLocalExtraCopy.deleteConversationLocalNote,
            PhoneLocalExtraCopy.deleteConversationSyncedNote,
            PhoneLocalExtraCopy.deleteAddressTitle,
            PhoneLocalExtraCopy.deleteAddressNote,
            PhoneLocalExtraCopy.chooseModel,
            PhoneLocalExtraCopy.appleSection,
            PhoneLocalExtraCopy.addressesSection,
            PhoneLocalExtraCopy.noAddressesYet,
            PhoneLocalExtraCopy.copySection,
            PhoneLocalExtraCopy.nameLabel,
            PhoneLocalExtraCopy.namePlaceholder,
            PhoneLocalExtraCopy.formatLabel,
            PhoneLocalExtraCopy.urlLabel,
            PhoneLocalExtraCopy.urlPlaceholder,
            PhoneLocalExtraCopy.modelLabel,
            PhoneLocalExtraCopy.modelPlaceholder,
            PhoneLocalExtraCopy.keyLabel,
            PhoneLocalExtraCopy.keyNewPlaceholder,
            PhoneLocalExtraCopy.keyKeepPlaceholder,
            PhoneLocalExtraCopy.removeSavedKey,
            PhoneLocalExtraCopy.deletedOnMacNote,
            PhoneLocalExtraCopy.modelFixedNote,
            PhoneLocalExtraCopy.keyInMessageWarning,
            PhoneLocalExtraCopy.sendAnyway,
            PhoneLocalExtraCopy.dismiss,
            PhoneLocalExtraCopy.open,
            PhoneLocalExtraCopy.messageLabel,
            PhoneLocalExtraCopy.addressesSummary(count: 0, usage: 0),
            PhoneLocalExtraCopy.addressesSummary(count: 0, usage: 2),
            PhoneLocalExtraCopy.addressesSummary(count: 1, usage: 0),
            PhoneLocalExtraCopy.addressesSummary(count: 2, usage: 3),
            PhoneLocalExtraCopy.endpointRowNote(protocolName: "OpenAI", host: "openrouter.ai", modelID: "gpt-4o-mini"),
        ]

        let banned = [
            "on-device", "worker", "chat", "thread", "job", "llm", "context", "token",
            "quota", "conflict", "worktree", "helper", "server", "syncing", "land",
            "rebase", "diff", "repo", "workspace", "picture", "please", "oops", "successfully",
        ]

        for text in samples {
            #expect(!text.isEmpty)
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.contains("\u{00B7}"))
            #expect(!text.contains("|"))
            for word in banned {
                #expect(!text.localizedCaseInsensitiveContains(word), "Found banned word \(word) in: \(text)")
            }
        }
    }
}
