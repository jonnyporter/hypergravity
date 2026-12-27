import SwiftUI

/// Shared list view for Rules on Mac and iPhone. Uses only `shared/Design/` primitives.
struct RulesListView: View {
    @Bindable var model: RulesListModel
    var onBack: (() -> Void)?
    var onNewRule: () -> Void
    var onSelectRule: (String) -> Void
    var onReviewWaiting: (RuleWaitingItem) -> Void
    var onCancelWaiting: (RuleWaitingItem) -> Void
    var onReviewSuggestion: (RuleSuggestion) -> Void
    var onOpenFile: ((String) -> Void)?
    var onOpenWeek: (() -> Void)? = nil

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var dismissMenuID: String?

    var body: some View {
        let view = model.overview(isAccessibilitySize: typeSize.isAccessibilitySize)
        VStack(spacing: 0) {
            #if os(iOS)
            header(view)
            Rule()
            #else
            // The tabs above say what this is. With no rule there is nothing to stop either.
            if model.isSupported, view.contentState != .empty || view.pausedAll {
                header(view)
                Rule()
            }
            #endif
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if let onOpenWeek {
                        Button(action: onOpenWeek) {
                            LinkRowLabel(title: Copy.Week.title, note: Copy.Week.rowNote, hasRule: false)
                        }
                        .buttonStyle(.row)
                        Rule()
                    }
                    if !model.isSupported {
                        unsupportedBlock
                    } else {
                        notices(view)
                        content(view)
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.vertical, 16)
                .frame(maxWidth: 720, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
            #if os(iOS)
            if model.isSupported, let action = footerPrimaryAction(view) {
                Rule()
                action
                    .padding(.horizontal, Space.side)
                    .padding(.top, 12)
                    .padding(.bottom, Space.bottom)
            }
            #endif
        }
        .background(HG.background)
        .task {
            if !model.hasLoaded {
                await model.load()
            }
        }
    }

    private func header(_ view: RulesOverview) -> some View {
        let layout = view.stacksControls
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 10))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 16))
        return layout {
            HStack(spacing: 10) {
                if let onBack {
                    RulesBack(action: onBack)
                }
                #if os(iOS)
                Text(Copy.Rules.title)
                    .type(.bar)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .truncationMode(.middle)
                #endif
            }
            if !view.stacksControls { Spacer(minLength: 8) }
            // With no rule there is nothing to stop.
            if model.isSupported && (view.contentState != .empty || view.pausedAll) {
                Toggle(isOn: Binding(
                    get: { !view.pausedAll },
                    set: { isOn in Task { await model.setPausedAll(!isOn) } }
                )) {
                    Text(Copy.Rules.allRules)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .fixedSize()
                }
                .toggleStyle(SwitchStyle())
                .disabled(!view.capabilities.canPauseAll || !model.hasLoaded || model.isLoading || model.isTogglingAll)
                .frame(maxWidth: view.stacksControls ? .infinity : 180)
                #if os(iOS)
                // Below the title it starts where the rules start.
                .padding(.leading, view.stacksControls && onBack != nil ? Space.side - 12 : 0)
                #endif

                #if os(macOS)
                if !view.isLoading, view.contentState != .unreachable, view.contentState != .empty {
                    primaryButton(view, fillsWidth: false, height: 40)
                }
                #endif
            }
        }
        #if os(iOS)
        // As the head of every other screen.
        .padding(.leading, onBack == nil ? Space.side : 12)
        .padding(.trailing, Space.side)
        .frame(minHeight: 44)
        .padding(.top, 3)
        #else
        .padding(.horizontal, Space.side)
        .padding(.vertical, 12)
        #endif
    }

    @ViewBuilder
    private func notices(_ view: RulesOverview) -> some View {
        if let stopped = view.stoppedBanner {
            NoteBox(text: stopped)
                .padding(.bottom, 12)
        }
        if let disk = view.diskLowBanner {
            NoteBox(text: disk)
                .padding(.bottom, 12)
        }
        if !view.isReachable && view.contentState != .unreachable {
            VStack(alignment: .leading, spacing: 8) {
                NoteBox(text: view.topProblem ?? Copy.Rules.macNotReachable)
                Button(Copy.Rules.tryAgain) {
                    Task { await model.load() }
                }
                .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
            }
            .padding(.bottom, 12)
        } else if let problem = view.topProblem {
            VStack(alignment: .leading, spacing: 6) {
                Text(problem)
                    .type(.small)
                    .foregroundStyle(HG.bad)
                HStack(spacing: 12) {
                    Button(Copy.Rules.tryAgain) {
                        Task { await model.load() }
                    }
                    .buttonStyle(.quiet(HG.ink, .smallStrong, alignment: .leading))
                    if let filePath = model.problemFilePath, let onOpenFile {
                        Button(Copy.Rules.openFile) { onOpenFile(filePath) }
                            .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    }
                }
            }
            .padding(.bottom, 12)
        }
    }

    @ViewBuilder
    private func content(_ view: RulesOverview) -> some View {
        switch view.contentState {
        case .loading:
            HStack(spacing: 12) {
                OrbitRing(size: 18)
                Text(Copy.Rules.loading)
                    .type(.body)
                    .foregroundStyle(HG.muted)
            }
            .padding(.vertical, 32)
        case .unreachable:
            VStack(alignment: .leading, spacing: 16) {
                NoteBox(text: view.topProblem ?? Copy.Rules.macNotReachable)
                #if os(macOS)
                primaryButton(view, fillsWidth: false, height: 44)
                #endif
            }
            .padding(.vertical, 16)
        case .empty:
            VStack(alignment: .leading, spacing: 16) {
                Text(Copy.Rules.empty)
                    .type(.body)
                    .foregroundStyle(HG.muted)
                #if os(macOS)
                primaryButton(view, fillsWidth: false, height: 44)
                #endif
            }
            .padding(.vertical, 24)
        case .noMatch, .list:
            Group {
                if !view.waiting.isEmpty {
                    waitingSection(view.waiting, stacks: view.stacksControls)
                }
                if !view.suggestions.isEmpty {
                    suggestionsSection(view.suggestions, capabilities: view.capabilities)
                }
                if view.sections.showsSearch {
                    searchField
                }
                if view.contentState == .noMatch {
                    VStack(alignment: .leading, spacing: 8) {
                        Text(Copy.Rules.noMatch)
                            .type(.body)
                            .foregroundStyle(HG.muted)
                        Button(Copy.Rules.clearSearch) { model.query = "" }
                            .buttonStyle(.quiet(HG.ink, .smallStrong, alignment: .leading))
                    }
                    .padding(.vertical, 20)
                } else {
                    if !view.sections.active.items.isEmpty {
                        ruleSection(
                            Copy.Rules.activeSection,
                            slice: view.sections.active,
                            isExpanded: $model.activeExpanded,
                            view: view
                        )
                    }
                    if !view.sections.paused.items.isEmpty {
                        ruleSection(
                            Copy.Rules.pausedSection,
                            slice: view.sections.paused,
                            isExpanded: $model.pausedExpanded,
                            view: view
                        )
                    }
                }
            }
            .opacity(view.cachedRowsDimmed ? 0.6 : 1)
            .disabled(view.isReadOnly)
        }
    }

    private var unsupportedBlock: some View {
        NoteBox(text: Copy.Rules.updateMac)
            .padding(.vertical, 16)
    }

    private var searchField: some View {
        HStack(spacing: 8) {
            TextField(Copy.Rules.searchPlaceholder, text: $model.query)
                .textFieldStyle(.plain)
                .type(.row)
                .foregroundStyle(HG.ink)
                .autocorrectionDisabled()
                #if os(iOS)
                .textInputAutocapitalization(.never)
                #endif
                .padding(.vertical, 10)
            if !model.query.isEmpty {
                IconButton(.close, Copy.Rules.clearSearch, size: Sized.iconSmall) { model.query = "" }
            }
        }
        .overlay(alignment: .bottom) { Rule() }
        .padding(.bottom, 12)
    }

    private func waitingSection(_ items: [RuleWaitingItem], stacks: Bool) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Rules.waitingSection)
                .padding(.top, 8)
                .padding(.bottom, 6)
            ForEach(items) { item in
                VStack(alignment: .leading, spacing: 6) {
                    let rowLayout = stacks
                        ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                        : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 10))
                    rowLayout {
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            StatusMark(kind: item.kind == .uncertain ? .unfinished : .waiting, size: 12)
                            Text(item.ruleName)
                                .type(.rowStrong)
                                .foregroundStyle(HG.ink)
                                .lineLimit(2)
                        }
                        if !stacks { Spacer(minLength: 8) }
                        if let held = RuleFormatting.heldDuration(since: item.heldSince) {
                            Text(held)
                                .type(.monoSmall)
                                .foregroundStyle(HG.dim)
                        }
                    }
                    Text(item.summary)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .padding(.leading, 22)
                    ButtonPair(spacing: 16) {
                        Button(item.kind == .fileChanged ? Copy.Rules.reviewChange : Copy.Rules.review) {
                            onReviewWaiting(item)
                        }
                        .buttonStyle(.quiet(HG.accentText, .smallStrong, alignment: .leading))
                        Button(Copy.Rules.cancel) { onCancelWaiting(item) }
                            .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    }
                    .padding(.leading, 22)
                }
                .padding(.vertical, 10)
                Rule()
            }
        }
        .padding(.bottom, 16)
    }

    private func suggestionsSection(_ items: [RuleSuggestion], capabilities: RulesCapabilities) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Rules.suggestionsSection)
                .padding(.top, 8)
                .padding(.bottom, 6)
            ForEach(items) { item in
                VStack(alignment: .leading, spacing: 6) {
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        StatusMark(kind: .ready, size: 12)
                        // For a file it says where, and the line that would be added follows.
                        Text(item.target == .rule ? item.displayTitle : suggestionNote(item))
                            .type(.rowStrong)
                            .foregroundStyle(HG.ink)
                            .lineLimit(2)
                        Spacer(minLength: 8)
                        if item.sessionCount > 0 {
                            Text(Copy.Rules.sessionsCount(item.sessionCount))
                                .type(.label)
                                .foregroundStyle(HG.dim)
                        }
                    }
                    Text(item.target == .rule ? suggestionNote(item) : item.sentence)
                        .type(item.target == .rule ? .small : .monoSmall)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.leading, 22)
                    if let sources = item.sourcesLine() {
                        Text(sources)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                            .padding(.leading, 22)
                    }
                    if item.isMacOnlyToAccept && !capabilities.canAcceptAgentsMD {
                        Text(Copy.Rules.finishOnMac)
                            .type(.label)
                            .foregroundStyle(HG.dim)
                            .padding(.leading, 22)
                    }
                    ButtonPair(spacing: 16) {
                        Button(Copy.Rules.review) { onReviewSuggestion(item) }
                            .buttonStyle(.quiet(HG.accentText, .smallStrong, alignment: .leading))
                        Button(Copy.Rules.dismiss) {
                            dismissMenuID = dismissMenuID == item.id ? nil : item.id
                        }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    }
                    .padding(.leading, 22)
                    if dismissMenuID == item.id {
                        ButtonPair(spacing: 16) {
                            Button(Copy.Rules.notNow) {
                                dismissMenuID = nil
                                Task { await model.snoozeSuggestion(id: item.id) }
                            }
                            .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                            Button(Copy.Rules.neverForThis) {
                                dismissMenuID = nil
                                Task { await model.neverSuggestion(id: item.id) }
                            }
                            .buttonStyle(.quiet(HG.bad, .small, alignment: .leading))
                        }
                        .padding(.leading, 22)
                    }
                }
                .padding(.vertical, 10)
                .disabled(model.busySuggestionIDs.contains(item.id))
                Rule()
            }
        }
        .padding(.bottom, 16)
    }

    private func ruleSection(
        _ title: String,
        slice: RulesList.Slice<RuleSummary>,
        isExpanded: Binding<Bool>,
        view: RulesOverview
    ) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(title)
                .padding(.top, 8)
                .padding(.bottom, 6)
            ForEach(slice.items) { rule in
                ruleRow(rule, view: view)
                Rule()
            }
            if slice.showsToggle, let toggleTitle = slice.toggleTitle {
                Button(toggleTitle) { isExpanded.wrappedValue.toggle() }
                    .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    .padding(.vertical, 4)
            }
        }
        .padding(.bottom, 16)
    }

    private func ruleRow(_ rule: RuleSummary, view: RulesOverview) -> some View {
        let canEnable = view.capabilities.canEnable(rule)
        let rowLayout = view.stacksControls
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 12))
        return VStack(alignment: .leading, spacing: 4) {
            rowLayout {
                Button { onSelectRule(rule.id) } label: {
                    HStack(alignment: .top, spacing: 10) {
                        StatusMark(kind: rule.mark, size: 12)
                            .padding(.top, 5)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(rule.name)
                                .type(.rowStrong)
                                .foregroundStyle(HG.ink)
                                .lineLimit(view.titleLineLimit)
                                .multilineTextAlignment(.leading)
                            if !rule.summary.isEmpty {
                                Text(rule.summary)
                                    .type(.label)
                                    .foregroundStyle(HG.muted)
                                    .lineLimit(2)
                                    .multilineTextAlignment(.leading)
                            }
                            if let status = rule.statusLine, !status.isEmpty {
                                Text(status)
                                    .type(.label)
                                    .foregroundStyle(rule.isFailedThreeTimes ? HG.bad : HG.dim)
                                    // It says why the rule is off, so it is not cut on a narrow screen.
                                    .lineLimit(4)
                                    .multilineTextAlignment(.leading)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .buttonStyle(.row)

                Toggle(isOn: Binding(
                    get: { rule.isActive },
                    set: { isOn in
                        Task {
                            let openDiff = await model.setRuleEnabled(id: rule.id, enabled: isOn)
                            if openDiff { onSelectRule(rule.id) }
                        }
                    }
                )) {
                    EmptyView()
                }
                .labelsHidden()
                .toggleStyle(SwitchStyle())
                .frame(width: 72)
                .accessibilityLabel(rule.name)
                .disabled(model.togglingRuleIDs.contains(rule.id) || (!rule.isActive && !canEnable))
            }
            if rule.isFailedThreeTimes, let onOpenFile {
                ButtonPair(spacing: 16) {
                    Button(Copy.Rules.openFile) { onOpenFile(rule.filePath) }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    Button(Copy.Rules.history) { onSelectRule(rule.id) }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                }
                .padding(.leading, 22)
            }
        }
        .padding(.vertical, 10)
    }

    private func suggestionNote(_ item: RuleSuggestion) -> String {
        if item.target == .rule {
            return item.projectName.isEmpty ? item.sentence : Copy.Rules.offerHeading(item.projectName)
        }
        let target = item.projectName.isEmpty
            ? item.displayTargetFile
            : "\(item.projectName) \(item.displayTargetFile)"
        return Copy.Rules.addToFile(target)
    }

    @ViewBuilder
    private func primaryButton(_ view: RulesOverview, fillsWidth: Bool, height: CGFloat) -> some View {
        switch view.primaryAction {
        case .newRule:
            Button(Copy.Rules.newRule, .new, action: onNewRule)
                .buttonStyle(.pill(.filled, height: height, fillsWidth: fillsWidth))
        case .tryAgain:
            Button(Copy.Rules.tryAgain) { Task { await model.load() } }
                .buttonStyle(.pill(.filled, height: height, fillsWidth: fillsWidth))
        }
    }

    #if os(iOS)
    private func footerPrimaryAction(_ view: RulesOverview) -> AnyView? {
        guard !view.isLoading else { return nil }
        return AnyView(primaryButton(view, fillsWidth: true, height: 52))
    }
    #endif
}

/// Back from a page of rules: at the edge of the text on the Mac, on the phone where every screen has its arrow.
struct RulesBack: View {
    let action: () -> Void

    var body: some View {
        let arrow = IconButton(.back, Copy.Rules.back, color: HG.ink, action: action)
        #if os(macOS)
        arrow.atEdge(.leading)
        #else
        arrow
        #endif
    }
}
