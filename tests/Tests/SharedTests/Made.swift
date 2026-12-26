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

    static func model(
        _ id: String = "m1",
        name: String? = nil,
        state: String = "ready",
        line: String? = nil,
        _ more: [String: Any] = [:]
    ) throws -> ModelInfo {
        var all: [String: Any] = [
            "id": id,
            "display_name": name ?? id,
            "state": state,
            "loaded": state == "loaded",
            "fits_in_memory": state != "too_large",
        ]
        if let line { all["line"] = line }
        all.merge(more) { $1 }
        return try decode(ModelInfo.self, all)
    }

    /// Only the ten fields an older helper sent before built-in model management.
    static func oldModel(
        _ id: String = "m1",
        name: String? = nil,
        loaded: Bool = false,
        fits: Bool = true,
        _ more: [String: Any] = [:]
    ) throws -> ModelInfo {
        var all: [String: Any] = [
            "id": id,
            "display_name": name ?? id,
            "architecture": "qwen2",
            "params_label": "30B",
            "quant_format": "MLX",
            "size_bytes": 18_000_000_000,
            "loaded": loaded,
            "is_abliterated": false,
            "is_vision": false,
            "fits_in_memory": fits,
        ]
        all.merge(more) { $1 }
        return try decode(ModelInfo.self, all)
    }

    static func download(
        _ id: String = "d1",
        repo: String = "org/model",
        name: String = "Model",
        state: String = "running",
        _ more: [String: Any] = [:]
    ) throws -> ModelDownload {
        var all: [String: Any] = [
            "id": id,
            "repo": repo,
            "variant": "4bit",
            "display_name": name,
            "state": state,
            "line": state == "paused" ? "Download paused" : "Downloading, 1.0 of 10.0 GB",
            "done_bytes": 1_000_000_000,
            "total_bytes": 10_000_000_000,
            "progress": 0.1,
        ]
        all.merge(more) { $1 }
        return try decode(ModelDownload.self, all)
    }

    static func offer(
        _ repo: String = "org/model",
        name: String = "Model",
        _ more: [String: Any] = [:]
    ) throws -> ModelOffer {
        var all: [String: Any] = [
            "repo": repo,
            "display_name": name,
            "publisher": String(repo.split(separator: "/").first ?? "org"),
            "architecture": "qwen3",
            "params_label": "30B",
            "engine": "mlx",
            "variant": "4bit",
            "quant_format": "4-bit",
            "size_bytes": 17_000_000_000,
            "fit": "yes",
            "have": "no",
        ]
        all.merge(more) { $1 }
        return try decode(ModelOffer.self, all)
    }

    static func status(_ more: [String: Any] = [:]) throws -> ServerStatus {
        var all: [String: Any] = [
            "hostname": "Studio",
            "lm_studio_online": true,
            "loaded_models": [],
            "default_workspace": "/Users/sam/Developer",
            "memory_total_gb": 64.0,
            "memory_used_gb": 30.0,
            "memory_available_gb": 34.0,
            "swap_used_gb": 0.0,
        ]
        all.merge(more) { $1 }
        return try decode(ServerStatus.self, all)
    }
}
