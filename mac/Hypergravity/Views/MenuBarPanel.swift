import SwiftUI

/// What the menu bar item shows: the model, the sessions that wait or work, the phone.
struct MenuBarPanel: View {
    @Environment(AppModel.self) private var app
    /// Opened by itself, the first time the last window was closed.
    var isIntroduction = false

    private static let most = 5

    var body: some View {
        @Bindable var preferences = app.preferences
        let busy = app.groups.waiting + app.groups[.working]
        VStack(alignment: .leading, spacing: 0) {
            if isIntroduction {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Hypergravity keeps working up here").type(.bar).foregroundStyle(HG.ink)
                    Text("Your phone still reaches it. Only Quit ends it.").type(.macRow).foregroundStyle(HG.muted)
                }
                .accessibilityElement(children: .combine)
                .padding(.bottom, 16)
                Rule().padding(.bottom, 16)
            }
            model
            VStack(spacing: 0) {
                ForEach(busy.prefix(Self.most)) { session in
                    MenuBarSession(session: session, isFirst: session.id == busy.first?.id) { Desk.shared.show(session.id) }
                }
                if busy.count > Self.most {
                    Button("\(busy.count - Self.most) more") { Desk.shared.openMain() }
                        .buttonStyle(.macQuiet())
                        .frame(maxWidth: .infinity, minHeight: 36, alignment: .leading)
                        .overlay(alignment: .top) { Rule() }
                }
                if busy.isEmpty {
                    Text(app.isConnected ? "No session is working." : HelperNotice(app.supervisor.state) == nil ? "Starting" : "Open the window to see what is wrong.")
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, minHeight: 50, alignment: .leading)
                        .overlay(alignment: .top) { Rule() }
                }
                Rule()
            }
            .padding(.top, 18)

            phone.padding(.vertical, 14)
            OpenAtStartRow()
            Rule()
            Toggle(isOn: $preferences.keepsAwake) {
                Text("Keep the Mac awake while it works").type(.macRow).foregroundStyle(HG.ink)
            }
            .toggleStyle(MacSwitchStyle())
            .padding(.vertical, 12)
            .onChange(of: preferences.keepsAwake) { _, _ in app.updateKeepAwake() }
            Rule()
            HStack(spacing: 18) {
                Button("New session") { Desk.shared.startNew() }
                Button("Open window") { Desk.shared.openMain() }
                Spacer(minLength: 0)
                Button("Quit") { NSApplication.shared.terminate(nil) }
            }
            .buttonStyle(.macQuiet())
            .padding(.top, 8)
        }
        .padding(.horizontal, 22)
        .padding(.top, 20)
        .padding(.bottom, 10)
        .frame(width: 360)
        .windowLife(isPanel: true)
        .macLook()
        .onAppear { app.refresh(all: true) }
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
                    Button(app.modelServer == .closed ? "Start it" : "Get LM Studio") { Task { await app.startLMStudio() } }
                        .buttonStyle(.macQuiet(HG.accentText, .macRow))
                default:
                    Button(app.loadedModel == nil ? "Choose a model" : "Another model") { Desk.shared.showMac() }
                        .buttonStyle(.macQuiet(HG.accentText, .macRow))
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private var phone: some View {
        let connected = app.phones.first(where: \.connected)
        return HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 1) {
                Text(connected == nil ? "No phone connected" : "Phone connected").type(.macRow).foregroundStyle(HG.ink)
                if let connected { Text(connected.place).type(.macNote).foregroundStyle(HG.muted) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Button(app.phones.isEmpty ? "Pair a phone" : "Pair another") { Desk.shared.openPairing() }
                .buttonStyle(.macPill(isFilled: false, height: 30))
        }
    }
}

/// A session that waits or works. A short command, or a change with its size, can be approved
/// right here; anything longer has to be looked at first.
private struct MenuBarSession: View {
    @Environment(AppModel.self) private var app
    let session: SessionSummary
    /// Only the first one has a filled button.
    let isFirst: Bool
    let onOpen: () -> Void

    @State private var armedID: String?

    var body: some View {
        let approval = app.approval(for: session.id)
        let line = SessionLine(session, approval: approval, question: app.question(for: session.id))
        let canAllow = approval.map { ApprovalText($0).canApproveFromCard($0) } ?? false
        VStack(alignment: .leading, spacing: 0) {
            Button(action: onOpen) {
                HStack(spacing: 12) {
                    StatusMark(kind: session.mark, size: 16)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(session.title).type(.macRow).foregroundStyle(HG.ink).lineLimit(1)
                        SessionReason(line: line, code: .macMonoSmall)
                            .type(.macNote)
                            .lineLimit(canAllow ? nil : 2)
                            .fixedSize(horizontal: false, vertical: true)
                        // Whatever can be allowed here is shown whole.
                        if canAllow, let command = approval.flatMap({ ApprovalText($0).command(besides: line.reason) }) {
                            Text(verbatim: command).type(.macMonoSmall).foregroundStyle(HG.ink).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .multilineTextAlignment(.leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    SessionTime(session: session)
                }
                .padding(.vertical, 6)
                .frame(minHeight: 50)
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityHint("Opens the session")
            if let approval, canAllow {
                HStack(spacing: 8) {
                    Button(Copy.Row.look, action: onOpen).buttonStyle(.macPill(isFilled: false, height: 28))
                    Button(session.work?.offers(.allow)?.title ?? Copy.Row.allow) {
                        guard armedID == approval.id else { return }
                        Task { await app.decide(approval, .approve) }
                    }
                    .buttonStyle(.macPill(isFilled: isFirst, height: 28))
                    Spacer(minLength: 0)
                    if let diff = ApprovalText(approval).diff { ChangeCounts(added: diff.added, removed: diff.removed, style: .macMono) }
                }
                .padding(.leading, 28)
                .padding(.bottom, 12)
            }
        }
        .overlay(alignment: .top) { Rule() }
        .task(id: approval?.id) {
            armedID = nil
            try? await Task.sleep(for: ApprovalGuard.delay)
            if !Task.isCancelled { armedID = approval?.id }
        }
    }
}

/// The mark in the menu bar: the hole with its disk. A dot joins it when something waits.
enum MenuBarMark {
    static func image(isWaiting: Bool) -> NSImage {
        let image = NSImage(size: NSSize(width: 20, height: 18), flipped: false) { _ in
            NSColor.black.setStroke()
            NSColor.black.setFill()
            let center = NSPoint(x: 10, y: 9)
            NSBezierPath(ovalIn: NSRect(x: center.x - 4, y: center.y - 4, width: 8, height: 8)).fill()

            let disk = NSBezierPath(ovalIn: NSRect(x: -8.6, y: -2.6, width: 17.2, height: 5.2))
            disk.transform(using: AffineTransform(rotationByDegrees: 9))
            disk.transform(using: AffineTransform(translationByX: center.x, byY: center.y))
            // Cut free where the disk passes in front.
            NSGraphicsContext.current?.compositingOperation = .destinationOut
            disk.lineWidth = 3
            disk.stroke()
            NSGraphicsContext.current?.compositingOperation = .sourceOver
            disk.lineWidth = 1.3
            disk.stroke()
            if isWaiting {
                NSBezierPath(ovalIn: NSRect(x: 15, y: 12, width: 5, height: 5)).fill()
            }
            return true
        }
        image.isTemplate = true
        image.accessibilityDescription = isWaiting ? "Hypergravity, a session waits for you" : "Hypergravity"
        return image
    }
}
