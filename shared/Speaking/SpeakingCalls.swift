import Foundation

// MARK: - Dictionary helpers

extension DictationDictionary {
    static let speechAnalyzerLimit = 500
    static let speechRecognizerLimit = 100

    /// Ranked vocabulary strings for recognizer hints, deduplicated case-insensitively.
    /// `SFSpeechRecognizer` takes up to 100; OS 26 `AnalysisContext` takes up to 500.
    func contextualStrings(limit: Int = speechRecognizerLimit) -> [String] {
        guard limit > 0 else { return [] }
        var seen: Set<String> = []
        var result: [String] = []
        result.reserveCapacity(min(limit, files.count + terms.count + 1))

        func appendIfNew(_ raw: String?) {
            guard result.count < limit, let raw else { return }
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed.lowercased()).inserted else { return }
            result.append(trimmed)
        }

        for file in files {
            appendIfNew(file)
        }
        appendIfNew(branch)
        for term in terms {
            appendIfNew(term)
        }
        return result
    }

    /// Fallback vocabulary built on the client when an older helper returns 404 for dictionary routes.
    static func fallback(
        changedPaths: [String],
        branch: String? = nil,
        workspaceName: String? = nil
    ) -> DictationDictionary {
        var seenFiles: Set<String> = []
        var files: [String] = []
        var seenTerms: Set<String> = []
        var terms: [String] = []

        func appendTerm(_ raw: String) {
            guard terms.count < speechAnalyzerLimit else { return }
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard trimmed.count >= 3, seenTerms.insert(trimmed.lowercased()).inserted else { return }
            terms.append(trimmed)
        }

        for path in changedPaths {
            guard !looksSecretPath(path) else { continue }
            let name = (path as NSString).lastPathComponent
            guard !name.isEmpty, name != ".", name != "/" else { continue }
            if seenFiles.insert(name.lowercased()).inserted {
                files.append(name)
            }
            let stem = (name as NSString).deletingPathExtension
            if !stem.isEmpty {
                appendTerm(stem)
            }
            if files.count >= speechAnalyzerLimit { break }
        }

        if let workspaceName, workspaceName != "/", workspaceName != "iPhone" {
            appendTerm(workspaceName)
        }

        let cleanBranch = branch?.trimmingCharacters(in: .whitespacesAndNewlines)
        return DictationDictionary(
            branch: (cleanBranch?.isEmpty == false) ? cleanBranch : nil,
            files: files,
            terms: terms,
            updatedAt: nil
        )
    }

    private static let exampleWords: Set<String> = [
        "example", "sample", "template", "dist", "defaults", "schema",
    ]
    private static let nonExampleExtensions: Set<String> = [
        "ts", "tsx", "js", "mjs", "cjs", "json", "yaml", "yml", "toml", "py", "rb", "go", "md", "txt", "sh",
    ]
    private static let secretFilenames: Set<String> = [
        "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
        ".netrc", ".npmrc", ".pypirc", ".git-credentials",
        "credentials", "credentials.json",
        "secret.json", "secret.yaml", "secret.yml", "secret.toml",
        "secrets.json", "secrets.yaml", "secrets.yml", "secrets.toml",
    ]
    private static let secretExtensions: [String] = [
        ".pem", ".p12", ".pfx", ".key", ".keystore", ".jks", ".kdbx",
    ]

    /// Matches `looks_secret` in `files/hiding.py` and also skips `EXAMPLE_WORDS` env files from `files/where.py`.
    private static func looksSecretPath(_ path: String) -> Bool {
        let lowerName = (path as NSString).lastPathComponent.lowercased()
        if isEnvFilename(lowerName) || isEnvExampleFilename(lowerName) {
            return true
        }
        if secretFilenames.contains(lowerName) {
            return true
        }
        return secretExtensions.contains { lowerName.hasSuffix($0) }
    }

    private static func isEnvFilename(_ lowerName: String) -> Bool {
        lowerName == ".envrc"
            || lowerName == ".env"
            || lowerName.hasPrefix(".env.")
            || (lowerName.hasSuffix(".env") && lowerName.count > 4)
    }

    private static func isEnvExampleFilename(_ lowerName: String) -> Bool {
        let parts = lowerName.split(separator: ".").map(String.init)
        guard let last = parts.last, !nonExampleExtensions.contains(last) else { return false }
        let remaining = parts.filter { !exampleWords.contains($0) }
        guard remaining.count < parts.count, let first = remaining.first else { return false }
        let candidate = (first == "env" ? "." : "") + remaining.joined(separator: ".")
        return isEnvFilename(candidate)
    }
}

// MARK: - API calls

extension APIClient {
    /// Fetches the dictation dictionary for a session. Returns `nil` on older helpers (404/405).
    func fetchSessionDictionary(sessionID: String) async throws -> DictationDictionary? {
        let path = try Self.safePathSegment(sessionID, under: "/api/sessions") + "/dictionary"
        do {
            return try await send(method: "GET", path: path, timeout: 15)
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            return nil
        }
    }

    /// Fetches the dictation dictionary for a known project folder. Returns `nil` on older helpers (404/405).
    func fetchProjectDictionary(path projectPath: String) async throws -> DictationDictionary? {
        let query = [URLQueryItem(name: "path", value: projectPath)]
        do {
            return try await send(method: "GET", path: "/api/projects/dictionary", queryItems: query, timeout: 15)
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            return nil
        }
    }

    /// Fetches the unified decision queue decoded into the caller's decision response type.
    /// Returns `nil` on older helpers (404/405).
    func fetchDecisions<Response: Decodable>(as type: Response.Type = Response.self) async throws -> Response? {
        do {
            return try await send(method: "GET", path: "/api/decisions", timeout: 15)
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            return nil
        }
    }

    /// Fetches the latest morning report for spoken playback. Returns `nil` on older helpers (404/405).
    func fetchMorningReportSummary() async throws -> SpeechScript.MorningReport? {
        do {
            return try await send(method: "GET", path: "/api/night/report", timeout: 15)
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            return nil
        }
    }

    /// Copies standalone iPhone conversations to the paired Mac idempotently.
    func importPhoneSessions(_ request: PhoneImportRequest) async throws -> PhoneImportResponse {
        try await send(method: "POST", path: "/api/sessions/import-phone", body: request, timeout: 30)
    }
}
