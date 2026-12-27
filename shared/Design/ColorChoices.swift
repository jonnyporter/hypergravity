import SwiftUI

/// A small sample of the app in the colors being chosen: the black hole, the two buttons and a
/// few changed lines. The lines run from edge to edge, so give it the full width.
struct ColorPreview: View {
    var side: CGFloat = Space.side

    // Four real lines, so that both kinds and the text around them can be judged.
    private static let sample = FileDiff("""
    @@ -64,2 +64,3 @@
     def parse_row(row, name):
    -  day = row["date"]
    +  day = row.get("date")
    +  if not day:
    """)
    private static let share = MemoryShare(total: 4, model: 2, free: 1)

    var body: some View {
        VStack(spacing: 14) {
            HStack(spacing: 20) {
                MemoryHole(share: Self.share, size: 92, gap: 3)
                ButtonPair(spacing: 20) {
                    Button(Copy.Screen.labelAllow) {}.buttonStyle(.pill(height: 44))
                    Button(Copy.Screen.labelDeny) {}.buttonStyle(.pill(.outlined, height: 44))
                }
            }
            .padding(.horizontal, side)
            DiffLines(places: Self.sample.places)
                .padding(.vertical, 8)
                .background(HG.code)
                .overlay(alignment: .top) { Rule() }
                .overlay(alignment: .bottom) { Rule() }
        }
        .allowsHitTesting(false)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Copy.Screen.labelColorPreview)
    }
}

/// Accent, background, black hole and changed lines. Every choice takes effect at once,
/// everywhere in the app.
struct ColorChoices: View {
    @Bindable var store = ColorStore.shared

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            AppIconRow().padding(.bottom, 18)
            accent
            background.padding(.top, 14)
            hole.padding(.top, 22)
            EditorThemeButton(store: store).padding(.top, 16)
            lines.padding(.top, 12)
            if store.settings.adjustsCustomContrast {
                Text(Copy.Screen.contrastNote)
                    .type(.label).foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 8)
            }
        }
    }

    // MARK: - Accent

    private var accent: some View {
        VStack(alignment: .leading, spacing: 6) {
            ChoiceTitle(Copy.Screen.labelAccent, value: store.settings.accent.name)
            HStack(spacing: 0) {
                ForEach(ColorSettings.Accent.allCases) { choice in
                    if choice != .indigo { Spacer(minLength: 0) }
                    Swatch(
                        name: choice.name,
                        color: choice.preset ?? (store.settings.accent == .own ? store.settings.ownAccent : nil),
                        isOn: store.settings.accent == choice
                    ) { store.settings.accent = choice }
                }
            }
            .padding(.horizontal, -7)
            .frame(maxWidth: 420, alignment: .leading)
            if store.settings.accent == .own {
                OwnColorRow(title: Copy.Screen.labelCustomAccent, color: $store.settings.ownAccent)
            }
        }
    }

    // MARK: - Background

    private var background: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 12) {
                backgroundTitle
                Spacer(minLength: 0)
                backgroundSwatches
            }
            VStack(alignment: .leading, spacing: 6) {
                backgroundTitle
                backgroundSwatches.padding(.leading, -7)
            }
        }
    }

    private var backgroundTitle: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(Copy.Screen.labelBackground).type(.row).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
            Text(store.settings.editorBackground == nil ? store.settings.background.name : Copy.List.editorTheme).type(.label).foregroundStyle(HG.muted)
        }
        .fixedSize()
    }

    private var backgroundSwatches: some View {
        HStack(spacing: 0) {
            ForEach(ColorSettings.Background.allCases) { choice in
                Swatch(
                    name: choice.name,
                    color: choice.surface,
                    isOutlined: true,
                    isOn: store.settings.editorBackground == nil && store.settings.background == choice
                ) {
                    store.settings.editorBackground = nil
                    store.settings.editorForeground = nil
                    store.settings.background = choice
                }
            }
        }
        .padding(.trailing, -7)
    }

    // MARK: - Black hole

    private var hole: some View {
        VStack(alignment: .leading, spacing: 0) {
            ChoiceTitle(Copy.Screen.labelBlackHole, value: store.settings.holeName)
            WarmthSlider(value: $store.settings.holeBlueness, spoken: store.settings.holeName)
        }
    }

    // MARK: - Changed lines

    private var lines: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Screen.labelChangedLines)
                .type(.row)
                .foregroundStyle(HG.ink)
                .padding(.bottom, 8)
                .accessibilityAddTraits(.isHeader)
            ForEach(ColorSettings.ChangedLines.allCases) { choice in
                let isOn = store.settings.changedLines == choice
                Button { store.settings.changedLines = choice } label: {
                    HStack(spacing: 14) {
                        ChoiceMark(isOn: isOn)
                        RowText(title: name(choice), note: choice.note)
                        LineDots(choice: choice, settings: store.settings)
                    }
                    .padding(.vertical, 4)
                    .frame(minHeight: 46)
                    .overlay(alignment: .top) { Rule() }
                }
                .buttonStyle(.row)
                .accessibilityElement(children: .combine)
                .accessibilityHint(choice.note ?? "")
                .accessibilityAddTraits(isOn ? [.isButton, .isSelected] : .isButton)
            }
            if store.settings.changedLines == .own {
                OwnColorRow(title: Copy.Screen.labelAddedLines, color: $store.settings.ownAdded)
                OwnColorRow(title: Copy.Screen.labelRemovedLines, color: $store.settings.ownRemoved)
            }
        }
    }

    private func name(_ choice: ColorSettings.ChangedLines) -> String {
        switch choice {
        case .greenAndRed: return Copy.Screen.labelGreenAndRed
        case .blueAndOrange: return Copy.Screen.labelBlueAndOrange
        case .app:
            let accent = store.settings.accent
            return Copy.Screen.labelAnd("\(accent == .own ? Copy.Screen.labelCustomAccent : accent.name)", "\(store.palette.badName)")
        case .own: return Copy.Screen.labelCustom
        }
    }
}

/// Goes back to how the app looked at first. There is nothing to undo while it does.
struct OriginalColorsButton: View {
    @Bindable var store = ColorStore.shared

    var body: some View {
        Button(Copy.Screen.labelResetColors) { store.reset() }
            .buttonStyle(.quiet())
            .disabled(store.settings == .original)
    }
}

// MARK: - Parts

private struct ChoiceTitle: View {
    let title: String
    let value: String

    init(_ title: String, value: String) {
        self.title = title
        self.value = value
    }

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(title).type(.row).foregroundStyle(HG.ink)
            Spacer(minLength: 0)
            Text(value).type(.label).foregroundStyle(HG.muted)
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }
}

/// A round sample of a color. Without one it shows a plus.
private struct Swatch: View {
    let name: String
    let color: RGB?
    var isOutlined = false
    let isOn: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            ZStack {
                Circle().strokeBorder(isOn ? HG.ink : .clear, lineWidth: 2).frame(width: 40, height: 40)
                Circle()
                    .fill(color?.color ?? .clear)
                    .overlay {
                        if isOutlined || color == nil { Circle().strokeBorder(HG.dim, lineWidth: 1) }
                    }
                    .frame(width: 30, height: 30)
                if color == nil { SmallPlus() }
            }
            .frame(width: 44, height: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .accessibilityLabel(name)
        .accessibilityAddTraits(isOn ? .isSelected : [])
    }
}

private struct SmallPlus: View {
    var body: some View {
        Path { path in
            path.move(to: CGPoint(x: 5, y: 0))
            path.addLine(to: CGPoint(x: 5, y: 10))
            path.move(to: CGPoint(x: 0, y: 5))
            path.addLine(to: CGPoint(x: 10, y: 5))
        }
        .stroke(HG.ink, lineWidth: 1.6)
        .frame(width: 10, height: 10)
        .accessibilityHidden(true)
    }
}

/// The two sign colors a choice stands for.
private struct LineDots: View {
    let choice: ColorSettings.ChangedLines
    let settings: ColorSettings

    var body: some View {
        Group {
            if choice == .own, settings.changedLines != .own {
                SmallPlus()
            } else {
                let palette = Palette(with(choice))
                HStack(spacing: 5) {
                    Circle().fill(palette.added.sign.color).frame(width: 14, height: 14)
                    Circle().fill(palette.removed.sign.color).frame(width: 14, height: 14)
                }
            }
        }
        .accessibilityHidden(true)
    }

    private func with(_ choice: ColorSettings.ChangedLines) -> ColorSettings {
        var settings = settings
        settings.changedLines = choice
        return settings
    }
}

/// Opens the system's own color picker.
private struct OwnColorRow: View {
    let title: String
    @Binding var color: RGB

    var body: some View {
        ColorPicker(
            selection: Binding(get: { color.color }, set: { color = RGB($0) }),
            supportsOpacity: false
        ) {
            Text(title).type(.row).foregroundStyle(HG.ink)
        }
        .frame(minHeight: 46)
        .overlay(alignment: .top) { Rule() }
    }
}

/// From a warm black hole over white to blue.
private struct WarmthSlider: View {
    @Binding var value: Double
    let spoken: String

    private let knob: CGFloat = 24
    @State private var isDragging = false
    @State private var isIgnored = false

    var body: some View {
        GeometryReader { proxy in
            let range = max(proxy.size.width - knob, 1)
            ZStack(alignment: .leading) {
                Capsule()
                    .fill(LinearGradient(
                        colors: [RGB(0xe0914a).color, RGB(0xf3ece2).color, RGB(0x8fb4ff).color],
                        startPoint: .leading,
                        endPoint: .trailing
                    ))
                    .frame(height: 4)
                Circle()
                    .fill(HG.ink)
                    .frame(width: knob, height: knob)
                    .offset(x: range * value)
            }
            .frame(maxHeight: .infinity)
            .contentShape(Rectangle())
            .gesture(
                DragGesture(minimumDistance: 4)
                    .onChanged { drag in
                        // Up or down first means the page is meant, not the slider.
                        if !isDragging, !isIgnored {
                            isIgnored = abs(drag.translation.height) > abs(drag.translation.width)
                            isDragging = !isIgnored
                        }
                        if isDragging { set(drag.location.x, range) }
                    }
                    .onEnded { _ in
                        isDragging = false
                        isIgnored = false
                    }
            )
            .simultaneousGesture(SpatialTapGesture().onEnded { set($0.location.x, range) })
        }
        .frame(height: 44)
        .accessibilityRepresentation {
            Slider(value: $value, in: 0...1, step: 0.1) { Text(Copy.Screen.labelBlackHoleColor) }
                .accessibilityValue(spoken)
        }
    }

    private func set(_ x: CGFloat, _ range: CGFloat) {
        let position = min(max((x - knob / 2) / range, 0), 1)
        // The warm end is easy to come back to.
        value = position < 0.02 ? 0 : (position * 100).rounded() / 100
    }
}

private extension ColorSettings.Background {
    var surface: RGB {
        var settings = ColorSettings()
        settings.background = self
        return Palette(settings).background
    }
}
