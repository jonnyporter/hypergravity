import SwiftUI
import UIKit

struct PairingView: View {
    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    let isModal: Bool

    @State private var macName: String = ""
    @State private var lanURL: String = ""
    @State private var tailscaleURL: String = ""
    @State private var wormholeURL: String = ""
    @State private var wormholeRoomID: String = ""
    @State private var wormholeKey: String = ""
    @State private var token: String = ""
    @State private var serverID: String? = nil
    @State private var showToken: Bool = false
    @State private var showWormholeKey: Bool = false
    @State private var showScanner: Bool = false
    @State private var showManualConfig: Bool = false
    @State private var isConnecting: Bool = false
    @State private var errorMessage: String?
    @State private var statusMessage: String?
    @State private var shockwaveTrigger: Int = 0

    var body: some View {
        NavigationStack {
            ZStack {
                CosmicBackgroundView(accentGlow: isConnecting ? HGTheme.violet : HGTheme.accent)

                ScrollView {
                    VStack(spacing: 22) {
                        heroSingularitySection
                        primaryActionsCard
                        manualConfigDisclosureCard

                        if let errorMessage {
                            HStack(alignment: .top, spacing: 10) {
                                Image(systemName: "exclamationmark.triangle.fill")
                                    .foregroundStyle(HGTheme.danger)
                                Text(errorMessage)
                                    .font(.footnote)
                                    .foregroundStyle(HGTheme.danger)
                            }
                            .padding(13)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .cosmicGlassCard(cornerRadius: 14, highlightColor: HGTheme.danger)
                        }

                        if let statusMessage {
                            HStack(spacing: 10) {
                                Image(systemName: "checkmark.circle.fill")
                                    .foregroundStyle(HGTheme.success)
                                Text(statusMessage)
                                    .font(.footnote.weight(.medium))
                                    .foregroundStyle(HGTheme.success)
                            }
                            .padding(13)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .cosmicGlassCard(cornerRadius: 14, highlightColor: HGTheme.success)
                        }

                        if isModal && appState.isPaired {
                            Button(role: .destructive) {
                                appState.disconnectAndUnpair()
                                dismiss()
                            } label: {
                                Label("Unpair This Mac", systemImage: "link.badge.minus")
                                    .font(.subheadline.weight(.semibold))
                                    .foregroundStyle(HGTheme.danger)
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 13)
                                    .cosmicGlassCard(cornerRadius: 14, highlightColor: HGTheme.danger.opacity(0.6))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(.horizontal, 20)
                    .padding(.top, 8)
                    .padding(.bottom, 32)
                }
            }
            .navigationTitle(isModal ? "Mac Connection" : "")
            .navigationBarTitleDisplayMode(.inline)
            .toolbarBackground(.hidden, for: .navigationBar)
            .toolbar {
                if isModal {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Done") { dismiss() }
                            .foregroundStyle(HGTheme.cyan)
                    }
                }
            }
            .sheet(isPresented: $showScanner) {
                QRScannerSheet { scanned in
                    applyScannedPayload(scanned)
                }
            }
            .onAppear {
                if let cfg = appState.connectionConfig {
                    macName = cfg.macName
                    lanURL = cfg.lanURL
                    tailscaleURL = cfg.tailscaleURL ?? ""
                    wormholeURL = cfg.wormholeURL ?? ""
                    wormholeRoomID = cfg.wormholeRoomID ?? ""
                    wormholeKey = cfg.wormholeKey ?? ""
                    token = cfg.token
                    serverID = cfg.serverID
                    if isModal {
                        showManualConfig = true
                    }
                }
            }
        }
    }

    // MARK: - Hero Singularity

    private var heroSingularitySection: some View {
        VStack(spacing: 10) {
            BlackHoleView(
                mode: isConnecting ? .thinking : .hero,
                size: 220,
                interactive: true,
                showStarfield: true,
                shockwaveTrigger: shockwaveTrigger,
                fillsWidth: true,
                isOccluded: showScanner
            )
            .clipShape(RoundedRectangle(cornerRadius: 24, style: .continuous))
            .padding(.top, isModal ? 0 : 6)

            VStack(spacing: 6) {
                Text("HYPERGRAVITY")
                    .font(.system(size: 26, weight: .bold, design: .rounded))
                    .tracking(5.2)
                    .foregroundStyle(HGTheme.wordmarkGradient)
                    .shadow(color: HGTheme.cyan.opacity(0.32), radius: 12, x: 0, y: 0)

                Text("Local-first AI agent on your Mac")
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(HGTheme.textSecondary)

                if let cfg = appState.connectionConfig, appState.isConnected {
                    if cfg.activeRoute == .wormhole {
                        StatusPill(
                            text: "Wormhole E2EE",
                            systemImage: "hurricane",
                            tint: HGTheme.cyan
                        )
                        .padding(.top, 2)
                    } else {
                        StatusPill(
                            text: "Connected via \(cfg.activeRoute.displayName)",
                            systemImage: cfg.activeRoute.systemImage,
                            tint: HGTheme.success
                        )
                        .padding(.top, 2)
                    }
                } else if hasValidManualWormhole {
                    StatusPill(
                        text: "Wormhole E2EE Ready",
                        systemImage: "lock.shield.fill",
                        tint: HGTheme.success
                    )
                    .padding(.top, 2)
                }
            }
        }
        .frame(maxWidth: .infinity)
    }

    // MARK: - Primary Cosmic Glass Action Card

    private var primaryActionsCard: some View {
        VStack(spacing: 12) {
            Button {
                shockwaveTrigger += 1
                showScanner = true
            } label: {
                HStack(spacing: 10) {
                    Image(systemName: "qrcode.viewfinder")
                        .font(.system(size: 18, weight: .semibold))
                    Text("Scan Mac QR Code")
                        .font(.headline)
                }
                .foregroundStyle(.white)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 15)
                .background(
                    LinearGradient(
                        colors: [HGTheme.accent, HGTheme.cyan],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                )
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .stroke(Color.white.opacity(0.35), lineWidth: 1)
                )
                .shadow(color: HGTheme.cyan.opacity(0.35), radius: 14, x: 0, y: 4)
            }
            .buttonStyle(.plain)

            Button {
                shockwaveTrigger += 1
                if let paste = UIPasteboard.general.string {
                    applyScannedPayload(paste)
                } else {
                    errorMessage = "Clipboard is empty."
                }
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: "doc.on.clipboard")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(HGTheme.cyan)
                    Text("Paste Pairing Link")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(HGTheme.textPrimary)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 13)
                .background(HGTheme.surfaceElevated.opacity(0.75))
                .clipShape(RoundedRectangle(cornerRadius: 13, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 13, style: .continuous)
                        .stroke(HGTheme.specularBorderGradient, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)

            Text("Run ./start-hypergravity.sh on your Mac and scan the terminal QR code, or paste your hypergravity://pair link.")
                .font(.caption)
                .foregroundStyle(HGTheme.textTertiary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 2)
        }
        .padding(16)
        .cosmicGlassCard(cornerRadius: 20, elevated: true)
    }

    // MARK: - Collapsible Manual LAN / Tailscale Card

    private var manualConfigDisclosureCard: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button {
                withAnimation(.spring(response: 0.34, dampingFraction: 0.82)) {
                    showManualConfig.toggle()
                }
            } label: {
                HStack(spacing: 10) {
                    ZStack {
                        RoundedRectangle(cornerRadius: 9, style: .continuous)
                            .fill(HGTheme.accentSoft)
                            .frame(width: 30, height: 30)
                        Image(systemName: "network")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(HGTheme.cyan)
                    }

                    VStack(alignment: .leading, spacing: 2) {
                        Text("Manual LAN / Tailscale / Wormhole")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(HGTheme.textPrimary)
                        Text("Inspect or edit endpoints, Wormhole E2EE, and token")
                            .font(.caption2)
                            .foregroundStyle(HGTheme.textTertiary)
                    }

                    Spacer()

                    Image(systemName: showManualConfig ? "chevron.up" : "chevron.down")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(HGTheme.textSecondary)
                }
                .padding(15)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if showManualConfig {
                Divider().overlay(HGTheme.border)

                VStack(alignment: .leading, spacing: 14) {
                    fieldGroup(
                        label: "LAN URL",
                        placeholder: "http://192.168.1.24:8765",
                        text: $lanURL,
                        keyboard: .URL
                    )
                    fieldGroup(
                        label: "Tailscale URL (Optional)",
                        placeholder: "http://100.x.y.z:8765",
                        text: $tailscaleURL,
                        keyboard: .URL
                    )

                    Divider().overlay(HGTheme.border)

                    HStack {
                        Label("Wormhole E2EE (LTE / Remote)", systemImage: "hurricane")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(HGTheme.cyan)
                        Spacer()
                        if hasValidManualWormhole {
                            StatusPill(text: "E2EE Ready", systemImage: "lock.fill", tint: HGTheme.success)
                        }
                    }

                    fieldGroup(
                        label: "Wormhole Relay URL (Optional)",
                        placeholder: "https://hypergravity-wormhole.example.workers.dev",
                        text: $wormholeURL,
                        keyboard: .URL
                    )
                    fieldGroup(
                        label: "Wormhole Room ID (Optional)",
                        placeholder: "16-64 char room ID from QR link",
                        text: $wormholeRoomID,
                        keyboard: .asciiCapable
                    )

                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text("Wormhole E2EE Key (Optional)")
                                .font(.caption.weight(.medium))
                                .foregroundStyle(HGTheme.textSecondary)
                            Spacer()
                            Button {
                                showWormholeKey.toggle()
                            } label: {
                                Text(showWormholeKey ? "Hide" : "Show")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(HGTheme.cyan)
                            }
                        }
                        Group {
                            if showWormholeKey {
                                TextField("Base64url 32-byte key (ekey)", text: $wormholeKey)
                            } else {
                                SecureField("Base64url 32-byte key (ekey)", text: $wormholeKey)
                            }
                        }
                        .font(.system(size: 14, design: .monospaced))
                        .foregroundStyle(HGTheme.textPrimary)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .padding(12)
                        .background(HGTheme.codeBackground)
                        .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 11, style: .continuous)
                                .stroke(HGTheme.border, lineWidth: 1)
                        )
                    }

                    Divider().overlay(HGTheme.border)

                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text("Bearer Token")
                                .font(.caption.weight(.medium))
                                .foregroundStyle(HGTheme.textSecondary)
                            Spacer()
                            Button {
                                showToken.toggle()
                            } label: {
                                Text(showToken ? "Hide" : "Show")
                                    .font(.caption.weight(.semibold))
                                    .foregroundStyle(HGTheme.cyan)
                            }
                        }
                        Group {
                            if showToken {
                                TextField("Paste token from ~/.hypergravity/config.json", text: $token)
                            } else {
                                SecureField("Paste token from ~/.hypergravity/config.json", text: $token)
                            }
                        }
                        .font(.system(size: 14, design: .monospaced))
                        .foregroundStyle(HGTheme.textPrimary)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .padding(12)
                        .background(HGTheme.codeBackground)
                        .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 11, style: .continuous)
                                .stroke(HGTheme.border, lineWidth: 1)
                        )
                    }

                    connectButton
                        .padding(.top, 2)
                }
                .padding(15)
            }
        }
        .cosmicGlassCard(cornerRadius: 18)
    }

    private func fieldGroup(
        label: String,
        placeholder: String,
        text: Binding<String>,
        keyboard: UIKeyboardType
    ) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label)
                .font(.caption.weight(.medium))
                .foregroundStyle(HGTheme.textSecondary)
            TextField(placeholder, text: text)
                .font(.system(size: 14, design: .monospaced))
                .foregroundStyle(HGTheme.textPrimary)
                .keyboardType(keyboard)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .padding(12)
                .background(HGTheme.codeBackground)
                .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 11, style: .continuous)
                        .stroke(HGTheme.border, lineWidth: 1)
                )
        }
    }

    private var connectButton: some View {
        Button {
            shockwaveTrigger += 1
            Task { await testAndConnect() }
        } label: {
            HStack(spacing: 10) {
                if isConnecting {
                    ProgressView()
                        .tint(.white)
                }
                Text(isConnecting ? "Testing Connection..." : "Test & Connect")
                    .font(.headline)
            }
            .foregroundStyle(canConnect ? .white : HGTheme.textTertiary)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 14)
            .background(
                canConnect
                    ? AnyShapeStyle(HGTheme.surfaceElevated)
                    : AnyShapeStyle(HGTheme.surface.opacity(0.6))
            )
            .clipShape(RoundedRectangle(cornerRadius: 13, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 13, style: .continuous)
                    .stroke(canConnect ? HGTheme.cyan.opacity(0.65) : HGTheme.border, lineWidth: 1)
            )
            .shadow(color: canConnect ? HGTheme.cyan.opacity(0.20) : .clear, radius: 10)
        }
        .buttonStyle(.plain)
        .disabled(!canConnect || isConnecting)
    }

    private var hasValidManualWormhole: Bool {
        let wh = wormholeURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let room = wormholeRoomID.trimmingCharacters(in: .whitespacesAndNewlines)
        let key = wormholeKey.trimmingCharacters(in: .whitespacesAndNewlines)
        return ConnectionConfig.validatedWormholeRelayURL(wh) != nil &&
            ConnectionConfig.isValidWormholeRoomID(room) &&
            ConnectionConfig.isValidWormholeKey(key)
    }

    private var canConnect: Bool {
        let hasURL = !lanURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ||
            !tailscaleURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ||
            !wormholeURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        let hasToken = !token.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return hasURL && hasToken
    }

    private func applyScannedPayload(_ payload: String) {
        if let parsed = ConnectionConfig.parsePairingURI(payload) {
            macName = parsed.macName
            lanURL = parsed.lanURL
            tailscaleURL = parsed.tailscaleURL ?? ""
            wormholeURL = parsed.wormholeURL ?? ""
            wormholeRoomID = parsed.wormholeRoomID ?? ""
            wormholeKey = parsed.wormholeKey ?? ""
            token = parsed.token
            serverID = parsed.serverID
            errorMessage = nil
            statusMessage = "QR code parsed. Connecting to \(parsed.macName)..."
            Task { await testAndConnect() }
        } else {
            errorMessage = "Unrecognized or invalid QR code. Expected a valid hypergravity://pair URI."
        }
    }

    private func testAndConnect() async {
        errorMessage = nil
        statusMessage = nil

        let trimmedLAN = lanURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedTS = tailscaleURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedWH = wormholeURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedRoom = wormholeRoomID.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedKey = wormholeKey.trimmingCharacters(in: .whitespacesAndNewlines)

        let cleanedLAN: String
        if !trimmedLAN.isEmpty {
            guard let validLAN = ConnectionConfig.validatedBaseURL(trimmedLAN) else {
                errorMessage = "Invalid LAN URL. Use http(s)://host:port (bracket IPv6 like [fd00::1]:8765)."
                return
            }
            cleanedLAN = validLAN
        } else {
            cleanedLAN = ""
        }

        let cleanedTS: String?
        if !trimmedTS.isEmpty {
            guard let validTS = ConnectionConfig.validatedBaseURL(trimmedTS) else {
                errorMessage = "Invalid Tailscale URL. Use http(s)://host:port (bracket IPv6 like [fd00::1]:8765)."
                return
            }
            cleanedTS = validTS
        } else {
            cleanedTS = nil
        }

        let cleanedWH: String?
        let cleanedRoom: String?
        let cleanedKey: String?
        let hasAnyWH = !trimmedWH.isEmpty || !trimmedRoom.isEmpty || !trimmedKey.isEmpty
        if hasAnyWH {
            guard let validWH = ConnectionConfig.validatedWormholeRelayURL(trimmedWH) else {
                errorMessage = "Invalid Wormhole relay URL. Use https://<relay-host> (http/ws allowed only for loopback)."
                return
            }
            guard ConnectionConfig.isValidWormholeRoomID(trimmedRoom) else {
                errorMessage = "Invalid Wormhole room ID. Must be 16 to 64 URL-safe characters."
                return
            }
            guard ConnectionConfig.isValidWormholeKey(trimmedKey) else {
                errorMessage = "Invalid Wormhole E2EE key. Expected an unpadded base64url 32-byte key."
                return
            }
            cleanedWH = validWH
            cleanedRoom = trimmedRoom
            cleanedKey = trimmedKey
        } else {
            cleanedWH = nil
            cleanedRoom = nil
            cleanedKey = nil
        }

        guard !cleanedLAN.isEmpty || cleanedTS != nil || cleanedWH != nil else {
            errorMessage = "Enter a valid LAN, Tailscale, or Wormhole E2EE endpoint."
            return
        }

        isConnecting = true
        defer { isConnecting = false }

        // Only keep an existing serverID if URLs still belong to the same config;
        // otherwise let the fresh pairing discover and pin the new server's identity.
        let effectiveServerID: String?
        if let existing = appState.connectionConfig,
           existing.normalizedLANURL == cleanedLAN,
           existing.normalizedTailscaleURL == cleanedTS,
           existing.normalizedWormholeURL == cleanedWH,
           existing.wormholeRoomID == cleanedRoom {
            effectiveServerID = serverID ?? existing.serverID
        } else {
            effectiveServerID = serverID
        }

        let initialRoute: ActiveRoute
        if !cleanedLAN.isEmpty {
            initialRoute = .lan
        } else if cleanedTS != nil {
            initialRoute = .tailscale
        } else {
            initialRoute = .wormhole
        }

        let config = ConnectionConfig(
            macName: macName.isEmpty ? "My Mac" : macName,
            lanURL: cleanedLAN,
            tailscaleURL: cleanedTS,
            wormholeURL: cleanedWH,
            wormholeRoomID: cleanedRoom,
            wormholeKey: cleanedKey,
            token: token.trimmingCharacters(in: .whitespacesAndNewlines),
            activeRoute: initialRoute,
            serverID: effectiveServerID
        )

        do {
            try await appState.pair(with: config)
            let routeName = appState.connectionConfig?.activeRoute == .wormhole
                ? "Wormhole E2EE"
                : (appState.connectionConfig?.activeRoute.displayName ?? "LAN")
            statusMessage = "Connected to \(appState.connectionConfig?.macName ?? "Mac") via \(routeName)."
            if isModal {
                dismiss()
            }
        } catch {
            errorMessage = appState.pairingMessage(for: error) ?? error.localizedDescription
        }
    }
}
