import SwiftUI

/// The names with values of a session, as a page beside its files.
struct EnvSide: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let session: SessionSummary

    var body: some View {
        if let files = app.files {
            EnvPage(env: files.env(.session(session.id)), files: files) { path, line in window.openFile(path, FileTarget(line: line), isAsText: true) }
        }
    }
}

/// The names with values of a project: all files, or the one that was opened by its name.
struct EnvPage: View {
    @Environment(WindowModel.self) private var window: WindowModel?

    let env: EnvWork
    let files: OpenFiles
    var only: String?
    let onText: (String, Int?) -> Void

    @State private var width: CGFloat = 440

    /// The files that are watched, with the versions they have.
    private var watched: [FileWork] { (env.env?.files ?? []).map { files.work(FileKey(place: env.place, path: $0.path)) } }

    var body: some View {
        VStack(spacing: 0) {
            EnvNotices(env: env)
            ScrollView {
                EnvSections(env: env, only: only, width: width, onText: onText)
            }
        }
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { width = $0 }
        .onAppear {
            env.load()
            if let window, !window.hasChosenWidth { window.wantedWidth = 560 }
        }
        .onDisappear {
            env.hide()
            window?.wantedWidth = nil
        }
        .background { ForEach(watched) { Watcher(work: $0, files: files) { env.load() } } }
    }
}

/// Hears when somebody else writes into a file with keys.
private struct Watcher: View {
    let work: FileWork
    let files: OpenFiles
    let onChange: () -> Void

    var body: some View {
        Color.clear
            .onAppear { files.show(work) }
            .onDisappear { files.hide(work) }
            .onChange(of: work.file?.version) { old, _ in if old != nil { onChange() } }
    }
}
