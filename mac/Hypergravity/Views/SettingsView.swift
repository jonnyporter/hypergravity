import ServiceManagement
import SwiftUI

enum SettingsPage: String, CaseIterable, Identifiable {
    case general, colors, connection, keyboard

    var id: String { rawValue }

    var title: String {
        switch self {
        case .general: return "General"
        case .colors: return "Colors"
        case .connection: return "Connection"
        case .keyboard: return "Keyboard"
        }
    }

    static let key = "SettingsPage"
}

struct SettingsView: View {
    @AppStorage(SettingsPage.key) private var page = SettingsPage.general

    var body: some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 2) {
                // Read here: inside the loop a change of the page was not always noticed.
                let chosen = page
                ForEach(SettingsPage.allCases) { item in
                    PageRow(title: item.title, isChosen: item == chosen) { page = item }
                }
                Spacer()
            }
            .padding(12)
            .frame(width: 170)
            HG.rule.frame(width: 1)
            Group {
                switch page {
                case .general: GeneralPage()
                case .colors: ColorsPage()
                case .connection: ConnectionPage()
                case .keyboard: KeyboardPage()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        }
        .frame(width: 780, height: 560)
        .windowLife()
        .macLook()
    }
}

private struct PageRow: View {
    let title: String
    let isChosen: Bool
    let onChoose: () -> Void

    var body: some View {
        Button(action: onChoose) {
            Text(title)
                .type(isChosen ? .macRowStrong : .macRow)
                .foregroundStyle(isChosen ? HG.ink : HG.muted)
                .padding(.horizontal, 12)
                .frame(maxWidth: .infinity, minHeight: 34, alignment: .leading)
                .background { RoundedRectangle(cornerRadius: 9).fill(isChosen ? HG.accentSoft : .clear) }
        }
        .buttonStyle(.row)
        .accessibilityAddTraits(isChosen ? .isSelected : [])
    }
}

/// A page's own margins, and scrolling when the text is set large.
private struct PageScroll<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) { content }
                .padding(28)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .scrollBounceBehavior(.basedOnSize)
    }
}

private struct SwitchRow: View {
    let title: String
    var note: String?
    var hasRule = true
    @Binding var isOn: Bool

    var body: some View {
        Toggle(isOn: $isOn) { MacRowText(title: title, note: note, noteLines: nil) }
            .toggleStyle(MacSwitchStyle())
            .padding(.vertical, 8)
            .frame(minHeight: 46)
            .overlay(alignment: .top) { if hasRule { Rule() } }
    }
}

// MARK: - General

private struct GeneralPage: View {
    @Environment(AppModel.self) private var app
    @State private var opensAtLogin = SMAppService.mainApp.status == .enabled
    @State private var loginProblem: String?

    var body: some View {
        @Bindable var preferences = app.preferences
        PageScroll {
            SwitchRow(title: "Open at login", hasRule: false, isOn: Binding(get: { opensAtLogin }, set: { setLogin($0) }))
            if let loginProblem {
                Text(loginProblem).type(.macNote).foregroundStyle(HG.bad).padding(.bottom, 10)
            }
            SwitchRow(title: "Show it in the menu bar", isOn: $preferences.showsMenuBarItem)
            SwitchRow(
                title: "Keep the Mac awake while it works",
                note: "Only while a session is working. The screen may still go dark.",
                isOn: $preferences.keepsAwake
            )
            .onChange(of: preferences.keepsAwake) { _, _ in app.updateKeepAwake() }

            MacLabel("Notifications").padding(.top, 24).padding(.bottom, 6)
            SwitchRow(title: "When a session waits for you", isOn: $preferences.tellsWaiting)
            SwitchRow(title: "When a session is done", isOn: $preferences.tellsDone)

            MacLabel("Quick question").padding(.top, 24).padding(.bottom, 6)
            SwitchRow(
                title: "Ask from any app",
                note: "Opens a small window for one question. It reads files and answers, it changes nothing.",
                isOn: $preferences.hasQuickQuestion
            )
            if preferences.hasQuickQuestion {
                HStack {
                    Text("Keys").type(.macRow).foregroundStyle(HG.ink)
                    Spacer()
                    KeyRecorder(choice: $preferences.quickQuestionKey)
                }
                .frame(minHeight: 46)
                .overlay(alignment: .top) { Rule() }
            }

            if let settings = app.settings {
                MacLabel("Your phone").padding(.top, 24).padding(.bottom, 6)
                HStack(spacing: 12) {
                    MacRowText(title: "Folder it starts in", note: PathWords.short(settings.defaultWorkspace))
                    Button("Choose") {
                        FolderPanel.choose(from: settings.defaultWorkspace) { folder in
                            Task { await app.change(HelperSettingsChange(defaultWorkspace: folder)) }
                        }
                    }
                    .buttonStyle(.macPill(isFilled: false, height: 28))
                }
                .frame(minHeight: 50)
                .overlay(alignment: .top) { Rule() }
            }
        }
    }

    private func setLogin(_ on: Bool) {
        do {
            if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
            loginProblem = SMAppService.mainApp.status == .requiresApproval
                ? "macOS wants you to allow it first, in System Settings under Login Items." : nil
        } catch {
            loginProblem = "This did not work. You can add Hypergravity in System Settings under Login Items."
        }
        opensAtLogin = SMAppService.mainApp.status == .enabled
    }
}

/// Shows the keys and takes new ones after a click.
private struct KeyRecorder: View {
    @Binding var choice: KeyChoice
    @State private var monitor: Any?

    var body: some View {
        HStack(spacing: 12) {
            if monitor == nil, choice != .original {
                Button("Back to \(KeyChoice.original.text)") { choice = .original }.buttonStyle(.macQuiet())
            }
            Button(monitor == nil ? choice.text : "Press the new keys") { monitor == nil ? start() : stop() }
                .buttonStyle(.macPill(isFilled: false, height: 28))
                .accessibilityLabel("Keys for a quick question")
                .accessibilityValue(choice.text)
        }
        .onDisappear(perform: stop)
    }

    private func start() {
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            if event.keyCode == 53 {
                stop()
            } else if let new = KeyChoice(event) {
                choice = new
                stop()
            }
            return nil
        }
    }

    private func stop() {
        if let monitor { NSEvent.removeMonitor(monitor) }
        monitor = nil
    }
}

// MARK: - Colors

private struct ColorsPage: View {
    var body: some View {
        VStack(spacing: 0) {
            ColorPreview(side: 28).padding(.top, 24)
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    ColorChoices()
                    OriginalColorsButton()
                }
                .padding(28)
            }
            .scrollBounceBehavior(.basedOnSize)
        }
    }
}

// MARK: - Connection

private struct ConnectionPage: View {
    @Environment(AppModel.self) private var app
    @State private var address = ""

    var body: some View {
        PageScroll {
            helper
            if let settings = app.settings {
                MacLabel("Models").padding(.top, 24).padding(.bottom, 6)
                VStack(alignment: .leading, spacing: 8) {
                    MacRowText(title: "Address of LM Studio", note: "It can also run on another Mac in your network.")
                    HStack(spacing: 10) {
                        TextField("", text: $address)
                            .textFieldStyle(.plain)
                            .type(.macMono)
                            .foregroundStyle(HG.ink)
                            .padding(.horizontal, 12)
                            .frame(height: 32)
                            .overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(HG.dim, lineWidth: 1) }
                            .accessibilityLabel("Address of LM Studio")
                            .onSubmit(save)
                        Button("Use it", action: save)
                            .buttonStyle(.macPill(isFilled: false))
                            .disabled(address == settings.lmStudioURL || address.isEmpty)
                    }
                }
                .padding(.vertical, 10)
                .overlay(alignment: .top) { Rule() }
                .onAppear { address = settings.lmStudioURL }

                MacLabel("Phones").padding(.top, 24).padding(.bottom, 6)
                SwitchRow(
                    title: "Reach this Mac from anywhere",
                    note: "Through a relay, encrypted from end to end. The relay only passes sealed messages on. It can't read them. Off, a phone works on the same network only.",
                    isOn: Binding(get: { settings.relayEnabled }, set: { on in Task { await app.change(HelperSettingsChange(relayEnabled: on)) } })
                )
                if settings.relayEnabled {
                    Text(settings.relayConnected ? "The relay is connected." : "The relay does not answer right now. It is tried again by itself.")
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .padding(.bottom, 10)
                }
            } else if app.isOldHelper {
                Text("It is an older version, so its settings can only be changed in Terminal.")
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 16)
            }
            PhonesRow()
            if let problem = app.problem { ProblemLine(text: problem) { app.problem = nil }.padding(.top, 16) }
        }
        .onAppear { app.refresh(all: true) }
    }

    @ViewBuilder
    private var helper: some View {
        if let notice = HelperNotice(app.supervisor.state) {
            NoticeView(notice: notice)
        } else {
            HStack(spacing: 12) {
                switch app.supervisor.state {
                case let .running(running) where running.owner == .app:
                    MacRowText(title: "Runs in this app", note: "On port \(running.port). It stops when you quit.")
                case let .running(running):
                    MacRowText(
                        title: "Started somewhere else",
                        note: "Hypergravity \(running.version) was already running on port \(running.port), perhaps in Terminal. This app uses it and leaves it running.",
                        noteLines: nil
                    )
                default:
                    MacRowText(title: "Starting", note: "One moment")
                }
                Button("Show the log") { Outside.showInFinder(app.supervisor.files.log.path) }.buttonStyle(.macQuiet())
            }
        }
    }

    private func save() {
        Task {
            await app.change(HelperSettingsChange(lmStudioURL: address.trimmingCharacters(in: .whitespaces)))
            if let settings = app.settings { address = settings.lmStudioURL }
        }
    }
}

private struct PhonesRow: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        let phone = app.phones.first(where: \.connected)
        HStack(spacing: 12) {
            MacRowText(title: phone == nil ? "No phone connected" : "Phone connected", note: phone?.place)
            Button("Pair a phone") { Desk.shared.openPairing() }.buttonStyle(.macPill(isFilled: false, height: 28))
        }
        .frame(minHeight: 50)
        .overlay(alignment: .top) { Rule() }
    }
}

// MARK: - Keyboard

/// Every key the app knows, from the same list as the menus.
private struct KeyboardPage: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        PageScroll {
            Grid(alignment: .topLeading, horizontalSpacing: 36, verticalSpacing: 28) {
                GridRow {
                    group(.sessions, extra: ("Sessions 1 to 9 in the list", "⌘1 to ⌘9"))
                    group(.message, extra: ("New line", "⌥Return"))
                }
                GridRow {
                    group(.window)
                    group(.more, extra: app.preferences.hasQuickQuestion ? ("Quick question", app.preferences.quickQuestionKey.text) : nil)
                }
            }
        }
    }

    private func group(_ group: AppCommand.Group, extra: (String, String)? = nil) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(group.rawValue).padding(.bottom, 6)
            ForEach(group.commands) { row($0.explanation, $0.keys) }
            if let extra { row(extra.0, extra.1) }
        }
        .frame(maxWidth: .infinity, alignment: .topLeading)
    }

    private func row(_ title: String, _ keys: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(title).type(.macNote).foregroundStyle(HG.ink).frame(maxWidth: .infinity, alignment: .leading)
            Text(keys).type(.macNote).foregroundStyle(HG.muted).fixedSize()
        }
        .padding(.vertical, 6)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
    }
}
