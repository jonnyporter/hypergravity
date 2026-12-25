import Foundation
@testable import Shared

/// Things as the Mac sends them. Only what a test is about has to be said.
enum Made {
    /// Every case of the table in docs/plan/engine.md, by name.
    static let works: [String: Work] = {
        let url = Bundle.module.url(forResource: "works", withExtension: "json")!
        return try! JSONDecoder().decode([String: Work].self, from: Data(contentsOf: url))
    }()

    static func work(_ name: String) -> Work { works[name]! }

    static func work(_ state: String, _ why: String, _ line: String = "", _ more: [String: Any] = [:]) throws -> Work {
        var all: [String: Any] = ["state": state, "why": why, "line": line]
        all.merge(more) { $1 }
        return try decode(Work.self, all)
    }

    static func session(_ id: String = "s1", work: Work? = nil, updated: String = "2026-12-25T12:00:00Z", with more: [String: Any] = [:]) throws -> SessionSummary {
        var all: [String: Any] = [
            "id": id, "title": id, "model_id": "m", "workspace_path": "/Users/sam/Developer/fieldnotes", "mode": "agent",
            "reasoning_effort": "medium", "context_length": 32768, "auto_approve": false, "status": "idle",
            "created_at": updated, "updated_at": updated, "message_count": 2,
        ]
        all.merge(more) { $1 }
        var session = try decode(SessionSummary.self, all)
        session.work = work
        return session
    }

    static func command(_ command: String, id: String = "a1", sandboxed: Bool? = true) -> ApprovalRequest {
        ApprovalRequest(
            id: id, sessionID: "s1", toolCallID: "t1", toolName: "run_command", summary: "", argumentsJSON: "{}", diffPreview: nil,
            command: command, sandboxed: sandboxed, createdAt: ""
        )
    }

    static func edit(_ path: String = "importer.py", id: String = "a1", lines: Int = 3) -> ApprovalRequest {
        let diff = "--- a/\(path)\n+++ b/\(path)\n@@ -1,1 +1,\(lines + 1) @@\n one\n" + (0..<lines).map { "+line \($0)" }.joined(separator: "\n")
        return ApprovalRequest(
            id: id, sessionID: "s1", toolCallID: "t1", toolName: "edit_file", summary: "", argumentsJSON: "{\"path\": \"\(path)\"}",
            diffPreview: diff, command: nil, sandboxed: nil, createdAt: ""
        )
    }

    static func question(_ text: String = "Which date format should it use?", options: [String] = ["ISO 8601", " ", "Day first"]) -> UserQuestion {
        UserQuestion(id: "q1", sessionID: "s1", toolCallID: "t1", question: text, options: options)
    }

    static func ending(_ outcome: RunOutcome = .completed) -> RunState {
        .ended(RunEnding(run: LastRun(outcome: outcome), steps: [], updatedAt: "2026-12-25T12:00:00Z"))
    }

    static func decode<T: Decodable>(_ type: T.Type, _ fields: [String: Any]) throws -> T {
        try JSONDecoder().decode(type, from: JSONSerialization.data(withJSONObject: fields))
    }
}
