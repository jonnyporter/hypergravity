import SwiftUI

/// How freely it works, in the message box: how far it may go alone, whether it asks before it
/// changes a file, and where its commands may write.
struct ModeChoice: View {
    let mode: AgentMode
    @Binding var approvesFiles: Bool
    @Binding var sandbox: SandboxPolicy
    let onChoose: (AgentMode) -> Void

    var body: some View {
        ChoiceButton(choice: .mode, title: mode.label, label: "Agent mode", width: 380) { close in
            VStack(alignment: .leading, spacing: 20) {
                VStack(alignment: .leading, spacing: 10) {
                    MacLabel("Agent mode")
                    ReachPicker(mode: mode, asksForFiles: !approvesFiles) { chosen in
                        // Auto asks first, and the question needs the room.
                        if chosen == .auto { close() }
                        onChoose(chosen)
                    }
                    Toggle(isOn: Binding(get: { !approvesFiles }, set: { approvesFiles = !$0 })) {
                        MacRowText(title: Copy.Freely.asksForFiles, note: mode == .agent ? nil : Copy.Freely.asksForFilesRests)
                    }
                    .toggleStyle(MacSwitchStyle())
                    .disabled(mode != .agent)
                    .frame(minHeight: 38)
                }
                VStack(alignment: .leading, spacing: 6) {
                    MacLabel("Where commands can write")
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
    @Binding var ownCopy: Bool
    let onChoose: (String) -> Void

    private var title: String {
        guard let folder else { return "Choose folder" }
        return PathWords.name(folder) + (ownCopy ? ", copy" : "")
    }

    var body: some View {
        ChoiceButton(choice: .folder, title: title, short: folder.map(PathWords.name), label: "Folder") { close in
            VStack(alignment: .leading, spacing: 8) {
                MacLabel("Folder on this Mac")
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
                Button("Choose another folder") {
                    close()
                    FolderPanel.choose(from: folder, onChoose)
                }
                .buttonStyle(.macQuiet())
                Rule()
                Toggle(isOn: $ownCopy) {
                    MacRowText(title: ChoiceWords.ownCopy, note: ChoiceWords.ownCopyNote, noteLines: nil)
                }
                .toggleStyle(MacSwitchStyle())
                .padding(.top, 4)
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
        panel.prompt = "Choose"
        panel.message = "Choose a folder to work in."
        if let start { panel.directoryURL = URL(fileURLWithPath: start).deletingLastPathComponent() }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        then(url.path)
    }
}
