import SwiftUI
import UIKit

/// The first screen on an unpaired phone. Size the text and actions first.
/// Only the artwork takes the remaining space.
struct PairScreen: View {
    @Environment(\.scenePhase) private var scenePhase
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.bottomSpace) private var bottomSpace
    @State private var showHelp = false

    var body: some View {
        GeometryReader { area in
            let wide = area.size.height < 520 && area.size.width > area.size.height
            let compact = area.size.height < 700
            ViewThatFits(in: .vertical) {
                if wide {
                    landscape(showDetails: true)
                } else {
                    portrait(compact: compact, showDetails: true)
                }
                // At large text sizes, move the explanation behind a labelled
                // help button. Keep all three destinations on this page.
                if wide {
                    landscape(showDetails: false)
                        .dynamicTypeSize(...DynamicTypeSize.accessibility2)
                } else {
                    portrait(compact: true, showDetails: false)
                }
            }
            .frame(maxWidth: wide ? 900 : ScreenWidth.column, maxHeight: wide ? .infinity : 860)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(.horizontal, compact ? 20 : 24)
            .padding(.bottom, compact ? 8 : bottomSpace)
        }
        .screen()
        .alert(Copy.FirstStart.pairHelp, isPresented: $showHelp) {
            Button(Copy.Screen.labelDone, role: .cancel) {}
        } message: {
            Text([lead, Copy.FirstStart.pairMacRequirement, permissions].joined(separator: "\n\n"))
        }
        .alert(Copy.Screen.labelHypergravity, isPresented: Binding(
            get: { appState.lastError != nil && navigator.path.isEmpty && !showHelp },
            set: { if !$0 { appState.lastError = nil } }
        )) {
            Button(Copy.Screen.labelDismiss, role: .cancel) {}
        } message: {
            Text(appState.lastError ?? "")
        }
        .task(id: scenePhase == .active && navigator.path.isEmpty) {
            if scenePhase == .active, navigator.path.isEmpty { await appState.callMacBefore() }
        }
    }

    private var lead: String {
        guard appState.macBefore != nil else { return Copy.Screen.labelRunAgentsAndModelsOnYourMac }
        return appState.isMacBeforeOld ? Copy.Screen.labelTheConnectionToYourMacIsEncrypted
            : Copy.Screen.labelTheConnectionToYourMacIsEncrypted2
    }

    private var permissions: String {
        Copy.Phrase.pairPermissions(PermissionHint.iosCamera.text, PermissionHint.iosLocalNetwork.text)
    }

    private func portrait(compact: Bool, showDetails: Bool) -> some View {
        VStack(spacing: 0) {
            artwork(besideButtons: false).frame(minHeight: showDetails ? 136 : 0)
            VStack(alignment: .leading, spacing: compact ? 10 : 14) {
                heading(compact: compact, showDetails: showDetails)
                if showDetails { directions }
                actions(compact: compact)
                if showDetails { privacy }
            }
            .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func landscape(showDetails: Bool) -> some View {
        HStack(spacing: 24) {
            VStack(alignment: .leading, spacing: 10) {
                artwork(besideButtons: true).frame(minHeight: showDetails ? 80 : 0)
                heading(compact: true, showDetails: showDetails)
            }
            VStack(spacing: 12) {
                if showDetails { directions }
                actions(compact: true)
                if showDetails { privacy }
            }
            .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.vertical, 8)
    }

    private func artwork(besideButtons: Bool) -> some View {
        GeometryReader { space in
            // Fade the disk inside its column before it reaches the outlined button.
            let edge = besideButtons ? 0.85 : 1.0
            let scale = 1.875
            let width = besideButtons ? space.size.width / (scale * edge) : space.size.width
            let ring = max(0, min(324, width, space.size.height * 0.79))
            if ring >= 64 {
                BlackHoleView(
                    state: .opening,
                    size: ring * scale,
                    framing: .open,
                    touch: .turnAndRipple,
                    companion: HoleCompanion(),
                    edge: edge,
                    isCovered: !navigator.path.isEmpty || showHelp
                )
                .position(x: space.size.width / 2, y: space.size.height / 2)
            }
        }
        .contentShape(Rectangle())
    }

    private func heading(compact: Bool, showDetails: Bool) -> some View {
        VStack(alignment: .leading, spacing: compact ? 8 : 12) {
            HStack(spacing: 8) {
                Text(Copy.Screen.labelHypergravity)
                    .type(compact ? .serifTitle : .brandLarge)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .minimumScaleFactor(0.5)
                    .accessibilityAddTraits(.isHeader)
                if !showDetails {
                    Spacer(minLength: 0)
                    Button { showHelp = true } label: {
                        Image(systemName: "info.circle").font(.title2)
                    }
                    .buttonStyle(.quiet(HG.muted))
                    .accessibilityLabel(Copy.FirstStart.pairHelp)
                }
            }
            if showDetails {
                Text(lead)
                    .type(compact ? .body : .lead)
                    .foregroundStyle(HG.muted)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    private var directions: some View {
        Text(Copy.FirstStart.pairMacRequirement)
            .type(.small)
            .foregroundStyle(HG.muted)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var privacy: some View {
        Text(permissions)
            .type(.label)
            .foregroundStyle(HG.dim)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func actions(compact: Bool) -> some View {
        VStack(spacing: compact ? 8 : 12) {
            Button(Copy.Screen.labelScanPairingCode) { navigator.open(.pairAgain) }
                .buttonStyle(.pill(height: compact ? 48 : 52))
            Button(Copy.Screen.labelPastePairingLink) { navigator.open(.byHand) }
                .buttonStyle(.pill(.outlined, height: compact ? 48 : 52))
            Button { navigator.open(.phoneLocal) } label: {
                Text(Copy.PhoneLocal.entry)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity, minHeight: 48)
            }
            .buttonStyle(.quiet(HG.muted, .small))
        }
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

/// Addresses to type, for when a computer has moved or there is no code to scan.
struct ManualScreen: View {
    var editsCurrent: Bool = false
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var pairing: PairingModel
    @State private var showsRelay = false
    @FocusState private var focus: Field?

    private enum Field { case address, relay, room }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: appState.isPaired ? Copy.Screen.labelAddress : Copy.Screen.labelPairManually)  // words: draft
            ScreenPage {
                VStack(alignment: .leading, spacing: 20) {
                    VStack(alignment: .leading, spacing: 16) {
                        Text(Copy.Screen.labelPasteThePairingLinkFromYourMac2)
                            .type(.body)
                            .foregroundStyle(HG.muted)
                        Button(Copy.Screen.labelPasteLink, action: paste)
                            .buttonStyle(.pill(height: 48, fillsWidth: false))
                            .disabled(pairing.isLooking)
                    }
                    line(Copy.Screen.labelWiFiAddress, text: $pairing.address, example: "192.168.1.24:8765", field: .address)
                    if showsRelay || !pairing.relay.isEmpty || !pairing.room.isEmpty {
                        line(Copy.Screen.labelRelay, text: $pairing.relay, example: "https://oovra-relay.pages.dev", field: .relay)
                        line(Copy.Screen.labelRelayRoom, text: $pairing.room, example: "", field: .room)
                    }
                    if !appState.isPaired {
                        Text(Copy.Screen.whereTheLinkIs(Copy.Screen.labelPairAPhone))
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
                    Button(Copy.Screen.labelConnect) {
                        focus = nil
                        // Without an address only the relay is left, so its fields have to be there.
                        if pairing.address.trimmingCharacters(in: .whitespaces).isEmpty { showsRelay = true }
                        pairing.connect(appState: appState)
                    }
                    .buttonStyle(.pill(.outlined))
                    .disabled(pairing.isLooking)
                }
            }
        }
        .screen()
        .onAppear {
            if editsCurrent && appState.isPaired {
                pairing.fill(from: appState.connectionConfig)
            } else {
                pairing.reset()
            }
            showsRelay = !pairing.relay.isEmpty
        }
        .onDisappear { pairing.stop() }
    }

    @ViewBuilder
    private var status: some View {
        if pairing.isLooking {
            HStack(spacing: 12) {
                StatusMark(kind: .working, size: 18)
                Text(Copy.Screen.labelConnectingToYourMac).type(.small).foregroundStyle(HG.muted)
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
