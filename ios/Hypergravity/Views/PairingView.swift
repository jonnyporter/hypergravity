import SwiftUI
import UIKit

struct PairingView: View {
    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    let isModal: Bool

    @State private var macName: String = ""
    @State private var lanURL: String = ""
    @State private var tailscaleURL: String = ""
    @State private var token: String = ""
    @State private var serverID: String? = nil
    @State private var showToken: Bool = false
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
                shockwaveTrigger: shockwaveTrigger
            )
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
                        Text("Manual LAN / Tailscale")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(HGTheme.textPrimary)
                        Text("Enter endpoint URL and bearer token")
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

    private var canConnect: Bool {
        let hasURL = !lanURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ||
            !tailscaleURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        let hasToken = !token.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return hasURL && hasToken
    }

    private func applyScannedPayload(_ payload: String) {
        if let parsed = ConnectionConfig.parsePairingURI(payload) {
            macName = parsed.macName
            lanURL = parsed.lanURL
            tailscaleURL = parsed.tailscaleURL ?? ""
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

        guard !cleanedLAN.isEmpty || cleanedTS != nil else {
            errorMessage = "Enter a valid LAN or Tailscale URL."
            return
        }

        isConnecting = true
        defer { isConnecting = false }

        // Only keep an existing serverID if URLs still belong to the same config;
        // otherwise let the fresh pairing discover and pin the new server's identity.
        let effectiveServerID: String?
        if let existing = appState.connectionConfig,
           existing.normalizedLANURL == cleanedLAN,
           existing.normalizedTailscaleURL == cleanedTS {
            effectiveServerID = serverID ?? existing.serverID
        } else {
            effectiveServerID = serverID
        }

        let config = ConnectionConfig(
            macName: macName.isEmpty ? "My Mac" : macName,
            lanURL: cleanedLAN,
            tailscaleURL: cleanedTS,
            token: token.trimmingCharacters(in: .whitespacesAndNewlines),
            activeRoute: cleanedLAN.isEmpty ? .tailscale : .lan,
            serverID: effectiveServerID
        )

        do {
            try await appState.pair(with: config)
            statusMessage = "Connected to \(appState.connectionConfig?.macName ?? "Mac") via \(appState.connectionConfig?.activeRoute.displayName ?? "LAN")."
            if isModal {
                dismiss()
            }
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}
