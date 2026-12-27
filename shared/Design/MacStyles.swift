import SwiftUI

#if os(macOS)
// The sizes of the Mac app: a little smaller than on the phone, since it is read from further
// away but with a pointer instead of a finger. Nothing is below 12 points.
extension TypeStyle {
    static let macTitle = TypeStyle(face: .sans, size: 22, weight: .medium, lineHeight: 1.25, tracking: -0.33)
    static let macBar = TypeStyle(face: .sans, size: 15, weight: .medium, lineHeight: 1.3)
    static let macBody = TypeStyle(face: .sans, size: 15, lineHeight: 1.5)
    static let macRow = TypeStyle(face: .sans, size: 14, lineHeight: 1.35)
    static let macRowStrong = TypeStyle(face: .sans, size: 14, weight: .medium, lineHeight: 1.35)
    static let macNote = TypeStyle(face: .sans, size: 13, lineHeight: 1.4)
    static let macMono = TypeStyle(face: .mono, size: 12.5, lineHeight: 1.4)
    /// Inside a note, where the mono face looks a little larger than the text around it.
    static let macMonoSmall = TypeStyle(face: .mono, size: 12, lineHeight: 1.4)
}

/// Words that can be clicked, in the height of a line of controls.
struct MacQuietStyle: ButtonStyle {
    var color: Color = HG.muted
    var style: TypeStyle = .macNote
    var height: CGFloat = 28

    func makeBody(configuration: Configuration) -> some View {
        Drawing(style: self, configuration: configuration)
    }

    private struct Drawing: View {
        @Environment(\.dynamicTypeSize) private var typeSize
        let style: MacQuietStyle
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled
        @State private var isOver = false

        var body: some View {
            let tone = isOver && isEnabled ? HG.ink : style.color
            configuration.label
                .type(style.style)
                .foregroundStyle(tone)
                .icons(tone, isPressed: configuration.isPressed)
                .frame(minWidth: typeSize.isAccessibilitySize ? 44 : nil,
                       minHeight: typeSize.isAccessibilitySize ? max(44, style.height) : style.height)
                .contentShape(Rectangle())
                .opacity(isEnabled ? (configuration.isPressed ? 0.6 : 1) : 0.4)
                .onHover { isOver = $0 }
        }
    }
}

extension ButtonStyle where Self == MacQuietStyle {
    static func macQuiet(_ color: Color = HG.muted, _ style: TypeStyle = .macNote, height: CGFloat = 28) -> MacQuietStyle {
        MacQuietStyle(color: color, style: style, height: height)
    }
}

/// The rounded button at the size of the Mac.
struct MacPillStyle: ButtonStyle {
    var isFilled = true
    var height: CGFloat = 32
    /// It takes something away.
    var removes = false

    func makeBody(configuration: Configuration) -> some View {
        Drawing(style: self, configuration: configuration)
    }

    private struct Drawing: View {
        @Environment(\.dynamicTypeSize) private var typeSize
        let style: MacPillStyle
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled

        var body: some View {
            let tone = style.removes ? HG.background : style.isFilled ? (isEnabled ? HG.onAccent : HG.muted) : HG.ink
            configuration.label
                .type(.macRowStrong)
                .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                .foregroundStyle(tone)
                .icons(tone, isPressed: configuration.isPressed, isInset: (style.isFilled || style.removes) && isEnabled)
                .padding(.horizontal, 16)
                .frame(minWidth: typeSize.isAccessibilitySize ? 44 : nil,
                       minHeight: typeSize.isAccessibilitySize ? max(44, style.height) : style.height)
                .background {
                    if style.removes {
                        Capsule(style: .circular).fill(HG.bad)
                    } else if style.isFilled {
                        Capsule(style: .circular).fill(isEnabled ? HG.accent : HG.accentSoft)
                    } else {
                        Capsule(style: .circular).strokeBorder(HG.dim, lineWidth: 1)
                    }
                }
                .contentShape(Capsule(style: .circular))
                .opacity(isEnabled ? (configuration.isPressed ? 0.7 : 1) : (style.isFilled ? 1 : 0.5))
        }
    }
}

extension ButtonStyle where Self == MacPillStyle {
    static func macPill(isFilled: Bool = true, height: CGFloat = 32, removes: Bool = false) -> MacPillStyle {
        MacPillStyle(isFilled: isFilled, height: height, removes: removes)
    }
}

/// On or off, at the size of the Mac.
struct MacSwitchStyle: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Drawing(configuration: configuration)
    }

    private struct Drawing: View {
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled
        @Environment(\.accessibilityReduceMotion) private var reduceMotion

        var body: some View {
            Button { configuration.isOn.toggle() } label: {
                HStack(spacing: 16) {
                    configuration.label.frame(maxWidth: .infinity, alignment: .leading)
                    ZStack(alignment: configuration.isOn ? .trailing : .leading) {
                        if configuration.isOn {
                            Capsule(style: .circular).fill(HG.accent)
                        } else {
                            Capsule(style: .circular).strokeBorder(HG.dim, lineWidth: 1.5)
                        }
                        Circle()
                            .fill(configuration.isOn ? HG.onAccent : HG.muted)
                            .frame(width: 16, height: 16)
                            .padding(4)
                    }
                    .frame(width: 42, height: 24)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .opacity(isEnabled ? 1 : 0.4)
            .animation(reduceMotion ? nil : .snappy(duration: 0.2), value: configuration.isOn)
            .accessibilityRepresentation {
                Toggle(isOn: configuration.$isOn) { configuration.label }
            }
        }
    }
}
#endif
