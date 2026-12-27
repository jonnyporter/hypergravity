import Observation
import SwiftUI

/// One of the programs being installed on the Mac, with what its installer says.
@MainActor
@Observable
final class AgentInstall {
    private(set) var isRunning = false
    private(set) var output = ""
    /// It ended without the program being there.
    private(set) var hasFailed = false
    /// Why it was never begun.
    private(set) var refusal: String?

    func start(_ agent: String, _ client: APIClient, then lookAgain: () async -> Void) async {
        guard !isRunning else { return }
        (isRunning, hasFailed, output, refusal) = (true, false, "", nil)
        defer { isRunning = false }
        do {
            let id = try ProjectPath.segment(agent)
            let tab: TerminalTab = try await client.send(method: "POST", path: "/api/agents/\(id)/install", body: [String: String]())
            let number = try await follow(tab, client)
            await lookAgain()
            hasFailed = number.map { $0 != 0 } ?? false
        } catch {
            if !error.isCancellation { refusal = error.localizedDescription }
        }
    }

    /// Goes on with one that was begun before the page was open.
    func pickUp(_ agent: String, _ client: APIClient, then lookAgain: () async -> Void) async {
        guard !isRunning, let tabs = try? await client.fetchTerminals(sessionID: "install-" + agent),
              let tab = tabs.first(where: { $0.status == .running }) else { return }
        isRunning = true
        defer { isRunning = false }
        hasFailed = (try? await follow(tab, client)).flatMap { $0 }.map { $0 != 0 } ?? false
        await lookAgain()
    }

    /// Reads along until it ends, and gives the number it ended with.
    func follow(_ tab: TerminalTab, _ client: APIClient) async throws -> Int? {
        guard let group = tab.sessionID else { return nil }
        while !Task.isCancelled {
            let current = try await client.fetchTerminals(sessionID: group).first { $0.id == tab.id }
            let log: TerminalLogResponse = try await client.send(
                method: "GET", path: try TerminalPath.terminalLog(tab.id),
                queryItems: [URLQueryItem(name: "as_text", value: "true")]
            )
            output = log.decodedText
            guard current?.status == .running else { return current?.exitCode }
            try await Task.sleep(for: .milliseconds(500))
        }
        return nil
    }

    /// The last thing it said, for a failure in one line.
    var lastLine: String? {
        output.split(whereSeparator: \.isNewline).last { !$0.allSatisfy(\.isWhitespace) }
            .map { $0.trimmingCharacters(in: .whitespaces) }
    }
}
