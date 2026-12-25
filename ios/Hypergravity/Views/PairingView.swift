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
    @State private var isConnecting: Bool = false
    @State private var errorMessage: String?
    @State private var statusMessage: String?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    headerCard
                    scanButtonSection
                    manualConfigCard

                    if let errorMessage {
                        HStack(alignment: .top, spacing: 10) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .foregroundStyle(HGTheme.danger)
                            Text(errorMessage)
                                .font(.footnote)
                                .foregroundStyle(HGTheme.danger)
                        }
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(HGTheme.danger.opacity(0.12))
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    }

                    if let statusMessage {
                        HStack(spacing: 10) {
                            Image(systemName: "checkmark.circle.fill")
                                .foregroundStyle(HGTheme.success)
                            Text(statusMessage)
                                .font(.footnote)
                                .foregroundStyle(HGTheme.success)
                        }
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(HGTheme.success.opacity(0.12))
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    }

                    connectButton

                    if isModal && appState.isPaired {
                        Button(role: .destructive) {
                            appState.disconnectAndUnpair()
                            dismiss()
                        } label: {
                            Text("Unpair This Mac")
                                .font(.subheadline.weight(.medium))
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 12)
                        }
                        .buttonStyle(.bordered)
                        .tint(HGTheme.danger)
                    }
                }
                .padding(20)
            }
            .background(HGTheme.background.ignoresSafeArea())
            .navigationTitle(isModal ? "Mac Connection" : "Pair with Mac")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if isModal {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Done") { dismiss() }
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
                }
            }
        }
    }

    private var headerCard: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 12) {
                ZStack {
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .fill(HGTheme.accentSoft)
                        .frame(width: 48, height: 48)
                    Image(systemName: "sparkles")
                        .font(.system(size: 22, weight: .semibold))
                        .foregroundStyle(HGTheme.brandGradient)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text("Hypergravity")
                        .font(.title2.bold())
                        .foregroundStyle(HGTheme.textPrimary)
                    Text("Local-first AI agent on your Mac")
                        .font(.subheadline)
                        .foregroundStyle(HGTheme.textSecondary)
                }
            }
            Text("Run ./start-hypergravity.sh on your Mac and scan the terminal QR code, or enter your LAN / Tailscale address and bearer token below.")
                .font(.footnote)
                .foregroundStyle(HGTheme.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(HGTheme.surface)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(HGTheme.border, lineWidth: 1)
        )
    }

    private var scanButtonSection: some View {
        VStack(spacing: 10) {
            Button {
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
                .background(HGTheme.brandGradient)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            }

            Button {
                if let paste = UIPasteboard.general.string {
                    applyScannedPayload(paste)
                } else {
                    errorMessage = "Clipboard is empty."
                }
            } label: {
                Label("Paste Pairing URI from Clipboard", systemImage: "doc.on.clipboard")
                    .font(.footnote.weight(.medium))
                    .foregroundStyle(HGTheme.textSecondary)
            }
            .buttonStyle(.plain)
        }
    }

    private var manualConfigCard: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("MANUAL CONNECTION")
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(HGTheme.textTertiary)
                .tracking(0.8)

            fieldGroup(label: "LAN URL", placeholder: "http://192.168.1.24:8765", text: $lanURL, keyboard: .URL)
            fieldGroup(label: "Tailscale URL (Optional)", placeholder: "http://100.x.y.z:8765", text: $tailscaleURL, keyboard: .URL)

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
                            .font(.caption)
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
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .padding(12)
                .background(HGTheme.codeBackground)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(HGTheme.border, lineWidth: 1)
                )
            }
        }
        .padding(16)
        .background(HGTheme.surface)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(HGTheme.border, lineWidth: 1)
        )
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
                .keyboardType(keyboard)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .padding(12)
                .background(HGTheme.codeBackground)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(HGTheme.border, lineWidth: 1)
                )
        }
    }

    private var connectButton: some View {
        Button {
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
            .foregroundStyle(.white)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 15)
            .background(canConnect ? HGTheme.surfaceElevated : HGTheme.surface)
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .stroke(canConnect ? HGTheme.cyan.opacity(0.6) : HGTheme.border, lineWidth: 1)
            )
        }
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
