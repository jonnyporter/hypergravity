import Darwin
import Foundation
import DeckelCore

/// Native, zero-dependency newline-delimited JSON-RPC 2.0 MCP server
/// compatible with MCP protocol versions 2024-11-05 and 2025-03-26.
public actor DeckelMCPServer {
    private let service: DeckelAgentService
    private var negotiatedProtocolVersion: String = "2025-03-26"
    private var initialized: Bool = false

    public init(service: DeckelAgentService) {
        self.service = service
    }

    public init(baseDirectoryURL: URL? = nil) throws {
        self.service = try DeckelAgentService(baseDirectoryURL: baseDirectoryURL)
    }

    // MARK: - Stdio Loop

    /// Runs the blocking newline-delimited JSON-RPC 2.0 loop reading from stdin and writing strictly to stdout.
    /// Diagnostic messages go strictly to stderr.
    public func runStdioLoop() async {
        let stdinFD = STDIN_FILENO
        let stdoutFD = STDOUT_FILENO
        var buffer = Data()
        var chunk = [UInt8](repeating: 0, count: 65_536)

        while true {
            let bytesRead = Darwin.read(stdinFD, &chunk, chunk.count)
            if bytesRead > 0 {
                // Only the new bytes can hold a newline. Looking through all of a long line each time
                // would take minutes for a few megabytes.
                var rest = chunk[0..<bytesRead]
                while let newlineIndex = rest.firstIndex(of: 0x0A) {
                    buffer.append(contentsOf: rest[..<newlineIndex])
                    let line = buffer
                    buffer = Data()
                    rest = rest[(newlineIndex + 1)...]
                    await processLine(line, stdoutFD: stdoutFD)
                }
                buffer.append(contentsOf: rest)
            } else if bytesRead == -1 && errno == EINTR {
                continue
            } else {
                // EOF or read error: process any trailing partial line without newline
                if !buffer.isEmpty {
                    await processLine(buffer, stdoutFD: stdoutFD)
                    buffer.removeAll()
                }
                break
            }
        }
    }

    private func processLine(_ rawLine: Data, stdoutFD: Int32) async {
        let trimmed = trimWhitespace(rawLine)
        guard !trimmed.isEmpty else { return }

        if let responseData = await handleRawMessage(trimmed) {
            var framed = responseData
            framed.append(0x0A)
            writeAll(fd: stdoutFD, data: framed)
        }
    }

    // MARK: - Testable Message Handler

    /// Processes a single JSON-RPC 2.0 line (request, notification, or batch) and returns compact JSON response data,
    /// or `nil` for notifications that require no reply.
    public func handleRawMessage(_ data: Data) async -> Data? {
        let trimmed = trimWhitespace(data)
        guard !trimmed.isEmpty else { return nil }

        let decoded: JSONValue
        do {
            decoded = try DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: trimmed)
        } catch {
            return encodeJSON(makeErrorResponse(
                id: .null,
                code: -32700,
                message: "Parse error: \(error.localizedDescription)"
            ))
        }

        switch decoded {
        case .object(let dict):
            guard let response = await handleSingleRequest(dict) else {
                return nil
            }
            return encodeJSON(response)

        case .array(let batch):
            guard !batch.isEmpty else {
                return encodeJSON(makeErrorResponse(id: .null, code: -32600, message: "Invalid Request: empty batch"))
            }
            var responses: [JSONValue] = []
            for item in batch {
                if case .object(let dict) = item {
                    if let resp = await handleSingleRequest(dict) {
                        responses.append(resp)
                    }
                } else {
                    responses.append(makeErrorResponse(id: .null, code: -32600, message: "Invalid Request in batch"))
                }
            }
            guard !responses.isEmpty else { return nil }
            return encodeJSON(.array(responses))

        default:
            return encodeJSON(makeErrorResponse(id: .null, code: -32600, message: "Invalid Request"))
        }
    }

    // MARK: - JSON-RPC Dispatch

    private func handleSingleRequest(_ req: [String: JSONValue]) async -> JSONValue? {
        let id = req["id"]
        let isNotification = (id == nil)

        guard req["jsonrpc"]?.stringValue == "2.0",
              let method = req["method"]?.stringValue else {
            guard !isNotification else { return nil }
            return makeErrorResponse(id: id ?? .null, code: -32600, message: "Invalid JSON-RPC 2.0 request")
        }

        switch id {
        case nil, .null, .string, .int, .double: break
        default: return makeErrorResponse(id: .null, code: -32600, message: "Invalid Request: id must be a string or a number")
        }

        let params = req["params"]?.objectValue ?? [:]

        switch method {
        case "initialize":
            let requestedVersion = params["protocolVersion"]?.stringValue
            if let requestedVersion, DeckelAgentVersion.supportedMCPProtocolVersions.contains(requestedVersion) {
                negotiatedProtocolVersion = requestedVersion
            } else if requestedVersion == "2024-11-05" {
                negotiatedProtocolVersion = "2024-11-05"
            } else {
                negotiatedProtocolVersion = "2025-03-26"
            }
            initialized = true

            let result: JSONValue = .object([
                "protocolVersion": .string(negotiatedProtocolVersion),
                "capabilities": .object([
                    "tools": .object([
                        "listChanged": .bool(false),
                    ]),
                ]),
                "serverInfo": .object([
                    "name": .string("deckel"),
                    "version": .string(DeckelAgentVersion.cliVersion),
                ]),
                "instructions": .string(
                    "Deckel protects parallel coding agents with cross-worktree conflict detection, instant private-index Git checkpoints, isolated verification gates, and process/port inspection. Create a checkpoint before risky edits, check conflicts before merging, check that all work landed before removing worktrees or branches, and inspect processes before stopping them."
                ),
            ])
            guard let id else { return nil }
            return makeSuccessResponse(id: id, result: result)

        case "notifications/initialized", "notifications/cancelled":
            return nil

        case "ping":
            guard let id else { return nil }
            return makeSuccessResponse(id: id, result: .object([:]))

        case "tools/list":
            guard let id else { return nil }
            let tools = DeckelToolCatalog.mcpTools()
            let toolsValue = toJSONValue(tools) ?? .array([])
            return makeSuccessResponse(id: id, result: .object([
                "tools": toolsValue,
            ]))

        case "tools/call":
            guard let id else { return nil }
            guard let name = params["name"]?.stringValue, !name.isEmpty else {
                return makeErrorResponse(id: id, code: -32602, message: "Missing required parameter 'name'")
            }
            guard let tool = DeckelToolCatalog.mcpTools().first(where: { $0.name == name }) else {
                return makeErrorResponse(id: id, code: -32602, message: "Unknown tool: \(name)")
            }
            let raw = params["arguments"] ?? .object([:])
            guard raw == .null || raw.objectValue != nil else {
                return makeErrorResponse(id: id, code: -32602, message: "'arguments' must be an object")
            }
            // An explicit null means the same as leaving the argument out.
            let arguments = (raw.objectValue ?? [:]).filter { $0.value != .null }
            do {
                try Self.check(arguments, against: tool.inputSchema)
            } catch {
                let mapped = DeckelErrorMapper.map(error)
                return makeSuccessResponse(id: id, result: makeToolError(code: mapped.code, message: mapped.message))
            }
            let toolResult = await executeTool(name: name, arguments: arguments)
            return makeSuccessResponse(id: id, result: toolResult)

        default:
            if isNotification {
                return nil
            }
            return makeErrorResponse(id: id ?? .null, code: -32601, message: "Method not found: \(method)")
        }
    }

    // MARK: - Tool Execution

    private func executeTool(name: String, arguments: [String: JSONValue]) async -> JSONValue {
        do {
            switch name {
            case "deckel_status":
                let paths = try optionalStringArray(arguments, key: "paths")
                let maxDepth = arguments["max_depth"]?.intValue ?? 4
                let payload = try await service.status(paths: paths, maxDepth: max(0, maxDepth))
                return makeToolSuccess(payload)

            case "deckel_conflicts":
                let paths = try optionalStringArray(arguments, key: "paths")
                let severity = arguments["severity"]?.stringValue?.lowercased() ?? "all"
                let maxDepth = arguments["max_depth"]?.intValue ?? 4
                let payload = try await service.conflicts(
                    paths: paths,
                    mergeOnly: severity == "merge",
                    maxDepth: max(0, maxDepth)
                )
                return makeToolSuccess(payload)

            case "deckel_landed":
                let options = LandedOptions(
                    target: arguments["into"]?.stringValue,
                    sources: try optionalStringArray(arguments, key: "sources") ?? [],
                    sinceDays: arguments["since_days"]?.intValue ?? 30,
                    timeLimitSeconds: Double(arguments["timeout_seconds"]?.intValue ?? 60)
                )
                let report = try await service.landed(path: try requiredString(arguments, key: "path"), options: options)
                return makeToolSuccess(LandedPayload(report: report, limit: arguments["limit"]?.intValue ?? 50))

            case "deckel_checkpoint_create":
                let path = try requiredString(arguments, key: "path")
                let label = arguments["label"]?.stringValue
                let triggerStr = arguments["trigger"]?.stringValue ?? "hook"
                guard let trigger = CheckpointTrigger(rawValue: triggerStr) else {
                    throw DeckelAgentError.invalidArguments("Invalid trigger '\(triggerStr)'. Expected manual, hook, quiet, or preGate.")
                }
                let pin = arguments["pin"]?.boolValue ?? false
                let includeIgnored = arguments["include_ignored"]?.boolValue ?? true
                let payload = try await service.createCheckpoint(
                    path: path,
                    label: label,
                    trigger: trigger,
                    pin: pin,
                    includeIgnored: includeIgnored
                )
                return makeToolSuccess(payload)

            case "deckel_checkpoint_list":
                let path = arguments["path"]?.stringValue
                let limit = arguments["limit"]?.intValue ?? 50
                let includeSafety = arguments["include_safety"]?.boolValue ?? true
                let payload = try await service.listCheckpoints(
                    path: path,
                    limit: max(1, limit),
                    includeSafety: includeSafety
                )
                return makeToolSuccess(payload)

            case "deckel_checkpoint_restore":
                let path = try requiredString(arguments, key: "path")
                let checkpointID = try requiredString(arguments, key: "checkpoint_id")
                let dryRun = arguments["dry_run"]?.boolValue ?? false
                let relPaths = try optionalStringArray(arguments, key: "paths")
                let restoreIgnored = arguments["restore_ignored"]?.boolValue ?? false
                let payload = try await service.restoreCheckpoint(
                    path: path,
                    identifier: checkpointID,
                    dryRun: dryRun,
                    relativePaths: relPaths,
                    restoreIgnored: restoreIgnored
                )
                return makeToolSuccess(payload)

            case "deckel_run_gates":
                let path = try requiredString(arguments, key: "path")
                let listOnly = arguments["list_only"]?.boolValue ?? false
                if listOnly {
                    let payload = try await service.listGates(path: path)
                    return makeToolSuccess(payload)
                }
                let gateFilter = arguments["gate"]?.stringValue
                let command = arguments["command"]?.stringValue
                let timeout = arguments["timeout_seconds"]?.intValue ?? 300
                let payload = try await service.runGates(
                    path: path,
                    gateFilter: gateFilter,
                    adHocCommand: command,
                    timeoutSeconds: max(1, timeout)
                )
                return makeToolSuccess(payload)

            case "deckel_kill_deck":
                let paths = try optionalStringArray(arguments, key: "paths")
                let filter = arguments["filter"]?.stringValue ?? "all"
                let portFilter: UInt16?
                if let portInt = arguments["port"]?.intValue {
                    guard let p = UInt16(exactly: portInt) else {
                        throw DeckelAgentError.invalidArguments("Port must be between 1 and 65535.")
                    }
                    portFilter = p
                } else {
                    portFilter = nil
                }
                let payload = try await service.killDeck(paths: paths, filter: filter, portFilter: portFilter)
                return makeToolSuccess(payload)

            case "deckel_stop_process":
                guard let pid = arguments["pid"]?.int32Value else {
                    throw DeckelAgentError.invalidArguments("Missing required integer parameter 'pid'.")
                }
                let confirm = arguments["confirm"]?.boolValue ?? false
                let force = arguments["force"]?.boolValue ?? false
                let verify = arguments["verify"]?.boolValue ?? true
                let payload = try await service.stopProcess(
                    pid: pid,
                    confirm: confirm,
                    force: force,
                    dryRun: false,
                    verify: verify
                )
                return makeToolSuccess(payload)

            default:
                throw DeckelAgentError.invalidArguments("Unknown tool: \(name)")
            }
        } catch {
            let mapped = DeckelErrorMapper.map(error)
            return makeToolError(code: mapped.code, message: mapped.message)
        }
    }

    // MARK: - Argument & Response Helpers

    /// Checks arguments against the schema the tool announces. Nothing may be ignored or guessed here:
    /// `"dry_run": "true"` taken as "not set" would turn a preview into a real restore.
    private static func check(_ arguments: [String: JSONValue], against schema: JSONValue) throws {
        let properties = schema["properties"]?.objectValue ?? [:]
        for name in schema["required"]?.stringArrayValue ?? [] where arguments[name] == nil {
            throw DeckelAgentError.invalidArguments("Missing required parameter '\(name)'.")
        }
        for (name, value) in arguments.sorted(by: { $0.key < $1.key }) {
            guard let rule = properties[name] else {
                throw DeckelAgentError.invalidArguments("Unknown parameter '\(name)'. Known: \(properties.keys.sorted().joined(separator: ", ")).")
            }
            switch rule["type"]?.stringValue {
            case "boolean":
                guard value.boolValue != nil else {
                    throw DeckelAgentError.invalidArguments("Parameter '\(name)' must be true or false.")
                }
            case "integer":
                guard let number = value.intValue else {
                    throw DeckelAgentError.invalidArguments("Parameter '\(name)' must be a whole number.")
                }
                let lowest = rule["minimum"]?.intValue ?? .min
                let highest = rule["maximum"]?.intValue ?? .max
                guard number >= lowest, number <= highest else {
                    throw DeckelAgentError.invalidArguments(highest == .max
                        ? "Parameter '\(name)' must be at least \(lowest)."
                        : "Parameter '\(name)' must be between \(lowest) and \(highest).")
                }
            case "array":
                guard let items = value.stringArrayValue else {
                    throw DeckelAgentError.invalidArguments("Parameter '\(name)' must be an array of strings.")
                }
                guard !items.isEmpty, items.allSatisfy({ !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }) else {
                    throw DeckelAgentError.invalidArguments("Parameter '\(name)' must not be empty. Leave it out instead.")
                }
            default:
                guard let text = value.stringValue else {
                    throw DeckelAgentError.invalidArguments("Parameter '\(name)' must be a string.")
                }
                if let allowed = rule["enum"]?.stringArrayValue, !allowed.contains(text) {
                    throw DeckelAgentError.invalidArguments("Parameter '\(name)' must be one of: \(allowed.joined(separator: ", ")).")
                }
            }
        }
    }

    private func requiredString(_ dict: [String: JSONValue], key: String) throws -> String {
        guard let value = dict[key]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines),
              !value.isEmpty else {
            throw DeckelAgentError.invalidArguments("Missing required string parameter '\(key)'.")
        }
        return value
    }

    private func optionalStringArray(_ dict: [String: JSONValue], key: String) throws -> [String]? {
        guard let raw = dict[key], raw != .null else { return nil }
        guard let list = raw.stringArrayValue else {
            throw DeckelAgentError.invalidArguments("Parameter '\(key)' must be an array of strings.")
        }
        return list
    }

    private func makeToolSuccess<T: Encodable>(_ payload: T) -> JSONValue {
        let text = (try? DeckelJSONCoding.encodePrettyString(payload)) ?? "{}"
        return .object([
            "content": .array([
                .object([
                    "type": .string("text"),
                    "text": .string(text),
                ]),
            ]),
            "isError": .bool(false),
        ])
    }

    private func makeToolError(code: String, message: String) -> JSONValue {
        let errObj = CLIErrorDetail(code: code, message: message)
        let text = (try? DeckelJSONCoding.encodePrettyString(["error": errObj])) ?? "{\"error\":{\"code\":\"\(code)\"}}"
        return .object([
            "content": .array([
                .object([
                    "type": .string("text"),
                    "text": .string(text),
                ]),
            ]),
            "isError": .bool(true),
        ])
    }

    private func makeSuccessResponse(id: JSONValue, result: JSONValue) -> JSONValue {
        .object([
            "jsonrpc": .string("2.0"),
            "id": id,
            "result": result,
        ])
    }

    private func makeErrorResponse(id: JSONValue, code: Int64, message: String) -> JSONValue {
        .object([
            "jsonrpc": .string("2.0"),
            "id": id,
            "error": .object([
                "code": .int(code),
                "message": .string(message),
            ]),
        ])
    }

    private func toJSONValue<T: Encodable>(_ value: T) -> JSONValue? {
        guard let data = try? DeckelJSONCoding.encodeCompactData(value) else { return nil }
        return try? DeckelJSONCoding.makeDecoder().decode(JSONValue.self, from: data)
    }

    private func encodeJSON(_ value: JSONValue) -> Data {
        (try? DeckelJSONCoding.encodeCompactData(value)) ?? Data("{}".utf8)
    }

    private func trimWhitespace(_ data: Data) -> Data {
        var start = data.startIndex
        var end = data.endIndex
        while start < end && isASCIIWhitespace(data[start]) {
            start = data.index(after: start)
        }
        while end > start && isASCIIWhitespace(data[data.index(before: end)]) {
            end = data.index(before: end)
        }
        return Data(data[start..<end])
    }

    private func isASCIIWhitespace(_ byte: UInt8) -> Bool {
        byte == 0x20 || byte == 0x09 || byte == 0x0A || byte == 0x0D
    }

    private func writeAll(fd: Int32, data: Data) {
        data.withUnsafeBytes { rawBuf in
            guard let base = rawBuf.baseAddress else { return }
            var offset = 0
            while offset < rawBuf.count {
                let n = Darwin.write(fd, base.advanced(by: offset), rawBuf.count - offset)
                if n > 0 {
                    offset += n
                } else if n == -1 && errno == EINTR {
                    continue
                } else {
                    break
                }
            }
        }
    }
}
