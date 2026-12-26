import SwiftUI

/// An agent that cannot work yet: what is wrong and the one thing that helps, or how far signing
/// in to it is.
struct AgentSetup: View {
    let agent: AgentInfo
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

    var body: some View {
        let signingIn = agent.signIn
        // The code belongs to the device on which someone has asked for it.
        let isHere = signingIn?.on == AgentInfo.Device.this.rawValue
        let words = refusal ?? agent.signInWords() ?? agent.problem ?? ""
        VStack(alignment: .leading, spacing: 12) {
            Text.marked(words, code: Sized.mono)
                .type(Sized.text)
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
                help(words)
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
            Button(copied == command ? Copy.Agents.copied : Copy.Agents.copyCommand) { copy(command) }
                .mainButton(isFilled: isFilled, size: .small)
        case let .get(page):
            Button(Copy.Agents.get) { openURL(page) }.mainButton(isFilled: isFilled, size: .small)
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
        Button(copied == text ? Copy.Agents.copied : title) { copy(text) }.plainButton(HG.ink)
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
