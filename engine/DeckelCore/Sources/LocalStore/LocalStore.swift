import Foundation
import SQLite3
import DeckelModel

private let SQLITE_TRANSIENT = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

public actor LocalStore {
    public nonisolated let baseDirectoryURL: URL
    public let databaseURL: URL
    public let vaultDirectoryURL: URL
    public nonisolated let logsDirectoryURL: URL
    public let quarantineDirectoryURL: URL

    /// Only this actor uses it. `deinit` may close it, because then nobody else has the actor any more.
    nonisolated(unsafe) private var db: OpaquePointer?
    private let encoder: JSONEncoder
    private let decoder: JSONDecoder

    /// `DECKEL_STORE_DIR` keeps a second copy of the app apart, as it does for the command line.
    public static func defaultBaseDirectory() -> URL {
        if let path = ProcessInfo.processInfo.environment["DECKEL_STORE_DIR"], !path.isEmpty {
            return URL(fileURLWithPath: path, isDirectory: true)
        }
        let appSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support")
        return appSupport.appendingPathComponent("Oovra/Deckel", isDirectory: true)
    }

    public init(baseDirectoryURL: URL? = nil) throws {
        let root = baseDirectoryURL ?? Self.defaultBaseDirectory()
        self.baseDirectoryURL = root
        self.databaseURL = root.appendingPathComponent("deckel.sqlite")
        self.vaultDirectoryURL = root.appendingPathComponent("Vault", isDirectory: true)
        self.logsDirectoryURL = root.appendingPathComponent("GateLogs", isDirectory: true)
        self.quarantineDirectoryURL = root.appendingPathComponent("Quarantine", isDirectory: true)

        let enc = JSONEncoder()
        enc.dateEncodingStrategy = .iso8601
        self.encoder = enc

        let dec = JSONDecoder()
        dec.dateDecodingStrategy = .iso8601
        self.decoder = dec

        let fm = FileManager.default
        try fm.createDirectory(at: root, withIntermediateDirectories: true)
        try fm.createDirectory(at: vaultDirectoryURL, withIntermediateDirectories: true)
        try fm.createDirectory(at: logsDirectoryURL, withIntermediateDirectories: true)
        try fm.createDirectory(at: quarantineDirectoryURL, withIntermediateDirectories: true)

        var handle: OpaquePointer?
        let rc = sqlite3_open_v2(
            databaseURL.path,
            &handle,
            SQLITE_OPEN_CREATE | SQLITE_OPEN_READWRITE | SQLITE_OPEN_FULLMUTEX,
            nil
        )
        guard rc == SQLITE_OK, let handle else {
            let msg = handle.flatMap { String(cString: sqlite3_errmsg($0)) } ?? "sqlite3_open failed"
            if let handle { sqlite3_close(handle) }
            throw DeckelError.databaseError(msg)
        }
        self.db = handle
        // The app, the CLI and MCP servers of several agents can use the store at the same moment.
        sqlite3_busy_timeout(handle, 10_000)
        try Self.configureAndMigrate(db: handle)
    }

    deinit {
        if let db {
            sqlite3_close(db)
        }
    }

    private static func configureAndMigrate(db: OpaquePointer) throws {
        let statements = [
            "PRAGMA journal_mode=WAL;",
            "PRAGMA synchronous=FULL;",
            "PRAGMA foreign_keys=ON;",
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                updated_at REAL NOT NULL
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS checkpoints (
                id TEXT PRIMARY KEY,
                worktree_id TEXT NOT NULL,
                created_at REAL NOT NULL,
                is_pinned INTEGER NOT NULL DEFAULT 0,
                is_safety INTEGER NOT NULL DEFAULT 0,
                payload TEXT NOT NULL
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_checkpoints_worktree ON checkpoints(worktree_id, created_at DESC);",
            """
            CREATE TABLE IF NOT EXISTS approvals (
                id TEXT PRIMARY KEY,
                worktree_id TEXT NOT NULL,
                path TEXT NOT NULL,
                layer TEXT NOT NULL,
                old_blob TEXT NOT NULL,
                new_blob TEXT NOT NULL,
                hunk_hash TEXT NOT NULL,
                approved_at REAL NOT NULL
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_approvals_worktree ON approvals(worktree_id);",
            """
            CREATE TABLE IF NOT EXISTS gate_specs (
                id TEXT PRIMARY KEY,
                workspace_path TEXT NOT NULL,
                payload TEXT NOT NULL
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_gate_specs_ws ON gate_specs(workspace_path);",
            """
            CREATE TABLE IF NOT EXISTS gate_runs (
                id TEXT PRIMARY KEY,
                worktree_id TEXT NOT NULL,
                gate_id TEXT NOT NULL,
                started_at REAL NOT NULL,
                payload TEXT NOT NULL
            );
            """,
            "CREATE INDEX IF NOT EXISTS idx_gate_runs_ws ON gate_runs(worktree_id, started_at DESC);",
            """
            CREATE TABLE IF NOT EXISTS restore_journal (
                id TEXT PRIMARY KEY,
                worktree_id TEXT NOT NULL,
                target_checkpoint_id TEXT NOT NULL,
                safety_checkpoint_id TEXT NOT NULL,
                state TEXT NOT NULL,
                created_at REAL NOT NULL,
                detail TEXT NOT NULL
            );
            """,
        ]

        for sql in statements {
            var errMsg: UnsafeMutablePointer<CChar>?
            var rc = sqlite3_exec(db, sql, nil, nil, &errMsg)
            // Switching to WAL reports "busy" at once, without waiting for the busy timeout.
            for _ in 0..<200 where rc == SQLITE_BUSY {
                sqlite3_free(errMsg)
                errMsg = nil
                usleep(50_000)
                rc = sqlite3_exec(db, sql, nil, nil, &errMsg)
            }
            if rc != SQLITE_OK {
                let message = errMsg.map { String(cString: $0) } ?? "SQLite error \(rc)"
                if let errMsg { sqlite3_free(errMsg) }
                throw DeckelError.databaseError(message)
            }
        }
    }

    // MARK: - Settings

    public func loadSettings() throws -> DeckelSettings {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql = "SELECT payload FROM settings WHERE key = 'app_settings' LIMIT 1;"
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }

        let step = sqlite3_step(stmt)
        // A failed read is not the same as no settings yet: the default would scan folders nobody asked for.
        guard step == SQLITE_ROW || step == SQLITE_DONE else { throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db))) }
        if step == SQLITE_ROW, let cStr = sqlite3_column_text(stmt, 0) {
            let data = Data(String(cString: cStr).utf8)
            if let decoded = try? decoder.decode(DeckelSettings.self, from: data) {
                return decoded
            }
        }
        return DeckelSettings.defaultSettings()
    }

    public func saveSettings(_ settings: DeckelSettings) throws {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let data = try encoder.encode(settings)
        guard let json = String(data: data, encoding: .utf8) else {
            throw DeckelError.databaseError("Failed to encode settings JSON")
        }

        let sql = "INSERT OR REPLACE INTO settings (key, payload, updated_at) VALUES ('app_settings', ?, ?);"
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }

        sqlite3_bind_text(stmt, 1, json, -1, SQLITE_TRANSIENT)
        sqlite3_bind_double(stmt, 2, Date().timeIntervalSince1970)

        guard sqlite3_step(stmt) == SQLITE_DONE else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
    }

    // MARK: - Checkpoints

    public func saveCheckpoint(_ checkpoint: Checkpoint) throws {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let data = try encoder.encode(checkpoint)
        guard let json = String(data: data, encoding: .utf8) else {
            throw DeckelError.databaseError("Failed to encode checkpoint JSON")
        }

        let sql = """
        INSERT OR REPLACE INTO checkpoints (id, worktree_id, created_at, is_pinned, is_safety, payload)
        VALUES (?, ?, ?, ?, ?, ?);
        """
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }

        sqlite3_bind_text(stmt, 1, checkpoint.id.uuidString, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 2, checkpoint.worktreeID, -1, SQLITE_TRANSIENT)
        sqlite3_bind_double(stmt, 3, checkpoint.createdAt.timeIntervalSince1970)
        sqlite3_bind_int(stmt, 4, checkpoint.isPinned ? 1 : 0)
        sqlite3_bind_int(stmt, 5, checkpoint.isSafetyBackup ? 1 : 0)
        sqlite3_bind_text(stmt, 6, json, -1, SQLITE_TRANSIENT)

        guard sqlite3_step(stmt) == SQLITE_DONE else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
    }

    public func listCheckpoints(worktreeID: String? = nil, limit: Int = 200) throws -> [Checkpoint] {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql: String
        if worktreeID != nil {
            sql = "SELECT payload FROM checkpoints WHERE worktree_id = ? ORDER BY created_at DESC LIMIT ?;"
        } else {
            sql = "SELECT payload FROM checkpoints ORDER BY created_at DESC LIMIT ?;"
        }
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }

        if let worktreeID {
            sqlite3_bind_text(stmt, 1, worktreeID, -1, SQLITE_TRANSIENT)
            sqlite3_bind_int64(stmt, 2, Int64(limit))
        } else {
            sqlite3_bind_int64(stmt, 1, Int64(limit))
        }

        var items: [Checkpoint] = []
        while sqlite3_step(stmt) == SQLITE_ROW {
            if let cStr = sqlite3_column_text(stmt, 0) {
                let data = Data(String(cString: cStr).utf8)
                if let cp = try? decoder.decode(Checkpoint.self, from: data) {
                    items.append(cp)
                }
            }
        }
        return items
    }

    public func deleteCheckpoint(id: UUID) throws {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql = "DELETE FROM checkpoints WHERE id = ?;"
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, id.uuidString, -1, SQLITE_TRANSIENT)
        guard sqlite3_step(stmt) == SQLITE_DONE else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
    }

    // MARK: - Approvals (Blob-Hash-Bound)

    public func saveApproval(_ approval: Approval) throws {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql = """
        INSERT OR REPLACE INTO approvals
        (id, worktree_id, path, layer, old_blob, new_blob, hunk_hash, approved_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }

        sqlite3_bind_text(stmt, 1, approval.id, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 2, approval.worktreeID, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 3, approval.path, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 4, approval.layer.rawValue, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 5, approval.oldBlobOID, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 6, approval.newBlobOID, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 7, approval.hunkHash, -1, SQLITE_TRANSIENT)
        sqlite3_bind_double(stmt, 8, approval.approvedAt.timeIntervalSince1970)

        guard sqlite3_step(stmt) == SQLITE_DONE else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
    }

    public func deleteApproval(id: String) throws {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql = "DELETE FROM approvals WHERE id = ?;"
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, id, -1, SQLITE_TRANSIENT)
        guard sqlite3_step(stmt) == SQLITE_DONE else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
    }

    public func listApprovals(worktreeID: String) throws -> [Approval] {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql = """
        SELECT worktree_id, path, layer, old_blob, new_blob, hunk_hash, approved_at
        FROM approvals WHERE worktree_id = ?;
        """
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, worktreeID, -1, SQLITE_TRANSIENT)

        var list: [Approval] = []
        while sqlite3_step(stmt) == SQLITE_ROW {
            guard let wsC = sqlite3_column_text(stmt, 0),
                  let pathC = sqlite3_column_text(stmt, 1),
                  let layerC = sqlite3_column_text(stmt, 2),
                  let oldC = sqlite3_column_text(stmt, 3),
                  let newC = sqlite3_column_text(stmt, 4),
                  let hashC = sqlite3_column_text(stmt, 5) else { continue }
            let layer = DiffLayer(rawValue: String(cString: layerC)) ?? .working
            let date = Date(timeIntervalSince1970: sqlite3_column_double(stmt, 6))
            list.append(Approval(
                worktreeID: String(cString: wsC),
                path: String(cString: pathC),
                layer: layer,
                oldBlobOID: String(cString: oldC),
                newBlobOID: String(cString: newC),
                hunkHash: String(cString: hashC),
                approvedAt: date
            ))
        }
        return list
    }

    // MARK: - Gate Specs & Runs

    public func saveGateSpec(_ spec: GateSpec) throws {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let data = try encoder.encode(spec)
        guard let json = String(data: data, encoding: .utf8) else {
            throw DeckelError.databaseError("Failed to encode GateSpec")
        }
        let sql = "INSERT OR REPLACE INTO gate_specs (id, workspace_path, payload) VALUES (?, ?, ?);"
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, spec.id.uuidString, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 2, spec.workspacePath, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 3, json, -1, SQLITE_TRANSIENT)
        guard sqlite3_step(stmt) == SQLITE_DONE else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
    }

    public func listGateSpecs(workspacePath: String) throws -> [GateSpec] {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql = "SELECT payload FROM gate_specs WHERE workspace_path = ?;"
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, workspacePath, -1, SQLITE_TRANSIENT)

        var specs: [GateSpec] = []
        while sqlite3_step(stmt) == SQLITE_ROW {
            if let cStr = sqlite3_column_text(stmt, 0) {
                let data = Data(String(cString: cStr).utf8)
                if let spec = try? decoder.decode(GateSpec.self, from: data) {
                    specs.append(spec)
                }
            }
        }
        return specs
    }

    public func deleteGateSpec(id: UUID) throws {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql = "DELETE FROM gate_specs WHERE id = ?;"
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, id.uuidString, -1, SQLITE_TRANSIENT)
        guard sqlite3_step(stmt) == SQLITE_DONE else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
    }

    public func saveGateRun(_ run: GateRun) throws {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let data = try encoder.encode(run)
        guard let json = String(data: data, encoding: .utf8) else {
            throw DeckelError.databaseError("Failed to encode GateRun")
        }
        let sql = """
        INSERT OR REPLACE INTO gate_runs (id, worktree_id, gate_id, started_at, payload)
        VALUES (?, ?, ?, ?, ?);
        """
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, run.id.uuidString, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 2, run.worktreeID, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 3, run.gateID.uuidString, -1, SQLITE_TRANSIENT)
        sqlite3_bind_double(stmt, 4, run.startedAt.timeIntervalSince1970)
        sqlite3_bind_text(stmt, 5, json, -1, SQLITE_TRANSIENT)
        guard sqlite3_step(stmt) == SQLITE_DONE else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
    }

    public func listGateRuns(worktreeID: String, limit: Int = 50) throws -> [GateRun] {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql = "SELECT payload FROM gate_runs WHERE worktree_id = ? ORDER BY started_at DESC LIMIT ?;"
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, worktreeID, -1, SQLITE_TRANSIENT)
        sqlite3_bind_int64(stmt, 2, Int64(limit))

        var runs: [GateRun] = []
        while sqlite3_step(stmt) == SQLITE_ROW {
            if let cStr = sqlite3_column_text(stmt, 0) {
                let data = Data(String(cString: cStr).utf8)
                if let run = try? decoder.decode(GateRun.self, from: data) {
                    runs.append(run)
                }
            }
        }
        return runs
    }

    /// What the checks said about exactly this content, the newest first. Runs for a saved state are left out, since their
    /// mark also counts files by the thousand that others only count.
    public func listGateRuns(worktreeID: String, tree: String) throws -> [GateRun] {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql = """
        SELECT payload FROM gate_runs WHERE worktree_id = ? AND json_extract(payload, '$.pinnedTreeOID') = ?
        AND json_extract(payload, '$.checkpointID') IS NULL ORDER BY started_at DESC;
        """
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, worktreeID, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 2, tree, -1, SQLITE_TRANSIENT)
        var runs: [GateRun] = []
        while sqlite3_step(stmt) == SQLITE_ROW {
            if let text = sqlite3_column_text(stmt, 0), let run = try? decoder.decode(GateRun.self, from: Data(String(cString: text).utf8)) { runs.append(run) }
        }
        return runs
    }

    /// Takes out all but the newest runs of the same gate in the same worktree, and returns them.
    public func deleteOldGateRuns(like run: GateRun, keeping count: Int = 20) throws -> [GateRun] {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql = """
        DELETE FROM gate_runs WHERE id IN (
            SELECT id FROM gate_runs WHERE worktree_id = ? AND gate_id = ? ORDER BY started_at DESC LIMIT -1 OFFSET ?
        ) RETURNING payload;
        """
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, run.worktreeID, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 2, run.gateID.uuidString, -1, SQLITE_TRANSIENT)
        sqlite3_bind_int64(stmt, 3, Int64(count))
        var removed: [GateRun] = []
        while sqlite3_step(stmt) == SQLITE_ROW {
            if let text = sqlite3_column_text(stmt, 0), let old = try? decoder.decode(GateRun.self, from: Data(String(cString: text).utf8)) { removed.append(old) }
        }
        return removed
    }

    // MARK: - Restore Journal

    public func recordRestoreJournal(
        txnID: UUID,
        worktreeID: String,
        targetCheckpointID: UUID,
        safetyCheckpointID: UUID,
        state: String,
        detail: String
    ) throws {
        guard let db else { throw DeckelError.databaseError("Database closed") }
        let sql = """
        INSERT OR REPLACE INTO restore_journal
        (id, worktree_id, target_checkpoint_id, safety_checkpoint_id, state, created_at, detail)
        VALUES (?, ?, ?, ?, ?, ?, ?);
        """
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
        defer { sqlite3_finalize(stmt) }
        sqlite3_bind_text(stmt, 1, txnID.uuidString, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 2, worktreeID, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 3, targetCheckpointID.uuidString, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 4, safetyCheckpointID.uuidString, -1, SQLITE_TRANSIENT)
        sqlite3_bind_text(stmt, 5, state, -1, SQLITE_TRANSIENT)
        sqlite3_bind_double(stmt, 6, Date().timeIntervalSince1970)
        sqlite3_bind_text(stmt, 7, detail, -1, SQLITE_TRANSIENT)
        guard sqlite3_step(stmt) == SQLITE_DONE else {
            throw DeckelError.databaseError(String(cString: sqlite3_errmsg(db)))
        }
    }
}
