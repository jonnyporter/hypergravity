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
                MacLabel(Copy.Computer.switchName)
                switch value {
                case let .unavailable(why):
                    MacRowText(title: Copy.Computer.switchName, note: why, noteLines: nil)
                case let .permissionMissing(isOn, permission):
                    toggle(isOn, note: permission.text)
                    Button(Copy.Computer.openSettings, action: onSetUp).buttonStyle(.macQuiet())
                default:
                    toggle(value.isOn, note: value.isOn ? Copy.Computer.switchOn : Copy.Computer.switchOff)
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
struct ComputerCard: View {
    let approval: ApprovalRequest
    let question: ComputerQuestion
    @ObservedObject var socket: SessionSocket
    let onDecide: (ApprovalDecision) -> Void

    // A button that has just appeared is not pressed by a click meant for something else.
    @State private var isReady = false

    var body: some View {
        let standing = ComputerStanding(shown: approval, pending: socket.pendingApprovals)
        VStack(alignment: .leading, spacing: 10) {
            Text(question.title).type(.headline).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
            if !question.text.isEmpty { Text(question.text).type(.macRow).foregroundStyle(HG.muted) }
            if !question.window.isEmpty { Text(question.window).type(.macNote).foregroundStyle(HG.dim) }
            if let picture = question.picture {
                ComputerPicture(name: picture, frame: question.frame, socket: socket)
            }
            ForEach(Array(question.lines.enumerated()), id: \.offset) { _, line in
                VStack(alignment: .leading, spacing: 1) {
                    if !line.name.isEmpty { Text(line.name).type(.macNote).foregroundStyle(HG.dim) }
                    Text(verbatim: line.value).type(.macRow).foregroundStyle(HG.ink).textSelection(.enabled)
                }
                .accessibilityElement(children: .combine)
            }
            if let read = question.read { quoted(read) }
            if case .changed = standing { Text(Copy.Computer.changed).type(.macNote).foregroundStyle(HG.bad) }
            buttons
                .disabled(!isReady || standing != .open || socket.submittingApprovalIDs.contains(approval.id))
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .task {
            try? await Task.sleep(for: ApprovalGuard.delay)
            isReady = true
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
            HStack(spacing: 10) { choices }
            VStack(alignment: .leading, spacing: 6) { choices }
        }
    }

    @ViewBuilder
    private var choices: some View {
        // A question without any choice the app knows is still answered with yes or no.
        if question.choices.isEmpty {
            Button(Copy.Row.allow) { onDecide(.approve) }.buttonStyle(.macPill())
        }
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
            if let image {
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
                    Button(Copy.Computer.close) { isLarge = false }
                        .buttonStyle(.macQuiet())
                        .keyboardShortcut(.cancelAction)
                }
                .padding(16)
                .frame(minWidth: 600, idealWidth: 1000, maxWidth: 1400, minHeight: 400, idealHeight: 700, maxHeight: 900)
                .macLook()
            }
        }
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
            ForEach(steps) { step in
                if let picture = step.pictures.best {
                    Button { open = open == step.n ? nil : step.n } label: { line(step) }
                        .buttonStyle(.row)
                        .accessibilityAddTraits(open == step.n ? .isSelected : [])
                    if open == step.n { ComputerPicture(name: picture, socket: socket) }
                } else {
                    line(step)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func line(_ step: ComputerStep) -> some View {
        Text(verbatim: step.line).type(.macNote).foregroundStyle(HG.muted).frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// While an agent works in an app, or waits for something there: which one, and Stop.
struct ComputerStrip: View {
    @ObservedObject var socket: SessionSocket

    var body: some View {
        if let state = socket.computer.state, state.appAtWork != nil || state.waitsFor != nil {
            HStack(spacing: 10) {
                Text(verbatim: state.now.isEmpty ? state.app?.name ?? "" : state.now)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .lineLimit(2)
                Spacer(minLength: 8)
                if state.waitsFor == .permission {
                    Button(Copy.Computer.allow) { Task { await socket.askForComputerPermission("accessibility") } }
                        .buttonStyle(.macQuiet(HG.ink))
                }
                Button(Copy.Computer.stop) { Task { await socket.stopGeneration() } }
                    .buttonStyle(.macQuiet(HG.ink))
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
            let parts = list.parts(isWorking: socket.computer.state?.isWorking == true)
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text(verbatim: list.words).type(.macRow).foregroundStyle(HG.muted)
                    group(Copy.Computer.now, parts.now.map { [$0] } ?? [])
                    group(Copy.Computer.open, parts.open)
                    group(Copy.Computer.done, parts.done)
                }
                .padding(20)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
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

/// Settings: what macOS allows, and what agents may always use.
struct ComputerSettingsPage: View {
    @Environment(AppModel.self) private var app

    private struct Always: Identifiable {
        let session: SessionSummary
        let allowed: ComputerAllowed
        var id: String { "\(session.id) \(allowed.what)" }
    }

    @State private var about: ComputerAbout?
    @State private var always: [Always] = []
    @State private var problem: String?
    @State private var isOlder = false

    var body: some View {
        PageScroll {
            if isOlder {
                Text(Copy.Computer.olderHelper).type(.macRow).foregroundStyle(HG.muted)
            } else if let about {
                if !about.isThere {
                    Text(verbatim: about.text).type(.macRow).foregroundStyle(HG.muted)
                } else {
                    permissions(about.permissions)
                    MacLabel(Copy.Computer.always).padding(.top, 24).padding(.bottom, 6)
                    if always.isEmpty {
                        Text(Copy.Computer.nothingAlways).type(.macNote).foregroundStyle(HG.muted)
                    }
                    ForEach(always) { one in
                        HStack(spacing: 12) {
                            MacRowText(title: one.allowed.line, note: PathWords.short(one.session.copyOf ?? one.session.workspacePath))
                            Button(Copy.Computer.takeBack) { Task { await takeBack(one) } }.buttonStyle(.macQuiet())
                        }
                        .frame(minHeight: 48)
                        .overlay(alignment: .top) { Rule() }
                    }
                }
            }
            if let problem { Text(verbatim: problem).type(.macNote).foregroundStyle(HG.bad) }
        }
        .task { await load() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            Task { await load() }
        }
    }

    @ViewBuilder
    private func permissions(_ permissions: [ComputerPermission]) -> some View {
        // One filled button: the first permission that is still missing.
        let first = permissions.first { !$0.isGiven }?.name
        ForEach(permissions) { permission in
            HStack(spacing: 12) {
                MacRowText(title: permission.title, note: permission.text, noteLines: nil)
                Text(permission.isGiven ? Copy.Computer.given : Copy.Computer.notGiven).type(.macNote).foregroundStyle(HG.dim)
                if !permission.isGiven {
                    Button(Copy.Computer.allow) { Task { await ask(permission.name) } }
                        .buttonStyle(.macPill(isFilled: permission.name == first))
                        .accessibilityLabel("\(Copy.Computer.allow) \(permission.title)")
                }
            }
            .frame(minHeight: 48)
        }
    }

    private func load() async {
        guard let client = app.client else { return }
        do {
            guard let found = try await client.fetchComputerAbout() else { isOlder = true; return }
            about = found
            guard found.isThere else { return }
            // What is allowed for a project is asked of one session in each.
            var byProject: [String: SessionSummary] = [:]
            for session in app.sessions { byProject[session.copyOf ?? session.workspacePath] = session }
            var list: [Always] = []
            for session in byProject.values.sorted(by: { $0.workspacePath < $1.workspacePath }) {
                let state = try await client.fetchComputer(sessionID: session.id, last: 0)
                list += (state?.allowed ?? []).filter { $0.until == "project" }.map { Always(session: session, allowed: $0) }
            }
            always = list
            problem = nil
        } catch {
            problem = error.localizedDescription
        }
    }

    private func ask(_ name: String) async {
        guard let client = app.client else { return }
        do {
            about = try await client.askForComputerPermission(name)
        } catch {
            problem = error.localizedDescription
        }
    }

    private func takeBack(_ one: Always) async {
        guard let client = app.client else { return }
        do {
            _ = try await client.forbidComputer(sessionID: one.session.id, what: one.allowed.what)
            await load()
        } catch is CancellationError {
            return
        } catch {
            problem = error.localizedDescription
        }
    }
}
