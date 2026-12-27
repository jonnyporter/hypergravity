import SwiftUI

/// The rounded button. One filled button per screen, for the thing to do; the rest are
/// outlined.
struct PillButtonStyle: ButtonStyle {
    /// `removing` is for what takes something away.
    enum Kind: Sendable { case filled, outlined, removing }

    var kind: Kind = .filled
    /// 52 at the bottom of a screen, 48 in a row, 44 in a card.
    var height: CGFloat = 52
    /// Off where the button should be only as wide as its words.
    var fillsWidth = true

    func makeBody(configuration: Configuration) -> some View {
        PillBody(style: self, configuration: configuration)
    }

    private struct PillBody: View {
        let style: PillButtonStyle
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled
        @Environment(\.dynamicTypeSize) private var typeSize

        var body: some View {
            let shape = RoundedRectangle(cornerRadius: style.height / 2, style: .circular)
            configuration.label
                .type(style.height <= 44 && !style.fillsWidth ? .smallStrong : .button)
                .multilineTextAlignment(.center)
                // A short word must not break in the middle when the text is set large.
                .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                .minimumScaleFactor(typeSize.isAccessibilitySize ? 1 : 0.7)
                .foregroundStyle(words)
                .padding(.horizontal, style.fillsWidth ? 12 : 16)
                .padding(.vertical, 6)
                .frame(maxWidth: style.fillsWidth ? .infinity : nil, minHeight: style.height)
                .background {
                    switch style.kind {
                    case .filled: shape.fill(isEnabled ? HG.accent : HG.accentSoft)
                    case .removing: shape.fill(HG.bad)
                    case .outlined: shape.strokeBorder(HG.dim, lineWidth: 1)
                    }
                }
                .contentShape(shape)
                // A filled button that is off gets quiet colors instead, so its words stay readable.
                .opacity(isEnabled ? (configuration.isPressed ? 0.7 : 1) : (style.kind == .filled ? 1 : 0.5))
        }

        private var words: Color {
            switch style.kind {
            case .filled: return isEnabled ? HG.onAccent : HG.muted
            case .removing: return HG.background
            case .outlined: return HG.ink
            }
        }
    }
}

/// Two buttons next to each other, or one above the other when the text is set very large.
struct ButtonPair<Content: View>: View {
    var spacing: CGFloat = 10
    @ViewBuilder let content: Content

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(spacing: 8))
            : AnyLayout(HStackLayout(spacing: spacing))
        layout { content }
    }
}

/// Words that can be tapped, without a shape of their own. At least 44 points high.
struct QuietButtonStyle: ButtonStyle {
    var color: Color
    var style: TypeStyle = .small
    var alignment: Alignment = .center

    func makeBody(configuration: Configuration) -> some View {
        QuietBody(style: self, configuration: configuration)
    }

    private struct QuietBody: View {
        let style: QuietButtonStyle
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled
        @Environment(\.accessibilityShowBorders) private var showBorders
        @Environment(\.colorSchemeContrast) private var contrast

        var body: some View {
            configuration.label
                .type(style.style)
                .foregroundStyle(style.color)
                .frame(minWidth: 44, minHeight: 44, alignment: style.alignment)
                .overlay {
                    if showBorders {
                        RoundedRectangle(cornerRadius: 8)
                            .strokeBorder(style.color, lineWidth: contrast == .increased ? 2 : 1)
                            .allowsHitTesting(false)
                            .accessibilityHidden(true)
                    }
                }
                .contentShape(Rectangle())
                .opacity(isEnabled ? (configuration.isPressed ? 0.5 : 1) : 0.4)
        }
    }
}

/// A whole row that can be tapped.
struct RowButtonStyle: ButtonStyle {
    @Environment(\.dynamicTypeSize) private var typeSize

    private var minimum: CGFloat? {
        #if os(iOS)
        return 44
        #else
        return typeSize.isAccessibilitySize ? 44 : nil
        #endif
    }

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .frame(minWidth: minimum, minHeight: minimum)
            .contentShape(Rectangle())
            .opacity(configuration.isPressed ? 0.6 : 1)
    }
}

extension ButtonStyle where Self == PillButtonStyle {
    static func pill(_ kind: PillButtonStyle.Kind = .filled, height: CGFloat = 52, fillsWidth: Bool = true) -> PillButtonStyle {
        PillButtonStyle(kind: kind, height: height, fillsWidth: fillsWidth)
    }
}

extension ButtonStyle where Self == QuietButtonStyle {
    static func quiet(_ color: Color = HG.muted, _ style: TypeStyle = .small, alignment: Alignment = .center) -> QuietButtonStyle {
        QuietButtonStyle(color: color, style: style, alignment: alignment)
    }
}

extension ButtonStyle where Self == RowButtonStyle {
    static var row: RowButtonStyle { RowButtonStyle() }
}

/// Drawn, not a font symbol, so that every arrow in the app has the same line.
struct Chevron: View {
    enum Direction { case back, forward, down, up }

    var direction: Direction = .forward
    var width: CGFloat = 6
    var lineWidth: CGFloat = 1.6

    var body: some View {
        let isUpright = direction == .down || direction == .up
        let size = isUpright ? CGSize(width: width, height: width / 2) : CGSize(width: width, height: width * 2)
        Path { path in
            switch direction {
            case .back:
                path.move(to: CGPoint(x: size.width, y: 0))
                path.addLine(to: CGPoint(x: 0, y: size.height / 2))
                path.addLine(to: CGPoint(x: size.width, y: size.height))
            case .forward:
                path.move(to: .zero)
                path.addLine(to: CGPoint(x: size.width, y: size.height / 2))
                path.addLine(to: CGPoint(x: 0, y: size.height))
            case .down:
                path.move(to: .zero)
                path.addLine(to: CGPoint(x: size.width / 2, y: size.height))
                path.addLine(to: CGPoint(x: size.width, y: 0))
            case .up:
                path.move(to: CGPoint(x: 0, y: size.height))
                path.addLine(to: CGPoint(x: size.width / 2, y: 0))
                path.addLine(to: CGPoint(x: size.width, y: size.height))
            }
        }
        .stroke(style: StrokeStyle(lineWidth: lineWidth))
        .frame(width: size.width, height: size.height)
        .accessibilityHidden(true)
    }
}

/// The round button with a plus.
struct PlusButton: View {
    let label: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Path { path in
                path.move(to: CGPoint(x: 7, y: 0))
                path.addLine(to: CGPoint(x: 7, y: 14))
                path.move(to: CGPoint(x: 0, y: 7))
                path.addLine(to: CGPoint(x: 14, y: 7))
            }
            .stroke(HG.ink, lineWidth: 1.6)
            .frame(width: 14, height: 14)
            .frame(width: 44, height: 44)
            .overlay { Circle().strokeBorder(HG.dim, lineWidth: 1) }
            .contentShape(Circle())
        }
        .buttonStyle(.row)
        .accessibilityLabel(label)
    }
}
