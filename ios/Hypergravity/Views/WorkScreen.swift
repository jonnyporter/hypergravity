import SwiftUI

/// What stands behind a fact about the work of a session: its checks, a clash, or the main
/// branch.
struct WorkScreen: View {
    @ObservedObject var chat: ChatModel
    let place: WorkPlace

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: title)
            // A step taken here can be refused, and the session's own line is below this screen.
            if let notice = chat.socket.notice {
                NoticeLine(text: notice.text, isProblem: notice.isProblem) { chat.socket.putAwayNotice() }
                    .padding(.horizontal, Space.side)
                    .frame(maxWidth: ScreenWidth.column)
            }
            page
        }
        .screen()
        .environment(\.isMacInReach, chat.isInReach)
    }

    private var title: String {
        switch place {
        case .changes, .checks: return Copy.Checks.name
        case .clash: return Copy.Clash.name
        case .main: return Copy.Main.name(chat.work?.main?.branch ?? "main")
        }
    }

    @ViewBuilder
    private var page: some View {
        let session = chat.session
        // For a copy, the folder it was made from is the project.
        let path = session.copyOf ?? session.workspacePath
        switch place {
        case .changes, .checks:
            ChecksView(
                checks: chat.checks, work: chat.work, project: session.workspaceName, path: path,
                running: chat.steps.running, onStep: take
            )
        case .clash:
            ClashView(
                clash: chat.clash, work: chat.work, ourName: "\(session.title), \(appState.name(session.worker))",
                running: chat.steps.running, onStep: take
            )
        case .main:
            if let work = chat.work {
                MainView(
                    main: chat.main, work: work, path: path, isOwnCopy: session.isInCopy, running: chat.steps.running,
                    onAsk: { navigator.ask(ChoiceWords.aboutLost(work.main?.branch ?? "main"), in: chat) }, onStep: take
                )
            } else {
                Spacer(minLength: 0)
            }
        }
    }

    private func take(_ step: Work.Step) { navigator.take(step, in: chat) }
}
