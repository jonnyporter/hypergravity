import SwiftUI
import UIKit

/// The first screen of a phone that has no Mac yet.
struct PairScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.bottomSpace) private var bottomSpace

    var body: some View {
        GeometryReader { proxy in
            let isSmall = proxy.size.height < 700
            ScrollView {
                VStack(spacing: 0) {
                    hole(width: proxy.size.width, height: proxy.size.height, isSmall: isSmall)
                    Spacer(minLength: isSmall ? 12 : 24)
                    words
                }
                // On an iPad it stays together in the middle.
                .frame(minHeight: min(proxy.size.height, 860))
                .fixedSize(horizontal: false, vertical: true)
                .frame(minHeight: proxy.size.height)
                .frame(maxWidth: ScreenWidth.column)
                .frame(maxWidth: .infinity)
            }
            .scrollBounceBehavior(.basedOnSize)
            // The glow reaches past the top of the page.
            .scrollClipDisabled()
        }
        .screen()
    }

    /// The ring's place on the board: its middle at a third of the screen.
    private func hole(width: CGFloat, height: CGFloat, isSmall: Bool) -> some View {
        let ring = min(324, width - 60, max(170, height * (typeSize.isAccessibilitySize ? 0.3 : (isSmall ? 0.34 : 0.42))))
        return ZStack {
            BlackHoleView(
                state: .opening,
                size: ring * 1.875,
                framing: .open,
                touch: .turnAndRipple,
                isCovered: !navigator.path.isEmpty
            )
            OrbitRing(size: ring, dotSize: 14, lineWidth: 1.5, color: HG.ink.opacity(0.55), period: 14)
                .allowsHitTesting(false)
                .accessibilityHidden(true)
        }
        .frame(width: ring, height: ring)
        .padding(.top, max(16, min(67, height * 0.09)))
    }

    private var words: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Hypergravity")
                .type(.brandLarge)
                .foregroundStyle(HG.ink)
                .lineLimit(1)
                .minimumScaleFactor(0.5)
                .accessibilityAddTraits(.isHeader)
            Text("Run the models on your Mac from your phone. Your code stays on your own machines.")
                .type(.lead)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 14)
                .padding(.bottom, 26)
            if let error = appState.lastError {
                NoticeLine(text: error, isProblem: true) { appState.lastError = nil }
                    .padding(.bottom, 12)
            }
            VStack(spacing: 12) {
                Button("Scan the code on your Mac") { navigator.open(.pairAgain) }
                    .buttonStyle(.pill())
                Button("Paste a link instead") { navigator.open(.byHand) }
                    .buttonStyle(.pill(.outlined))
            }
            Text("Open Hypergravity on your Mac and choose Pair\u{a0}a\u{a0}phone.")
                .type(.label)
                .foregroundStyle(HG.dim)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 22)
        }
        .padding(.horizontal, 24)
        .padding(.bottom, bottomSpace + 4)
    }
}

/// The camera, with what came of the last code.
struct PairByCamera: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @EnvironmentObject private var pairing: PairingModel

    var body: some View {
        ScanScreen(
            isLooking: pairing.isLooking,
            problem: pairing.problem,
            onScan: { pairing.use(link: $0, appState: appState) },
            onPaste: { navigator.open(.byHand) }
        )
        .onAppear { pairing.forgetProblem() }
    }
}

/// Addresses and keys to type, for when there is no code to scan.
struct ManualScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var pairing: PairingModel
    @State private var showsKey = false
    @State private var showsAwayKey = false
    @State private var showsRelay = false
    @FocusState private var focus: Field?

    private enum Field { case address, key, awayKey, relay, room }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: appState.isPaired ? "Address and keys" : "Connect by hand")
            ScreenPage {
                VStack(alignment: .leading, spacing: 20) {
                    VStack(alignment: .leading, spacing: 16) {
                        Text("Paste the link your Mac shows. It fills in the rest.")
                            .type(.body)
                            .foregroundStyle(HG.muted)
                        Button("Paste the link", action: paste)
                            .buttonStyle(.pill(height: 48, fillsWidth: false))
                            .disabled(pairing.isLooking)
                    }
                    line("Address on your Wi-Fi", text: $pairing.address, example: "192.168.1.24:8765", field: .address)
                    secret(
                        "Key", text: $pairing.key, isShown: $showsKey, field: .key,
                        hint: Text("On the Mac it is in ") + Text.code("~/.hypergravity/config.json")
                    )
                    secret(
                        "Key for when you are away", text: $pairing.awayKey, isShown: $showsAwayKey, field: .awayKey,
                        hint: Text("Leave it empty to use Hypergravity at home only.")
                    )
                    if showsRelay || !pairing.awayKey.isEmpty || !pairing.relay.isEmpty || !pairing.room.isEmpty {
                        line("Relay", text: $pairing.relay, example: "https://oovra-relay.pages.dev", field: .relay)
                        line("Room on the relay", text: $pairing.room, example: "", field: .room)
                    }
                    if !appState.isPaired {
                        (Text("Without the Mac app, start it in Terminal with\n") + Text.code("./start-hypergravity.sh"))
                            .type(.label)
                            .foregroundStyle(HG.dim)
                    }
                }
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, Space.side)
                .padding(.top, 10)
            } bottom: {
                VStack(spacing: 16) {
                    status
                    Button("Connect") {
                        focus = nil
                        pairing.connect(appState: appState)
                    }
                    .buttonStyle(.pill(.outlined))
                    .disabled(pairing.isLooking)
                }
            }
        }
        .screen()
        .onAppear {
            showsRelay = !pairing.relay.isEmpty
            if appState.isPaired { pairing.fill(from: appState.connectionConfig) } else { pairing.forgetProblem() }
        }
        .onDisappear { pairing.stop() }
    }

    @ViewBuilder
    private var status: some View {
        if pairing.isLooking {
            HStack(spacing: 12) {
                StatusMark(kind: .working, size: 18)
                Text("Looking for your Mac").type(.small).foregroundStyle(HG.muted)
                Spacer(minLength: 0)
            }
            .accessibilityElement(children: .combine)
        } else if let problem = pairing.problem {
            ProblemText(problem)
        }
    }

    private func paste() {
        focus = nil
        let text = UIPasteboard.general.string?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        pairing.use(link: text, appState: appState)
    }

    private func line(_ label: String, text: Binding<String>, example: String, field: Field) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(label).type(.small).foregroundStyle(HG.ink).accessibilityHidden(true)
            TextField("", text: text, prompt: Text(example).foregroundStyle(HG.dim))
                .plainEntry(label)
                .keyboardType(.URL)
                .focused($focus, equals: field)
                .entryBox(isFocused: focus == field)
                .onTapGesture { focus = field }
        }
    }

    private func secret(
        _ label: String, text: Binding<String>, isShown: Binding<Bool>, field: Field, hint: Text
    ) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(label).type(.small).foregroundStyle(HG.ink).accessibilityHidden(true)
            HStack(spacing: 8) {
                Group {
                    if isShown.wrappedValue {
                        TextField("", text: text)
                    } else {
                        SecureField("", text: text)
                    }
                }
                .plainEntry(label)
                .focused($focus, equals: field)
                if !text.wrappedValue.isEmpty {
                    Button(isShown.wrappedValue ? "Hide" : "Show") { isShown.wrappedValue.toggle() }
                        .buttonStyle(.quiet(HG.muted, .label))
                        .accessibilityLabel(isShown.wrappedValue ? "Hide \(label)" : "Show \(label)")
                }
            }
            .entryBox(isFocused: focus == field)
            .onTapGesture { focus = field }
            hint.type(.label).foregroundStyle(HG.dim).padding(.top, -2)
        }
    }
}

private extension View {
    func plainEntry(_ label: String) -> some View {
        type(.mono)
            .foregroundStyle(HG.ink)
            .textFieldStyle(.plain)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .submitLabel(.done)
            .accessibilityLabel(label)
    }

    func entryBox(isFocused: Bool) -> some View {
        padding(.horizontal, 14)
            .frame(minHeight: 48)
            .overlay {
                RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(isFocused ? HG.accent : HG.dim, lineWidth: 1)
            }
            .contentShape(Rectangle())
    }
}
