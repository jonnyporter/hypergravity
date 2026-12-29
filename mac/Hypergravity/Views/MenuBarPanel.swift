import SwiftUI

/// What the menu bar item shows: the model, up to five active sessions, and the phone.
struct MenuBarPanel: View {
    @Environment(AppModel.self) private var app
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    /// Opened by itself, the first time the last window was closed.
    var isIntroduction = false

    @State private var freeze = MacListFreeze()
    @State private var workOverrides = MacWorkOverrides()
    @State private var rowProblems: [String: String] = [:]

    var body: some View {
        @Bindable var preferences = app.preferences
        // Freeze the full active non-Done pool without a Pinned bucket so pinned Working rows never displace Ready rows.
        let (liveGroups, pinnedIDs) = Self.menuBarPool(from: app.groups)
        let allDisplayed = freeze.hasDisplayed ? freeze.groups.flatMap(\.sessions) : liveGroups.all
        let shown = Array(allDisplayed.prefix(SessionGroups.mostInMenuBar))
        let effectiveShown = shown.map { Self.restoringPinned($0, pinnedIDs: pinnedIDs, overrides: workOverrides) }
        let hiddenCount = max(0, liveGroups.all.count - shown.count)
        let firstActionableID = Self.firstActionableID(in: effectiveShown, app: app)

        VStack(alignment: .leading, spacing: 0) {
            if isIntroduction {
                VStack(alignment: .leading, spacing: 3) {
                    Text(Copy.Screen.labelHypergravityStaysInTheMenuBar).type(.bar).foregroundStyle(HG.ink)
                    Text(Copy.Screen.labelYourPhoneCanStillConnectUseQuit).type(.macRow).foregroundStyle(HG.muted)
                }
                .accessibilityElement(children: .combine)
                .padding(.bottom, 16)
                Rule().padding(.bottom, 16)
            }
            model

            ComputerStopBar()

            limits

            pendingBar(liveGroups)

            VStack(spacing: 0) {
                ForEach(shown) { session in
                    let effective = Self.restoringPinned(session, pinnedIDs: pinnedIDs, overrides: workOverrides)
                    MenuBarSession(
                        session: effective,
                        liveWork: session.work,
                        isFirstFilled: session.id == firstActionableID,
                        rowProblem: rowProblems[session.id],
                        onProblem: { rowProblems[session.id] = $0 },
                        onWork: { updated, basedOn in
                            workOverrides.apply(updated, for: session.id, basedOn: basedOn)
                        },
                        onInteract: { freeze.touch() },
                        onEditingChange: { freeze.setEditing(session.id, isEditing: $0) },
                        onOpen: {
                            freeze.touch()
                            Desk.shared.show(session.id)
                        }
                    )
                }
                if hiddenCount > 0 {
                    Button(Copy.Screen.labelMore("\(hiddenCount)")) { Desk.shared.openMain() }
                        .buttonStyle(.macQuiet())
                        .frame(maxWidth: .infinity, minHeight: 36, alignment: .leading)
                        .overlay(alignment: .top) { Rule() }
                }
                if shown.isEmpty {
                    Text(app.isConnected ? Copy.Screen.labelNoSessionsWorking : HelperNotice(app.supervisor.state) == nil ? Copy.Screen.labelStarting : Copy.Screen.labelOpenTheWindowToSeeWhatWent)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, minHeight: 50, alignment: .leading)
                        .overlay(alignment: .top) { Rule() }
                }
                Rule()
            }

            if preferences.hasSlingshot {
                Button { Desk.shared.onSlingshot() } label: {
                    HStack {
                        Text(app.slingshotIsOn ? Copy.Slingshot.stop : Copy.Slingshot.title)
                            .type(.macRow).foregroundStyle(app.slingshotIsOn ? HG.bad : HG.ink)
                        Spacer()
                        Text(verbatim: preferences.slingshotKey.text).type(.macNote).foregroundStyle(HG.dim)
                    }
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.row)
                Rule()
            }
            phone.padding(.vertical, 14)
            OpenAtStartRow()
            Rule()
            Toggle(isOn: $preferences.keepsAwake) {
                Text(Copy.Screen.labelKeepMacAwakeWhileWorking).type(.macRow).foregroundStyle(HG.ink)
            }
            .toggleStyle(MacSwitchStyle())
            .padding(.vertical, 12)
            .onChange(of: preferences.keepsAwake) { _, _ in app.updateKeepAwake() }
            Rule()
            HStack(spacing: 18) {
                Button(Copy.Screen.labelNewSession, .new) { Desk.shared.startNew() }
                Button(Copy.Screen.labelOpenWindow) { Desk.shared.openMain() }
                Spacer(minLength: 0)
                Button(Copy.Screen.labelQuit) { NSApplication.shared.terminate(nil) }
            }
            .buttonStyle(.macQuiet())
            .padding(.top, 8)
        }
        .padding(.horizontal, 22)
        .padding(.top, 20)
        .padding(.bottom, 10)
        .frame(width: 360)
        .modifier(WatchAgents(evenBehind: true, andLimits: true))
        .windowLife(isPanel: true)
        .macLook()
        .onHover { hovering in
            if hovering {
                freeze.begin(.hover)
            } else {
                freeze.end(.hover)
            }
        }
        .onAppear {
            app.refresh(all: true)
            freeze.sync(liveGroups, reduceMotion: reduceMotion)
        }
        .onDisappear {
            freeze.stop()
        }
        .onChange(of: reduceMotion) { _, newValue in
            freeze.setReduceMotion(newValue)
        }
        .onChange(of: liveGroups) { _, next in
            freeze.sync(next, reduceMotion: reduceMotion)
            workOverrides.reconcile(with: next.all)
            let validIDs = Set(next.all.map(\.id))
            rowProblems = rowProblems.filter { validIDs.contains($0.key) }
        }
    }

    /// Reserves a fixed band above the rows so pending update notices never push rows down.
    private func pendingBar(_ liveGroups: SessionGroups) -> some View {
        Group {
            if freeze.pendingCount > 0 {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(Copy.List.updatesPending(freeze.pendingCount))
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                    Spacer(minLength: 8)
                    Button(Copy.List.reorder) { freeze.reorder(liveGroups, reduceMotion: reduceMotion) }
                        .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 20))
                        .fixedSize()
                }
            } else {
                Color.clear
            }
        }
        .frame(height: 24)
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder private var limits: some View {
        let table = PlanLimits(agents: app.agents, workers: app.workers?.agents ?? [])
        if !table.isEmpty {
            Button { Desk.shared.showMac() } label: {
                PlanLimitsTable(limits: table, text: .macRow, note: .macNote, isShort: true, isNarrow: true)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityHint(Copy.Places.thisMac)
            .padding(.top, 14)
        }
    }

    private var model: some View {
        let words = MacSentence(app)
        return HStack(spacing: 18) {
            HoleOfThisMac(size: 104)
            VStack(alignment: .leading, spacing: 3) {
                Text(words.title).type(.bar).foregroundStyle(HG.ink).lineLimit(2)
                Text(words.note).type(.macRow).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
                switch app.modelServer {
                case _ where !app.isConnected:
                    EmptyView()
                case .closed, .notInstalled:
                    Button(app.modelServer == .closed ? Copy.Screen.labelStartLmStudio : Copy.Screen.labelGetLmStudio) { Task { await app.startLMStudio() } }
                        .buttonStyle(.macQuiet(HG.accentText, .macRow))
                default:
                    ChooserButton(
                        source: modelSource, chosen: app.loadedModel.map { [Worker(modelID: $0.id)] } ?? [],
                        rules: ModelChoices.Rules(takesAgents: false)
                    ) { picked in
                        if let worker = picked.first { Task { await app.load(picked: worker) } }
                    } label: {
                        Text(app.loadedModel == nil ? Copy.Screen.labelChooseModel : Copy.Screen.labelChangeModel)
                    }
                    .buttonStyle(.macQuiet(HG.accentText, .macRow))
                    .disabled(app.loading != nil)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    /// The page of the Mac has all the rest, such as models to download.
    private var modelSource: ChooserSource {
        var source = app.chooserSource
        source.known.models.removeAll { $0.computer != nil }
        source.desk.extras = { _ in
            [ChooserDesk.Extra(title: Copy.Screen.labelModelsAndMemory) { Desk.shared.showMac() }]
        }
        return source
    }

    private var phone: some View {
        let connected = app.phones.first(where: \.connected)
        return HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 1) {
                Text(connected == nil ? Copy.Screen.labelNoPhoneConnected : Copy.Screen.labelPhoneConnected).type(.macRow).foregroundStyle(HG.ink)
                if let connected { Text(connected.place).type(.macNote).foregroundStyle(HG.muted) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Button(app.phones.isEmpty ? Copy.Screen.labelPairAPhone : Copy.Screen.labelPairAnother) { Desk.shared.openPairing() }
                .buttonStyle(.macPill(isFilled: false, height: 30))
        }
    }

    private static func menuBarPool(from source: SessionGroups) -> (groups: SessionGroups, pinnedIDs: Set<String>) {
        var pinnedIDs: Set<String> = []
        var kept: [String: Work] = [:]
        let readyIDs = Set(source[.ready].map(\.id))
        let active = (source[.needsYou] + source[.ready] + source[.working]).map { session -> SessionSummary in
            if session.pinned { pinnedIDs.insert(session.id) }
            if readyIDs.contains(session.id), let work = session.work, work.state == .done {
                kept[session.id] = Work(
                    state: .ready,
                    why: work.why,
                    line: work.line,
                    next: work.next,
                    also: work.also,
                    order: work.order,
                    isSeen: work.isSeen,
                    asks: work.asks,
                    changes: work.changes,
                    checks: work.checks,
                    clash: work.clash,
                    main: work.main,
                    request: work.request,
                    limit: work.limit,
                    landing: work.landing,
                    guard: work.`guard`,
                    handover: work.handover,
                    race: work.race,
                    group: work.group,
                    byHand: work.byHand,
                    eventID: work.eventID,
                    outsideRead: work.outsideRead
                )
            }
            var copy = session
            copy.pinned = false
            return copy
        }
        return (SessionGroups(active, kept: kept, order: .state), pinnedIDs)
    }

    private static func restoringPinned(
        _ session: SessionSummary,
        pinnedIDs: Set<String>,
        overrides: MacWorkOverrides
    ) -> SessionSummary {
        var effective = overrides.effective(session)
        if pinnedIDs.contains(effective.id) { effective.pinned = true }
        return effective
    }

    private static func firstActionableID(in sessions: [SessionSummary], app: AppModel) -> String? {
        for session in sessions {
            let approval = app.approval(for: session.id)
            let question = app.question(for: session.id)
            let line = SessionLine(session, approval: approval, question: question)
            let actions = ListRowActions.resolve(
                for: session,
                approval: approval,
                question: question,
                sameInProject: approval.map { app.sameCommands(for: $0.id) } ?? [],
                lineReason: line.reason
            )
            if isEligibleForFill(actions) {
                return session.id
            }
        }
        return nil
    }

    private static func isEligibleForFill(_ actions: ListRowActions) -> Bool {
        switch actions {
        case .approval:
            return true
        case let .question(plan):
            if case .openForm = plan.layout { return true }
            return false
        case let .work(plan):
            guard let next = plan.next, let action = next.action else { return false }
            return action != .stop && !next.isQuiet
        case .secret, .none:
            return false
        }
    }
}

/// A session that waits, is ready, or works, with inline actions when safe.
private struct MenuBarSession: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize

    let session: SessionSummary
    let liveWork: Work?
    /// Only the first actionable session holds the panel's filled button.
    let isFirstFilled: Bool
    let rowProblem: String?
    let onProblem: (String?) -> Void
    let onWork: (Work, Work?) -> Void
    let onInteract: () -> Void
    let onEditingChange: (Bool) -> Void
    let onOpen: () -> Void

    @State private var isOver = false
    @State private var isStopping = false

    var body: some View {
        let approval = app.approval(for: session.id)
        let question = app.question(for: session.id)
        let line = SessionLine(session, approval: approval, question: question)
        let actions = ListRowActions.resolve(
            for: session,
            approval: approval,
            question: question,
            sameInProject: approval.map { app.sameCommands(for: $0.id) } ?? [],
            lineReason: line.reason
        )
        let trailingStop = SessionRow.hasOnlyStop(actions) && !typeSize.isAccessibilitySize
        let showsControls = !trailingStop && SessionRow.hasControls(actions, problem: rowProblem)
        let approvalDetails: ListRowActions.ApprovalPlan? = {
            if case let .approval(plan) = actions { return plan }
            return nil
        }()
        let workNote: String? = {
            if case let .work(plan) = actions { return plan.note }
            return nil
        }()
        let appName = app.appName(for: session.id, beside: line.plain)
        let extraValues = [appName, approvalDetails?.exactCommand, approvalDetails?.sameCommandNote, workNote]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
        let helpText = SessionRow.helpText(title: session.title, line: line.plain, extras: extraValues)

        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 12) {
                Button(action: onOpen) {
                    HStack(spacing: 12) {
                        StatusMark(kind: session.mark, size: 16)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(session.title).type(.macRow).foregroundStyle(HG.ink).lineLimit(typeSize.isAccessibilitySize ? nil : 1)
                            if let appName {
                                Text(verbatim: appName).type(.macNote).foregroundStyle(HG.ink)
                            }
                            SessionReason(
                                line: line,
                                code: .macMonoSmall,
                                lines: typeSize.isAccessibilitySize || approvalDetails?.canApproveInline == true ? nil : 3
                            )
                            .type(.macNote)
                            // Whatever can be allowed here is shown whole.
                            if let command = approvalDetails?.exactCommand {
                                Text(verbatim: command)
                                    .type(.macMonoSmall)
                                    .foregroundStyle(HG.ink)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if let sameNote = approvalDetails?.sameCommandNote {
                                Text(sameNote)
                                    .type(.macNote)
                                    .foregroundStyle(HG.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if let workNote {
                                Text(workNote)
                                    .type(.macNote)
                                    .foregroundStyle(HG.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        .multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .buttonStyle(.row)
                .help(helpText)
                .accessibilityElement(children: .combine)
                .accessibilityHint(Copy.Screen.labelOpensTheSession)

                if isStopping {
                    Text(Copy.List.stopping).type(.macNote).foregroundStyle(HG.muted).fixedSize()
                } else if trailingStop && isOver {
                    IconButton(.stop, Copy.Row.stopSpoken, size: Sized.iconSmall) { stopSession() }
                        .padding(.vertical, -5)
                        .padding(.trailing, -6)
                } else {
                    SessionTime(session: session)
                        .allowsHitTesting(false)
                }
            }
            .padding(.top, 6)

            if showsControls {
                SessionActionControls(
                    session: session,
                    liveWork: liveWork,
                    approval: approval,
                    question: question,
                    actions: actions,
                    indent: 28,
                    isFirstFilled: isFirstFilled,
                    isHovered: isOver,
                    showsDiffCounts: true,
                    pillHeight: typeSize.isAccessibilitySize ? 44 : 28,
                    problem: rowProblem,
                    onProblem: onProblem,
                    onWork: onWork,
                    onInteract: onInteract,
                    onEditingChange: onEditingChange,
                    onOpen: onOpen,
                    onOpenApproval: { openSession(session.id).look(at: $0) },
                    onOpenQuestion: { openSession(session.id).askForAnswer() },
                    onOpenPlace: { openSession(session.id).open(WindowModel.Side($0)) },
                    onOpenRestore: { openSession(session.id).ask = .restore(session.id, before: nil) },
                    onOpenPullRequest: { step in
                        openSession(session.id).showPullRequest(for: step)
                    }
                )
            } else if let rowProblem {
                ProblemLine(text: rowProblem) { onProblem(nil) }
                    .padding(.leading, 28)
            }
        }
        .padding(.bottom, showsControls || rowProblem != nil ? 10 : 6)
        .frame(minHeight: 50)
        .overlay(alignment: .top) { Rule() }
        .contentShape(Rectangle())
        .onHover { isOver = $0 }
        .accessibilityElement(children: .contain)
        .accessibilityAction(named: Copy.Row.stopSpoken) {
            if trailingStop && !isStopping { stopSession() }
        }
    }

    @MainActor
    private func openSession(_ id: String) -> WindowModel {
        Desk.shared.show(id)
        return Desk.shared.model(.session(id)) ?? Desk.shared.openMain()
    }

    private func stopSession() {
        guard !isStopping, app.client != nil else { return }
        isStopping = true
        onProblem(nil)
        onInteract()
        let baseWork = liveWork
        Task {
            defer { isStopping = false }
            await MacStepRunner.run(
                .stop,
                session: session,
                liveWork: baseWork,
                app: app,
                onWork: onWork,
                onProblem: onProblem
            )
        }
    }
}

/// The mark in the menu bar: a Gargantua black hole with an open dark event horizon,
/// upper and lower gravitationally lensed arches, and a tilted accretion disk.
/// A dot joins it at top-right when something waits.
enum MenuBarMark {
    private static let idleImage = render(isWaiting: false)
    private static let waitingImage = render(isWaiting: true)

    static func image(isWaiting: Bool) -> NSImage {
        let img = isWaiting ? waitingImage : idleImage
        img.accessibilityDescription = isWaiting ? Copy.Screen.labelHypergravitySessionWaitingForYou : Copy.Screen.labelHypergravity
        return img
    }

    private static func render(isWaiting: Bool) -> NSImage {
        let size = NSSize(width: 24, height: 18)
        let image = NSImage(size: size, flipped: false) { _ in
            guard let ctx = NSGraphicsContext.current?.cgContext else { return false }
            let center = CGPoint(x: 12.0, y: 9.0)
            let holeRadius: CGFloat = 3.7

            ctx.saveGState()
            ctx.translateBy(x: center.x, y: center.y)
            ctx.rotate(by: -9.0 * .pi / 180.0)

            NSColor.black.setFill()
            NSColor.black.setStroke()

            // Continuous smooth Gargantua gravitational-lensing outer halo:
            // prominent upper arch and softer lower arch around the circular event horizon.
            ctx.fillEllipse(in: CGRect(x: -5.4, y: -4.1, width: 10.8, height: 10.2))
            ctx.fillEllipse(in: CGRect(x: -4.85, y: -5.3, width: 9.7, height: 9.2))

            // Carve out the circular dark event horizon void so the center reads as a black hole.
            ctx.saveGState()
            ctx.setBlendMode(.clear)
            ctx.fillEllipse(in: CGRect(
                x: -holeRadius, y: -holeRadius,
                width: holeRadius * 2, height: holeRadius * 2
            ))
            ctx.restoreGState()

            // Carve a crisp thin gap along the front accretion disk for foreground/background depth.
            let gap = CGMutablePath()
            gap.move(to: CGPoint(x: -10.8, y: 0.15))
            gap.addQuadCurve(to: CGPoint(x: 10.8, y: 0.15), control: CGPoint(x: 0.0, y: -1.85))
            ctx.saveGState()
            ctx.setBlendMode(.clear)
            ctx.addPath(gap)
            ctx.setLineWidth(2.6)
            ctx.setLineCap(.round)
            ctx.strokePath()
            ctx.restoreGState()

            // Tapered equatorial accretion disk sweeping cleanly across the front.
            let disk = CGMutablePath()
            disk.move(to: CGPoint(x: -10.9, y: 0.15))
            disk.addCurve(
                to: CGPoint(x: 0.0, y: -1.55),
                control1: CGPoint(x: -7.2, y: -0.95),
                control2: CGPoint(x: -3.4, y: -1.55)
            )
            disk.addCurve(
                to: CGPoint(x: 10.9, y: 0.15),
                control1: CGPoint(x: 3.4, y: -1.55),
                control2: CGPoint(x: 7.2, y: -0.95)
            )
            disk.addCurve(
                to: CGPoint(x: 0.0, y: 0.15),
                control1: CGPoint(x: 6.8, y: 0.05),
                control2: CGPoint(x: 3.2, y: 0.15)
            )
            disk.addCurve(
                to: CGPoint(x: -10.9, y: 0.15),
                control1: CGPoint(x: -3.2, y: 0.15),
                control2: CGPoint(x: -6.8, y: 0.05)
            )
            disk.closeSubpath()
            ctx.addPath(disk)
            ctx.fillPath()

            ctx.restoreGState()

            if isWaiting {
                ctx.saveGState()
                ctx.setBlendMode(.clear)
                ctx.fillEllipse(in: CGRect(x: 17.6, y: 12.2, width: 5.4, height: 5.4))
                ctx.restoreGState()
                NSColor.black.setFill()
                ctx.fillEllipse(in: CGRect(x: 18.5, y: 13.1, width: 3.6, height: 3.6))
            }
            return true
        }
        image.isTemplate = true
        image.accessibilityDescription = isWaiting ? Copy.Screen.labelHypergravitySessionWaitingForYou : Copy.Screen.labelHypergravity
        return image
    }
}
