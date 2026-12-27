import SwiftUI

extension EnvironmentValues {
    /// A button tells the icon inside it which colour it has at the moment.
    @Entry var iconColor: Color?
    /// And whether it is being pushed down.
    @Entry var iconLie = IconBody.Lie.resting
}

/// One icon, as a view. It says nothing to VoiceOver, so what stands around it has to.
struct IconView: View {
    let icon: Icon
    var size: CGFloat
    /// The colour of the button around it where there is none.
    var color: Color?
    var lie: IconBody.Lie?

    @Environment(\.displayScale) private var scale
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.iconColor) private var surrounding
    @Environment(\.iconLie) private var pushed
    @ScaledMetric(relativeTo: .callout) private var type: CGFloat = 1

    init(_ icon: Icon, size: CGFloat = Sized.icon, color: Color? = nil, lie: IconBody.Lie? = nil) {
        self.icon = icon
        self.size = size
        self.color = color
        self.lie = lie
    }

    var body: some View {
        // Whole points, so that every line still falls on whole pixels.
        let side = (size * min(type, 1.6)).rounded()
        IconPicture(form: .icon(icon), side: side, color: color ?? surrounding ?? HG.muted,
                    lie: contrast == .increased ? .flat : (lie ?? pushed), scale: scale)
    }
}

/// The kept picture of an icon, or of the round body that carries one.
private struct IconPicture: View {
    let form: IconBody.Form
    let side: CGFloat
    let color: Color
    let lie: IconBody.Lie
    let scale: CGFloat

    var body: some View {
        Group {
            if let image = IconBody.image(form, size: side, scale: scale, color: RGB(color), lie: lie) {
                Image(decorative: image, scale: scale.rounded(.up))
            }
        }
        // The picture has room for a shadow around it, which takes no place.
        .frame(width: side, height: side)
    }
}

/// An icon and its word on one line. Where there is no room the icon stands alone.
struct IconLabel: View {
    let icon: Icon?
    let title: String
    var size: CGFloat = Sized.icon
    var showsTitle = true

    var body: some View {
        HStack(spacing: 7) {
            if let icon { IconView(icon, size: size) }
            if showsTitle { Text(title).lineLimit(1) }
        }
    }
}

extension Button where Label == IconLabel {
    /// An icon before its word, where there is room for both.
    init(_ title: String, _ icon: Icon?, size: CGFloat = Sized.iconSmall, action: @escaping () -> Void) {
        self.init(action: action) { IconLabel(icon: icon, title: title, size: size) }
    }
}

/// Something everybody knows from other apps, so an icon says it. The label is its name for
/// VoiceOver, and on the Mac also what appears under the pointer, with its keys.
struct IconButton: View {
    let icon: Icon
    let label: String
    var keys: String?
    var size: CGFloat
    var color: Color?
    var isActive: Bool
    let action: () -> Void

    init(_ icon: Icon, _ label: String, keys: String? = nil, size: CGFloat = Sized.icon, color: Color? = nil,
         isActive: Bool = false, action: @escaping () -> Void) {
        self.icon = icon
        self.label = label
        self.keys = keys
        self.size = size
        self.color = color
        self.isActive = isActive
        self.action = action
    }

    @State private var turns = 0

    var body: some View {
        Button {
            if icon == .refresh { turns += 1 }
            action()
        } label: {
            ChangingIcon(icon: icon, size: size, turns: turns)
        }
        .buttonStyle(.icon(color, isActive: isActive))
        .accessibilityLabel(label)
        .accessibilityAddTraits(isActive ? .isSelected : [])
        .tip(label, keys)
    }
}

/// One icon gives way to the next in the same place. Refreshing turns it round once.
private struct ChangingIcon: View {
    let icon: Icon
    let size: CGFloat
    let turns: Int
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        ZStack {
            IconView(icon, size: size)
                .id(icon)
                .transition(reduceMotion ? .opacity : .scale(scale: 0.7).combined(with: .opacity))
        }
        .animation(.easeOut(duration: 0.16), value: icon)
        .rotationEffect(.degrees(reduceMotion ? 0 : Double(turns) * 360))
        .animation(.easeInOut(duration: 0.6), value: turns)
    }
}

/// Copies something, and shows a check for a moment.
struct CopyButton: View {
    let label: String
    var size = Sized.icon
    var color: Color?
    let copy: () -> Void
    @State private var copies = 0
    @State private var isDone = false

    var body: some View {
        IconButton(isDone ? .check : .copy, isDone ? Copy.Screen.labelCopied : label, size: size, color: isDone ? HG.ink : color) {
            copy()
            copies += 1
        }
        .sensoryFeedback(.success, trigger: copies)
        .task(id: copies) {
            guard copies > 0 else { return }
            isDone = true
            AccessibilityNotification.Announcement(Copy.Screen.labelCopied).post()
            try? await Task.sleep(for: .seconds(1.4))
            if !Task.isCancelled { isDone = false }
        }
    }
}

/// Three dots, or another icon, that open a menu.
struct MoreMenu<Content: View>: View {
    var icon = Icon.more
    var label = Copy.Files.more
    @ViewBuilder let content: Content

    var body: some View {
        Menu { content } label: { IconView(icon).menuName(label) }
            .menuStyle(.button)
            .buttonStyle(.icon())
            .menuIndicator(.hidden)
            .fixedSize()
            .tip(label)
    }
}

/// The system draws menus and takes only pictures for them, so the app's own signs go in as such.
enum MenuIcon {
    @MainActor static func image(_ icon: Icon, size: CGFloat = Sized.icon, color: Color = HG.ink) -> Image? {
        #if os(macOS)
        let scale = NSScreen.main?.backingScaleFactor ?? 2
        return IconBody.image(icon, size: size, scale: scale, color: RGB(color)).map {
            Image(nsImage: NSImage(cgImage: $0, size: NSSize(width: CGFloat($0.width) / scale, height: CGFloat($0.height) / scale)))
        }
        #else
        let scale = UITraitCollection.current.displayScale
        return IconBody.image(icon, size: size, scale: scale, color: RGB(color)).map {
            Image(uiImage: UIImage(cgImage: $0, scale: scale, orientation: .up).withRenderingMode(.alwaysOriginal))
        }
        #endif
    }
}

/// A line of a menu: its sign, then its word.
struct MenuLine: View {
    let title: String
    let icon: Icon
    var color = HG.ink
    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
        Label { Text(title) } icon: { MenuIcon.image(icon, color: isEnabled ? color : HG.dim) }
            .labelStyle(.titleAndIcon)
    }
}

extension Button where Label == MenuLine {
    /// A line of a menu.
    init(_ title: String, sign: Icon, role: ButtonRole? = nil, action: @escaping () -> Void) {
        self.init(role: role, action: action) { MenuLine(title: title, icon: sign, color: role == .destructive ? HG.bad : HG.ink) }
    }
}

extension View {
    /// Icons in here have the colour of the words around them and are pressed together with them.
    /// On a filled button they are set into it.
    func icons(_ color: Color, isPressed: Bool = false, isInset: Bool = false) -> some View {
        environment(\.iconColor, color).environment(\.iconLie, isInset ? .inset : isPressed ? .pressed : .resting)
    }

    /// The drawing stands at the edge of the text above and below, not the place around it that can be pressed.
    func atEdge(_ edge: Edge.Set, of width: CGFloat = Sized.icon) -> some View {
        modifier(AtEdge(edge: edge, width: width))
    }

    /// The name of a menu that is only drawn. It has to be on the drawing itself:
    /// VoiceOver passes by a menu with nothing to read in its label, whatever the menu is called.
    func menuName(_ words: String) -> some View {
        accessibilityElement().accessibilityLabel(words)
    }

    /// The name of something without words, under the pointer. A finger has no such place.
    @ViewBuilder
    func tip(_ words: String, _ keys: String? = nil) -> some View {
        #if os(macOS)
        help(keys.map { $0.isEmpty ? words : "\(words) (\($0))" } ?? words)
        #else
        self
        #endif
    }
}

/// 28 points to click on the Mac, 44 to touch on the phone.
struct IconButtonStyle: ButtonStyle {
    var color: Color?
    var isActive = false
    var side: CGFloat = Sized.iconSide

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.modifier(IconPlace(color: color, isActive: isActive, isPressed: configuration.isPressed, side: side))
    }
}

extension ButtonStyle where Self == IconButtonStyle {
    static func icon(_ color: Color? = nil, isActive: Bool = false, side: CGFloat = Sized.iconSide) -> IconButtonStyle {
        IconButtonStyle(color: color, isActive: isActive, side: side)
    }
}

/// Takes away what the place is wider than the drawing. The drawing grows with large type, the place hardly does.
private struct AtEdge: ViewModifier {
    let edge: Edge.Set
    let width: CGFloat
    @Environment(\.dynamicTypeSize) private var typeSize
    @ScaledMetric(relativeTo: .callout) private var type: CGFloat = 1

    func body(content: Content) -> some View {
        content.padding(edge, -max(0, (IconPlace.least(Sized.iconSide, typeSize) - (width * min(type, 1.6)).rounded()) / 2))
    }
}

/// How an icon that can be pressed behaves. The plate behind it shows only under the pointer, while
/// it is pressed and while what it does is going on. Pressed, the piece sinks to the ground.
struct IconPlace: ViewModifier {
    /// How wide and high the place is at least.
    static func least(_ side: CGFloat, _ typeSize: DynamicTypeSize) -> CGFloat { max(side, typeSize.isAccessibilitySize ? 44 : 0) }

    var color: Color?
    var isActive = false
    var isPressed = false
    var side: CGFloat = Sized.iconSide
    var isRound = false
    @Environment(\.isEnabled) private var isEnabled
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityShowBorders) private var showBorders
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var isOver = false

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: isRound ? side / 2 : Sized.iconCorner, style: isRound ? .circular : .continuous)
        let isDown = isPressed && isEnabled
        let tone = isActive ? HG.accentText : (isOver || isDown) && isEnabled ? HG.ink : (color ?? HG.muted)
        let least = Self.least(side, typeSize)
        content
            .foregroundStyle(tone)
            .icons(tone, isPressed: isDown)
            .offset(y: isDown && !reduceMotion ? 1 : 0)
            .frame(minWidth: least, minHeight: least)
            .background {
                ZStack {
                    if isActive { shape.fill(HG.accentSoft) }
                    shape.fill(HG.ink).opacity(!isEnabled ? 0 : isDown ? 0.12 : isOver ? 0.07 : 0)
                    if showBorders { shape.strokeBorder(tone, lineWidth: 1) }
                }
                .padding(Sized.iconInset)
            }
            .contentShape(Rectangle())
            // In a line of text the drawing stands in the middle of the letters.
            .alignmentGuide(.firstTextBaseline) { $0[VerticalAlignment.center] + Sized.iconBaseline }
            .alignmentGuide(.lastTextBaseline) { $0[VerticalAlignment.center] + Sized.iconBaseline }
            #if os(macOS)
            .contentShape(.focusEffect, shape)
            .onHover { isOver = $0 }
            #else
            .contentShape(.hoverEffect, shape)
            .hoverEffect()
            #endif
            .opacity(isEnabled ? 1 : 0.4)
    }
}

extension Sized {
    #if os(macOS)
    static let icon: CGFloat = 18
    /// Beside a small line of text.
    static let iconSmall: CGFloat = 16
    /// In a row of tabs.
    static let iconTiny: CGFloat = 12
    static let iconSide: CGFloat = 28
    static let iconInset: CGFloat = 0
    static let iconCorner: CGFloat = 7
    /// From the middle of an icon down to the line the letters beside it stand on.
    static let iconBaseline: CGFloat = 4.5
    /// Above and below the line over a piece of code.
    static let codeHead: CGFloat = 4
    /// The round body in a message box.
    static let round: CGFloat = 30
    /// The same in a row of a list.
    static let roundSmall: CGFloat = 24
    #else
    static let icon: CGFloat = 22
    static let iconSmall: CGFloat = 18
    static let iconTiny: CGFloat = 14
    static let iconSide: CGFloat = 44
    static let iconInset: CGFloat = 4
    static let iconCorner: CGFloat = 10
    static let iconBaseline: CGFloat = 5.5
    static let codeHead: CGFloat = 0
    static let round: CGFloat = 36
    static let roundSmall: CGFloat = 32
    #endif
}

// MARK: - Round bodies

/// The one round button of a message box. The arrow is set into it. While somebody works and
/// nothing new is written, the arrow has left and the same body stops them.
struct SendButton: View {
    var does = MessageButton.send
    /// Said instead of what it does.
    var label: String?
    var keys: String?
    /// The filled button of the page. Otherwise the body is dark glass.
    var isFilled = true
    /// The message goes into tonight's plan and not out now.
    var isForTonight = false
    let action: () -> Void

    var body: some View {
        RoundButton(does == .stop ? .stop : isForTonight ? .moon : .send, isForTonight ? Copy.Night.queueForTonight : label ?? does.title, keys: keys, isFilled: isFilled && does != .stop, action: action)
    }
}

struct RoundButton: View {
    let icon: Icon
    let label: String
    var keys: String?
    var size: CGFloat
    var isFilled: Bool
    let action: () -> Void

    init(_ icon: Icon, _ label: String, keys: String? = nil, size: CGFloat = Sized.round, isFilled: Bool = true, action: @escaping () -> Void) {
        self.icon = icon
        self.label = label
        self.keys = keys
        self.size = size
        self.isFilled = isFilled
        self.action = action
    }

    var body: some View {
        Button(action: action) { Color.clear }
            .buttonStyle(RoundStyle(icon: icon, size: size, isFilled: isFilled))
            .fixedSize()
            .accessibilityLabel(label)
            .tip(label, keys)
    }
}

private struct RoundStyle: ButtonStyle {
    let icon: Icon
    let size: CGFloat
    let isFilled: Bool

    func makeBody(configuration: Configuration) -> some View {
        RoundFace(icon: icon, size: size, isFilled: isFilled, isPressed: configuration.isPressed)
    }
}

struct RoundFace: View {
    let icon: Icon
    var size: CGFloat = Sized.round
    let isFilled: Bool
    let isPressed: Bool
    @Environment(\.isEnabled) private var isEnabled
    @Environment(\.displayScale) private var scale
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var isOver = false
    @ScaledMetric(relativeTo: .callout) private var type: CGFloat = 1

    var body: some View {
        let side = (size * min(type, 1.6)).rounded()
        let isLit = isFilled && isEnabled, isDown = isPressed && isEnabled
        let lie: IconBody.Lie = contrast == .increased ? .flat : isDown ? .pressed : .resting
        ZStack {
            IconPicture(form: .disc, side: side, color: HG.glass, lie: lie, scale: scale)
            IconPicture(form: .disc, side: side, color: HG.accent, lie: lie, scale: scale).opacity(isLit ? 1 : 0)
            ZStack {
                IconView(icon, size: size * (icon == .send ? 0.66 : 0.6),
                         color: isLit ? HG.onAccent : isEnabled ? HG.ink : HG.dim, lie: isLit ? .inset : .resting)
                    .id(icon)
                    .transition(change(side))
            }
            .frame(width: side, height: side)
            .clipShape(Circle())
            Circle().fill(HG.ink).opacity(isOver && isEnabled && !isDown ? 0.10 : 0)
        }
        .frame(width: side, height: side)
        .offset(y: isDown && !reduceMotion ? 1 : 0)
        .animation(.easeOut(duration: 0.16), value: isLit)
        .animation(reduceMotion ? .easeOut(duration: 0.16) : .spring(response: 0.28, dampingFraction: 1), value: icon)
        .frame(minWidth: max(side, Sized.iconSide), minHeight: max(side, Sized.iconSide))
        .contentShape(Rectangle())
        #if os(macOS)
        .contentShape(.focusEffect, Circle())
        .onHover { isOver = $0 }
        #endif
    }

    /// The arrow leaves upwards, and the next one comes from below. Everything else grows in its place.
    private func change(_ side: CGFloat) -> AnyTransition {
        guard !reduceMotion else { return .opacity }
        guard icon == .send else { return .scale(scale: 0.5).combined(with: .opacity) }
        return .asymmetric(insertion: .offset(y: side * 0.7).combined(with: .opacity),
                           removal: .offset(y: -side * 0.8).combined(with: .opacity))
    }
}

extension HG {
    /// The body of a round button that is not the filled one.
    static var glass: Color {
        let palette = ColorStore.shared.palette
        return palette.raised.mixed(with: palette.ink, 0.12).color
    }
}

/// The microphone, or what one hears of it where the sound itself is sent. While it listens, a fine
/// ring around it follows the voice.
struct MicView: View {
    var records = false
    var isListening = false

    var body: some View {
        IconView(records ? .wave : .dictate)
            .background { if isListening { VoiceRing() } }
    }
}

private struct VoiceRing: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    private var level: VoiceLevel { .shared }

    var body: some View {
        let still = Sized.iconSide - 2 * Sized.iconInset
        let reach = reduceMotion ? 0 : level.value * 9
        Circle()
            .strokeBorder(HG.accentText, lineWidth: 1)
            .opacity(0.45 + 0.4 * level.value)
            .frame(width: still + 2 + reach, height: still + 2 + reach)
            .fixedSize()
            .animation(.easeOut(duration: 0.14), value: level.value)
            .onDisappear { level.rest() }
    }
}

/// Takes away the thing it sits on, a picture for instance.
struct RemoveMark: View {
    var body: some View {
        ZStack {
            IconPicture(form: .disc, side: Self.side, color: HG.glass, lie: .resting, scale: scale)
            IconView(.close, size: Self.side * 0.6, color: HG.ink)
        }
        .frame(width: Self.side, height: Self.side)
    }

    @Environment(\.displayScale) private var scale
    #if os(macOS)
    static let side: CGFloat = 20
    #else
    static let side: CGFloat = 24
    #endif
}
