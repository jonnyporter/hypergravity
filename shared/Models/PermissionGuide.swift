import Foundation
import Observation

enum AccessItem: String, CaseIterable, Sendable {
    case desktop, documents, downloads, drives, accessibility, screen
    case network, login, awake, notifications, microphone, speech, disk
}

struct AccessReport: Codable, Equatable, Sendable {
    var states: [String: Bool] = [:]
    /// A refusal can change where the button leads on this device. It stays here.
    var settings: Set<AccessItem> = []
    enum CodingKeys: CodingKey { case states }

    subscript(_ item: AccessItem) -> Bool {
        get { states[item.rawValue] == true }
        set { states[item.rawValue] = newValue }
    }

    var listed: [AccessItem] {
        AccessItem.allCases.filter { states[$0.rawValue] != nil }
    }

    var remote: [AccessItem] {
        listed.filter { ![.notifications, .microphone, .speech, .disk].contains($0) }
    }

    var remoteMissing: [AccessItem] { remote.filter { !self[$0] } }

    var missing: [AccessItem] { listed.filter { $0 != .disk && !self[$0] } }
}

extension APIClient {
    func macPermissions() async throws -> AccessReport {
        do {
            return try await send(method: "GET", path: "/api/permissions")
        } catch let error as APIError where error.statusCode == 404 {
            return AccessReport()
        }
    }

    func reportPermissions(_ report: AccessReport) async throws {
        let _: AccessReport = try await send(method: "POST", path: "/api/permissions", body: report)
    }

    func accessFolders() async throws -> [String] {
        try await send(method: "GET", path: "/api/permissions/folders")
    }

    func checkFolder(_ key: String) async throws -> Bool {
        struct Result: Decodable { let given: Bool }
        let result: Result = try await send(method: "POST", path: "/api/permissions/folders",
                                            body: ["key": key], timeout: 120)
        return result.given
    }
}

@MainActor
protocol PermissionSource {
    func read() async -> AccessReport
    func ask(_ item: AccessItem) async
    func reopen(_ item: AccessItem)
    func publish(_ report: AccessReport) async
}

extension PermissionSource {
    func reopen(_ item: AccessItem) {}
    func publish(_ report: AccessReport) async {}
}

@MainActor
final class SamplePermissions: PermissionSource {
    var report: AccessReport
    var asked: [AccessItem] = []
    var denied: Set<AccessItem> = []

    init(phone: Bool = false) {
        report = AccessReport()
        for item in AccessItem.allCases where !phone || [.notifications, .microphone, .speech].contains(item) {
            report[item] = false
        }
    }

    func read() async -> AccessReport { report }
    func ask(_ item: AccessItem) async {
        asked.append(item)
        report[item] = !denied.contains(item)
        if denied.contains(item) { report.settings.insert(item) }
        else { report.settings.remove(item) }
    }
}

@MainActor
@Observable
final class PermissionGuide {
    static let steps: [[AccessItem]] = [
        [.desktop, .documents, .downloads, .drives], [.accessibility], [.screen],
        [.network], [.login], [.awake], [.notifications], [.microphone, .speech]
    ]

    private let source: any PermissionSource
    private(set) var report = AccessReport()
    private(set) var ready = false
    private(set) var busy = false
    private(set) var waiting: AccessItem?
    private var passed: Set<AccessItem> = []
    private var job: Task<Void, Never>?
    private var revision = 0

    init(_ source: any PermissionSource) { self.source = source }

    var remaining: [[AccessItem]] {
        let missing = Set(report.missing).subtracting(passed)
        return Self.steps.filter { !missing.isDisjoint(with: $0) }
    }

    func refresh() async {
        guard !busy else { return }
        revision += 1
        let ticket = revision
        let next = await source.read()
        guard ticket == revision, !Task.isCancelled else { return }
        report = next
        ready = true
        await source.publish(next)
    }

    func reopen() { if let waiting { source.reopen(waiting) } }

    func skip(_ shown: [AccessItem]? = nil) {
        guard let step = remaining.first, shown == nil || shown == step else { return }
        passed.formUnion(step)
        cancel()
    }

    func cancel() {
        revision += 1
        waiting = nil
        job?.cancel()
        job = nil
        busy = false
    }

    func allow(_ items: [AccessItem], advance: Bool) {
        guard !busy, !advance || remaining.first == items else { return }
        busy = true
        revision += 1
        job = Task {
            var openedSettings = false
            for item in items where report.listed.contains(item) && !report[item] {
                guard !Task.isCancelled else { return }
                // Reopening Settings twice would cover the first pane.
                if report.settings.contains(item) {
                    if openedSettings { continue }
                    openedSettings = true
                }
                await source.ask(item)
            }
            guard !Task.isCancelled else { return }
            var next = await source.read()
            guard !Task.isCancelled else { return }
            if advance, let item = items.first, [.accessibility, .screen, .login].contains(item) {
                while !next[item] {
                    waiting = item
                    do { try await Task.sleep(for: .seconds(1)) } catch { return }
                    next = await source.read()
                    guard !Task.isCancelled else { return }
                }
                waiting = nil
            }
            if advance { passed.formUnion(items) }
            report = next
            busy = false
            // Closing the sheet must not cancel the report of the last answer.
            job = nil
            await source.publish(next)
        }
    }

    func finishRequest() async { await job?.value }
}
