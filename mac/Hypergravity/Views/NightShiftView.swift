import SwiftUI

extension WindowModel {
    static func isTonight(_ text: String) -> Bool {
        text.split(whereSeparator: \.isWhitespace).first == Substring(Copy.Night.slashCommand)
    }

    func queuePoint(_ text: String, session: SessionSummary, index: Int, app: AppModel) {
        guard !queuingNight, let client = app.client, app.night != nil, keys.maySend(text) else { return }
        queuingNight = true
        Task {
            defer { queuingNight = false }
            do {
                var task = NightTaskCreateRequest(project: session.effectiveProjectPath, prompt: text, worker: session.worker)
                task.source = .openPoint
                task.sourceRef = "\(session.id):\(index)"
                _ = try await client.addNightTask(task)
                nightNotice = Copy.Night.addedToTonight
                await app.refreshNight()
            } catch { nightNotice = NightSupport.errorMessage(for: error) }
        }
    }

    /// Where a task is written, with the word in front that puts it into tonight's plan.
    func writeForTonight() {
        if !Self.isTonight(new.text) { new.text = Copy.Night.slashCommand + " " + new.text }
        startNew()
    }

    func queueTonight(_ app: AppModel) {
        guard !queuingNight else { return }
        guard let client = app.client, app.night != nil else { nightNotice = Copy.Night.olderHelper; return }
        let conversation = sessionID.flatMap(app.conversation)
        let text = conversation?.draft ?? new.text
        let session = sessionID.flatMap(app.session)
        let folder = session?.effectiveProjectPath ?? new.folder ?? app.suggestedFolder
        let prompt = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let task = Self.isTonight(text) ? String(prompt.dropFirst(Copy.Night.slashCommand.count)) : prompt
        let voice = conversation?.voice ?? startVoice
        guard !voice.isBusy, voice.state.attachedClip == nil,
              (conversation?.pictures ?? new.pictures).isEmpty, conversation?.pins.isEmpty != false, PastedDraft(text).given.isEmpty,
              !task.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            nightNotice = Copy.Screen.labelEnterATextTaskWithoutAttachments // words: draft
            return
        }
        guard let folder, session?.hasNoProject != true, !WithoutProject.covers(folder) else {
            nightNotice = Copy.Night.nonGitRefusal
            return
        }
        guard keys.maySend(task) else { return }
        queuingNight = true
        Task {
            defer { queuingNight = false }
            do {
                _ = try await client.addNightTask(.init(project: folder, prompt: task, worker: session?.worker ?? new.worker))
                if let conversation {
                    if conversation.draft == text { conversation.draft = "" }
                } else if new.text == text { new.text = "" }
                nightNotice = Copy.Night.addedToTonight
                await app.refreshNight()
            } catch { nightNotice = NightSupport.errorMessage(for: error) }
        }
    }
}

struct NightShiftView: View {
    let client: APIClient
    let list: RulesListModel
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @State private var plan: NightPlanResponse?
    @State private var report: NightReport?
    @State private var busy = false
    @State private var problem: String?
    @State private var settings = NightSettings()
    @State private var editing = false
    @State private var expanded = false
    @State private var showsPower = false
    @State private var issues: [ProjectIssue] = []
    @State private var issuePath: String?

    private var state: NightQueueState {
        NightQueueState.make(
            overview: app.night ?? .init(), plan: plan, report: report, hasLoaded: plan != nil,
            problem: problem, device: .mac, queueExpanded: expanded, readyExpanded: expanded,
            needsYouExpanded: expanded, notDoneExpanded: expanded
        )
    }

    var body: some View {
        let now = state
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) {
                Text(now.statusLine).type(.macBar)
                if let verdict = now.verdict {
                    Text(verdict).type(.macNote).foregroundStyle(now.cannotRun ? HG.bad : HG.muted)
                    if let power = now.powerLine {
                        Button(showsPower ? Copy.Multi.hideDetails : Copy.Multi.showDetails) { showsPower.toggle() }
                        if showsPower { Text(power).type(.macNote).foregroundStyle(HG.muted) }
                    }
                }
                if let reason = problem ?? now.topProblem {
                    Text(reason).foregroundStyle(HG.bad)
                    Button(Copy.Night.tryAgain) { run {} }
                }
                if busy { ProgressView() }
                buttons(now)
                if editing { settingsForm }
                if !issues.isEmpty, let path = issuePath {
                    ForEach(issues) { issue in
                        Button("#\(issue.number) \(issue.title)") {
                            run {
                                _ = try await client.addNightTask(.init(
                                    project: path, prompt: issue.title + "\n" + issue.bodyExcerpt,
                                    source: .issue, sourceRef: "\(path)#\(issue.number)"
                                ))
                                issues = []
                            }
                        }
                    }
                }
                Rule()
                // An empty queue is said once, at the top.
                if now.contentState != .empty { Text(Copy.Night.planHeading).type(.macRowStrong) }
                if now.isLoading && problem == nil { Text(Copy.Night.buildingPlan) }
                ForEach(now.queueSlice.items) { item in
                    planRow(item)
                    Rule()
                }
                Text(now.notTouchedLine).type(.macNote).foregroundStyle(HG.dim)
                if let report { morning(report, now) }
                if let toggle = [now.queueSlice.toggleTitle, now.readySlice.toggleTitle,
                                 now.needsYouSlice.toggleTitle, now.notDoneSlice.toggleTitle].compactMap({ $0 }).first {
                    Button(toggle) { expanded.toggle() }
                }
                RuleOfferBanner(list: list)
            }
            .buttonStyle(.macQuiet())
            .type(.macRow)
            .padding(20)
            .disabled(busy)
        }
        .task { run {} }
        .onChange(of: window.stopNightRequest) { _, _ in stop() }
        .onChange(of: app.night?.shift?.state) { _, _ in if !busy { run {} } }

    }

    @ViewBuilder private func buttons(_ now: NightQueueState) -> some View {
        HStack(spacing: 16) {
            if now.contentState == .running {
                Button(Copy.Night.pause, .pause) {
                    run { _ = try await client.pauseNight(); app.releaseNight() }
                }.buttonStyle(.macPill())
            } else if now.contentState == .paused || now.contentState == .ready {
                Button(now.contentState == .paused ? Copy.Night.resume : Copy.Night.startNight) {
                    if let plan { run { _ = try await client.startNight(planHash: plan.planHash) } }
                }
                .buttonStyle(.macPill())
                .disabled(plan?.hasPlanHash != true || (!now.canStart && now.contentState != .paused))
            }
            if now.contentState == .running || now.contentState == .paused {
                Button(Copy.Night.stop, .stop) { stop() }
            } else if now.contentState == .stopping {
                Text(Copy.Night.stopping)
            } else {
                Button(Copy.Night.queueForTonight, .moon) { window.writeForTonight() }
                    .buttonStyle(.macPill(isFilled: now.contentState == .empty))
                Menu(Copy.Night.addFromIssues) {
                    ForEach(app.projects) { project in
                        Button(project.name) {
                            run {
                                issues = try await client.fetchProjectIssues(path: project.path).issues
                                issuePath = project.path
                                if issues.isEmpty { problem = Copy.Screen.labelNoOpenIssues } // words: draft
                            }
                        }
                    }
                }
                Button(Copy.Night.editMorningTime) {
                    settings = app.night?.settings ?? .init()
                    editing.toggle()
                }
            }
        }
    }

    private var settingsForm: some View {
        VStack(alignment: .leading) {
            Stepper(settings.morningTargetLabel, value: $settings.morningHour, in: NightLimits.morningHourRange)
            Stepper(Copy.Screen.labelKeepGbFree("\(settings.diskFloorGB.formatted(.number.locale(AppLanguage.locale)))"), value: $settings.diskFloorGB, in: 1...100) // words: draft
            Toggle(Copy.Screen.labelOnlyWhenIdle, isOn: $settings.onlyWhenIdle) // words: draft
            Button(Copy.Night.save) {
                run {
                    _ = try await client.updateNightSettings(.init(morningHour: settings.morningHour,
                        diskFloorGB: settings.diskFloorGB, onlyWhenIdle: settings.onlyWhenIdle))
                    editing = false
                }
            }.disabled(!settings.isValid)
        }
    }

    private func planRow(_ item: NightPlanItem) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(item.title).lineLimit(2).help(item.title)
            Text([item.projectName, item.agentName, item.fitLabel(), item.reason ?? ""]
                .filter { !$0.isEmpty }.joined(separator: " · ")).type(.macNote)
            Text("\(item.agentMode.label) · \(item.sandboxPolicy.label)").type(.macNote)
            if item.autoApprove {
                Text(Copy.Screen.labelWorkspaceEditsAreAllowedUnapprovedCommandsWait).type(.macNote) // words: draft
            }
            if let items = plan?.items, app.night?.shift?.state == .draft {
                HStack {
                    ForEach([-1, 1], id: \.self) { offset in
                        Button(offset < 0 ? Copy.Screen.labelMoveUp : Copy.Screen.labelMoveDown) { // words: draft
                            let ids = NightQueueState.moveItem(in: items, fromID: item.id, offset: offset)
                            run { _ = try await client.reorderNightPlan(ids: ids) }
                        }.disabled((offset < 0 ? items.first : items.last)?.id == item.id)
                    }
                    Button(Copy.Night.skip) { run { _ = try await client.removeNightTask(id: item.id) } }
                }
            }
        }
    }

    private func morning(_ report: NightReport, _ now: NightQueueState) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Rule()
            Text(Copy.Night.lastNight).type(.macBar)
            Text(report.countsLine)
                .task(id: report.shiftID) {
                    guard !Task.isCancelled else { return }
                    _ = try? await client.markDisplayedReportSeen(report)
                }
            if let reason = report.stopReason { Text(reason) }
            if !report.waitingSessionIDs.isEmpty {
                Button(Copy.Night.reviewDecisions(report.waitingSessionIDs.count)) {
                    window.showDecisions(sessionIDs: report.waitingSessionIDs)
                }.buttonStyle(.macPill(isFilled: now.contentState == .empty))
            }
            Text(Copy.Night.readyHeading).type(.macRowStrong)
            ForEach(now.readySlice.items) { item in reportRow(item.title, item.proof, item.sessionID) }
            Text(Copy.Night.needsYouHeading).type(.macRowStrong)
            ForEach(now.needsYouSlice.items) { item in reportRow(item.title, item.question, item.sessionID) }
            Text(Copy.Night.notDoneHeading).type(.macRowStrong)
            ForEach(now.notDoneSlice.items) { item in reportRow(item.title, item.reason, item.sessionID) }
            Text(Copy.Night.costHeading).type(.macRowStrong)
            ForEach(report.cost.byAgent) { agent in Text(agent.line()) }
            Text(report.cost.usdLabel)
            Text(report.cost.totalTimeLine)
        }
    }

    private func reportRow(_ title: String, _ note: String, _ id: String?) -> some View {
        Button { if let id { window.show(id) } } label: {
            VStack(alignment: .leading) {
                Text(title).lineLimit(2).help(title)
                Text(note).type(.macNote)
            }
        }.disabled(id == nil)
    }

    private func stop() { run { _ = try await client.stopNight(); app.releaseNight() } }

    private func run(_ change: @escaping () async throws -> Void) {
        guard !busy else { return }
        busy = true
        problem = nil
        Task {
            do { try await change() }
            catch { problem = NightSupport.errorMessage(for: error) }
            await reload()
            busy = false
        }
    }

    private func reload() async {
        await app.refreshNight()
        do {
            plan = try await client.fetchNightPlan()
        } catch {
            plan = nil
            problem = NightSupport.errorMessage(for: error)
        }
        guard let last = app.night?.lastReport else { report = nil; return }
        if report?.shiftID != last.shiftID { report = nil }
        do {
            report = try await client.fetchNightReport(shiftID: last.shiftID)
        } catch { problem = NightSupport.errorMessage(for: error) }
    }
}
