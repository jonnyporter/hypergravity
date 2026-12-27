import SwiftUI

/// Read-only agent detail sheet on iPhone with phone sign-in when supported.
struct AgentDetailSheet: View {
    let agentID: String
    let initialAgent: AgentInfo
    var onAgentChanged: () -> Void = {}

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var showsOlder = false

    private var liveAgent: AgentInfo? {
        appState.agent(id: agentID)
    }

    var body: some View {
        if let agent = liveAgent {
            detailContent(agent)
        } else {
            BottomSheet(title: initialAgent.displayName) {
                SheetText(Copy.Agents.removedFromMac)
                Button(Copy.Screen.labelDone) { dismiss() }
                    .buttonStyle(.pill(.outlined))
                    .padding(.top, 26)
            }
        }
    }

    private func detailContent(_ agent: AgentInfo) -> some View {
        let status = Copy.Agents.statusLabel(for: agent)
        let facts = Copy.Agents.detailFacts(for: agent)
        let outOfDate = Copy.Agents.outOfDateNote(for: agent)
        let footer = Copy.Agents.footerNote(for: agent)

        return BottomSheet(title: agent.displayName) {
            Text(status)
                .type(.body)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 6)

            if agent.canCheckUpdate == true, let client = appState.apiClient {
                AgentProgramButton(agent: agent, client: client, updating: true) {
                    await appState.lookForAgents(again: true)
                    onAgentChanged()
                }
                .id(agent.version)
            }
            if agent.state == .checking && agent.signIn == nil {
                HStack(spacing: 12) {
                    StatusMark(kind: .working, size: 14)
                    Text(Copy.Agents.checking)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                }
                .padding(.top, 16)
            } else if Copy.Agents.showsSetup(for: agent) {
                AgentSetup(
                    agent: agent,
                    client: appState.apiClient,
                    isFilled: Copy.Agents.showsFilledSignIn(for: agent, on: .phone),
                    signIn: {
                        let error = await appState.signIn(to: agent.id)
                        if error == nil { onAgentChanged() }
                        return error
                    },
                    stop: {
                        let error = await appState.stopSigningIn(to: agent.id)
                        if error == nil { onAgentChanged() }
                        return error
                    },
                    lookAgain: {
                        await appState.lookForAgents(again: true)
                        onAgentChanged()
                    }
                )
                .padding(.top, 16)
            } else if let problem = Copy.Agents.problemLine(for: agent) {
                Text.marked(problem, code: Sized.mono, HG.ink)
                    .type(.body)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 14)
            }

            if let outOfDate {
                Text.marked(outOfDate, code: Sized.mono, HG.muted)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 12)
            }

            if !facts.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(facts) { fact in
                        factRow(fact)
                    }
                }
                .padding(.top, 18)
            }

            if !agent.usage.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    SectionLabel(Copy.Agents.usageHeading)
                    ForEach(Array(agent.usage.enumerated()), id: \.offset) { _, usage in
                        Text(usage.words())
                            .type(.small)
                            .foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.top, 18)
                .overlay(alignment: .top) { Rule() }
            }

            if !agent.notes.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(Array(agent.notes.enumerated()), id: \.offset) { _, note in
                        Text.marked(note, code: Sized.mono, HG.muted)
                            .type(.small)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.top, 14)
            }

            if agent.state == .ready && !agent.models.isEmpty {
                modelsSection(agent)
                    .padding(.top, 18)
            }

            VStack(alignment: .leading, spacing: 6) {
                if let footer {
                    Text(footer)
                }
                Text(Copy.Agents.manageOnMac)
            }
            .type(.label)
            .foregroundStyle(HG.dim)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.top, 18)

            Button(Copy.Screen.labelDone) { dismiss() }
                .buttonStyle(.pill(.outlined))
                .padding(.top, 22)
        }
    }

    @ViewBuilder
    private func factRow(_ fact: Copy.Agents.Fact) -> some View {
        let valueStyle: TypeStyle = fact.isMono ? .monoSmall : .small
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 2) {
                    Text(fact.title)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                    Text(verbatim: fact.value)
                        .type(valueStyle)
                        .foregroundStyle(HG.ink)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 14) {
                    Text(fact.title)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                    Spacer(minLength: 8)
                    Text(verbatim: fact.value)
                        .type(valueStyle)
                        .foregroundStyle(HG.ink)
                        .multilineTextAlignment(.trailing)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }

    private func modelsSection(_ agent: AgentInfo) -> some View {
        let sections = agent.modelSections
        return VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Agents.modelsHeading)
                .padding(.bottom, 6)
            ForEach(sections.current) { model in
                modelRow(agent, model, hasRule: model.id != sections.current.first?.id)
            }
            if sections.hasOlder {
                Button { showsOlder.toggle() } label: {
                    HStack(spacing: 12) {
                        Text(Copy.Models.olderVersions)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Chevron(direction: showsOlder ? .up : .down, width: 8, lineWidth: 1.5)
                            .foregroundStyle(HG.dim)
                    }
                    .padding(.vertical, 8)
                    .frame(minHeight: 44)
                    .overlay(alignment: .top) { if !sections.current.isEmpty { Rule() } }
                }
                .buttonStyle(.row)
                .accessibilityElement(children: .combine)
                .accessibilityValue(showsOlder ? Copy.Files.isOpen : Copy.Files.isClosed)
                if showsOlder {
                    ForEach(sections.older) { model in
                        modelRow(agent, model, hasRule: true)
                    }
                }
            }
        }
        .padding(.top, 10)
        .overlay(alignment: .top) { Rule() }
    }

    private func modelRow(_ agent: AgentInfo, _ model: AgentInfo.Model, hasRule: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(model.name)
                .type(.small)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            if let trailing = agent.trailingWord(for: model) {
                Text(trailing)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize()
            }
        }
        .padding(.vertical, 8)
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }
}
