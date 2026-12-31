import Foundation

/// One proposal, also used for a local choice that never goes to a helper.
struct Sure: Decodable, Equatable, Sendable {
    struct Checks: Decodable, Equatable, Sendable {
        let state: String
        let text: String
        let at: String?
    }

    struct Item: Decodable, Equatable, Identifiable, Sendable {
        let id: String
        let title: String
        let project: String
        var branch: String?
        var files: Int?
        var added: Int?
        var removed: Int?
        var summary: String?
        var tests: [String]?
        var multi: Bool?
    }

    let title: String
    let action: String
    var facts: [String]
    let undo: String
    let reversible: Bool
    let destructive: Bool
    var checks: Checks?
    var warning: String?
    var comparison: [GuardFinding]?
    var code: String?
    var tasks: [Item]?
    var afterwards: String?

    var button: String { warning == nil ? action : Copy.Sure.anyway(action) }
    var acceptsReturn: Bool { reversible && warning == nil && !destructive }

    var details: [String] {
        let shown: [String?] = (tasks ?? []).flatMap { item -> [String?] in
            [item.title, item.project, item.branch, item.summary]
        } + [afterwards]
        return facts.filter { !shown.contains($0) && !title.contains("“\($0)”") }
    }

    /// Flat previews put the consequence after the names. Keep every other fact,
    /// including paths and destinations, in its original order.
    var consequence: String? {
        guard !(tasks ?? []).contains(where: { $0.files != nil }) else { return nil }
        return details.last
    }

    var context: [String] {
        consequence == nil ? details : Array(details.dropLast())
    }

    var spoken: String {
        let ordered = consequence.map { first in [first] + facts.filter { $0 != first } } ?? facts
        let change = comparison?.first
        let code = [change?.path, change?.name,
                    change.map { Copy.Checks.guardBefore + " " + $0.before },
                    change.map { Copy.Checks.guardAfter + " " + $0.after }]
        return ([title, warning] + code + ordered + [checks?.text, undo]).compactMap { $0 }.joined(separator: ". ")
    }

    static func decode(_ data: Data) throws -> Self? {
        struct Need: Decodable { let required: Bool }
        let decoder = JSONDecoder()
        guard try decoder.decode(Need.self, from: data).required else { return nil }
        return try validated(decoder.decode(Self.self, from: data))
    }

    static func replacement(_ data: Data) throws -> Self? {
        struct Conflict: Decodable { let sure: Sure? }
        guard let value = try? JSONDecoder().decode(Conflict.self, from: data).sure else { return nil }
        return try validated(value)
    }

    private static func validated(_ value: Self) throws -> Self {
        guard let code = value.code, !code.isEmpty, !value.title.isEmpty, !value.action.isEmpty,
              !value.undo.isEmpty, !value.reversible || !value.destructive else {
            throw APIError.decodingError(Copy.Sure.unavailable)
        }
        return value
    }

    static func proposal(method: String, target: String, body: Data?) throws -> Data {
        var object: [String: Any] = ["method": method, "path": target]
        if let body { object["body"] = try JSONSerialization.jsonObject(with: body) }
        return try JSONSerialization.data(withJSONObject: object)
    }

    static func draft(method: String, path: String, body: Data?) -> Self? {
        guard ["POST", "PUT", "PATCH", "DELETE"].contains(method) else { return nil }
        let path = String(path.prefix { $0 != "?" })
        let parts = (method + " " + (path.removingPercentEncoding ?? path)).split(separator: "/")
        let values = body.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
        let match = routes.first { pattern, _ in
            let fields = pattern.split(separator: "/")
            guard fields.count == parts.count || (fields.last == "**" && parts.count >= fields.count) else {
                return false
            }
            return zip(fields, parts).allSatisfy { $0 == "{}" || $0 == "**" || $0 == $1 }
        }
        guard let match, let choice = match.value(values, String(parts.last ?? "")) else { return nil }
        let names = ["model_id", "name", "path", "target", "visibility", "rights", "label", "port"]
        var facts = names.compactMap { values[$0] as? String }.filter { !$0.isEmpty }
        if facts.isEmpty {
            let fields = match.key.split(separator: "/")
            for (field, value) in zip(fields, parts) where field == "{}" || field == "**" {
                facts.append(String(value))
            }
        }
        return Sure(title: Copy.Sure.question(choice.action), action: choice.action, facts: facts,
                    undo: Copy.Sure.undo, reversible: false, destructive: choice.destructive)
    }

    private struct Choice {
        let action: String
        var destructive = false
    }

    private typealias Pick = @Sendable ([String: Any], String) -> Choice?
    private static let bypass: Pick = { body, _ in
        body["bypass"] as? Bool == true ? Choice(action: Copy.Sure.bypass) : nil
    }

    private static let routes: [String: Pick] = [
        "DELETE /api/agents/accounts/{}": { _, _ in Choice(action: Copy.Sure.account) },
        "DELETE /api/agents/acp/{}": { _, _ in Choice(action: Copy.Sure.agent) },
        "DELETE /api/agents/endpoints/{}": { _, _ in Choice(action: Copy.Sure.endpoint) },
        "PATCH /api/agents/endpoints/{}": { body, _ in
            body["clear_key"] as? Bool == true || body["api_key"] is String
                ? Choice(action: Copy.Sure.keys, destructive: true) : nil
        },
        "POST /api/sessions": bypass,
        "PATCH /api/sessions/{}": bypass,
        "POST /api/sessions/{}/reset-care": { _, _ in Choice(action: Copy.Tools.resetCare) },
        "DELETE /api/devices/me": { _, _ in Choice(action: Copy.Sure.unpair) },
        "DELETE /api/devices/{}": { _, _ in Choice(action: Copy.Sure.device) },
        "DELETE /api/files/dropped/{}": { _, _ in Choice(action: Copy.Sure.lines, destructive: true) },
        "DELETE /api/guests/{}": { _, _ in Choice(action: Copy.Sure.endGuest) },
        "DELETE /api/hosts/{}/sign-in": { _, _ in Choice(action: Copy.Sure.disconnect) },
        "DELETE /api/widgets/{}": { _, _ in Choice(action: Copy.Sure.widget, destructive: true) },
        "DELETE /api/imports/index": { _, _ in Choice(action: Copy.Sure.index, destructive: true) },
        "DELETE /api/models/places": { _, _ in Choice(action: Copy.Sure.folder) },
        "DELETE /api/night/tasks/{}": { _, _ in Choice(action: Copy.Sure.nightTask) },
        "DELETE /api/places/{}": { _, _ in Choice(action: Copy.Sure.place) },
        "DELETE /api/places/{}/helper": { _, _ in Choice(action: Copy.Sure.uninstall) },
        "DELETE /api/rules/{}": { _, _ in Choice(action: Copy.Sure.rule, destructive: true) },
        "DELETE /api/sessions/{}": { _, _ in Choice(action: Copy.Sure.deleteSession, destructive: true) },
        "DELETE /api/sessions/{}/comments/{}": { _, _ in Choice(action: Copy.Sure.comment, destructive: true) },
        "DELETE /api/sessions/{}/computer/allowed/**": { _, _ in Choice(action: Copy.Sure.revokeApp) },
        "POST /api/agents/{}/install": { _, _ in Choice(action: Copy.Install.install) },
        "POST /api/agents/{}/update": { _, _ in Choice(action: Copy.Agents.updateAgent) },
        "DELETE /api/terminals/{}": { _, _ in Choice(action: Copy.Sure.terminal) },
        "DELETE /api/tools/servers/{}": { _, _ in Choice(action: Copy.Sure.server) },
        "DELETE /api/tools/servers/{}/sign-in": { _, _ in Choice(action: Copy.Sure.disconnect) },
        "DELETE /api/tools/skill-folders": { _, _ in Choice(action: Copy.Sure.folder) },
        "PATCH /api/agents/mcp": { _, _ in Choice(action: Copy.Sure.access) },
        "PATCH /api/devices/{}": { _, _ in Choice(action: Copy.Sure.rights) },
        "PATCH /api/project/issues/{}": { _, _ in Choice(action: Copy.Sure.issue) },
        "PATCH /api/rules/{}": { _, _ in Choice(action: Copy.Sure.editRule) },
        "POST /api/agents/mcp/rotate": { _, _ in Choice(action: Copy.Sure.rotate) },
        "POST /api/computer/revoke": { _, _ in Choice(action: Copy.Sure.revokeApp) },
        "POST /api/env/kept/{}/back": { _, _ in Choice(action: Copy.Sure.restore) },
        "POST /api/files/delete": { _, _ in Choice(action: Copy.Sure.file) },
        "POST /api/files/dropped/{}/back": { _, _ in Choice(action: Copy.Sure.restore) },
        "POST /api/groups/{}/land": { _, _ in Choice(action: Copy.Sure.merge) },
        "POST /api/guests": { _, _ in Choice(action: Copy.Sure.guest) },
        "POST /api/models/trash": { body, _ in
            body["confirmed"] as? Bool == true ? Choice(action: Copy.Sure.model) : nil
        },
        "POST /api/hosts/{}/token": keys,
        "POST /api/night/start": { _, _ in Choice(action: Copy.Sure.night) },
        "POST /api/night/stop": { _, _ in Choice(action: Copy.Sure.stopNight) },
        "POST /api/pairing/rotate": { _, _ in Choice(action: Copy.Sure.rotate) },
        "POST /api/places/mac": { _, _ in Choice(action: Copy.Sure.pair) },
        "POST /api/places/{}/install": { _, _ in Choice(action: Copy.Sure.install) },
        "POST /api/places/{}/ports": { _, _ in Choice(action: Copy.Sure.port) },
        "POST /api/project/checkpoints/{}/restore": { _, _ in Choice(action: Copy.Sure.restore) },
        "POST /api/project/issues/{}/link-pr": { _, _ in Choice(action: Copy.Sure.linkPr) },
        "POST /api/project/merge-all": { _, _ in Choice(action: Copy.Sure.mergeAll) },
        "POST /api/project/publish": { _, _ in Choice(action: Copy.Sure.publish) },
        "POST /api/doctor": { body, _ in
            body["action"] as? String == "processes" ? Choice(action: Copy.List.endLeft, destructive: true) : nil
        },
        "POST /api/storage": { body, _ in
            switch body["kind"] as? String {
            case "kept": return Choice(action: Copy.List.clearStates, destructive: true)
            case "checkpoints": return Choice(action: Copy.List.packGit)
            default: return nil
            }
        },
        "POST /api/project/space/clear": { _, _ in Choice(action: Copy.Sure.space, destructive: true) },
        "POST /api/races/{}/remove-loser": { _, _ in Choice(action: Copy.Sure.copy) },
        "POST /api/rules/suggestions/{}/accept": { _, _ in Choice(action: Copy.Sure.acceptRule) },
        "POST /api/rules/{}/hook/rotate": { _, _ in Choice(action: Copy.Sure.rotate) },
        "POST /api/rules/{}/run": { _, _ in Choice(action: Copy.Sure.runRule) },
        "POST /api/running/stop": { _, _ in Choice(action: Copy.Sure.stop) },
        "POST /api/sessions/{}/clean-up": { _, _ in Choice(action: Copy.Sure.copy) },
        "POST /api/sessions/{}/git/incoming": { _, _ in Choice(action: Copy.Main.takeIn) },
        "POST /api/sessions/{}/git/bring-back": { _, _ in Choice(action: Copy.Sure.merge) },
        "POST /api/sessions/{}/git/pull-request": { _, _ in Choice(action: Copy.Sure.pull) },
        "POST /api/cloud/push": { _, _ in Choice(action: Copy.Sure.push) },
        "POST /api/sessions/{}/git/push": { _, _ in Choice(action: Copy.Sure.push) },
        "POST /api/sessions/{}/land": { _, _ in Choice(action: Copy.Sure.merge) },
        "POST /api/sessions/{}/move": { _, _ in Choice(action: Copy.Sure.move) },
        "POST /api/sessions/{}/move/reclaim": { _, _ in Choice(action: Copy.Sure.reclaim) },
        "POST /api/sessions/{}/parts/undo": { _, _ in Choice(action: Copy.Sure.discard, destructive: true) },
        "POST /api/sessions/{}/pull-requests": { _, _ in Choice(action: Copy.Sure.pulls) },
        "POST /api/sessions/{}/push-all": { _, _ in Choice(action: Copy.Sure.push) },
        "POST /api/sessions/{}/restore": { _, _ in Choice(action: Copy.Sure.restore) },
        "POST /api/sessions/{}/rewind": { _, _ in Choice(action: "Go back") }, // words: draft
        "POST /api/sessions/{}/undo-merge": { _, _ in Choice(action: Copy.Sure.undoMerge) },
        "POST /api/tools/servers": { _, _ in Choice(action: Copy.Sure.addServer) },
        "POST /api/tools/servers/{}/stop": { _, _ in Choice(action: Copy.Sure.stopServer) },
        "PUT /api/sessions/{}/computer/allowed/{}": { _, _ in Choice(action: Copy.Sure.allowApp) },
        "POST /api/sessions/{}/do": { body, _ in
            switch body["do"] as? String {
            case "land": return Choice(action: Copy.Sure.merge)
            case "commit": return Choice(action: Copy.Sure.commit)
            case "push": return Choice(action: Copy.Sure.push)
            case "clean_up": return Choice(action: Copy.Sure.copy)
            case "always_allow": return Choice(action: Copy.Sure.always)
            case "allow_site": return Choice(action: Copy.Sure.site)
            default: return nil
            }
        },
        "POST /api/approvals/{}": { body, _ in
            switch body["decision"] as? String {
            case "approve_always": return Choice(action: Copy.Sure.always)
            case "approve_session": return Choice(action: Copy.Approval.allChanges)
            case "approve_hook": return Choice(action: Copy.Sure.hook)
            case "allow_site": return Choice(action: Copy.Sure.site)
            default: return nil
            }
        },
        "POST /api/sessions/{}/request/{}": { _, action in
            switch action {
            case "merge": return Choice(action: Copy.Sure.mergePr)
            case "squash": return Choice(action: Copy.Sure.squash)
            case "close": return Choice(action: Copy.Sure.closePr)
            case "reopen": return Choice(action: Copy.Sure.reopenPr)
            case "ready": return Choice(action: Copy.Sure.ready)
            case "auto_merge": return Choice(action: Copy.Sure.autoMerge)
            case "reviewers": return Choice(action: Copy.Sure.reviewers)
            case "update_base": return Choice(action: Copy.Sure.base)
            default: return nil
            }
        },
        "POST /api/sessions/{}/git/commit": { body, _ in
            Choice(action: body["push"] as? Bool == true ? Copy.Sure.commitPush : Copy.Sure.commit)
        },
        "PATCH /api/screen/{}": { body, _ in
            body["mode"] as? String == "off" ? nil : Choice(action: ScreenWords.allow)
        },
        "PATCH /api/computer": appsHere,
        "PATCH /api/sessions/{}/computer": apps,
        "POST /api/pairing": { body, _ in
            (body["rights"] as? String ?? "all") == "all" ? Choice(action: Copy.Sure.pair) : nil
        },
        "POST /api/rules/pause-all": { body, _ in
            body["paused"] as? Bool == false ? Choice(action: Copy.Sure.enable) : nil
        },
        "POST /api/rules": enabled,
        "POST /api/rules/{}/enable": enabled,
        "POST /api/agents/mcp/requests/{}": { body, _ in
            body["decision"] as? String == "approve" ? Choice(action: Copy.Sure.merge) : nil
        },
        "POST /api/models/downloads/{}": { body, _ in
            body["do"] as? String == "cancel" ? Choice(action: Copy.Sure.download) : nil
        },
        "PATCH /api/project": { body, _ in
            if body["add_always_allowed"] != nil { return Choice(action: Copy.Sure.always) }
            if body["no_longer_allowed"] != nil { return Choice(action: Copy.Sure.revoke) }
            return body["checks"] != nil || body["checks_by_itself"] as? Bool == true ? Choice(action: Copy.Sure.trust) : nil
        },
        "POST /api/sessions/{}/checks": trust,
        "POST /api/sessions/{}/setup/retry": trust,
        "POST /api/project/actions/{}/run": trust,
        "POST /api/project/actions": trust,
        "POST /api/env/save": keys,
        "POST /api/env/paste": keys,
        "POST /api/tools/web/secret": keys,
        "PATCH /api/tools/web": access,
        "PATCH /api/tools/skills/{}": access,
        "PATCH /api/tools/servers/{}": { _, _ in Choice(action: Copy.Sure.editServer) }
    ]

    private static let apps: Pick = { body, _ in
        body["is_on"] as? Bool == true ? Choice(action: Copy.Sure.apps) : nil
    }

    private static let appsHere: Pick = { body, path in
        ["serious", "never"].contains(body["asks"] as? String ?? "") ? Choice(action: Copy.Sure.appsFree) : apps(body, path)
    }

    private static let enabled: Pick = { body, _ in
        body["enabled"] as? Bool == true ? Choice(action: Copy.Sure.enable) : nil
    }

    private static let access: Pick = { body, _ in
        Set(body.keys).isDisjoint(with: ["enabled", "scope", "projects", "allowed_domains", "blocked_domains"])
            ? nil : Choice(action: Copy.Sure.access)
    }

    private static let keys: Pick = { body, _ in
        let changes = ["remove", "replaces", "everywhere"].contains { !(body[$0] as? [String] ?? []).isEmpty }
        let take = body["take"] as? [String: String] ?? [:]
        let writes = !(body["set"] as? [String: Any] ?? [:]).isEmpty && body["only_new"] as? Bool != true
        return changes || writes || !take.isEmpty || body["clear"] as? Bool == true
            ? Choice(action: Copy.Sure.keys, destructive: true) : nil
    }

    private static let trust: Pick = { body, _ in
        if body["run_on_create"] as? Bool == true || body["run_on_settle"] as? Bool == true {
            return Choice(action: Copy.Sure.trust)
        }
        return body["trust"] != nil || body["trust_hash"] != nil || !(body["trust_hashes"] as? [String] ?? []).isEmpty
            ? Choice(action: Copy.Sure.trust) : nil
    }
}

extension Sure {
    struct Decision: Sendable {
        let client: ObjectIdentifier
        let epoch: Int
        let method: String
        let target: String
        let body: Data?
        let facts: Sure

        func replacing(_ facts: Sure) -> Decision {
            Decision(client: client, epoch: epoch, method: method, target: target, body: body, facts: facts)
        }
    }

    @MainActor final class Update {
        private(set) var facts: Sure?
        func receive(_ value: Sure) { facts = value }
    }

    @TaskLocal static var update: Update?
    @TaskLocal static var approval: Decision?

    static func normalized(_ data: Data?) throws -> Data? {
        guard let data else { return nil }
        return try JSONSerialization.data(withJSONObject: JSONSerialization.jsonObject(with: data), options: .sortedKeys)
    }
}

/// The device remembers the Mac it was paired with. A preview code is only for one request.
extension ServerStatus {
    @MainActor
    func confirmBypassDefault(
        using client: APIClient, worker: Worker?, folder: String?, presenter: SurePrompt.Present? = nil
    ) async throws -> String {
        guard bypassModes, let serverID, let present = presenter ?? SurePrompt.presenter else {
            throw APIError.notConfigured
        }
        let sample = CreateSessionRequest(title: nil, workspacePath: folder ?? defaultWorkspace,
                                          agentID: worker?.agentID ?? Worker.local, modelID: worker?.modelID ?? Worker.anyModel,
                                          reasoningEffort: .medium, agentMode: .bypass, contextLength: 0, autoApprove: false)
        let decision = try await client.prepareBypass(sample, on: serverID)
        let facts = decision.facts
        let question = Sure(title: Copy.Freely.defaultTitle, action: facts.action,
                            facts: facts.facts + [Copy.Freely.defaultScope], undo: Copy.Sure.changeBack,
                            reversible: false, destructive: true, warning: facts.warning)
        guard try await present(SurePrompt(question, client: client)) != nil else { throw CancellationError() }
        return serverID
    }
}
