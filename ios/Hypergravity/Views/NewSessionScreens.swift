import SwiftUI

/// A new session: the box to write in, with the keyboard up. Who works, where and how freely is decided already, and a tap
/// changes it.
struct NewSessionScreen: View {
    @ObservedObject var draft: NewSessionDraft
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Screen.labelNewSession)
            FirstMessage(draft: draft, isOnTop: navigator.path.last == .newSession(draft)) { EmptyView() }
        }
        .screen()
    }
}

// MARK: - Folder

/// Walks through the folders on the Mac.
struct FolderScreen: View {
    /// Where to begin. The Mac's own choice without it.
    let start: String?
    let onChoose: (String) -> Void

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator

    @State private var place: WorkspaceResponse?
    @State private var isLoading = true
    @State private var problem: String?
    @State private var lookup: Task<Void, Never>?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Screen.labelChooseFolder)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let place {
                        Text(PathWords.short(place.currentPath))
                            .type(.mono)
                            .foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.vertical, 12)
                        if let client = appState.apiClient {
                            CloneChoice(client: client, parent: place.currentPath, choose: onChoose)
                                .padding(.vertical, 8)
                        }
                        if let parent = place.parentPath, !parent.isEmpty, parent != place.currentPath {
                            row(Copy.Screen.labelUpTo("\(name(parent))"), color: HG.muted) { go(to: parent) }
                        }
                        ForEach(place.entries.filter(\.isDir)) { entry in
                            row(entry.name) { go(to: entry.path) }
                        }
                        if !place.entries.contains(where: \.isDir) {
                            Text(Copy.Screen.labelNoFoldersHere)
                                .type(.small)
                                .foregroundStyle(HG.muted)
                                .frame(maxWidth: .infinity, minHeight: 58, alignment: .leading)
                                .overlay(alignment: .top) { Rule() }
                        }
                        if !place.quickPaths.isEmpty {
                            SectionLabel(Copy.Screen.labelOtherFolders).padding(.top, 26).padding(.bottom, 8)
                            ForEach(place.quickPaths) { quick in
                                row(quick.name, note: PathWords.short(quick.path)) { go(to: quick.path) }
                            }
                        }
                    }
                    if let problem { ProblemText(problem).padding(.top, 16) }
                    if place == nil, isLoading {
                        HStack(spacing: 12) {
                            StatusMark(kind: .working)
                            Text(Copy.Screen.labelLoadingFolders).type(.small).foregroundStyle(HG.muted)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.top, 20)
                    }
                }
                .opacity(isLoading && place != nil ? 0.5 : 1)
                .padding(.horizontal, Space.side)
            } bottom: {
                Button(place.map { Copy.Screen.labelUse3("\(name($0.currentPath))") } ?? Copy.Screen.labelUseThisFolder) {
                    guard let place else { return }
                    onChoose(place.currentPath)
                }
                .buttonStyle(.pill())
                // Only a folder that is on screen can be used.
                .disabled(place == nil || isLoading)
            }
        }
        .screen()
        .onAppear { if place == nil { go(to: start ?? appState.serverStatus?.defaultWorkspace, isFirst: true) } }
        .onDisappear { lookup?.cancel() }
    }

    private func name(_ path: String) -> String {
        let short = PathWords.short(path)
        return short == "~" ? Copy.Screen.labelYourHomeFolder : PathWords.name(short)
    }

    private func row(_ title: String, note: String? = nil, color: Color = HG.ink, action: @escaping () -> Void) -> some View {
        Button(action: action) { LinkRowLabel(title: title, note: note, minHeight: note == nil ? 52 : 62, titleColor: color) }
            .buttonStyle(.row)
    }

    private func go(to path: String?, isFirst: Bool = false) {
        lookup?.cancel()
        isLoading = true
        problem = nil
        lookup = Task {
            guard let client = appState.apiClient else { return }
            do {
                let answer = try await client.fetchWorkspaces(path: path)
                guard !Task.isCancelled else { return }
                place = answer
            } catch {
                guard !Task.isCancelled else { return }
                // A folder that was moved or deleted must not block the way to the others.
                if isFirst, path != nil, let code = (error as? APIError)?.statusCode, [400, 403, 404].contains(code) {
                    return go(to: nil)
                }
                problem = appState.message(for: error)
            }
            isLoading = false
        }
    }
}
