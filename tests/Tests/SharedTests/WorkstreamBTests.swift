import Combine
import Foundation
import Testing
@testable import Shared

@MainActor
struct WorkstreamBTests {
    private static func makeSocket() -> SessionSocket {
        let config = ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:1", token: "t")
        return SessionSocket(sessionID: "s1", apiClient: APIClient(config: config))
    }

    @Test func providerMarkUsesExactProviderIDs() {
        #expect(ProviderMark.canonicalID(for: "antigravity") == "antigravity")
        #expect(ProviderMark.canonicalID(for: "agy") == "antigravity")
        #expect(ProviderMark.canonicalID(for: "claude") == "claude")
        #expect(ProviderMark.canonicalID(for: "claude-code") == "claude")
        #expect(ProviderMark.canonicalID(for: "anthropic") == "claude")
        #expect(ProviderMark.canonicalID(for: "codex") == "codex")
        #expect(ProviderMark.canonicalID(for: "local") == "local")
        #expect(ProviderMark.canonicalID(for: "mlx-qwen") == "local")
        #expect(ProviderMark.canonicalID(for: "llama-cpp") == "local")

        // Custom endpoints containing vendor/model substrings must not be mislabeled.
        #expect(ProviderMark.canonicalID(for: "my-gemini-proxy") == "my-gemini-proxy")
        #expect(ProviderMark.canonicalID(for: "custom-gpt-4") == "custom-gpt-4")
        #expect(ProviderMark.canonicalID(for: "openai-compatible") == "openai-compatible")
        #expect(ProviderMark.displayName(for: "my-gemini-proxy") == "my-gemini-proxy")
        #expect(ProviderMark.displayName(for: "custom-gpt-4") == "custom-gpt-4")
        #expect(ProviderMark.displayName(for: "openai-compatible") == "openai-compatible")
        #expect(ProviderMark.displayName(for: "antigravity") == "Antigravity")
        #expect(ProviderMark.displayName(for: "codex") == "Codex")
        #expect(ProviderMark.displayName(for: "claude") == "Claude Code")
    }

    @Test func toolCallParsedArgumentsCachesValidJSONAndSkipsInvalidOrHugePayloads() {
        let json = #"{"agent":"reviewer","task":"Inspect diff","count":2}"#
        let call = ToolCallItem(id: "t1", name: "helper", argumentsJSON: json, status: .completed)
        let first = call.parsedArguments
        let second = call.parsedArguments
        #expect(first["agent"] as? String == "reviewer")
        #expect(second["task"] as? String == "Inspect diff")
        #expect(second["count"] as? Int == 2)

        let invalid = ToolCallItem(id: "t2", name: "helper", argumentsJSON: "{bad", status: .completed)
        #expect(invalid.parsedArguments.isEmpty)

        let hugeValue = String(repeating: "x", count: 70_000)
        let huge = ToolCallItem(
            id: "t3",
            name: "other",
            argumentsJSON: #"{"blob":"\#(hugeValue)"}"#,
            status: .completed
        )
        #expect((huge.parsedArguments["blob"] as? String)?.count == 70_000)
    }

    @Test func codeTextColoredCachesAndInvalidatesOnThemeChange() {
        let store = ColorStore.shared
        let saved = store.settings
        defer { store.settings = saved }

        let lang = CodeLanguage.named("swift")
        let snippet = "let answer = 42 // comment"
        let first = CodeText.colored(snippet, lang)
        let second = CodeText.colored(snippet, lang)
        #expect(first == second)

        let themeBefore = CodeText.themeKey
        var next = saved
        next.accent = saved.accent == .indigo ? .amber : .indigo
        next.background = saved.background == .night ? .slate : .night
        store.settings = next
        let themeAfter = CodeText.themeKey
        #expect(themeBefore != themeAfter)
        let third = CodeText.colored(snippet, lang)
        #expect(String(third.characters) == snippet)
    }

    @Test func fileDiffCacheHasBoundedCostLimit() {
        #expect(FileDiff.cacheTotalCostLimit == 16 * 1024 * 1024)
        let diff = "@@ -1,1 +1,1 @@\n-old\n+new\n"
        #expect(FileDiff.cached(diff) == FileDiff.cached(diff))
    }

    @Test func sessionSocketFlushAppendsInPlaceAndPublishesOnce() throws {
        let socket = Self.makeSocket()
        let msgJSON = #"{"type":"message_created","message":{"id":"m1","session_id":"s1","role":"assistant","content":"","tool_calls":[{"id":"c1","name":"run_command","arguments":"{\"command\":\"ls\"}","status":"running"}]}}"#
        socket.handleIncomingData(Data(msgJSON.utf8))

        var changeCount = 0
        let cancellable = socket.objectWillChange.sink { changeCount += 1 }
        defer { cancellable.cancel() }

        let events = [
            #"{"type":"reasoning_delta","message_id":"m1","delta":"Think "}"#,
            #"{"type":"reasoning_delta","message_id":"m1","delta":"more."}"#,
            #"{"type":"content_delta","message_id":"m1","delta":"Hello "}"#,
            #"{"type":"content_delta","message_id":"m1","delta":"world!"}"#,
            #"{"type":"tool_output_delta","message_id":"m1","tool_call_id":"c1","delta":"line 1\n"}"#,
            #"{"type":"tool_output_delta","message_id":"m1","tool_call_id":"c1","delta":"line 2\n"}"#,
        ]
        for event in events {
            socket.handleIncomingData(Data(event.utf8))
        }
        let revBefore = socket.streamRevision
        changeCount = 0

        socket.flushPendingDeltas()

        #expect(socket.streamRevision == revBefore + 1)
        #expect(changeCount == 1)
        #expect(socket.messages.count == 1)
        #expect(socket.messages[0].reasoningContent == "Think more.")
        #expect(socket.messages[0].content == "Hello world!")
        #expect(socket.messages[0].toolCalls[0].output == "line 1\nline 2\n")
    }

    @Test func sessionSocketTruncatesToolOutputSafelyOnUTF8Boundaries() {
        let socket = Self.makeSocket()
        let msgJSON = #"{"type":"message_created","message":{"id":"m1","session_id":"s1","role":"assistant","content":"","tool_calls":[{"id":"c1","name":"run_command","arguments":"{}","status":"running"}]}}"#
        socket.handleIncomingData(Data(msgJSON.utf8))

        let prefix = String(repeating: "a", count: 131_070)
        let delta = prefix + "🚀tail"
        let encoded = try! JSONSerialization.data(withJSONObject: [
            "type": "tool_output_delta",
            "message_id": "m1",
            "tool_call_id": "c1",
            "delta": delta,
        ])
        socket.handleIncomingData(encoded)
        socket.flushPendingDeltas()

        let output = socket.messages[0].toolCalls[0].output ?? ""
        #expect(output.hasPrefix(prefix))
        #expect(output.hasSuffix(Copy.Socket.outputShortened))
        #expect(!output.contains("\u{FFFD}"))

        #expect(SessionSocket.utf8Prefix("a🚀b", maxBytes: 2) == "a")
        #expect(SessionSocket.utf8Prefix("a🚀b", maxBytes: 5) == "a🚀")
    }

    @Test func reconnectBackoffUsesPlusMinusTwentyFivePercentJitter() {
        #expect(SessionSocket.jitteredBackoff(attempt: 1, randomFactor: 0.75) == 0.75)
        #expect(SessionSocket.jitteredBackoff(attempt: 1, randomFactor: 1.25) == 1.25)
        #expect(SessionSocket.jitteredBackoff(attempt: 10, cap: 15.0, randomFactor: 0.75) == 11.25)
        #expect(SessionSocket.jitteredBackoff(attempt: 10, cap: 15.0, randomFactor: 1.25) == 18.75)
        for attempt in 1...8 {
            let base = min(pow(2.0, Double(attempt - 1)), 15.0)
            let delay = SessionSocket.jitteredBackoff(attempt: attempt)
            #expect(delay >= base * 0.75)
            #expect(delay <= base * 1.25)
        }
    }
}
