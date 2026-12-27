import SwiftUI

/// How freely it works, in the message box: how far it may go alone, whether it asks before it
/// changes a file, and where its commands may write.
struct ModeChoice: View {
    /// The session's connection, for the switch of work in other apps. A new session has none yet.
    var computer: SessionSocket? = nil
    let mode: AgentMode
    var bypassModes = false
    var agent: AgentInfo?
    @Binding var approvesFiles: Bool
    @Binding var sandbox: SandboxPolicy
    let onChoose: (AgentMode) -> Void

    var body: some View {
        ChoiceButton(choice: .mode, title: mode.label, label: Copy.Screen.labelAgentMode2, color: mode == .bypass ? HG.bad : HG.muted, width: 380) { close in
            options(close: close)
        }
    }

    func options(close: @escaping () -> Void) -> some View {
        VStack(alignment: .leading, spacing: 20) {
            VStack(alignment: .leading, spacing: 10) {
                MacLabel(Copy.Screen.labelAgentMode2)
                ReachPicker(mode: mode, bypassModes: bypassModes, asksForFiles: !approvesFiles) { chosen in
                    if chosen == .bypass { close() }
                    onChoose(chosen)
                }
                Toggle(isOn: Binding(get: { !approvesFiles }, set: { approvesFiles = !$0 })) {
                    MacRowText(title: Copy.Freely.asksForFiles, note: mode == .agent ? nil : Copy.Freely.asksForFilesRests)
                }
                .toggleStyle(MacSwitchStyle())
                .disabled(mode != .agent)
                .frame(minHeight: 38)
            }
            if let computer {
                ComputerSwitchRows(socket: computer) {
                    close()
                    Desk.shared.openSettings(.computer)
                } onTurnOn: {
                    close()
                    Task {
                        // The sheet belongs to the window, not to the popover that is closing.
                        try? await Task.sleep(for: .milliseconds(300))
                        await computer.setComputer(isOn: true)
                    }
                }
            }
            if let note = mode.reviewNote(for: agent) {
                Text(note).type(.macNote).foregroundStyle(HG.muted)
            }
            if mode.showsSandbox(for: agent) {
                VStack(alignment: .leading, spacing: 6) {
                    MacLabel(Copy.Screen.labelWhereCommandsCanWrite)
                    VStack(spacing: 0) {
                        ForEach(SandboxPolicy.allCases) { policy in
                            MacChoiceRow(title: policy.title, note: policy.note, isOn: sandbox == policy, hasRule: policy != .workspace) {
                                sandbox = policy
                            }
                        }
                    }
                }
            }
        }
    }
}

/// The folder for a session that is not there yet.
struct FolderChoice: View {
    @Environment(AppModel.self) private var app

    let folder: String?
    /// Copies and repositories are only for a folder with Git.
    var hasGit = true
    @Binding var ownCopy: Bool
    @Binding var repositories: SessionRepositories
    let onChoose: (String) -> Void

    private var title: String {
        guard let folder else { return Copy.Screen.labelChooseFolder }
        if WithoutProject.covers(folder) { return Copy.Screen.labelNoFolder }
        return PathWords.name(folder) + (ownCopy ? Copy.Screen.labelCopy2 : "")
    }

    var body: some View {
        ChoiceButton(choice: .folder, title: title, short: WithoutProject.covers(folder) ? title : folder.map(PathWords.name), label: Copy.Screen.labelFolder) { close in
            VStack(alignment: .leading, spacing: 8) {
                MacLabel(Copy.Screen.labelFolderOnThisMac)
                let folders = Array(app.folders.prefix(FirstStartState.maxFolders))
                if !folders.isEmpty {
                    ScrollView {
                        VStack(spacing: 0) {
                            ForEach(folders, id: \.self) { path in
                                MacChoiceRow(
                                    title: PathWords.name(path),
                                    note: PathWords.short(path),
                                    isOn: path == folder,
                                    hasRule: path != folders.first
                                ) {
                                    onChoose(path)
                                    close()
                                }
                            }
                        }
                    }
                    .frame(maxHeight: 280)
                    .scrollBounceBehavior(.basedOnSize)
                    Rule()
                }
                MacChoiceRow(title: Copy.Screen.withoutProject, note: WithoutProject.note(on: app.status),
                             isOn: WithoutProject.covers(folder), hasRule: false) {
                    ownCopy = false
                    onChoose(WithoutProject.folder)
                    close()
                }
                Button(Copy.Screen.labelChooseAnotherFolder) {
                    close()
                    FolderPanel.choose(from: WithoutProject.covers(folder) ? nil : folder, onChoose)
                }
                .buttonStyle(.macQuiet())
                Rule()
                if app.knowsGit, let client = app.client, let parent = app.status?.defaultWorkspace ?? app.folders.first {
                    CloneChoice(client: client, parent: parent) { path in
                        onChoose(path)
                        close()
                    }
                }
                if hasGit, !WithoutProject.covers(folder) {
                    SessionRepositoryMenu(client: app.client, path: folder, selection: $repositories)
                    Toggle(isOn: $ownCopy) {
                        MacRowText(title: ChoiceWords.ownCopy, note: ChoiceWords.ownCopyNote, noteLines: nil)
                    }
                    .toggleStyle(MacSwitchStyle())
                    .padding(.top, 4)
                }
            }
        }
    }
}

enum FolderPanel {
    @MainActor
    static func choose(from start: String? = nil, _ then: @escaping (String) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        panel.prompt = Copy.Screen.labelChoose
        panel.message = Copy.Screen.labelChooseAFolderToWorkIn
        if let start { panel.directoryURL = URL(fileURLWithPath: start).deletingLastPathComponent() }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        then(url.path)
    }
}
