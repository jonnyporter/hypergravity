import SwiftUI

// MARK: - Buttons

/// One button family for the whole app, so weight always signals importance the same way:
/// `filled` for the main action on a surface, `tinted` for alternatives, `plain` for the rest.
struct HGButtonStyle: ButtonStyle {
    enum Kind { case filled, tinted, plain }

    var kind: Kind = .filled
    var tint: Color = .white
    var fullWidth = true
    var compact = false

    func makeBody(configuration: Configuration) -> some View {
        StyledLabel(configuration: configuration, style: self)
    }

    private struct StyledLabel: View {
        let configuration: Configuration
        let style: HGButtonStyle

        @Environment(\.isEnabled) private var isEnabled

        private var foreground: Color {
            guard isEnabled else { return HGTheme.textTertiary }
            return style.kind == .filled ? .black : style.tint
        }

        private var fill: Color {
            switch style.kind {
            case .filled: return isEnabled ? style.tint : .white.opacity(0.07)
            case .tinted: return isEnabled ? style.tint.opacity(0.13) : .white.opacity(0.04)
            case .plain: return .clear
            }
        }

        var body: some View {
            let shape = RoundedRectangle(cornerRadius: style.compact ? 11 : 14, style: .continuous)
            configuration.label
                .font(style.compact ? .footnote.weight(.semibold) : .callout.weight(.semibold))
                .foregroundStyle(foreground)
                .lineLimit(1)
                .minimumScaleFactor(0.8)
                .padding(.horizontal, style.compact ? 14 : 18)
                .frame(maxWidth: style.fullWidth ? .infinity : nil, minHeight: style.compact ? 38 : 50)
                .background(fill, in: shape)
                .contentShape(shape)
                .opacity(configuration.isPressed ? 0.7 : 1)
                .scaleEffect(configuration.isPressed ? 0.98 : 1)
                .animation(.easeOut(duration: 0.14), value: configuration.isPressed)
        }
    }
}

extension ButtonStyle where Self == HGButtonStyle {
    static func hg(
        _ kind: HGButtonStyle.Kind,
        tint: Color = .white,
        fullWidth: Bool = true,
        compact: Bool = false
    ) -> HGButtonStyle {
        HGButtonStyle(kind: kind, tint: tint, fullWidth: fullWidth, compact: compact)
    }
}

/// Gives a tappable card a small, quick response to touch.
struct PressableCardStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .contentShape(Rectangle())
            .opacity(configuration.isPressed ? 0.75 : 1)
            .animation(.easeOut(duration: 0.14), value: configuration.isPressed)
    }
}

// MARK: - Notices

/// A calm inline message: what happened, what to do about it, and at most one action.
struct NoticeCard: View {
    let systemImage: String
    let title: String
    var message: String?
    var tint: Color = HGTheme.textSecondary
    var actionTitle: String?
    var isBusy = false
    var action: (() -> Void)?
    var onDismiss: (() -> Void)?

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: systemImage)
                .font(.callout.weight(.medium))
                .foregroundStyle(tint)
                .frame(width: 24)

            VStack(alignment: .leading, spacing: 4) {
                Text(title)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(HGTheme.textPrimary)
                if let message {
                    Text(message)
                        .font(.footnote)
                        .foregroundStyle(HGTheme.textSecondary)
                }
                if let actionTitle, let action {
                    Button(action: action) {
                        HStack(spacing: 6) {
                            if isBusy { ProgressView().controlSize(.mini) }
                            Text(actionTitle)
                        }
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(HGTheme.cyan)
                        .padding(.vertical, 6)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(isBusy)
                }
            }
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)

            if let onDismiss {
                Button("Dismiss", systemImage: "xmark", action: onDismiss)
                    .labelStyle(.iconOnly)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(HGTheme.textTertiary)
                    .buttonStyle(.plain)
                    .padding(6)
                    .contentShape(Rectangle())
            }
        }
        .padding(14)
        .cosmicGlassCard(cornerRadius: 16)
    }
}

/// A black hole above a line of text, for waits long enough to notice.
struct GravityLoadingView: View {
    let title: String
    var mode: BlackHoleMode = .thinking

    var body: some View {
        VStack(spacing: 12) {
            BlackHoleView(mode: mode, size: 96)
            Text(title)
                .font(.subheadline)
                .foregroundStyle(HGTheme.textSecondary)
        }
        .frame(maxWidth: .infinity)
    }
}

// MARK: - Terminal Text

/// Wrapped monospaced text that hugs its content and scrolls only once it gets too tall.
/// Wrapping matters for commands awaiting approval: nothing can hide past the right edge.
struct TerminalTextBox: View {
    let text: String
    var color: Color = HGTheme.textPrimary
    var maxHeight: CGFloat = 140

    var body: some View {
        ViewThatFits(in: .vertical) {
            content
            ScrollView { content }
        }
        .frame(maxHeight: maxHeight)
        .codeSurface()
    }

    private var content: some View {
        Text(text)
            .font(.system(.caption, design: .monospaced))
            .foregroundStyle(color)
            .textSelection(.enabled)
            .padding(10)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}

extension View {
    /// The recessed dark surface that code, diffs and terminal output sit on.
    func codeSurface(cornerRadius: CGFloat = 10, border: Color = HGTheme.border) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        return background(HGTheme.codeBackground)
            .clipShape(shape)
            .overlay { shape.strokeBorder(border, lineWidth: 1) }
    }
}

/// Small caption above a code surface.
struct CodeCaption: View {
    let text: String
    var tint: Color = HGTheme.textTertiary

    var body: some View {
        Text(text)
            .font(.caption2.weight(.semibold))
            .foregroundStyle(tint)
    }
}

// MARK: - Approval Safety

/// Shown when the Mac says a command will run outside its sandbox.
struct UnsandboxedWarning: View {
    var body: some View {
        Label("Runs outside the sandbox, with full access to your Mac.", systemImage: "exclamationmark.shield.fill")
            .font(.caption.weight(.medium))
            .foregroundStyle(HGTheme.danger)
            .fixedSize(horizontal: false, vertical: true)
    }
}
