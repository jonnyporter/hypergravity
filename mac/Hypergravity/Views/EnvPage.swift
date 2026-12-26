import SwiftUI

/// The names with values of a session, as a page beside its files.
struct EnvSide: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let session: SessionSummary

    var body: some View {
        if let files = app.files {
            EnvPage(env: files.env(.session(session.id)), files: files, only: window.linkedEnvPath) { path, line in window.openFile(path, FileTarget(line: line), isAsText: true) }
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

    var body: some View {
        VStack(spacing: 0) {
            EnvNotices(env: env)
            ScrollView {
                EnvSections(env: env, only: only, width: width, onText: onText)
                    // A click on an empty place leaves the field, and that saves it.
                    .frame(maxHeight: .infinity, alignment: .top)
                    .background { LeavingArea() }
            }
            .background { LeavingArea() }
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
        .background { EnvWatch(env: env, files: files) }
    }
}

/// A click on an empty place leaves the field one was in, as everywhere on the Mac.
private struct LeavingArea: NSViewRepresentable {
    final class Area: NSView {
        override func mouseDown(with event: NSEvent) { window?.makeFirstResponder(nil) }
    }

    func makeNSView(context: Context) -> Area { Area() }
    func updateNSView(_ area: Area, context: Context) {}
}
