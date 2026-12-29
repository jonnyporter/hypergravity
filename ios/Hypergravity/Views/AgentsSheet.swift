import SwiftUI

/// Sheet listing collaborating agents and swarms for the active session on iPhone.
struct AgentsSheet: View {
    struct SwarmMember: Identifiable, Equatable {
        let id: String
        let name: String
        let task: String?
        let model: String?
        let status: StatusMark.Kind
    }

    struct Entry: Identifiable, Equatable {
        let id: String
        let helper: ToolCallItem
        let children: [ToolCallItem]
        let sessionID: String?
        let providerID: String
        let title: String
        let task: String?
        let model: String?
        let isSwarm: Bool
        let swarmTitle: String?
        let swarmMembers: [SwarmMember]

        var activeCount: Int {
            if isSwarm {
                return swarmMembers.filter { $0.status == .working }.count
            }
            return helper.status == .running ? 1 : 0
        }

        var totalCount: Int {
            isSwarm ? max(1, swarmMembers.count) : 1
        }

        var displayStatus: StatusMark.Kind {
            if isSwarm {
                if swarmMembers.contains(where: { $0.status == .working }) { return .working }
                if swarmMembers.contains(where: { $0.status == .failed }) { return .failed }
                if swarmMembers.allSatisfy({ $0.status == .unfinished }) { return .unfinished }
                return .arrived
            }
            return StepWords.statusKind(helper)
        }
    }

    @ObservedObject var chat: ChatModel
    @Binding var selectedID: String?

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dismiss) private var dismiss

    static func workerStatus(
        toolStatus: ToolCallStatus,
        isKilled: Bool,
        explicitStatus: String?
    ) -> StatusMark.Kind {
        if isKilled { return .unfinished }
        if let raw = explicitStatus?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(), !raw.isEmpty {
            switch raw {
            case "working", "running", "active", "starting":
                return .working
            case "waiting", "pending", "pending_approval", "waiting_answer":
                return .waiting
            case "failed", "error":
                return .failed
            case "killed", "stopped", "unfinished", "cancelled", "canceled", "rejected":
                return .unfinished
            case "done", "completed", "complete", "arrived", "idle", "ready":
                return .arrived
            default:
                break
            }
        }
        switch toolStatus {
        case .running:
            return .working
        case .pendingApproval, .waitingAnswer:
            return .waiting
        case .error:
            return .failed
        case .rejected:
            return .unfinished
        case .completed:
            return .arrived
        }
    }

    static func collect(
        from messages: [ChatMessage],
        parentAgentID: String,
        parentIsActive: Bool
    ) -> [Entry] {
        _ = parentIsActive
        let tools = messages.flatMap(\.toolCalls)
        var childrenByParent: [String: [ToolCallItem]] = [:]
        var killedMembersByParent: [String: Set<String>] = [:]
        var modelOverridesByParent: [String: [String: String]] = [:]
        for tool in tools {
            if let parent = tool.parentCallID, !parent.isEmpty, parent != tool.id {
                childrenByParent[parent, default: []].append(tool)
                if tool.name == "helper", tool.status != .error, tool.status != .rejected {
                    let args = tool.parsedArguments
                    if (args["kind"] as? String) == "swarm",
                       let target = (args["agent"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
                       !target.isEmpty {
                        let swarmAction = (args["swarm_action"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
                        if swarmAction == "kill" {
                            killedMembersByParent[parent, default: []].insert(target)
                        } else if swarmAction == "model",
                                  let newModel = (args["model"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
                                  !newModel.isEmpty {
                            modelOverridesByParent[parent, default: [:]][target] = newModel
                        }
                    }
                }
            }
        }
        let knownCanonicalProviders: Set<String> = ["antigravity", "claude", "codex", "local"]
        return tools.compactMap { tool in
            guard tool.name == "helper", tool.parentCallID == nil else { return nil }
            let args = tool.parsedArguments
            let kind = (args["kind"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let swarmAction = (args["swarm_action"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            if kind == "swarm", swarmAction != "add" {
                return nil
            }
            let sessionID = (args["session"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let cleanSession = (sessionID?.isEmpty == false) ? sessionID : nil
            let rawAgent = (args["agent"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let title = (rawAgent?.isEmpty == false ? rawAgent : tool.helperName) ?? Copy.Screen.labelOtherAgent
            let rawTask = (args["task"] as? String ?? args["prompt"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let task = (rawTask?.isEmpty == false) ? rawTask : nil
            let rawModel = (args["model"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let modelOverrides = modelOverridesByParent[tool.id] ?? [:]
            let baseModel = (rawModel?.isEmpty == false) ? rawModel : nil
            let model = modelOverrides[title] ?? baseModel
            let explicitProvider = StepWords.providerID(tool, fallback: nil)
            let finalProvider: String
            if let explicitProvider {
                let canonical = ProviderMark.canonicalID(for: explicitProvider)
                finalProvider = canonical.isEmpty ? ProviderMark.canonicalID(for: parentAgentID) : canonical
            } else if let rawAgent, knownCanonicalProviders.contains(ProviderMark.canonicalID(for: rawAgent)) {
                finalProvider = ProviderMark.canonicalID(for: rawAgent)
            } else {
                finalProvider = ProviderMark.canonicalID(for: parentAgentID)
            }
            let isSwarm = kind == "swarm" && swarmAction == "add"
            let rawSwarmTitle = (args["swarm_title"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
            let swarmTitle = (rawSwarmTitle?.isEmpty == false) ? rawSwarmTitle : nil
            let killedForParent = killedMembersByParent[tool.id] ?? []
            let explicitSwarmStatus = (args["swarm_status"] as? String) ?? (args["status"] as? String)
            var members: [SwarmMember] = []
            if isSwarm {
                if let rawMembers = args["swarm_workers"] as? [[String: Any]], !rawMembers.isEmpty {
                    members = rawMembers.enumerated().map { idx, item in
                        let mname = (item["name"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "\(title)-\(idx + 1)"
                        let mtask = (item["task"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
                        let mmodel = (item["model"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
                        let mstatus = (item["status"] as? String) ?? explicitSwarmStatus
                        let isKilled = killedForParent.contains(mname) || killedForParent.contains(title)
                        let status = workerStatus(toolStatus: tool.status, isKilled: isKilled, explicitStatus: mstatus)
                        return SwarmMember(
                            id: "\(tool.id)::\(mname)",
                            name: mname,
                            task: (mtask?.isEmpty == false) ? mtask : task,
                            model: modelOverrides[mname] ?? modelOverrides[title] ?? ((mmodel?.isEmpty == false) ? mmodel : baseModel),
                            status: status
                        )
                    }
                } else {
                    let isKilled = killedForParent.contains(title)
                    let status = workerStatus(toolStatus: tool.status, isKilled: isKilled, explicitStatus: explicitSwarmStatus)
                    members = [SwarmMember(id: "\(tool.id)::\(title)", name: title, task: task, model: model, status: status)]
                }
            }
            return Entry(
                id: tool.id,
                helper: tool,
                children: childrenByParent[tool.id] ?? [],
                sessionID: cleanSession,
                providerID: finalProvider,
                title: title,
                task: task,
                model: model,
                isSwarm: isSwarm,
                swarmTitle: swarmTitle,
                swarmMembers: members
            )
        }
    }

    private var entries: [Entry] {
        Self.collect(
            from: chat.socket.messages,
            parentAgentID: chat.session.agentID ?? "",
            parentIsActive: chat.isWorking
        )
    }

    private var activeEntry: Entry? {
        guard let selectedID else { return nil }
        return entries.first { entry in
            entry.id == selectedID
                || entry.sessionID == selectedID
                || entry.swarmMembers.contains { $0.id == selectedID }
        }
    }

    private var activeMember: SwarmMember? {
        guard let selectedID, let entry = activeEntry, entry.isSwarm else { return nil }
        return entry.swarmMembers.first { $0.id == selectedID }
    }

    private static func providerBreakdown(for list: [Entry]) -> [(id: String, count: Int)] {
        var counts: [String: Int] = [:]
        for entry in list {
            counts[entry.providerID, default: 0] += entry.totalCount
        }
        return counts
            .map { (id: $0.key, count: $0.value) }
            .sorted { $0.count > $1.count || ($0.count == $1.count && $0.id < $1.id) }
    }

    var body: some View {
        let list = entries
        NavigationStack {
            Group {
                if let entry = activeEntry {
                    detailView(entry, member: activeMember)
                } else if list.isEmpty {
                    VStack(alignment: .leading, spacing: 12) {
                        Text(Copy.Screen.labelOtherAgent)
                            .type(.body)
                            .foregroundStyle(HG.muted)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 20)
                } else {
                    listView(list)
                }
            }
            .background(HG.raised.ignoresSafeArea())
            .navigationTitle(activeMember?.name ?? activeEntry?.title ?? Copy.Helpers.agents)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if activeEntry != nil {
                    ToolbarItem(placement: .topBarLeading) {
                        Button(Copy.Helpers.agents) { selectedID = nil }
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button(Copy.Screen.labelDone) { dismiss() }
                }
            }
        }
        .presentationDetents([.medium, .large])
        .presentationCornerRadius(28)
        .presentationBackground(HG.raised)
        .preferredColorScheme(.dark)
    }

    private func listView(_ list: [Entry]) -> some View {
        let activeTotal = list.reduce(0) { $0 + $1.activeCount }
        let totalAgents = list.reduce(0) { $0 + $1.totalCount }
        let providerCounts = Self.providerBreakdown(for: list)
        let swarmEntries = list.filter(\.isSwarm)
        let regularEntries = list.filter { !$0.isSwarm }
        let grouped = Dictionary(grouping: swarmEntries) { $0.swarmTitle ?? Copy.Helpers.swarm }
        let groupTitles = grouped.keys.sorted()

        return VStack(spacing: 0) {
            HStack(spacing: 10) {
                if activeTotal > 0 {
                    StatusMark(kind: .working, size: 12)
                    Text(Copy.Helpers.working)
                        .type(.smallStrong)
                        .foregroundStyle(HG.ink)
                }
                Text(Copy.Helpers.count(totalAgents))
                    .type(.smallStrong)
                    .foregroundStyle(activeTotal > 0 ? HG.muted : HG.ink)
                Spacer(minLength: 0)
                HStack(spacing: 6) {
                    ForEach(providerCounts, id: \.id) { item in
                        HStack(spacing: 4) {
                            ProviderMark(providerID: item.id, size: 12)
                            Text("\(item.count)")
                                .type(.label)
                                .foregroundStyle(HG.muted)
                        }
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(HG.code, in: Capsule())
                    }
                }
            }
            .padding(.horizontal, Space.side)
            .padding(.vertical, 12)
            Rule()

            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(groupTitles, id: \.self) { groupTitle in
                        swarmGroup(title: groupTitle, entries: grouped[groupTitle] ?? [])
                    }
                    if !regularEntries.isEmpty {
                        if !swarmEntries.isEmpty {
                            Text(Copy.Helpers.agents)
                                .type(.label)
                                .foregroundStyle(HG.dim)
                                .padding(.horizontal, Space.side)
                                .padding(.top, 14)
                                .padding(.bottom, 4)
                        }
                        ForEach(Array(regularEntries.enumerated()), id: \.element.id) { index, entry in
                            if index > 0 { Rule() }
                            entryRow(entry)
                        }
                    }
                }
                .padding(.bottom, 24)
            }
        }
    }

    private func swarmGroup(title: String, entries group: [Entry]) -> some View {
        let members = group.flatMap(\.swarmMembers)
        let activeCount = members.filter { $0.status == .working }.count
        return VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                StatusMark(kind: activeCount > 0 ? .working : .arrived, size: 12)
                Text(title)
                    .type(.smallStrong)
                    .foregroundStyle(HG.ink)
                Spacer(minLength: 0)
                Text(Copy.Helpers.count(members.count))
                    .type(.label)
                    .foregroundStyle(HG.muted)
            }
            .padding(.horizontal, Space.side)
            .padding(.vertical, 10)
            .background(HG.code.opacity(0.6))
            ForEach(group) { entry in
                ForEach(entry.swarmMembers) { member in
                    Rule()
                    memberRow(entry: entry, member: member)
                }
            }
            Rule()
        }
    }

    private func memberRow(entry: Entry, member: SwarmMember) -> some View {
        Button { selectedID = member.id } label: {
            HStack(alignment: .top, spacing: 10) {
                StatusMark(kind: member.status, size: 12).padding(.top, 4)
                ProviderMark(providerID: entry.providerID, size: 15).padding(.top, 2)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(member.name)
                            .type(.smallStrong)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                        Text(ProviderMark.displayName(for: entry.providerID))
                            .type(.label)
                            .foregroundStyle(HG.dim)
                    }
                    if let model = member.model {
                        Text(verbatim: model)
                            .type(.label)
                            .foregroundStyle(HG.muted)
                            .lineLimit(1)
                    }
                    if let task = member.task {
                        Text(verbatim: task)
                            .type(.small)
                            .foregroundStyle(HG.muted)
                            .lineLimit(2)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, Space.side)
            .padding(.vertical, 12)
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
    }

    private func entryRow(_ entry: Entry) -> some View {
        Button { selectedID = entry.sessionID ?? entry.id } label: {
            HStack(alignment: .top, spacing: 10) {
                StatusMark(kind: entry.displayStatus, size: 12).padding(.top, 4)
                ProviderMark(providerID: entry.providerID, size: 15).padding(.top, 2)
                VStack(alignment: .leading, spacing: 3) {
                    Text(verbatim: entry.title)
                        .type(.smallStrong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(2)
                    HStack(spacing: 6) {
                        Text(ProviderMark.displayName(for: entry.providerID))
                            .type(.label)
                            .foregroundStyle(HG.dim)
                        if entry.sessionID != nil {
                            Text(Copy.Helpers.interactive)
                                .type(.label)
                                .foregroundStyle(HG.accentText)
                        }
                        if !entry.children.isEmpty {
                            Text(Copy.Helpers.followUps(entry.children.count))
                                .type(.label)
                                .foregroundStyle(HG.dim)
                        }
                    }
                    if let task = entry.task {
                        Text(verbatim: task)
                            .type(.small)
                            .foregroundStyle(HG.muted)
                            .lineLimit(2)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, Space.side)
            .padding(.vertical, 12)
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
    }

    private func detailView(_ entry: Entry, member: SwarmMember?) -> some View {
        let headerStatus = member?.status ?? entry.displayStatus
        let headerTask = member?.task ?? entry.task
        let visibleChildren: [ToolCallItem] = {
            guard let member else { return entry.children }
            return entry.children.filter { child in
                if child.helperName == member.name { return true }
                let target = (child.parsedArguments["agent"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines)
                return target == member.name
            }
        }()
        return ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack(spacing: 10) {
                    StatusMark(kind: headerStatus, size: 12)
                    ProviderMark(providerID: entry.providerID, size: 16)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(ProviderMark.displayName(for: entry.providerID))
                            .type(.smallStrong)
                            .foregroundStyle(HG.ink)
                        if let model = member?.model ?? entry.model {
                            Text(verbatim: model)
                                .type(.label)
                                .foregroundStyle(HG.muted)
                        }
                    }
                    Spacer(minLength: 0)
                }

                if let sessionID = entry.sessionID {
                    Button(Copy.Screen.labelOpen) {
                        dismiss()
                        navigator.openSession(id: sessionID, in: appState, tipJar: tipJar)
                    }
                    .buttonStyle(.pill(.outlined))
                }

                if let task = headerTask {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(Copy.Helpers.task)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                        Text(verbatim: task)
                            .type(.small)
                            .foregroundStyle(HG.ink)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }

                if !visibleChildren.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(Copy.Helpers.activity)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                        ForEach(visibleChildren) { child in
                            VStack(alignment: .leading, spacing: 4) {
                                Text(StepWords.describe(child).plain)
                                    .type(.smallStrong)
                                    .foregroundStyle(HG.ink)
                                if let task = StepWords.askedTask(child) {
                                    Text(verbatim: task)
                                        .type(.small)
                                        .foregroundStyle(HG.muted)
                                        .textSelection(.enabled)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                if let out = StepWords.readableOutput(child) {
                                    OutputBox(text: out, isRunning: child.status == .running, isBad: child.status == .error, wraps: true)
                                }
                            }
                            .padding(12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(HG.code, in: RoundedRectangle(cornerRadius: Space.cardRadius))
                        }
                    }
                }

                if let output = StepWords.readableOutput(entry.helper) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(Copy.Helpers.result)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                        OutputBox(text: output, isRunning: entry.helper.status == .running, isBad: entry.helper.status == .error, wraps: true)
                    }
                }
            }
            .padding(.horizontal, Space.side)
            .padding(.vertical, 16)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}
