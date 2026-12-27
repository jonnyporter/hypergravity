import SwiftUI

/// An agent that cannot work yet: what is wrong and the one thing that helps, or how far signing
/// in to it is.
struct AgentSetup: View {
    let agent: AgentInfo
    var client: APIClient?
    /// Off where several of them stand on one page.
    var isFilled = true
    /// Both say what went wrong, if something did.
    let signIn: () async -> String?
    let stop: () async -> String?
    /// For a helper that does not notice by itself what has changed.
    let lookAgain: () async -> Void

    @Environment(\.openURL) private var openURL
    @State private var refusal: String?
    @State private var isBusy = false
    /// What was copied just now.
    @State private var copied: String?
    @State private var isAnswering = false

    var body: some View {
        let signingIn = agent.signIn
        // The code belongs to the device on which someone has asked for it.
        let isHere = signingIn?.on == AgentInfo.Device.this.rawValue
        let words = refusal ?? agent.signInWords() ?? agent.setupProblem ?? ""
        VStack(alignment: .leading, spacing: 12) {
            Text.marked(words, code: Sized.mono)
                .type(Sized.aside)
                .foregroundStyle(HG.ink)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            if let signingIn, isHere, !signingIn.hasFailed {
                if let code = signingIn.code { codeLetters(code) }
                Flow(spacing: 14, lineSpacing: 4) {
                    if let link = Self.page(signingIn.link) {
                        // On the Mac the page is open already, this is for someone who has lost it.
                        Button(Copy.Agents.openPage) { openURL(link) }.mainButton(isFilled: isFilled && signingIn.code != nil, size: .small)
                    }
                    if let code = signingIn.code { copyButton(Copy.Agents.copyCode, code) }
                    plain(Copy.Agents.cancel, stop)
                }
            } else if let signingIn {
                Flow(spacing: 14, lineSpacing: 4) {
                    if signingIn.hasFailed, agent.help() == .signIn { main(Copy.Agents.signIn, signIn) }
                    plain(signingIn.hasFailed ? Copy.Agents.dismiss : Copy.Agents.cancel, stop)
                }
            } else {
                if let client, agent.kind == .builtin, agent.state == .missing, agent.install != nil {
                    AgentProgramButton(agent: agent, client: client, isFilled: isFilled, lookAgain: lookAgain)
                } else {
                    help(words)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .disabled(isBusy)
        .onChange(of: agent.state) { _, _ in refusal = nil }
    }

    @ViewBuilder
    private func help(_ words: String) -> some View {
        switch agent.help() {
        case .signIn:
            main(Copy.Agents.signIn, signIn)
        case .answer:
            if let client {
                if isAnswering {
                    SignInQuestions(agent: agent, client: client, lookAgain: lookAgain) { why in
                        isAnswering = false
                        refusal = why
                    }
                } else {
                    main(Copy.Agents.signIn) {
                        isAnswering = true
                        return nil
                    }
                }
            }
        case let .copy(command):
            if !words.contains(command) {
                Text(verbatim: command)
                    .type(Sized.mono)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .codeSurface()
            }
            Button(copied == command ? Copy.Agents.copied : Copy.Agents.copyCommand, copied == command ? .check : .copy) { copy(command) }
                .mainButton(isFilled: isFilled, size: .small)
        case let .get(page):
            Button(Copy.Agents.get, .outside) { openURL(page) }.mainButton(isFilled: isFilled, size: .small)
        case nil:
            if !agent.looksByItself, agent.state != .checking {
                Button(isBusy ? Copy.Screen.labelChecking2 : Copy.Screen.labelCheckAgain) {
                    act {
                        await lookAgain()
                        return nil
                    }
                }
                .mainButton(isFilled: false, size: .small)
            }
        }
    }

    // MARK: - Parts

    /// To be typed on another page, so each letter counts.
    private func codeLetters(_ code: String) -> some View {
        Text(verbatim: code)
            .type(Sized.code)
            .foregroundStyle(HG.ink)
            .textSelection(.enabled)
            .lineLimit(1)
            .minimumScaleFactor(0.6)
            .padding(.vertical, 4)
            .accessibilityLabel(Copy.Agents.code)
            .accessibilityValue(code.map(String.init).joined(separator: " "))
    }

    private func main(_ title: String, _ call: @escaping () async -> String?) -> some View {
        Button(title) { act(call) }.mainButton(isFilled: isFilled, size: .small)
    }

    private func plain(_ title: String, _ call: @escaping () async -> String?) -> some View {
        Button(title) { act(call) }.plainButton()
    }

    private func copyButton(_ title: String, _ text: String) -> some View {
        Button(copied == text ? Copy.Agents.copied : title, copied == text ? .check : .copy) { copy(text) }.plainButton(HG.ink)
    }

    private func act(_ call: @escaping () async -> String?) {
        isBusy = true
        Task {
            refusal = await call()
            isBusy = false
        }
    }

    private func copy(_ text: String) {
        Clipboard.copy(text)
        copied = text
        Task {
            try? await Task.sleep(for: .seconds(2))
            if copied == text { copied = nil }
        }
    }

    private static func page(_ link: String?) -> URL? {
        link.flatMap(URL.init(string:)).flatMap { $0.scheme == "https" ? $0 : nil }
    }
}

/// Setup has its own terminal because a first installation needs no project.
struct AgentProgramButton: View {
    let agent: AgentInfo
    let client: APIClient
    var updating = false
    var isFilled = true
    /// In a list: the name stands before the button, a tap on it opens the agent, and what the program says has the whole width below.
    var openRow: (() -> Void)?
    let lookAgain: () async -> Void
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var busy = false
    @State private var install = AgentInstall()
    @State private var said = ""
    @State private var latest: String?
    @State private var manager: String?
    private struct Release: Decodable {
        let latest: String?
        let manager: String?
        let copy: String?
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let openRow {
                let layout = typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0))
                    : AnyLayout(HStackLayout(alignment: .center, spacing: 12))
                layout {
                    Button(action: openRow) {
                        Text(agent.displayName)
                            .type(.rowStrong)
                            .foregroundStyle(HG.ink)
                            .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.row)
                    start
                }
            } else {
                if let latest {
                    note([Copy.Agents.versions(agent.version ?? "", latest), manager].compactMap { $0 }.joined(separator: ", "))
                }
                start
            }
            if !said.isEmpty {
                note(said)
            } else if !install.output.isEmpty {
                ScrollView {
                    Text(verbatim: install.output)
                        .type(Sized.mono)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(maxHeight: 220)
                .codeSurface()
                .accessibilityLabel(Copy.Terminal.title)
            }
        }
    }

    /// Looking for an update is never the main thing on a page.
    private var start: some View {
        HStack(spacing: 10) {
            let button = Button(updating ? (latest == nil ? Copy.Agents.checkUpdate : Copy.Agents.updateAgent) : Copy.Install.install) {
                busy = true
                Task { await run() }
            }
            if openRow != nil || (updating && latest == nil) {
                button.buttonStyle(.quiet(HG.accentText, Sized.aside, alignment: .leading)).fixedSize()
            } else {
                button.mainButton(isFilled: isFilled && !updating, size: .small)
            }
            if busy { ProgressView().controlSize(.small) }
        }
        .disabled(busy)
    }

    private func note(_ text: String) -> some View {
        Text(verbatim: text)
            .type(Sized.aside)
            .foregroundStyle(HG.muted)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
    }

    @MainActor private func run() async {
        defer { busy = false }
        do {
            let id = try ProjectPath.segment(agent.id)
            let tab: TerminalTab
            if updating {
                guard latest != nil else {
                    let release: Release = try await client.send(method: "GET", path: "/api/agents/\(id)/update")
                    manager = release.manager
                    if let command = release.copy {
                        said = Copy.Agents.versions(agent.version ?? "", release.latest ?? "") + "\n" + command
                    } else {
                        latest = release.latest
                        said = latest == nil ? Copy.Agents.noUpdate : ""
                    }
                    return
                }
                latest = nil
                tab = try await client.send(
                    method: "POST", path: "/api/agents/\(id)/update", body: [String: String]()
                )
            } else {
                tab = try await client.send(
                    method: "POST", path: "/api/agents/\(id)/install", body: [String: String]()
                )
            }
            said = ""
            _ = try await install.follow(tab, client)
            await lookAgain()
        } catch {
            said = error.localizedDescription
        }
    }
}
