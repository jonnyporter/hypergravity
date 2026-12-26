import SwiftUI

/// Shared detail and history view for a single rule. Uses only `shared/Design/` primitives.
struct RuleDetailView: View {
    @Bindable var model: RuleDetailModel
    var onBack: () -> Void
    var onEdit: (RuleDetail) -> Void
    var onOpenFile: (String) -> Void
    var onOpenProject: ((String) -> Void)?
    var onCopy: ((String) -> Void)?
    var onRequireFreshAuth: (() async -> Bool)?
    var onDeleted: () -> Void

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var expandedRunIDs: Set<String> = []
    @State private var confirmingDelete = false
    @State private var removeFileOnDelete = false
    @State private var copiedItem: CopiedItem?

    private struct CopiedItem: Equatable {
        let label: String
        let value: String
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            Rule()
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 18) {
                    if !model.isSupported {
                        NoteBox(text: Copy.Rules.updateMac)
                    } else if model.isLoading && model.rule == nil {
                        HStack(spacing: 12) {
                            OrbitRing(size: 18)
                            Text(Copy.Rules.loading)
                                .type(.body)
                                .foregroundStyle(HG.muted)
                        }
                        .padding(.vertical, 24)
                    } else if let detail = model.rule {
                        detailBody(detail)
                    } else if let problem = model.problem {
                        Text(problem)
                            .type(.small)
                            .foregroundStyle(HG.bad)
                        Button(Copy.Rules.tryAgain) { Task { await model.load() } }
                            .buttonStyle(.pill(.filled, height: 44, fillsWidth: false))
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.vertical, 16)
                .frame(maxWidth: 720, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
        }
        .background(HG.background)
        .task {
            if !model.hasLoaded {
                await model.load()
            }
        }
        .onChange(of: model.oneTimeSecret) { _, _ in
            copiedItem = nil
        }
        .onDisappear {
            model.clearOneTimeSecret()
        }
    }

    private var header: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 12))
        return layout {
            #if os(iOS)
            Button(action: onBack) {
                Chevron(direction: .back, width: 8, lineWidth: 1.8)
                    .foregroundStyle(HG.ink)
                    .frame(width: 44, height: 44)
            }
            .buttonStyle(.row)
            .accessibilityLabel(Copy.Rules.back)
            #else
            Button(action: onBack) {
                HStack(spacing: 6) {
                    Chevron(direction: .back)
                    Text(Copy.Rules.back)
                }
            }
            .buttonStyle(.quiet(HG.muted, .row, alignment: .leading))
            #endif
            if let title = title {
                Text(title)
                    .type(.bar)
                    .foregroundStyle(HG.ink)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !typeSize.isAccessibilitySize { Spacer(minLength: 8) }
            if let detail = model.rule, model.isSupported {
                let summary = RuleSummary(
                    id: detail.id,
                    enabled: detail.enabled,
                    enabledHash: detail.enabledHash,
                    currentHash: detail.currentHash,
                    pausedReason: detail.pausedReason
                )
                let canEnable = RulesCapabilities.forDevice(model.device, isReachable: model.isReachable).canEnable(summary)
                Toggle(isOn: Binding(
                    get: { detail.enabled && detail.pausedReasonKind == nil },
                    set: { isOn in Task { await model.setEnabled(isOn) } }
                )) {
                    EmptyView()
                }
                .labelsHidden()
                .toggleStyle(SwitchStyle())
                .frame(width: 72)
                .accessibilityLabel(detail.spec?.name ?? detail.id)
                .disabled(model.isBusy || (!detail.enabled && !canEnable))
            }
        }
        #if os(iOS)
        .padding(.leading, 12)
        .padding(.trailing, Space.side)
        .frame(minHeight: 44)
        .padding(.top, 3)
        #else
        .padding(.horizontal, Space.side)
        .padding(.vertical, 10)
        #endif
    }

    @ViewBuilder
    private func detailBody(_ detail: RuleDetail) -> some View {
        statusNotices(detail)
        webhookSection(detail)
        if !model.heldSteps.isEmpty {
            heldStepsSection(model.heldSteps)
        }
        if let problem = model.problem {
            VStack(alignment: .leading, spacing: 8) {
                Text(problem)
                    .type(.small)
                    .foregroundStyle(HG.bad)
                if model.isFileMissing {
                    Button(Copy.Rules.tryAgain) { Task { await model.load() } }
                        .buttonStyle(.quiet(HG.ink, .smallStrong, alignment: .leading))
                }
            }
        }
        actionRow(detail)
        Rule()
        if let spec = detail.spec {
            partsSection(spec)
            Rule()
        }
        if confirmingDelete {
            deleteConfirmation(detail)
            Rule()
        }
        historySection
    }

    @ViewBuilder
    private func statusNotices(_ detail: RuleDetail) -> some View {
        if !model.isReachable {
            NoteBox(text: Copy.Rules.macNotReachable)
        }
        if detail.isFileChanged {
            NoteBox(text: Copy.Rules.fileChanged)
            if let diff = detail.fileChangedDiff, !diff.isEmpty {
                monoScrollBlock(diff)
            }
            Button(Copy.Rules.openFile) { onOpenFile(detail.filePath) }
                .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
        }
        if detail.isDiskLow {
            NoteBox(text: Copy.Rules.diskLow)
            if let onOpenProject, !detail.projectPath.isEmpty {
                Button(Copy.Rules.openProject) { onOpenProject(detail.projectPath) }
                    .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
            }
        }
        if detail.isFailedThreeTimes {
            Text(Copy.Rules.failedThree)
                .type(.smallStrong)
                .foregroundStyle(HG.bad)
        }
        if detail.relaySupportsHooks == false {
            NoteBox(text: Copy.Rules.relayMissing)
        }
        if detail.usesExternalAgent {
            NoteBox(text: Copy.Rules.externalBudget)
        }
    }

    @ViewBuilder
    private func webhookSection(_ detail: RuleDetail) -> some View {
        if model.device == .mac, let banner = model.oneTimeSecret {
            VStack(alignment: .leading, spacing: 8) {
                NoteBox(text: Copy.Rules.copyOnceNote)
                if let url = banner.hookURL, !url.isEmpty {
                    copyableMonoRow(Copy.Rules.hookAddress, value: url)
                }
                copyableMonoRow(Copy.Rules.hookSecret, value: banner.secret)
                Button(Copy.Rules.dismiss) { model.clearOneTimeSecret() }
                    .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
            }
            Rule()
        } else if let hookURL = detail.hookURL, !hookURL.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                if model.device == .mac {
                    copyableMonoRow(Copy.Rules.hookAddress, value: hookURL)
                } else {
                    Text(Copy.Rules.macOnlyHook)
                        .type(.label)
                        .foregroundStyle(HG.dim)
                }
            }
            Rule()
        } else if detail.spec?.when.kind == .webhook && model.device != .mac {
            Text(Copy.Rules.macOnlyHook)
                .type(.label)
                .foregroundStyle(HG.dim)
            Rule()
        }
    }

    private func heldStepsSection(_ steps: [RuleStepRun]) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            SectionLabel(Copy.Rules.waitingSection)
            ForEach(Array(steps.enumerated()), id: \.element.id) { index, step in
                let isPrimary = index == 0
                let hasHash = !(step.payloadSHA256?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
                VStack(alignment: .leading, spacing: 10) {
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        StatusMark(kind: step.isUncertain ? .unfinished : .waiting, size: 12)
                        RowText(
                            title: step.action ?? step.stepID,
                            note: step.isUncertain ? Copy.Rules.uncertain : step.error
                        )
                    }
                    if let preview = step.payloadPreview, !preview.isEmpty {
                        monoScrollBlock(preview)
                    }
                    if let hash = step.payloadSHA256, !hash.isEmpty {
                        Text(Copy.Phrase.payloadHash("\(Copy.Rules.payloadHashLabel)", "\(hash)"))
                            .type(.monoSmall)
                            .foregroundStyle(HG.dim)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                    if step.isUncertain {
                        ButtonPair(spacing: 10) {
                            Button(Copy.Rules.markDone) {
                                Task {
                                    await model.decide(
                                        step: step,
                                        decision: .markDone,
                                        requireFreshAuth: onRequireFreshAuth
                                    )
                                }
                            }
                            .buttonStyle(.pill(isPrimary ? .filled : .outlined, height: 44, fillsWidth: true))
                            .disabled(model.isBusy)

                            Button(Copy.Rules.cancelRun) {
                                Task { await model.decide(step: step, decision: .cancel) }
                            }
                            .buttonStyle(.pill(.outlined, height: 44, fillsWidth: true))
                            .disabled(model.isBusy)
                        }
                    } else {
                        ButtonPair(spacing: 10) {
                            Button(Copy.Rules.allow) {
                                Task {
                                    await model.decide(
                                        step: step,
                                        decision: .allow,
                                        requireFreshAuth: onRequireFreshAuth
                                    )
                                }
                            }
                            .buttonStyle(.pill(isPrimary ? .filled : .outlined, height: 44, fillsWidth: true))
                            .disabled(model.isBusy || !hasHash)

                            Button(Copy.Rules.deny) {
                                Task { await model.decide(step: step, decision: .deny) }
                            }
                            .buttonStyle(.pill(.outlined, height: 44, fillsWidth: true))
                            .disabled(model.isBusy)
                        }
                        Button(Copy.Rules.cancelRun) {
                            Task { await model.decide(step: step, decision: .cancel) }
                        }
                        .buttonStyle(.quiet(HG.bad, .small, alignment: .leading))
                        .disabled(model.isBusy)
                    }
                }
                .padding(.vertical, 8)
                Rule()
            }
        }
    }

    private func actionRow(_ detail: RuleDetail) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            ButtonPair(spacing: 12) {
                Button(Copy.Rules.runNow) {
                    Task { await model.runNow() }
                }
                .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
                .disabled(!model.canRunNow)

                Button(Copy.Rules.openFile) { onOpenFile(detail.filePath) }
                    .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
            }
            ButtonPair(spacing: 12) {
                Button(Copy.Rules.edit) { onEdit(detail) }
                    .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    .disabled(!model.isReachable)

                if model.device == .mac && (detail.hookURL != nil || detail.spec?.when.kind == .webhook) {
                    Button(Copy.Rules.rotateSecret) {
                        Task { await model.rotateHookSecret() }
                    }
                    .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    .disabled(model.isBusy || !model.isReachable)
                }

                Button(Copy.Rules.deleteRule) { confirmingDelete = true }
                    .buttonStyle(.quiet(HG.bad, .small, alignment: .leading))
                    .disabled(model.isBusy || !model.isReachable)
            }
        }
    }

    private func partsSection(_ spec: RuleSpec) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            partRow(Copy.Rules.partWhen, value: whenSummary(spec.when))
            partRow(Copy.Rules.partWhere, value: whereSummary(spec.place))
            partRow(Copy.Rules.partWho, value: whoSummary(spec.who))
            partRow(Copy.Rules.partMayDo, value: mayDoSummary(spec.mayDo))
            partRow(
                Copy.Rules.partStopWhen,
                value: Copy.Screen.labelMinDayFailures("\(spec.stop.maxMinutes)", "\(CountWords.number(spec.stop.maxTokens))", "\(spec.stop.maxRunsPerDay)", "\(spec.stop.maxConsecutiveFailures)")
            )
        }
    }

    private func partRow(_ title: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            SectionLabel(title)
            Text(value)
                .type(.small)
                .foregroundStyle(HG.ink)
                .lineLimit(3)
                .truncationMode(.middle)
        }
    }

    private func deleteConfirmation(_ detail: RuleDetail) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(Copy.Rules.deleteAsk(detail.spec?.name ?? detail.id))
                .type(.rowStrong)
                .foregroundStyle(HG.ink)
            Text(Copy.Rules.deleteNote)
                .type(.small)
                .foregroundStyle(HG.muted)
            Toggle(isOn: $removeFileOnDelete) {
                Text(Copy.Rules.removeRuleFile)
                    .type(.small)
                    .foregroundStyle(HG.ink)
            }
            .toggleStyle(SwitchStyle())
            ButtonPair(spacing: 10) {
                Button(Copy.Rules.cancel) {
                    confirmingDelete = false
                    removeFileOnDelete = false
                }
                .buttonStyle(.pill(.outlined, height: 44, fillsWidth: true))
                Button(Copy.Rules.delete) {
                    Task {
                        if await model.deleteRule(removeFile: removeFileOnDelete) {
                            onDeleted()
                        }
                    }
                }
                .buttonStyle(.pill(.removing, height: 44, fillsWidth: true))
                .disabled(model.isBusy)
            }
        }
    }

    private var historySection: some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Rules.history)
                .padding(.bottom, 8)
            if model.runs.isEmpty {
                Text(Copy.Rules.noHistory)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 8)
            } else {
                ForEach(model.runs) { run in
                    runRow(run)
                    Rule()
                }
                if model.runsHasMore {
                    Button(Copy.Rules.loadMore) {
                        Task { await model.loadMoreRuns() }
                    }
                    .buttonStyle(.quiet(HG.accentText, .smallStrong, alignment: .leading))
                    .disabled(model.isLoadingRuns)
                    .padding(.vertical, 6)
                }
            }
        }
    }

    private func runRow(_ run: RuleRun) -> some View {
        let isExpanded = expandedRunIDs.contains(run.runID)
        let when = RuleFormatting.shortRunTime(run.startedAt) ?? run.startedAt
        let line = run.isQuiet ? Copy.Rules.quietNone : (run.summary ?? run.state.rawValue)
        return VStack(alignment: .leading, spacing: 6) {
            Button {
                if isExpanded { expandedRunIDs.remove(run.runID) }
                else { expandedRunIDs.insert(run.runID) }
            } label: {
                HStack(alignment: .center, spacing: 10) {
                    StatusMark(kind: runMark(run), size: 12)
                    Text(run.isQuiet ? "\(when), \(Copy.Rules.quietNone)" : "\(when), \(line)")
                        .type(.small)
                        .foregroundStyle(run.state == .failed ? HG.bad : HG.ink)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                    Spacer(minLength: 8)
                    Chevron(direction: isExpanded ? .up : .down, width: 8)
                        .foregroundStyle(HG.dim)
                }
                .padding(.vertical, 10)
            }
            .buttonStyle(.row)

            if isExpanded {
                if run.steps.isEmpty {
                    Text(Copy.Rules.emptyHistorySteps)
                        .type(.label)
                        .foregroundStyle(HG.dim)
                        .padding(.leading, 22)
                        .padding(.bottom, 8)
                } else {
                    ForEach(run.steps) { step in
                        VStack(alignment: .leading, spacing: 4) {
                            HStack(spacing: 8) {
                                StatusMark(kind: stepMark(step.state), size: 10)
                                Text(Copy.Phrase.stepState("\(step.stepID)", "\(step.kind.rawValue)", "\(step.state.rawValue)"))
                                    .type(.monoSmall)
                                    .foregroundStyle(HG.muted)
                            }
                            if let error = step.error, !error.isEmpty {
                                Text(error)
                                    .type(.label)
                                    .foregroundStyle(HG.bad)
                            }
                            if let result = step.resultJSON, !result.isEmpty {
                                monoScrollBlock(result)
                            }
                        }
                        .padding(.leading, 22)
                        .padding(.bottom, 8)
                    }
                }
            }
        }
    }

    private func copyableMonoRow(_ label: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(label)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                Spacer()
                if let onCopy {
                    Button(copiedItem == CopiedItem(label: label, value: value) ? Copy.Rules.copied : Copy.Rules.copy) {
                        onCopy(value)
                        copiedItem = CopiedItem(label: label, value: value)
                    }
                    .buttonStyle(.quiet(HG.accentText, .label))
                }
            }
            ScrollView(.horizontal) {
                Text(value)
                    .type(.monoSmall)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
            }
            .padding(10)
            .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.code) }
        }
    }

    private func monoScrollBlock(_ text: String) -> some View {
        ScrollView([.horizontal, .vertical]) {
            Text(text)
                .type(.monoSmall)
                .foregroundStyle(HG.ink)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .frame(maxHeight: 220)
        .padding(10)
        .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.code) }
    }

    private func runMark(_ run: RuleRun) -> StatusMark.Kind {
        switch run.state {
        case .pending, .running: return .working
        case .waiting: return .waiting
        case .succeeded: return run.isQuiet ? .done : .arrived
        case .failed: return .failed
        case .cancelled, .uncertain, .pausedDisk, .unknown: return .unfinished
        }
    }

    private func stepMark(_ state: RuleStepState) -> StatusMark.Kind {
        switch state {
        case .pending, .running: return .working
        case .waitingApproval, .waitingQuestion: return .waiting
        case .succeeded: return .arrived
        case .failed, .denied: return .failed
        case .skipped, .uncertain, .pausedDisk, .unknown: return .unfinished
        }
    }

    /// The sentence the rule was written as, which says more than its name or its number.
    private var title: String? {
        guard let rule = model.rule else { return nil }
        return [rule.spec?.sentence, rule.spec?.name].compactMap { $0 }.first { !$0.isEmpty } ?? rule.id
    }

    private func whenSummary(_ when: RuleWhen) -> String {
        switch when.kind {
        case .schedule:
            let days = when.days.map(\.shortLabel).joined(separator: ", ")
            return "\(days) \(when.time ?? ""), \(when.zone)"
        case .local:
            return when.event.map(Copy.Rules.event) ?? Copy.Rules.triggerLocal
        case .github:
            let list = (when.events.isEmpty ? [when.event ?? ""] : when.events).map(Copy.Rules.event).joined(separator: ", ")
            return "\(Copy.Rules.triggerGitHub): \(list)"
        case .webhook:
            return "\(Copy.Rules.triggerWebhook) (\(when.format?.rawValue ?? RuleWebhookFormat.hmacV1.rawValue))"
        case .unknown:
            return Copy.Rules.triggerLabel
        }
    }

    private func whereSummary(_ place: RuleWhere) -> String {
        let mode = place.session == .same ? Copy.Rules.sessionSame : Copy.Rules.sessionNew
        let copy = place.copy ? Copy.Rules.ownCopyLabel : ""
        // A point stands for the project itself and says nothing to anybody.
        return [place.projectRel == "." ? "" : place.projectRel, mode, copy].filter { !$0.isEmpty }.joined(separator: ", ")
    }

    private func whoSummary(_ who: RuleWho) -> String {
        let agent = who.agent == "local" ? Copy.Rules.agentOnYourMac : who.agent
        return who.model == "default" || who.model.isEmpty ? agent : "\(agent), \(who.model)"
    }

    private func mayDoSummary(_ mayDo: RuleMayDo) -> String {
        var parts = [AgentMode(rawValue: mayDo.mode.rawValue)?.label ?? mayDo.mode.rawValue]
        if !mayDo.commands.isEmpty { parts.append(mayDo.commands.joined(separator: ", ")) }
        if !mayDo.paths.isEmpty { parts.append(mayDo.paths.joined(separator: ", ")) }
        return parts.joined(separator: ", ")
    }
}
