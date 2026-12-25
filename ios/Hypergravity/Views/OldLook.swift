import SwiftUI

// What the screens that have not been redrawn yet still need. Goes away with the last of them.

enum HGTheme {
    // Obsidian surfaces
    static let obsidianDeep = Color(red: 0.020, green: 0.024, blue: 0.043)    // #05060B
    static let background = Color(red: 0.020, green: 0.024, blue: 0.043)      // #05060B
    static let surface = Color(red: 0.055, green: 0.068, blue: 0.106)         // #0E111B
    static let surfaceElevated = Color(red: 0.086, green: 0.108, blue: 0.162) // #161B29
    static let glassFill = Color(red: 0.060, green: 0.070, blue: 0.108).opacity(0.72)
    static let glassFillElevated = Color(red: 0.090, green: 0.106, blue: 0.158).opacity(0.86)
    static let codeBackground = Color(red: 0.031, green: 0.036, blue: 0.058)  // #08090F
    static let border = Color.white.opacity(0.09)
    static let borderStrong = Color.white.opacity(0.18)

    // Text. Tertiary is the dimmest that still reaches 4.5:1 on the obsidian canvas.
    static let textPrimary = Color(red: 0.956, green: 0.968, blue: 0.992)
    static let textSecondary = Color(red: 0.660, green: 0.706, blue: 0.790)
    static let textTertiary = Color(red: 0.490, green: 0.540, blue: 0.630)

    // Accents
    static let accent = Color(red: 0.494, green: 0.522, blue: 0.973)          // #7E85F8 Indigo
    static let accentSoft = accent.opacity(0.17)
    static let cyan = Color(red: 0.133, green: 0.827, blue: 0.933)            // #22D3EE Cyan
    static let cyanSoft = cyan.opacity(0.16)
    static let violet = Color(red: 0.690, green: 0.486, blue: 0.988)          // #B07CFC Violet
    static let success = Color(red: 0.204, green: 0.827, blue: 0.600)         // #34D399 Emerald
    static let warning = Color(red: 0.988, green: 0.753, blue: 0.165)         // #FCC02A Solar Amber
    static let amberGold = Color(red: 0.992, green: 0.725, blue: 0.184)       // #FDB92F Solar Gold
    static let amberGoldSoft = amberGold.opacity(0.16)
    static let danger = Color(red: 0.973, green: 0.443, blue: 0.443)          // #F87171 Rose
    static let info = Color(red: 0.220, green: 0.741, blue: 0.973)            // #38BDF8 Sky

    static let userBubble = Color(red: 0.235, green: 0.255, blue: 0.560)

    static var wordmarkGradient: LinearGradient {
        LinearGradient(
            colors: [.white, Color(red: 0.80, green: 0.92, blue: 1.0), cyan],
            startPoint: .leading,
            endPoint: .trailing
        )
    }

    static var specularBorderGradient: LinearGradient {
        LinearGradient(
            colors: [Color.white.opacity(0.18), Color.white.opacity(0.05)],
            startPoint: .top,
            endPoint: .bottom
        )
    }

    static var userBubbleGradient: LinearGradient {
        LinearGradient(
            colors: [userBubble, accent.opacity(0.86)],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
    }

    static var steerRimGradient: LinearGradient {
        LinearGradient(
            colors: [violet, cyan, accent.opacity(0.45)],
            startPoint: .topLeading,
            endPoint: .bottomTrailing
        )
    }

    static var progressGradient: LinearGradient {
        LinearGradient(colors: [cyan, violet], startPoint: .leading, endPoint: .trailing)
    }

    /// Around the composer while the agent can be steered. Starts and ends on the same colour
    /// so that it can rotate without a seam.
    static let steerRimColors: [Color] = [
        violet, cyan, accent.opacity(0.25), accent.opacity(0.25), violet
    ]

    static func color(for mode: AgentMode) -> Color {
        switch mode {
        case .ask: return info
        case .plan: return violet
        case .agent: return accent
        case .auto: return warning
        }
    }

    static func color(for policy: SandboxPolicy) -> Color {
        switch policy {
        case .workspace: return cyan
        case .readOnly: return success
        case .unrestricted: return warning
        }
    }
}

enum BlackHoleMode: Equatable {
    case idle
    /// `nil` means work is under way but the amount done is unknown, so no arc is drawn.
    case loading(Double?)
    case thinking
    case streaming
    case waitingApproval
    case runningTool
    case hero

    var loadingProgress: Double? {
        guard case let .loading(value) = self, let value else { return nil }
        return min(max(value, 0), 1)
    }
}

extension BlackHoleView {
    init(
        mode: BlackHoleMode, size: CGFloat = 180, interactive: Bool = false, showStarfield: Bool = false,
        shockwaveTrigger: Int = 0, fillsWidth: Bool = false, isOccluded: Bool = false
    ) {
        let state: BlackHoleState
        switch mode {
        case .idle: state = .idle
        case .loading: state = .loading
        case .thinking: state = .thinking
        case .streaming: state = .streaming
        case .waitingApproval: state = .waiting
        case .runningTool: state = .running
        case .hero: state = .opening
        }
        self.init(state: state, size: size, touch: interactive ? .turnAndRipple : .none, isCovered: isOccluded)
    }
}

extension TimestampFormatter {
    static func relativeString(from raw: String) -> String { short(raw) }
    static func shortTime(from raw: String) -> String { short(raw) }
}

extension DurationFormatter {
    static func elapsed(since start: Date, now: Date) -> String { clock(since: start, now: now) }
}

typealias MarkdownContentView = MessageText
typealias CodeBlockView = CodeBlock

struct UnifiedDiffView: View {
    let diff: String
    var maxHeight: CGFloat = 280
    var body: some View { DiffView(path: "", diff: .cached(diff)) }
}

struct DataURLThumbnailView: View {
    let dataURL: String
    var size: CGFloat = 72
    var body: some View { AttachedPicture(dataURL: dataURL, width: size, height: size) }
}

/// The app's canvas. The star field takes no time input, so it is rasterised once; only the
/// accent glow above it animates when the accent changes.
struct CosmicBackgroundView: View {
    var accentGlow: Color = HGTheme.accent

    @Environment(\.displayScale) private var displayScale

    var body: some View {
        Rectangle()
            .fill(HGTheme.obsidianDeep)
            .colorEffect(
                ShaderLibrary.hypergravityBackdrop(.boundingRect, .float(displayScale))
            )
            .overlay {
                RadialGradient(
                    colors: [accentGlow.opacity(0.10), .clear],
                    center: UnitPoint(x: 0.5, y: -0.05),
                    startRadius: 0,
                    endRadius: 420
                )
                .animation(.easeInOut(duration: 0.6), value: accentGlow)
            }
            .ignoresSafeArea()
            .allowsHitTesting(false)
            .accessibilityHidden(true)
    }
}

// MARK: - Glass Surfaces

/// Card surface for content. It uses flat translucent fills, not a live blur, because lists
/// can show dozens of these at once.
struct GlassCardModifier: ViewModifier {
    var cornerRadius: CGFloat = 16
    var elevated: Bool = false
    var highlightColor: Color? = nil
    var borderWidth: CGFloat = 1

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        content
            .background {
                shape
                    .fill(elevated ? HGTheme.glassFillElevated : HGTheme.glassFill)
                    .overlay {
                        shape.fill((highlightColor ?? .white).opacity(highlightColor == nil ? 0.012 : 0.055))
                    }
            }
            .clipShape(shape)
            .overlay {
                shape.strokeBorder(border, lineWidth: borderWidth)
            }
    }

    /// Lit from above, like a real edge.
    private var border: LinearGradient {
        let color = highlightColor ?? .white
        let isHighlighted = highlightColor != nil
        return LinearGradient(
            colors: [
                color.opacity(isHighlighted ? 0.55 : 0.16),
                color.opacity(isHighlighted ? 0.22 : 0.05)
            ],
            startPoint: .top,
            endPoint: .bottom
        )
    }
}

/// Surface for controls that float above scrolling content: Liquid Glass where the system
/// has it, a blurred material elsewhere.
struct FloatingGlassModifier<S: InsettableShape>: ViewModifier {
    let shape: S
    var tint: Color?
    var interactive = false

    func body(content: Content) -> some View {
        if #available(iOS 26.0, *) {
            content.glassEffect(.regular.tint(tint).interactive(interactive), in: shape)
        } else {
            content
                .background {
                    shape
                        .fill(.ultraThinMaterial)
                        .overlay { shape.fill(HGTheme.obsidianDeep.opacity(0.45)) }
                        .overlay { shape.fill((tint ?? .clear).opacity(0.55)) }
                }
                .clipShape(shape)
                .overlay { shape.strokeBorder(.white.opacity(0.12), lineWidth: 1) }
                .shadow(color: .black.opacity(0.35), radius: 14, y: 6)
        }
    }
}

extension View {
    func cosmicGlassCard(
        cornerRadius: CGFloat = 16,
        elevated: Bool = false,
        highlightColor: Color? = nil,
        borderWidth: CGFloat = 1
    ) -> some View {
        modifier(
            GlassCardModifier(
                cornerRadius: cornerRadius,
                elevated: elevated,
                highlightColor: highlightColor,
                borderWidth: borderWidth
            )
        )
    }

    func floatingGlass<S: InsettableShape>(
        in shape: S,
        tint: Color? = nil,
        interactive: Bool = false
    ) -> some View {
        modifier(FloatingGlassModifier(shape: shape, tint: tint, interactive: interactive))
    }
}
