import SwiftUI

/// Shared editor view for creating or editing a rule using only `shared/Design/` primitives.
struct RuleEditorView: View {
    @Bindable var model: RuleEditorModel
    var onBack: () -> Void
    var onSaved: (RuleMutationResponse) -> Void
    /// What stands under the head, such as the phone's choice of project.
    var belowHead: AnyView?

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var commandsText = ""
    @State private var pathsText = ""
    @State private var labelsText = ""
    @State private var newFilterKey = ""
    @State private var newFilterOp: RuleFilterOp = .eq
    @State private var newFilterValue = ""
    @State private var didSeedLists = false
    /// A new rule starts as one sentence; the parts come with its preview, or on request.
    @State private var showsParts = false

    private var isWhole: Bool { showsParts || model.isEditing }

    private static let githubEvents: [RuleGitHubEvent] = [
        .issueOpened, .issueLabeled, .issueUpdated, .prOpened, .prUpdated, .prCheckFailed,
    ]
    private static let localEvents: [RuleLocalEvent] = [.checkFailed, .branchMerged, .limitReset]

    var body: some View {
        VStack(spacing: 0) {
            header
            Rule()
            if let belowHead { belowHead }
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    sentenceBlock
                    if isWhole {
                        whenSection
                        Rule()
                        whereSection
                        Rule()
                        whoSection
                        Rule()
                        mayDoSection
                        Rule()
                        stopSection
                        Rule()
                        previewSummary
                        NoteBox(text: Copy.Rules.limitsNote)
                        if model.willPauseForWidening {
                            NoteBox(text: Copy.Rules.wideningNote)
                        }
                        if let problem = model.problem {
                            Text(problem)
                                .type(.small)
                                .foregroundStyle(HG.bad)
                        }
                        Button(model.isEditing ? Copy.Rules.saveChanges : Copy.Rules.turnOn) {
                            syncListFieldsToDraft()
                            Task {
                                if let saved = await model.save() {
                                    onSaved(saved)
                                }
                            }
                        }
                        .buttonStyle(.pill(.filled, height: 52, fillsWidth: true))
                        .disabled(model.isSaving || model.isPreviewing)
                    } else {
                        if let problem = model.problem {
                            Text(problem)
                                .type(.small)
                                .foregroundStyle(HG.bad)
                        }
                        Button(Copy.Rules.setUpByHand) { showsParts = true }
                            .buttonStyle(.quiet(HG.muted, .row, alignment: .leading))
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.vertical, 16)
                .frame(maxWidth: 720, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
        }
        .background(HG.background)
        .onAppear(perform: seedListFieldsIfNeeded)
        .onChange(of: commandsText) { _, newValue in
            if didSeedLists { model.draft.mayDo.commands = splitCSV(newValue) }
        }
        .onChange(of: pathsText) { _, newValue in
            if didSeedLists { model.draft.mayDo.paths = splitCSV(newValue) }
        }
        .onChange(of: labelsText) { _, newValue in
            if didSeedLists { model.draft.when.labels = splitCSV(newValue) }
        }
    }

    private var header: some View {
        HStack(spacing: 10) {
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
            Text(model.isEditing ? Copy.Rules.editRule : Copy.Rules.newRule)
                .type(.bar)
                .foregroundStyle(HG.ink)
                .lineLimit(1)
                .truncationMode(.middle)
            Spacer()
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

    private var sentenceBlock: some View {
        VStack(alignment: .leading, spacing: 10) {
            TextField(Copy.Rules.editorPrompt, text: $model.sentence, axis: .vertical)
                .textFieldStyle(.plain)
                .type(.lead)
                .foregroundStyle(HG.ink)
                .lineLimit(2...5)
                .padding(.vertical, 10)
                .overlay(alignment: .bottom) { Rule() }

            HStack(spacing: 12) {
                Button(Copy.Rules.previewRule) {
                    Task {
                        if await model.preview() {
                            seedListFieldsFromDraft()
                            showsParts = true
                        }
                    }
                }
                .buttonStyle(.pill(isWhole ? .outlined : .filled, height: 44, fillsWidth: false))
                .disabled(model.isPreviewing || model.sentence.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

                if model.isPreviewing {
                    OrbitRing(size: 16)
                    Text(Copy.Rules.readingSentence)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                }
            }

            if let note = model.parseNote, !note.isEmpty {
                Text(note)
                    .type(.small)
                    .foregroundStyle(HG.muted)
            }

            if isWhole { labeledField(Copy.Rules.nameLabel, text: $model.draft.name) }
        }
    }

    private var whenSection: some View {
        VStack(alignment: .leading, spacing: 12) {
            SectionLabel(Copy.Rules.partWhen)
            SegmentRow(
                label: Copy.Rules.triggerLabel,
                options: [RuleTriggerKind.schedule, .local, .github, .webhook],
                selection: $model.draft.when.kind
            ) { kind in
                switch kind {
                case .schedule: return Copy.Rules.triggerSchedule
                case .local: return Copy.Rules.triggerLocal
                case .github: return Copy.Rules.triggerGitHub
                case .webhook: return Copy.Rules.triggerWebhook
                case .unknown: return ""
                }
            }
            switch model.draft.when.kind {
            case .schedule: scheduleFields
            case .local: localFields
            case .github: githubFields
            case .webhook: webhookFields
            case .unknown: EmptyView()
            }
        }
    }

    private var scheduleFields: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(Copy.Rules.daysLabel)
                .type(.label)
                .foregroundStyle(HG.dim)
            let dayRows = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
                : AnyLayout(HStackLayout(spacing: 6))
            dayRows {
                ForEach(RuleDay.allCases, id: \.self) { day in
                    let isOn = model.draft.when.days.contains(day)
                    Button(day.shortLabel) { toggleDay(day) }
                        .buttonStyle(.quiet(isOn ? HG.accentText : HG.muted, isOn ? .smallStrong : .small))
                        .accessibilityAddTraits(isOn ? .isSelected : [])
                }
            }
            #if os(iOS)
            DatePicker(Copy.Rules.timeLabel, selection: time, displayedComponents: .hourAndMinute)
                .type(.row)
                .foregroundStyle(HG.ink)
                .tint(HG.accent)
            HStack {
                Text(Copy.Rules.zoneLabel).type(.row).foregroundStyle(HG.ink)
                Spacer(minLength: 8)
                Picker(Copy.Rules.zoneLabel, selection: $model.draft.when.zone) {
                    // What is written already stays on offer, also where the system does not know it.
                    if !TimeZone.knownTimeZoneIdentifiers.contains(model.draft.when.zone) {
                        Text(model.draft.when.zone).tag(model.draft.when.zone)
                    }
                    ForEach(TimeZone.knownTimeZoneIdentifiers, id: \.self) { Text($0).tag($0) }
                }
                .labelsHidden()
                .tint(HG.accentText)
            }
            #else
            labeledField(Copy.Rules.timeLabel, text: Binding(
                get: { model.draft.when.time ?? "" },
                set: { model.draft.when.time = $0.isEmpty ? nil : $0 }
            ), isMono: true)
            labeledField(Copy.Rules.zoneLabel, text: $model.draft.when.zone, isMono: true)
            #endif
            Text(Copy.Rules.missedPolicyHeading)
                .type(.label)
                .foregroundStyle(HG.dim)
            SegmentRow(
                label: Copy.Rules.missedPolicyLabel,
                options: [RuleMissedPolicy.once, .skip],
                selection: $model.draft.when.missedPolicy
            ) { policy in
                policy == .skip ? Copy.Rules.missedSkipOption : Copy.Rules.missedOnceOption
            }
        }
    }

    #if os(iOS)
    /// The rule keeps "08:00"; the system's picker wants a date.
    private var time: Binding<Date> {
        let calendar = Calendar.current
        return Binding(
            get: {
                let parts = (model.draft.when.time ?? "09:00").split(separator: ":").compactMap { Int($0) }
                return calendar.date(bySettingHour: parts.first ?? 9, minute: parts.count > 1 ? parts[1] : 0, second: 0, of: Date()) ?? Date()
            },
            set: {
                let parts = calendar.dateComponents([.hour, .minute], from: $0)
                model.draft.when.time = String(format: "%02d:%02d", parts.hour ?? 0, parts.minute ?? 0)
            }
        )
    }
    #endif

    private var localFields: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Self.localEvents, id: \.self) { event in
                ChoiceRow(
                    title: Copy.Rules.event(event.rawValue),
                    isOn: model.draft.when.event == event.rawValue,
                    hasRule: event != Self.localEvents.first
                ) {
                    model.draft.when.event = event.rawValue
                }
            }
            labeledField(Copy.Rules.branchLabel, text: Binding(
                get: { model.draft.when.branch ?? "" },
                set: { model.draft.when.branch = $0.isEmpty ? nil : $0 }
            ), isMono: true)
        }
    }

    private var githubFields: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Self.githubEvents, id: \.self) { event in
                ChoiceRow(
                    title: Copy.Rules.event(event.rawValue),
                    isOn: model.draft.when.events.contains(event.rawValue) || model.draft.when.event == event.rawValue,
                    hasRule: event != Self.githubEvents.first
                ) {
                    model.draft.when.events = []
                    model.draft.when.event = event.rawValue
                }
            }
            numberField(Copy.Rules.intervalLabel, value: Binding(
                get: { model.draft.when.intervalSeconds ?? RuleLimits.defaultGitHubInterval },
                set: { model.draft.when.intervalSeconds = $0 }
            ))
            labeledField(Copy.Rules.labelsLabel, text: $labelsText, hint: Copy.Rules.commaSeparatedHint)
            SegmentRow(
                label: Copy.Rules.authorLabel,
                options: [RuleAuthorFilter.any, .collaborator, .self],
                selection: Binding(
                    get: { model.draft.when.authorFilter ?? .any },
                    set: { model.draft.when.authorFilter = $0 }
                )
            ) { $0.rawValue }
            labeledField(Copy.Rules.branchLabel, text: Binding(
                get: { model.draft.when.branch ?? "" },
                set: { model.draft.when.branch = $0.isEmpty ? nil : $0 }
            ), isMono: true)
        }
    }

    private var webhookFields: some View {
        VStack(alignment: .leading, spacing: 10) {
            SegmentRow(
                label: Copy.Rules.formatLabel,
                options: [RuleWebhookFormat.hmacV1, .github],
                selection: Binding(
                    get: { model.draft.when.format ?? .hmacV1 },
                    set: { model.draft.when.format = $0 }
                ),
                isMono: true
            ) { $0.rawValue }
            Toggle(isOn: $model.draft.when.acceptQueued) {
                Text(Copy.Rules.acceptQueuedLabel)
                    .type(.row)
                    .foregroundStyle(HG.ink)
            }
            .toggleStyle(SwitchStyle())
            Text(Copy.Rules.filtersLabel)
                .type(.label)
                .foregroundStyle(HG.dim)
            ForEach(Array(model.draft.when.filters.enumerated()), id: \.offset) { index, filter in
                HStack(spacing: 8) {
                    Text("\(filter.key) \(filter.op.rawValue) \(filter.value)")
                        .type(.monoSmall)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Button(Copy.Rules.removeFilter) {
                        model.draft.when.filters.remove(at: index)
                    }
                    .buttonStyle(.quiet(HG.bad, .label))
                }
            }
            if model.draft.when.filters.count < RuleLimits.maxFilters {
                VStack(alignment: .leading, spacing: 8) {
                    labeledField(Copy.Rules.filterKeyHint, text: $newFilterKey, isMono: true)
                    SegmentRow(
                        label: Copy.Rules.filtersLabel,
                        options: [RuleFilterOp.eq, .prefix, .contains],
                        selection: $newFilterOp,
                        isMono: true
                    ) { $0.rawValue }
                    labeledField(Copy.Rules.filterValueHint, text: $newFilterValue, isMono: true)
                    Button(Copy.Rules.addFilter) { addFilter() }
                        .buttonStyle(.quiet(HG.accentText, .smallStrong, alignment: .leading))
                }
            }
        }
    }

    private var whereSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            SectionLabel(Copy.Rules.partWhere)
            labeledField(Copy.Rules.projectRelLabel, text: $model.draft.place.projectRel, isMono: true)
                .disabled(!model.canEditRestrictedFields)
            if !model.canEditRestrictedFields {
                Text(Copy.Rules.finishOnMac)
                    .type(.label)
                    .foregroundStyle(HG.dim)
            }
            SegmentRow(
                label: Copy.Rules.sessionLabel,
                options: [RuleSessionMode.new, .same],
                selection: $model.draft.place.session
            ) { $0 == .same ? Copy.Rules.sessionSame : Copy.Rules.sessionNew }
            Toggle(isOn: $model.draft.place.copy) {
                Text(Copy.Rules.ownCopyLabel)
                    .type(.row)
                    .foregroundStyle(HG.ink)
            }
            .toggleStyle(SwitchStyle())
            .disabled(!model.canEditRestrictedFields || model.draft.mayDo.mode != .ask)
        }
    }

    private var whoSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            SectionLabel(Copy.Rules.partWho)
            labeledField(Copy.Rules.agentLabel, text: $model.draft.who.agent, isMono: true)
            labeledField(Copy.Rules.modelLabel, text: $model.draft.who.model, isMono: true)
            labeledField(Copy.Rules.effortLabel, text: Binding(
                get: { model.draft.who.effort ?? "" },
                set: { model.draft.who.effort = $0.isEmpty ? nil : $0 }
            ), isMono: true)
            if model.draft.who.isExternalAgent {
                Text(Copy.Rules.externalBudget)
                    .type(.label)
                    .foregroundStyle(HG.dim)
            }
        }
    }

    private var mayDoSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            SectionLabel(Copy.Rules.partMayDo)
            SegmentRow(
                label: Copy.Rules.modeLabel,
                options: [RulePermissionMode.ask, .plan, .agent],
                selection: Binding(
                    get: { model.draft.mayDo.mode == .unknown ? .ask : model.draft.mayDo.mode },
                    set: { model.setMode($0) }
                )
            ) { mode in
                switch mode {
                case .ask: return Copy.Rules.modeAsk
                case .plan: return Copy.Rules.modePlan
                case .agent: return Copy.Rules.modeAgent
                case .unknown: return Copy.Rules.modeAsk
                }
            }
            .disabled(!model.canEditRestrictedFields)
            labeledField(Copy.Rules.commandsLabel, text: $commandsText, isMono: true, hint: Copy.Rules.commaSeparatedHint)
                .disabled(!model.canEditRestrictedFields)
            labeledField(Copy.Rules.pathsLabel, text: $pathsText, isMono: true, hint: Copy.Rules.commaSeparatedHint)
                .disabled(!model.canEditRestrictedFields)
            if !model.draft.steps.isEmpty {
                stepsSection
            }
            if !model.canEditRestrictedFields {
                Text(Copy.Rules.finishOnMac)
                    .type(.label)
                    .foregroundStyle(HG.dim)
            }
        }
    }

    private var stepsSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(Copy.Rules.stepsLabel)
                .type(.label)
                .foregroundStyle(HG.dim)
            ForEach(Array(model.draft.steps.enumerated()), id: \.element.id) { index, step in
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 8) {
                        Text(Copy.Phrase.stepEffect("\(step.id)", "\(step.kind.rawValue)", "\(step.effect.rawValue)"))
                            .type(.monoSmall)
                            .foregroundStyle(HG.muted)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        if model.canEditRestrictedFields && step.kind == .command {
                            Button(Copy.Rules.removeFilter) {
                                model.removeStep(at: index)
                            }
                            .buttonStyle(.quiet(HG.bad, .label))
                        }
                    }
                    if step.kind == .agent {
                        labeledField(
                            Copy.Rules.stepPromptLabel,
                            text: Binding(
                                get: { model.draft.steps.indices.contains(index) ? (model.draft.steps[index].prompt ?? "") : "" },
                                set: { newValue in
                                    guard model.draft.steps.indices.contains(index) else { return }
                                    model.draft.steps[index].prompt = newValue.isEmpty ? nil : newValue
                                }
                            )
                        )
                        .disabled(!model.canEditRestrictedFields)
                    } else if let command = step.command, !command.isEmpty {
                        Text(command)
                            .type(.monoSmall)
                            .foregroundStyle(HG.ink)
                    }
                }
            }
        }
    }

    private var stopSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            SectionLabel(Copy.Rules.partStopWhen)
            numberField(Copy.Rules.maxMinutesLabel, value: $model.draft.stop.maxMinutes)
                .disabled(!model.canEditRestrictedFields)
            numberField(Copy.Rules.maxWorkLabel, value: $model.draft.stop.maxTokens)
                .disabled(!model.canEditRestrictedFields)
            numberField(Copy.Rules.maxRunsLabel, value: $model.draft.stop.maxRunsPerDay)
                .disabled(!model.canEditRestrictedFields)
            numberField(Copy.Rules.maxFailuresLabel, value: $model.draft.stop.maxConsecutiveFailures)
                .disabled(!model.canEditRestrictedFields)
            if !model.canEditRestrictedFields {
                Text(Copy.Rules.finishOnMac)
                    .type(.label)
                    .foregroundStyle(HG.dim)
            }
        }
    }

    @ViewBuilder
    private var previewSummary: some View {
        if let runs = model.formattedLastThreeRuns {
            Text(runs)
                .type(.small)
                .foregroundStyle(HG.muted)
        }
        if let dst = model.formattedDSTNote {
            NoteBox(text: dst)
        }
    }

    private func labeledField(
        _ label: String,
        text: Binding<String>,
        isMono: Bool = false,
        hint: String? = nil
    ) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label)
                .type(.label)
                .foregroundStyle(HG.dim)
            TextField(hint ?? label, text: text)
                .textFieldStyle(.plain)
                .type(isMono ? .mono : .row)
                .foregroundStyle(HG.ink)
                .autocorrectionDisabled()
                #if os(iOS)
                .textInputAutocapitalization(isMono ? .never : .sentences)
                #endif
                .padding(.vertical, 8)
                .overlay(alignment: .bottom) { Rule() }
        }
    }

    private func numberField(_ label: String, value: Binding<Int>) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label)
                .type(.label)
                .foregroundStyle(HG.dim)
            TextField(label, text: Binding(
                get: { String(value.wrappedValue) },
                set: { raw in
                    let digits = raw.filter(\.isNumber)
                    if let parsed = Int(digits) { value.wrappedValue = parsed }
                }
            ))
            .textFieldStyle(.plain)
            .type(.mono)
            .foregroundStyle(HG.ink)
            #if os(iOS)
            .keyboardType(.numberPad)
            #endif
            .padding(.vertical, 8)
            .overlay(alignment: .bottom) { Rule() }
        }
    }

    private func toggleDay(_ day: RuleDay) {
        if let index = model.draft.when.days.firstIndex(of: day) {
            model.draft.when.days.remove(at: index)
        } else {
            model.draft.when.days.append(day)
            model.draft.when.days.sort {
                (RuleDay.allCases.firstIndex(of: $0) ?? 0) < (RuleDay.allCases.firstIndex(of: $1) ?? 0)
            }
        }
    }

    private func addFilter() {
        let key = newFilterKey.trimmingCharacters(in: .whitespacesAndNewlines)
        let value = newFilterValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !key.isEmpty, !value.isEmpty, model.draft.when.filters.count < RuleLimits.maxFilters else { return }
        model.draft.when.filters.append(RuleFilter(key: key, op: newFilterOp, value: value))
        newFilterKey = ""
        newFilterValue = ""
    }

    private func seedListFieldsIfNeeded() {
        guard !didSeedLists else { return }
        didSeedLists = true
        seedListFieldsFromDraft()
    }

    private func seedListFieldsFromDraft() {
        commandsText = model.draft.mayDo.commands.joined(separator: ", ")
        pathsText = model.draft.mayDo.paths.joined(separator: ", ")
        labelsText = model.draft.when.labels.joined(separator: ", ")
    }

    private func syncListFieldsToDraft() {
        model.draft.mayDo.commands = splitCSV(commandsText)
        model.draft.mayDo.paths = splitCSV(pathsText)
        model.draft.when.labels = splitCSV(labelsText)
    }

    private func splitCSV(_ raw: String) -> [String] {
        raw.split(separator: ",")
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }
}
