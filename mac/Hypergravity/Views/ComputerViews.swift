import AppKit
import SwiftUI

// Work in other apps, as the Mac shows it. What to show is decided in `shared/Models/ComputerWork.swift`.

/// The switch of a session, where its other choices are.
struct ComputerSwitchRows: View {
    @ObservedObject var socket: SessionSocket
    let onSetUp: () -> Void
    /// Switching on gives a lasting right, so the shared confirmation screen comes up, and the choices close first.
    let onTurnOn: () -> Void

    var body: some View {
        let value = ComputerSwitch(about: socket.computer.about, state: socket.computer.state)
        if value != .hidden {
            VStack(alignment: .leading, spacing: 6) {
                switch value {
                case let .unavailable(why):
                    MacRowText(title: Copy.Computer.switchName, note: why, noteLines: nil)
                case let .permissionMissing(isOn, permission):
                    toggle(isOn, note: (isOn ? "" : Copy.Computer.before + " ") + permission.text)
                    Button(Copy.Computer.openSettings, action: onSetUp).buttonStyle(.macQuiet())
                default:
                    // What it could do has to be said where a yes is asked for. With the whole Mac on nothing is.
                    let off = socket.computer.about?.isOn == true ? Copy.Computer.switchOff : Copy.Computer.before
                    toggle(value.isOn, note: value.isOn ? Copy.Computer.switchOn : off)
                }
            }
        }
    }

    private func toggle(_ isOn: Bool, note: String) -> some View {
        Toggle(isOn: Binding(get: { isOn }, set: { on in
            if on { onTurnOn() } else { Task { await socket.setComputer(isOn: false) } }
        })) {
            MacRowText(title: Copy.Computer.switchName, note: note, noteLines: nil)
        }
        .toggleStyle(MacSwitchStyle())
        .frame(minHeight: 38)
    }
}

/// A question about work in another app, with everything that a yes would do.
extension ComputerQuestion {
    var reviewLines: [(name: String, value: String)] {
        func rank(_ name: String) -> Int {
            switch name.lowercased().trimmingCharacters(in: CharacterSet.whitespacesAndNewlines.union(CharacterSet(charactersIn: ":"))) {
            case "to", "cc", "bcc", "recipient", "payee", "email", "name", "an", "empfänger": 0
            case "amount", "total", "price", "sum", "betrag", "summe": 1
            case "subject", "item", "description", "betreff", "message", "body": 2
            default: 3
            }
        }
        return lines.sorted { rank($0.name) < rank($1.name) }
    }
}

struct ComputerCard: View {
    let approval: ApprovalRequest
    let question: ComputerQuestion
    @ObservedObject var socket: SessionSocket
    let onDecide: (ApprovalDecision) -> Void
    var compact = false
    var still = false
    var issue: String?
    @Environment(\.dynamicTypeSize) private var typeSize

    // A button that has just appeared is not pressed by a click meant for something else.
    @State var isReady = false

    var body: some View {
        let standing = ComputerStanding(shown: approval, pending: socket.pendingApprovals)
        VStack(alignment: .leading, spacing: compact ? Space.bottom : 10) {
            Text(verbatim: question.title).type(compact ? .name : .headline).foregroundStyle(HG.ink)
                .lineLimit(compact ? 2 : nil).truncationMode(.middle)
                .accessibilityAddTraits(.isHeader).accessibilityLabel(question.title)
                .help(question.title)
                .fixedSize(horizontal: false, vertical: true)
            if compact {
                if question.kind != .app { Rule() }
                ViewThatFits(in: .vertical) {
                    details
                    VStack(alignment: .leading, spacing: Space.bottom) {
                        if still {
                            GeometryReader { _ in details }.clipped()
                        } else {
                            ScrollView { details }.scrollIndicators(.visible)
                        }
                        Text(Copy.Slingshot.scroll).type(.macNote).foregroundStyle(HG.muted)
                    }
                }
                .frame(maxHeight: question.kind == .app && issue == nil ? nil : .infinity, alignment: .top)
            } else {
                details
            }
            if case .changed = standing { Text(Copy.Computer.changed).type(.macNote).foregroundStyle(HG.bad) }
            buttons.fixedSize(horizontal: false, vertical: true)
                .disabled(!isReady || standing != .open || socket.submittingApprovalIDs.contains(approval.id))
        }
        .fixedSize(horizontal: false, vertical: !compact)
        .frame(maxWidth: .infinity, alignment: .leading)
        .task {
            try? await Task.sleep(for: ApprovalGuard.delay)
            isReady = true
        }
    }

    private var detailStyle: TypeStyle { compact && typeSize.isAccessibilitySize ? .heading : .macRow }

    private var details: some View {
        VStack(alignment: .leading, spacing: compact ? Space.bottom : 10) {
            if let issue { Text(verbatim: issue).type(detailStyle).foregroundStyle(HG.bad) }
            if !question.text.isEmpty { Text(verbatim: question.text).type(detailStyle).foregroundStyle(HG.muted) }
            if !compact { context }
            ForEach(Array((compact ? question.reviewLines : question.lines).enumerated()), id: \.offset) { _, line in
                VStack(alignment: .leading, spacing: 1) {
                    if !line.name.isEmpty {
                        Text(verbatim: line.name).type(compact && typeSize.isAccessibilitySize ? .macBar : .macNote)
                            .foregroundStyle(HG.dim)
                    }
                    Text(verbatim: line.value).type(detailStyle).foregroundStyle(HG.ink).textSelection(.enabled)
                }
                .accessibilityElement(children: .combine)
            }
            if compact { context }
            if let read = question.read { quoted(read) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder private var context: some View {
        if !question.window.isEmpty { Text(verbatim: question.window).type(.macNote).foregroundStyle(HG.dim) }
        if let picture = question.picture {
            ComputerPicture(name: picture, frame: question.frame, socket: socket)
        }
    }

    /// What others wrote is shown as plain text, without links or pictures.
    private func quoted(_ read: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(Copy.Computer.readLabel).type(.macNote).foregroundStyle(HG.dim)
            Text(verbatim: read).type(.macNote).foregroundStyle(HG.muted)
            ForEach(Array(question.readTexts.enumerated()), id: \.offset) { _, one in
                Text(verbatim: "\(one.source): \(one.text)").type(.macNote).foregroundStyle(HG.muted).lineLimit(4)
            }
        }
        .textSelection(.enabled)
    }

    private var buttons: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 10) { choices }.fixedSize(horizontal: true, vertical: false)
            VStack(alignment: .leading, spacing: 6) { choices }
        }
    }

    @ViewBuilder
    private var choices: some View {
        ForEach(question.choices) { choice in
            Button(choice.words) { onDecide(choice.decision) }.buttonStyle(.macPill(isFilled: choice.isFilled))
        }
    }
}

/// A picture of a window. It is held in memory only and loaded when it is looked at.
struct ComputerPicture: View {
    let name: String
    var frame: CGRect?
    @ObservedObject var socket: SessionSocket

    @State private var image: NSImage?
    @State private var hasLooked = false
    @State private var isLarge = false

    var body: some View {
        Group {
            if let image = shown {
                Button { isLarge = true } label: { marked(image).frame(maxHeight: 260, alignment: .leading) }
                    .buttonStyle(.plain)
                    .accessibilityLabel(frame == nil ? Copy.Computer.pictureOfWindow : Copy.Computer.pictureMarked)
                    .accessibilityHint(Copy.Computer.larger)
            } else if hasLooked {
                Text(Copy.Computer.noPicture).type(.macNote).foregroundStyle(HG.dim)
            }
        }
        // A picture that was not there yet is asked for again once the helper says it has it.
        .task(id: "\(name) \(socket.computer.arrived.contains(name))") {
            image = await socket.computerPicture(name).flatMap { NSImage(data: $0) }
            hasLooked = true
        }
        .sheet(isPresented: $isLarge) {
            if let image {
                VStack(alignment: .trailing, spacing: 10) {
                    marked(image)
                    ComputerStopBar()
                    CloseButton(label: Copy.Computer.close) { isLarge = false }
                        .keyboardShortcut(.cancelAction)
                }
                .padding(16)
                .frame(minWidth: 600, idealWidth: 1000, maxWidth: 1400, minHeight: 400, idealHeight: 700, maxHeight: 900)
                .macLook()
            }
        }
    }

    private var shown: NSImage? {
        #if HG_TESTING
        if let data = socket.examplePicture { return NSImage(data: data) }
        #endif
        return image
    }

    private func marked(_ image: NSImage) -> some View {
        Image(nsImage: image)
            .resizable()
            .aspectRatio(contentMode: .fit)
            .overlay {
                if let frame {
                    GeometryReader { space in
                        Rectangle()
                            .stroke(HG.accent, lineWidth: 2)
                            .frame(width: frame.width * space.size.width, height: frame.height * space.size.height)
                            .offset(x: frame.minX * space.size.width, y: frame.minY * space.size.height)
                    }
                }
            }
    }
}

/// The steps in the conversation, one quiet line each, that opens to its picture.
struct ComputerStepLines: View {
    let steps: [ComputerStep]
    @ObservedObject var socket: SessionSocket
    @State private var open: Int?

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            ForEach(Array(steps.enumerated()), id: \.element.id) { index, step in
                if let app = step.app, !app.name.isEmpty, index == 0 || steps[index - 1].app?.id != app.id {
                    MacLabel(app.name).accessibilityAddTraits(.isHeader)
                }
                if let picture = step.pictures.best {
                    Button { open = open == step.n ? nil : step.n } label: { line(step) }
                        .buttonStyle(.row)
                        .accessibilityValue(open == step.n ? Copy.Files.isOpen : Copy.Files.isClosed)
                        .accessibilityHint(Copy.Computer.pictureOfWindow)
                    if open == step.n { ComputerPicture(name: picture, socket: socket) }
                } else {
                    line(step)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func line(_ step: ComputerStep) -> some View {
        Text(verbatim: step.line.isEmpty ? step.action : step.line)
            .type(.macNote)
            .foregroundStyle(HG.muted)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// The conversation and its panels share the space above Stop in every window.
struct ComputerWindow<Content: View>: View {
    let content: Content

    var body: some View {
        VStack(spacing: 0) {
            content
            ComputerStopBar()
        }
    }
}

struct ComputerStopBar: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if !app.activeApps.isEmpty {
            HStack(spacing: 12) {
                let names = app.activeApps.map { $0.name.isEmpty ? Copy.Computer.switchName : $0.name }
                Text(verbatim: names.joined(separator: ", ")).type(.macRow).foregroundStyle(HG.ink)
                    .lineLimit(1).truncationMode(.tail)
                Spacer(minLength: 0)
                Button(names.count > 1 ? Copy.Computer.stopAll : Copy.Computer.stop, .stop, action: app.stopApps)
                    .buttonStyle(.macPill(isFilled: false))
                    .fixedSize()
                    .accessibilityIdentifier("computer.stop")
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 7)
            .overlay(alignment: .top) { Rule() }
            .fixedSize(horizontal: false, vertical: true)
            .layoutPriority(1)
        }
    }
}

/// While an agent works in an app, or waits for something there: which one, and Stop.
struct ComputerStrip: View {
    @Environment(AppModel.self) private var app
    @ObservedObject var socket: SessionSocket

    var body: some View {
        let covered = app.activeApps.contains { $0.session == socket.sessionID }
        // What macOS has to allow stands with its button in the question above the message box.
        if let state = socket.computer.state, !covered, state.waitsFor != .permission, state.appAtWork != nil || state.waitsFor != nil {
            HStack(spacing: 10) {
                Text(verbatim: state.now.isEmpty ? state.app?.name ?? "" : state.now)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .lineLimit(2)
                Spacer(minLength: 8)
                IconButton(.stop, Copy.Computer.stop, color: HG.ink) { Task { await socket.stopGeneration() } }
            }
            .accessibilityElement(children: .contain)
        }
    }
}

/// The work list beside the conversation: done, now and open.
struct ComputerWorkListPage: View {
    @ObservedObject var socket: SessionSocket

    var body: some View {
        if let list = socket.computer.workList {
            ScrollView { ComputerWorkRows(list: list, isWorking: socket.computer.state?.isWorking == true) }
        }
    }
}

struct ComputerWorkRows: View {
    let list: ComputerWorkList
    let isWorking: Bool

    var body: some View {
        let parts = list.parts(isWorking: isWorking)
        VStack(alignment: .leading, spacing: 14) {
            Text(verbatim: list.words).type(.macRow).foregroundStyle(HG.muted)
            group(Copy.Computer.now, parts.now.map { [$0] } ?? [])
            group(Copy.Computer.open, parts.open)
            group(Copy.Computer.done, parts.done)
        }
        .padding(20)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private func group(_ title: String, _ items: [ComputerWorkList.Item]) -> some View {
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                MacLabel(title)
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    // A skipped or failed one says why.
                    MacRowText(title: item.text, note: item.note, noteLines: nil)
                }
            }
        }
    }
}

struct ComputerGrantRows: View {
    let grants: [ComputerGrant]
    let onRevoke: (ComputerGrant) -> Void

    var body: some View {
        MacLabel(Copy.Computer.grants).padding(.top, 24).padding(.bottom, 6)
        if grants.isEmpty {
            Text(Copy.Computer.noneAllowed).type(.macNote).foregroundStyle(HG.muted)
        }
        ForEach(grants) { one in
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(verbatim: one.allowed.line).type(.macRow).foregroundStyle(HG.ink)
                    if one.allowed.kind == "files" {
                        Text(verbatim: String(one.allowed.what.split(separator: " ", maxSplits: 2).last ?? ""))
                            .type(.macNote).foregroundStyle(HG.muted)
                    }
                    Text(verbatim: [one.allowed.untilWords ?? "", one.title, one.project]
                        .filter { !$0.isEmpty }.joined(separator: " · "))
                        .type(.macNote).foregroundStyle(HG.muted)
                }
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                Button(Copy.Computer.takeBack) { onRevoke(one) }.buttonStyle(.macQuiet()).fixedSize()
                    .accessibilityLabel([Copy.Computer.takeBack, one.allowed.line, one.title, one.project]
                        .filter { !$0.isEmpty }.joined(separator: ", "))
            }
            .padding(.vertical, 8)
            .overlay(alignment: .top) { Rule() }
        }
    }
}

/// The switch for the whole Mac. An older helper only knows the one of each session.
struct ComputerEverywhere: View {
    let about: ComputerAbout
    let onTurn: (Bool) -> Void

    var body: some View {
        if let isOn = about.isOn {
            SwitchRow(title: Copy.Computer.switchName, note: isOn ? Copy.Computer.onHere : Copy.Computer.offHere,
                      hasRule: false, isOn: Binding(get: { isOn }, set: onTurn))
                .accessibilityIdentifier("computer.everywhere")
        }
    }
}

/// How much agents ask, for the whole Mac.
struct ComputerAsksRows: View {
    let asks: ComputerAsks
    let onChoose: (ComputerAsks) -> Void

    var body: some View {
        MacLabel(Copy.Computer.asksHeading).padding(.top, 20).padding(.bottom, 2)
        ForEach(ComputerAsks.allCases) { one in
            MacChoiceRow(title: one.title, note: one.note, isOn: one == asks, hasRule: one != .each) { onChoose(one) }
                .accessibilityIdentifier("computer.asks.\(one.rawValue)")
        }
        Text(Copy.Computer.alwaysClosed).type(.macNote).foregroundStyle(HG.dim).padding(.top, 6)
    }
}

struct ComputerPermissions: View {
    let permissions: [ComputerPermission]
    let onAsk: (String) -> Void

    var body: some View {
        // One filled button: the first permission that is still missing.
        let first = permissions.first { !$0.isGiven }?.name
        MacLabel(Copy.Computer.fromMacOS).padding(.top, 20).padding(.bottom, 2)
        ForEach(permissions) { permission in
            HStack(spacing: 12) {
                MacRowText(title: permission.title, note: permission.text, noteLines: nil)
                Text(permission.isGiven ? Copy.Computer.given : Copy.Computer.notGiven).type(.macNote).foregroundStyle(HG.dim)
                if !permission.isGiven {
                    Button(Copy.Computer.allow) { onAsk(permission.name) }
                        .buttonStyle(.macPill(isFilled: permission.name == first))
                        .accessibilityLabel("\(Copy.Computer.allow) \(permission.title)")
                }
            }
            .padding(.vertical, 6)
            .frame(minHeight: 48)
        }
    }
}

/// Settings for macOS permissions and the choices made in every session.
struct ComputerSettingsPage: View {
    @Environment(AppModel.self) private var app
    @State private var about: ComputerAbout?
    @State private var grants: [ComputerGrant]?
    @State private var learned: [LearnedTask]?
    @State private var legacy = false
    @State private var problem: String?
    @State private var isOlder = false

    var body: some View {
        PageScroll {
            if !app.isConnected || app.client == nil {
                Text(Copy.Screen.labelNotConnected).type(.macRow).foregroundStyle(HG.muted)
            } else if isOlder {
                Text(Copy.Computer.olderHelper).type(.macRow).foregroundStyle(HG.muted)
            } else if about == nil, problem == nil {
                Text(Copy.Computer.loading).type(.macRow).foregroundStyle(HG.muted)
            } else if about == nil {
                Button(Copy.Agents.tryAgain) {
                    problem = nil
                    Task { await load() }
                }
                .buttonStyle(.macPill(isFilled: false, height: 28))
            } else if let about {
                if !about.isThere {
                    Text(verbatim: about.text).type(.macRow).foregroundStyle(HG.muted)
                } else {
                    ComputerEverywhere(about: about) { isOn in Task { await turn(isOn) } }
                    if about.isOn != false {
                        if let asks = about.asks {
                            ComputerAsksRows(asks: asks) { one in Task { await choose(one) } }
                        }
                        PermissionRows(guide: app.permissions, only: [.accessibility, .screen])
                    }
                }
            }
            if let grants {
                ComputerGrantRows(grants: grants) { one in Task { await takeBack(one) } }
            }
            if let learned, !learned.isEmpty {
                MacLabel(Copy.Slingshot.learned).padding(.top, 24).padding(.bottom, 6)
                Text(Copy.Slingshot.learnedNote)
                    .type(.macNote).foregroundStyle(HG.muted)
                ForEach(learned) { task in
                    HStack(spacing: 12) {
                        let appName = NSWorkspace.shared.urlForApplication(withBundleIdentifier: task.app)?.deletingPathExtension().lastPathComponent
                        let when = task.saved.map { Date(timeIntervalSince1970: $0).formatted(date: .abbreviated, time: .shortened) }
                        MacRowText(title: [appName ?? task.app, when].compactMap { $0 }.joined(separator: " · "),
                                   note: task.steps.joined(separator: " · "), noteLines: nil)
                        Spacer()
                        Button(Copy.Agents.remove) { Task { await forget(task) } }.buttonStyle(.macQuiet())
                    }
                    .padding(.vertical, 8)
                }
            }
            if let problem { Text(verbatim: problem).type(.macNote).foregroundStyle(HG.bad) }
        }
        .task(id: app.isConnected ? app.connectionGeneration : nil) {
            about = nil
            grants = nil
            learned = nil
            problem = nil
            isOlder = false
            guard app.isConnected, app.client != nil else { return }
            await load()
            await app.permissions.refresh()
            while !Task.isCancelled && !legacy && !isOlder {
                do {
                    try await Task.sleep(for: .seconds(2))
                    if let result = try await app.client?.computerGrants() { grants = result.grants }
                    if learned != nil { learned = try await app.client?.learnedTasks()?.learned }
                } catch { return }
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            Task { await load(); await app.permissions.refresh() }
        }
        .onDisappear { app.permissions.cancel() }
    }

    private func load() async {
        guard app.isConnected, let client = app.client else { return }
        do {
            let found = try await client.fetchComputerAbout()
            guard !Task.isCancelled, app.client === client else { return }
            isOlder = found == nil
            about = found
            guard found != nil else { return }
            if let result = try await client.computerGrants() {
                grants = result.grants
                legacy = false
                learned = try await client.learnedTasks()?.learned
            } else {
                legacy = true
                var rows: [ComputerGrant] = []
                for session in app.sessions {
                    let state = try await client.fetchComputer(sessionID: session.id, last: 0)
                    for allowed in state?.allowed ?? [] {
                        let project = session.copyOf ?? session.workspacePath
                        if allowed.until == "project", rows.contains(where: {
                            $0.project == project && $0.allowed.what == allowed.what && $0.allowed.until == "project"
                        }) { continue }
                        rows.append(ComputerGrant(owner: session.id, project: project,
                                                  title: allowed.until == "project" ? "" : session.title, allowed: allowed))
                    }
                }
                grants = rows
            }
            problem = nil
        } catch {
            guard !Task.isCancelled, app.client === client else { return }
            problem = error.localizedDescription
        }
    }

    private func turn(_ isOn: Bool) async {
        guard let client = app.client else { return }
        do {
            about = try await client.setComputer(isOn: isOn)
            problem = nil
        } catch is CancellationError {
            return
        } catch {
            problem = error.localizedDescription
        }
    }

    private func choose(_ asks: ComputerAsks) async {
        guard let client = app.client, asks != about?.asks else { return }
        do {
            about = try await client.setComputer(asks: asks)
            problem = nil
        } catch is CancellationError {
            return
        } catch {
            problem = error.localizedDescription
        }
    }

    private func forget(_ task: LearnedTask) async {
        guard let client = app.client else { return }
        do {
            learned = try await client.forgetTask(task.id).learned
            problem = nil
        } catch {
            problem = error.localizedDescription
        }
    }

    private func takeBack(_ one: ComputerGrant) async {
        guard let client = app.client else { return }
        do {
            if legacy {
                _ = try await client.forbidComputer(sessionID: one.owner, what: one.allowed.what)
                await load()
            } else {
                grants = try await client.revokeComputer(one).grants
                problem = nil
            }
        } catch is CancellationError {
            return
        } catch {
            problem = error.localizedDescription
        }
    }
}
