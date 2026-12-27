import SwiftUI

/// The sign-in of an agent that asks questions of its own, in place: its program runs on this Mac, the person answers it
/// here, and the helper keeps nothing of that. It begins when it comes onto the page.
struct SignInQuestions: View {
    let agent: AgentInfo
    let client: APIClient
    let lookAgain: () async -> Void
    /// It is done, or the person has changed their mind. With the reason when it could not begin.
    let onEnd: (String?) -> Void

    @State private var tab: TerminalTab?
    @State private var attempt = 0
    /// Its last words stay on the page, they say why.
    @State private var hasFailed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let tab {
                SignInTerminal(tab: tab, client: client, name: agent.displayName) { number in
                    guard number == 0 else { return hasFailed = true }
                    await lookAgain()
                    onEnd(nil)
                }
                .id(tab.id)
            } else {
                ProgressView().controlSize(.small)
            }
            HStack(spacing: 14) {
                if hasFailed { Button(Copy.Agents.tryAgain) { attempt += 1 }.mainButton(isFilled: false, size: .small) }
                Button(hasFailed ? Copy.Agents.dismiss : Copy.Agents.cancel, action: stop).plainButton()
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .task(id: attempt) {
            (tab, hasFailed) = (nil, false)
            do {
                tab = try await client.answerSignIn(of: agent.id)
            } catch {
                if !error.isCancellation { onEnd(error.localizedDescription) }
            }
        }
    }

    private func stop() {
        if let tab, !hasFailed { Task { try? await client.closeTerminal(id: tab.id) } }
        onEnd(nil)
    }
}

/// What the program says stands here, and what is typed goes only to it.
private struct SignInTerminal: View {
    let tab: TerminalTab
    let client: APIClient
    let name: String
    /// With the number it ended with, if that is known.
    let onEnd: (Int?) async -> Void

    @State private var line = Line()

    var body: some View {
        TerminalEmulatorView(
            output: line.output, sessionKey: tab.id, isEditable: line.isOpen,
            accessibilityLabel: Copy.Phrase.modelAction(Copy.Agents.signIn, name), focusTrigger: line.focus,
            onInput: { line.send(.input($0)) },
            onResize: { line.send(.resize(cols: $0, rows: $1)) }
        )
        .frame(maxWidth: .infinity)
        .frame(height: 220)
        .codeSurface()
        .task {
            let number = await line.follow(TerminalSocket(terminalID: tab.id, api: client))
            if !Task.isCancelled { await onEnd(number) }
        }
    }

    @MainActor
    @Observable
    fileprivate final class Line {
        private(set) var output = Data()
        private(set) var isOpen = false
        private(set) var focus = 0
        @ObservationIgnored private var typed: AsyncStream<TerminalClientFrame>.Continuation?

        func send(_ frame: TerminalClientFrame) {
            if isOpen { typed?.yield(frame) }
        }

        func follow(_ socket: TerminalSocket) async -> Int? {
            let (frames, sink) = AsyncStream<TerminalClientFrame>.makeStream()
            typed = sink
            let typing = Task {
                for await frame in frames {
                    switch frame {
                    case let .input(data): try await socket.sendInput(data)
                    case let .resize(cols, rows): try await socket.sendResize(cols: cols, rows: rows)
                    }
                }
            }
            defer {
                isOpen = false
                typing.cancel()
                sink.finish()
            }
            var number: Int?
            let events = await socket.events()
            await socket.connect()
            follow: for await event in events {
                switch event {
                case let .output(data):
                    output.append(data)
                case let .ready(isHistory):
                    isOpen = !isHistory
                    focus += 1
                case let .exit(code):
                    number = code
                    break follow
                case .state(.disconnected), .state(.failed), .state(.unavailable), .state(.phoneNotAllowed):
                    break follow
                case .state:
                    break
                }
            }
            await socket.disconnect()
            return number
        }
    }
}

extension APIClient {
    /// The program's own login in a terminal of its own, or the one that is open already. Only on this Mac.
    fileprivate func answerSignIn(of agent: String) async throws -> TerminalTab {
        try await send(
            method: "POST", path: "/api/agents/\(ProjectPath.segment(agent))/sign-in/terminal", body: [String: String](), timeout: 60
        )
    }
}
