import SwiftUI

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
        let style: MacQuietStyle
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled
        @State private var isOver = false

        var body: some View {
            configuration.label
                .type(style.style)
                .foregroundStyle(isOver && isEnabled ? HG.ink : style.color)
                .frame(minHeight: style.height)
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
        let style: MacPillStyle
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled

        var body: some View {
            configuration.label
                .type(.macRowStrong)
                .lineLimit(1)
                .foregroundStyle(style.removes ? HG.background : style.isFilled ? (isEnabled ? HG.onAccent : HG.muted) : HG.ink)
                .padding(.horizontal, 16)
                .frame(minHeight: style.height)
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

/// A switch with what it does, as one line of a page.
struct SwitchRow: View {
    let title: String
    var note: String?
    var hasRule = true
    @Binding var isOn: Bool

    var body: some View {
        Toggle(isOn: $isOn) { MacRowText(title: title, note: note, noteLines: nil) }
            .toggleStyle(MacSwitchStyle())
            .padding(.vertical, 8)
            .frame(minHeight: 46)
            .overlay(alignment: .top) { if hasRule { Rule() } }
    }
}

/// A cross that closes a panel.
struct CloseButton: View {
    let label: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Path { path in
                path.move(to: .zero)
                path.addLine(to: CGPoint(x: 10, y: 10))
                path.move(to: CGPoint(x: 10, y: 0))
                path.addLine(to: CGPoint(x: 0, y: 10))
            }
            .stroke(style: StrokeStyle(lineWidth: 1.5))
            .frame(width: 10, height: 10)
            .frame(width: 28, height: 28)
        }
        .buttonStyle(.macQuiet())
        .accessibilityLabel(label)
        .help(label)
    }
}

/// The list at the left, as a drawing: a frame with a line where the list ends.
struct SidebarButton: View {
    let isOpen: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            ZStack {
                RoundedRectangle(cornerRadius: 3).strokeBorder(lineWidth: 1.4)
                Rectangle().frame(width: 1.4).offset(x: -3)
            }
            .frame(width: 17, height: 13)
            .frame(width: 28, height: 28)
        }
        .buttonStyle(.macQuiet())
        .accessibilityLabel(isOpen ? "Hide the list" : "Show the list")
        .help(isOpen ? "Hide the list" : "Show the list")
    }
}

/// Quiet words with a small arrow that open a few choices.
struct ChoiceButton<Content: View>: View {
    let title: String
    /// Said instead where there is no room for the whole title.
    var short: String?
    let label: String
    var width: CGFloat = 320
    @ViewBuilder let content: (_ close: @escaping () -> Void) -> Content

    @State private var isOpen = false

    var body: some View {
        Button { isOpen.toggle() } label: {
            HStack(spacing: 6) {
                ViewThatFits(in: .horizontal) {
                    Text(title).lineLimit(1)
                    Text(short ?? title).lineLimit(1).truncationMode(.tail)
                }
                Chevron(direction: .down, width: 7, lineWidth: 1.4)
            }
        }
        .buttonStyle(.macQuiet())
        .accessibilityLabel(label)
        .accessibilityValue(title)
        .popover(isPresented: $isOpen, arrowEdge: .bottom) { page }
        #if HG_TESTING
        .onReceive(NotificationCenter.default.publisher(for: Driver.openChoice)) { note in
            if note.object as? String == label { Driver.shared.present(page) }
        }
        #endif
    }

    private var page: some View {
        content { isOpen = false }
            .padding(20)
            .frame(width: width)
            .macLook()
    }
}

/// One of several in a list at the size of the Mac.
struct MacChoiceRow: View {
    let title: String
    var note: String?
    let isOn: Bool
    var trailing: String?
    var hasRule = true
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 12) {
                ChoiceMark(isOn: isOn, size: 14)
                MacRowText(title: title, note: note, isStrong: isOn)
                if let trailing {
                    Text(trailing).type(.macMono).foregroundStyle(HG.dim)
                }
            }
            .padding(.vertical, 7)
            .frame(minHeight: note == nil ? 38 : 48)
            .overlay(alignment: .top) { if hasRule { Rule() } }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isOn ? [.isButton, .isSelected] : .isButton)
    }
}

struct MacRowText: View {
    let title: String
    var note: String?
    var isStrong = false
    var noteLines: Int? = 2

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(title).type(isStrong ? .macRowStrong : .macRow).foregroundStyle(HG.ink)
            if let note, !note.isEmpty {
                Text(note).type(.macNote).foregroundStyle(HG.muted).lineLimit(noteLines)
            }
        }
        .multilineTextAlignment(.leading)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// The quiet line above a group.
struct MacLabel: View {
    let text: String
    var trailing: String?

    init(_ text: String, trailing: String? = nil) {
        self.text = text
        self.trailing = trailing
    }

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(text).accessibilityAddTraits(.isHeader)
            Spacer(minLength: 8)
            if let trailing { Text(trailing) }
        }
        .type(.macNote)
        .foregroundStyle(HG.dim)
    }
}

/// Something that went wrong, in one or two sentences, until it is put away.
struct ProblemLine: View {
    let text: String
    let onClose: () -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(text)
                .type(.macRow)
                .foregroundStyle(HG.bad)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            CloseButton(label: "Put away", action: onClose)
        }
        .accessibilityElement(children: .contain)
    }
}
