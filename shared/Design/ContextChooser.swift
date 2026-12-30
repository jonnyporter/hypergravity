#if os(macOS)
import AppKit
#elseif canImport(UIKit)
import UIKit
#endif
import Observation
import SwiftUI

/// Decisions and transient editing state for `ContextChooser`, kept out of SwiftUI views so
/// every interaction can be tested directly.
@Observable
final class ContextChooserModel {
    enum Action: Equatable, Sendable {
        case automatic
        case button(Int)
        case drag(Double)
        case endDrag(committed: Bool)
        case commitField
        case step(Int)
    }

    private static let sliderMinimumEnd = 16_384
    private static let gibibyte = 1_073_741_824.0

    /// Text currently in the mono field. Empty while showing automatic so typing starts clean.
    var fieldText: String
    /// Value while dragging the slider. `nil` at rest so the binding updates only on release.
    private(set) var draftTokens: Int?
    /// Set when the person asked for more than this Mac can fit with this model.
    private(set) var askedTooLong = false
    /// `true` while the mono field has keyboard focus.
    private(set) var isEditing = false
    /// Incremented only on direct tap/step choices so dragging and external updates never fire
    /// button haptics.
    private(set) var tapFeedbackCount = 0
    /// Incremented only when a slider drag ends with a commit, not when scrolling cancels it.
    private(set) var dragEndFeedbackCount = 0

    @ObservationIgnored private var editStart: String?
    @ObservationIgnored private var lastBounds: (most: Int?, possible: Int?)?

    init(context: Int = 0, scale: ContextScale = ContextScale()) {
        fieldText = Self.editableText(for: context)
        lastBounds = (most: scale.most, possible: scale.possible)
    }

    var isDragging: Bool { draftTokens != nil }

    /// The token count shown right now: live drag value, or the committed context.
    func displayed(context: Int) -> Int {
        draftTokens ?? context
    }

    /// Below 16K there is not enough range for a slider.
    static func showsSlider(for scale: ContextScale) -> Bool {
        scale.end >= sliderMinimumEnd
    }

    /// Minimum height of the mono length field: 44 pt for touch on iPhone, 26 pt on Mac.
    static func fieldMinHeight(for device: AgentInfo.Device = .this) -> CGFloat {
        device == .mac ? 26 : 44
    }

    /// Minimum width of a quick button: 44 pt for touch on iPhone, unconstrained on Mac.
    static func buttonMinWidth(for device: AgentInfo.Device = .this) -> CGFloat {
        device == .mac ? 0 : 44
    }

    /// Widths for one horizontal row of quick buttons, or `nil` when they should stack vertically
    /// so nothing shrinks past `minScale` or gets narrower than `minWidth`.
    static func buttonWidths(
        _ needs: [CGFloat],
        in room: CGFloat,
        minWidth: CGFloat = buttonMinWidth(),
        minScale: CGFloat = 0.82
    ) -> [CGFloat]? {
        guard !needs.isEmpty else { return [] }
        guard room > 0 else { return nil }
        let count = CGFloat(needs.count)
        let floors = needs.map { max($0, minWidth) }
        let total = floors.reduce(0, +)
        if total <= room {
            let share = room / count
            if floors.allSatisfy({ $0 <= share }) {
                return Array(repeating: share, count: needs.count)
            }
            let beside = (room - total) / count
            return floors.map { $0 + beside }
        }
        // Keep one row when gentle scaling leaves every label legible and at least `minWidth`.
        let scaled = needs.map { max($0 * minScale, minWidth) }
        let scaledTotal = scaled.reduce(0, +)
        guard scaledTotal <= room else { return nil }
        let spare = room - scaledTotal
        let unmet = zip(floors, scaled).map { max(0, $0 - $1) }
        let unmetTotal = unmet.reduce(0, +)
        guard unmetTotal > 0 else {
            let beside = spare / count
            return scaled.map { $0 + beside }
        }
        return zip(scaled, unmet).map { base, gap in
            base + spare * (gap / unmetTotal)
        }
    }

    /// Plain length wording for buttons and sheets: "256K", or "automatic" for 0.
    static func lengthText(for tokens: Int, locale: Locale = .current) -> String {
        tokens > 0 ? ContextScale.label(tokens, locale: locale) : Copy.Length.automatic.lowercased()
    }

    /// `true` only when a touch drag begins sideways rather than vertically or in place.
    static func isHorizontalSlide(translation: CGPoint, velocity: CGPoint) -> Bool {
        let dx = abs(translation.x)
        let dy = abs(translation.y)
        if dx > 0 || dy > 0 {
            return dx > dy
        }
        return abs(velocity.x) > abs(velocity.y)
    }

    /// `true` when this Mac's memory caps the model below its own limit.
    static func isCappedByMac(_ scale: ContextScale) -> Bool {
        guard let possible = scale.possible else { return false }
        return possible < scale.end
    }

    /// Position of the cap mark along the slider (0...1), or `nil` when the full scale fits.
    static func capPlace(for scale: ContextScale) -> Double? {
        guard isCappedByMac(scale), let possible = scale.possible else { return nil }
        return scale.place(of: possible)
    }

    /// Note below the Automatic row when the automatic length for this model is known.
    static func automaticNote(for scale: ContextScale) -> String? {
        scale.automatic.map { Copy.Length.automaticNote(ContextScale.label($0)) }
    }

    /// Formatted GB string for `tokens`, matching how memory is written elsewhere in the app.
    static func memoryText(for tokens: Int, scale: ContextScale) -> String? {
        guard let bytes = scale.bytes(for: tokens) else { return nil }
        return MemoryWords.gigabytes(Double(bytes) / gibibyte)
    }

    /// Whether a loaded model's length differs from what is chosen, so a Reload button should show.
    static func needsReload(
        chosen: Int,
        loaded: Int?,
        automatic: Int?,
        most: Int?,
        lastRequested: Int? = nil,
        changedHere: Bool = false
    ) -> Bool {
        if let loaded, loaded > 0 {
            if chosen == 0 {
                if let automatic, automatic > 0 { return loaded != automatic }
                if let lastRequested { return lastRequested != 0 }
                return changedHere
            }
            let target = most.map { $0 > 0 ? min(chosen, $0) : chosen } ?? chosen
            return loaded != target
        }
        if let lastRequested { return lastRequested != chosen }
        return changedHere
    }

    /// Whether an explicit reload must unload first so `LocalModels._has` does not treat a shorter
    /// length or automatic (0) as already satisfied and skip the reload.
    static func shouldUnloadBeforeReload(chosen: Int, loaded: Int?, most: Int?) -> Bool {
        guard let loaded, loaded > 0 else { return false }
        if chosen == 0 { return true }
        let target = most.map { $0 > 0 ? min(chosen, $0) : chosen } ?? chosen
        return loaded >= target
    }

    /// Placeholder shown when `fieldText` is empty (automatic).
    func fieldPlaceholder(context: Int, scale: ContextScale) -> String {
        let shown = displayed(context: context)
        if shown > 0 { return ContextScale.label(shown) }
        return scale.automatic.map { ContextScale.label($0) } ?? Copy.Length.automaticShort
    }

    /// What the person sees in the mono field right now.
    func visibleFieldText(context: Int, scale: ContextScale) -> String {
        fieldText.isEmpty ? fieldPlaceholder(context: context, scale: scale) : fieldText
    }

    /// Which quick button is lit, or `nil` when automatic or another length is active.
    func selectedChoice(context: Int, scale: ContextScale) -> Int? {
        let shown = displayed(context: context)
        guard shown > 0, scale.choices.contains(shown) else { return nil }
        return shown
    }

    /// Handle position along the slider (0...1), never going past `possible`.
    func handlePlace(context: Int, scale: ContextScale) -> Double {
        let raw = scale.place(of: displayed(context: context))
        guard let cap = Self.capPlace(for: scale) else { return raw }
        return min(raw, cap)
    }

    /// One quiet line below the slider, or `nil` when nothing is known.
    func note(context: Int, scale: ContextScale, device: AgentInfo.Device = .this) -> String? {
        let shown = displayed(context: context)
        if Self.isCappedByMac(scale), let possible = scale.possible,
           askedTooLong || (draftTokens == nil && !scale.fits(shown)) {
            return Copy.Length.mostPossible(ContextScale.label(possible), on: device)
        }
        let memory = Self.memoryText(for: shown, scale: scale)
        // Distinguish a model that reports no limit from an empty scale where nothing is known.
        let namesNoLimit = scale.most == nil && (scale.possible != nil || scale.automatic != nil || !scale.memory.isEmpty)
        switch (memory, namesNoLimit) {
        case let (gb?, false): return Copy.Length.memoryWhenFull(gb)
        case let (gb?, true): return "\(Copy.Length.memoryWhenFull(gb)) \(Copy.Length.noLimit)"
        case (nil, true): return Copy.Length.noLimit
        case (nil, false): return nil
        }
    }

    /// VoiceOver value for the slider: length and memory when known, never a percentage.
    func spokenValue(context: Int, scale: ContextScale) -> String {
        let shown = displayed(context: context)
        let length: String
        if shown == 0 {
            length = scale.automatic.map { "\(Copy.Length.automatic), \(ContextScale.label($0))" } ?? Copy.Length.automatic
        } else {
            length = ContextScale.label(shown)
        }
        return Copy.Length.spoken(length, memory: Self.memoryText(for: shown, scale: scale))
    }

    // MARK: - Actions

    /// Routes every user action through one path so tests cover the exact commit behavior of the view.
    func perform(_ action: Action, current: Int, scale: ContextScale, commit: (Int) -> Void) {
        switch action {
        case .automatic:
            let next = chooseAutomatic()
            if next != current {
                tapFeedbackCount += 1
                commit(next)
            }
        case let .button(choice):
            let wasTooLong = askedTooLong
            let next = chooseButton(choice, scale: scale)
            if next != current || askedTooLong != wasTooLong {
                tapFeedbackCount += 1
            }
            if next != current { commit(next) }
        case let .drag(position):
            drag(to: position, scale: scale)
        case let .endDrag(committed):
            let wasDragging = isDragging
            let next = endDrag(committed: committed, current: current, scale: scale)
            if committed {
                if wasDragging { dragEndFeedbackCount += 1 }
                if next != current { commit(next) }
            }
        case .commitField:
            let next = commitField(current: current, scale: scale)
            if next != current { commit(next) }
        case let .step(delta):
            let next = step(by: delta, current: current, scale: scale)
            if next != current {
                tapFeedbackCount += 1
                commit(next)
            }
        }
    }

    /// Keeps field text and cap notice aligned when `context` or `scale` changes externally.
    func sync(context: Int, scale: ContextScale) {
        let bounds = (most: scale.most, possible: scale.possible)
        if let last = lastBounds, last.most != bounds.most || last.possible != bounds.possible {
            askedTooLong = false
            draftTokens = nil
        }
        lastBounds = bounds
        if context != scale.possible {
            askedTooLong = false
        }
        if !isEditing && !isDragging {
            fieldText = Self.editableText(for: context)
        }
    }

    func beginEditing(context: Int) {
        guard !isEditing else { return }
        fieldText = Self.editableText(for: context)
        editStart = fieldText
        isEditing = true
    }

    func cancelEditing(context: Int) {
        isEditing = false
        editStart = nil
        fieldText = Self.editableText(for: context)
    }

    /// Parses typed input, settles it onto `scale`, and returns the resulting length.
    /// Unreadable input restores the previous length.
    @discardableResult
    func commitField(current: Int, scale: ContextScale) -> Int {
        let start = editStart
        isEditing = false
        editStart = nil
        if let start, fieldText == start {
            fieldText = Self.editableText(for: current)
            return current
        }
        guard let parsed = ContextScale.read(fieldText) else {
            fieldText = Self.editableText(for: current)
            return current
        }
        let settled = scale.settled(parsed)
        askedTooLong = Self.isCappedByMac(scale) && !scale.fits(parsed)
        fieldText = Self.editableText(for: settled)
        return settled
    }

    /// Choosing Automatic sets context to 0.
    @discardableResult
    func chooseAutomatic() -> Int {
        isEditing = false
        editStart = nil
        draftTokens = nil
        askedTooLong = false
        fieldText = ""
        return 0
    }

    /// Tapping a quick button takes `choice` if it fits, or `possible` with the cap note if not.
    @discardableResult
    func chooseButton(_ choice: Int, scale: ContextScale) -> Int {
        isEditing = false
        editStart = nil
        draftTokens = nil
        let settled = scale.settled(choice)
        askedTooLong = Self.isCappedByMac(scale) && !scale.fits(choice)
        fieldText = Self.editableText(for: settled)
        return settled
    }

    /// Updates live preview while dragging; never commits to the binding.
    func drag(to position: Double, scale: ContextScale) {
        isEditing = false
        editStart = nil
        askedTooLong = false
        let tokens = scale.tokens(at: position)
        draftTokens = tokens
        fieldText = Self.editableText(for: tokens)
    }

    /// Finishes a drag and returns the value to commit, or `current` if cancelled.
    @discardableResult
    func endDrag(committed: Bool, current: Int, scale: ContextScale) -> Int {
        let target = committed ? (draftTokens ?? current) : current
        draftTokens = nil
        fieldText = Self.editableText(for: target)
        return target
    }

    /// Moves by one slider stop for Mac arrow keys and VoiceOver adjustable actions.
    @discardableResult
    func step(by delta: Int, current: Int, scale: ContextScale) -> Int {
        let stops = scale.stops
        guard !stops.isEmpty, delta != 0 else { return current }
        let base = current == 0 ? (scale.automatic ?? stops[0]) : current
        let next: Int
        if delta > 0 {
            next = stops.first { $0 > base } ?? current
        } else if base > stops.last! {
            // The handle is clamped at the cap, so stepping down moves to the stop before it.
            next = stops.count >= 2 ? stops[stops.count - 2] : stops[0]
        } else {
            next = stops.last { $0 < base } ?? current
        }
        guard next != current else { return current }
        isEditing = false
        editStart = nil
        draftTokens = nil
        askedTooLong = false
        fieldText = Self.editableText(for: next)
        return next
    }

    private static func editableText(for tokens: Int) -> String {
        tokens > 0 ? ContextScale.label(tokens) : ""
    }
}

/// Lets a person choose a conversation length by automatic mode, quick buttons, slider, or typing.
struct ContextChooser: View {
    @Binding var context: Int
    let scale: ContextScale

    @State private var model: ContextChooserModel
    @Environment(\.dynamicTypeSize) private var typeSize

    #if os(macOS)
    @Environment(\.lengthFieldArea) private var inheritedArea
    @State private var ownArea = LengthFieldArea()
    @State private var isMacFieldFocused = false
    @State private var macFocusRequest = 0
    @State private var macResignRequest = 0
    @ScaledMetric(relativeTo: .footnote) private var scaledFieldWidth: CGFloat = 96
    @ScaledMetric(relativeTo: .footnote) private var scaledFieldFontSize: CGFloat = TypeStyle.macMono.size
    private static let fieldHorizontalPadding: CGFloat = 8
    private static let fieldVerticalPadding: CGFloat = 4
    private static let markSize: CGFloat = 14
    private static let rowSpacing: CGFloat = 12
    private static let rowMinHeight: CGFloat = 36
    #else
    @FocusState private var isFieldFocused: Bool
    @ScaledMetric(relativeTo: .footnote) private var scaledFieldWidth: CGFloat = 112
    private static let fieldFont = TypeStyle.mono
    private static let fieldHorizontalPadding: CGFloat = 10
    private static let fieldVerticalPadding: CGFloat = 10
    private static let markSize: CGFloat = 18
    private static let rowSpacing: CGFloat = 14
    private static let rowMinHeight: CGFloat = 44
    #endif

    private static let fieldMinHeight = ContextChooserModel.fieldMinHeight()

    init(context: Binding<Int>, scale: ContextScale) {
        _context = context
        self.scale = scale
        _model = State(initialValue: ContextChooserModel(context: context.wrappedValue, scale: scale))
    }

    var body: some View {
        let displayed = model.displayed(context: context)
        let isAutomatic = displayed == 0
        let note = model.note(context: context, scale: scale)

        let stack = VStack(alignment: .leading, spacing: 10) {
            header
            automaticRow(isOn: isAutomatic)
                .ignoresLengthFieldCommitOnMac()
            ContextButtons(
                choices: scale.choices,
                selected: model.selectedChoice(context: context, scale: scale),
                scale: scale
            ) { choice in
                clearFocus()
                run(.button(choice))
            }
            .ignoresLengthFieldCommitOnMac()
            if ContextChooserModel.showsSlider(for: scale) {
                ContextSlider(
                    scale: scale,
                    handlePlace: model.handlePlace(context: context, scale: scale),
                    isDragging: model.isDragging,
                    spokenValue: model.spokenValue(context: context, scale: scale),
                    onDrag: { position in
                        clearFocus()
                        run(.drag(position))
                    },
                    onEnd: { committed in
                        run(.endDrag(committed: committed))
                    },
                    onStep: { delta in
                        clearFocus()
                        run(.step(delta))
                    }
                )
                .ignoresLengthFieldCommitOnMac()
            }
            if let note {
                Text(note)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .sensoryFeedback(.selection, trigger: model.tapFeedbackCount)
        .sensoryFeedback(trigger: model.draftTokens) { old, new in
            new == nil || old == new ? nil : .selection
        }
        .sensoryFeedback(.impact(weight: .light), trigger: model.dragEndFeedbackCount)
        .onChange(of: context) { _, new in model.sync(context: new, scale: scale) }
        .onChange(of: scale) { _, new in model.sync(context: context, scale: new) }
        .onDisappear {
            if model.isEditing { run(.commitField) }
        }

        #if os(macOS)
        stack.environment(\.lengthFieldArea, inheritedArea ?? ownArea)
        #else
        stack.onChange(of: isFieldFocused) { _, focused in
            if focused {
                model.beginEditing(context: context)
            } else if model.isEditing {
                run(.commitField)
            }
        }
        #endif
    }

    @ViewBuilder
    private var header: some View {
        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 6) {
                titleLabel
                lengthField
            }
        } else {
            HStack(alignment: .center, spacing: 12) {
                titleLabel
                Spacer(minLength: 8)
                lengthField
            }
        }
    }

    private var titleLabel: some View {
        Text(Copy.Length.title)
            .type(Sized.note)
            .foregroundStyle(HG.dim)
            .accessibilityAddTraits(.isHeader)
    }

    private var lengthField: some View {
        @Bindable var model = model
        let placeholder = model.fieldPlaceholder(context: context, scale: scale)
        let isAccessible = typeSize.isAccessibilitySize

        #if os(macOS)
        let area = inheritedArea ?? ownArea
        return MacLengthField(
            text: $model.fieldText,
            placeholder: placeholder,
            isEditing: { model.isEditing },
            fontSize: scaledFieldFontSize,
            alignment: isAccessible ? .left : .right,
            focusRequest: macFocusRequest,
            resignRequest: macResignRequest,
            ignoredArea: area,
            onBeginEditing: { model.beginEditing(context: context) },
            onCommit: { live in
                model.fieldText = live
                run(.commitField)
                return model.fieldText
            },
            onCancel: {
                model.cancelEditing(context: context)
                return model.fieldText
            },
            onFocusChange: { focused in
                if isMacFieldFocused != focused { isMacFieldFocused = focused }
            }
        )
        .padding(.horizontal, Self.fieldHorizontalPadding)
        .padding(.vertical, Self.fieldVerticalPadding)
        .frame(
            minWidth: isAccessible ? nil : scaledFieldWidth,
            maxWidth: isAccessible ? .infinity : scaledFieldWidth,
            minHeight: Self.fieldMinHeight
        )
        .background {
            RoundedRectangle(cornerRadius: 7)
                .fill(HG.raised)
                .onTapGesture { macFocusRequest += 1 }
        }
        .overlay {
            RoundedRectangle(cornerRadius: 7)
                .strokeBorder(isMacFieldFocused ? HG.accent : HG.rule, lineWidth: 1)
                .allowsHitTesting(false)
        }
        #else
        return TextField("", text: $model.fieldText, prompt: Text(placeholder).foregroundStyle(HG.muted))
            .textFieldStyle(.plain)
            .type(Self.fieldFont)
            .foregroundStyle(HG.ink)
            .multilineTextAlignment(isAccessible ? .leading : .trailing)
            .autocorrectionDisabled()
            .keyboardType(.numbersAndPunctuation)
            .textInputAutocapitalization(.never)
            .submitLabel(.done)
            .focused($isFieldFocused)
            .padding(.horizontal, Self.fieldHorizontalPadding)
            .padding(.vertical, Self.fieldVerticalPadding)
            .frame(
                minWidth: isAccessible ? nil : scaledFieldWidth,
                maxWidth: isAccessible ? .infinity : scaledFieldWidth,
                minHeight: Self.fieldMinHeight
            )
            .background {
                RoundedRectangle(cornerRadius: 7)
                    .fill(HG.raised)
                    .onTapGesture { isFieldFocused = true }
            }
            .overlay {
                RoundedRectangle(cornerRadius: 7)
                    .strokeBorder(isFieldFocused ? HG.accent : HG.rule, lineWidth: 1)
                    .allowsHitTesting(false)
            }
            .keepsKeyboard()
            .onSubmit {
                run(.commitField)
                isFieldFocused = false
            }
            .accessibilityLabel(Copy.Length.title)
        #endif
    }

    private func automaticRow(isOn: Bool) -> some View {
        let note = ContextChooserModel.automaticNote(for: scale)
        return Button {
            clearFocus()
            run(.automatic)
        } label: {
            HStack(spacing: Self.rowSpacing) {
                ChoiceMark(isOn: isOn, size: Self.markSize)
                VStack(alignment: .leading, spacing: 1) {
                    Text(Copy.Length.automatic)
                        .type(isOn ? Sized.strong : Sized.row)
                        .foregroundStyle(HG.ink)
                    if let note {
                        Text(note)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                }
                .multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.vertical, 4)
            .frame(minHeight: Self.rowMinHeight)
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isOn ? [.isButton, .isSelected] : .isButton)
    }

    private func clearFocus() {
        #if os(macOS)
        isMacFieldFocused = false
        macResignRequest += 1
        #else
        isFieldFocused = false
        #endif
    }

    private func run(_ action: ContextChooserModel.Action) {
        model.perform(action, current: context, scale: scale) { context = $0 }
    }
}

/// Quick round-number buttons that keep touch width at least 44 pt on iPhone, dimming choices
/// above what fits on this Mac.
private struct ContextButtons: View {
    let choices: [Int]
    let selected: Int?
    let scale: ContextScale
    let onChoose: (Int) -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        ContextButtonsLayout(stacked: typeSize.isAccessibilitySize) {
            ForEach(choices, id: \.self) { option in
                let isOn = option == selected
                let fits = scale.fits(option)
                Button { onChoose(option) } label: {
                    Text(ContextScale.label(option))
                        .type(.mono)
                        .lineLimit(1)
                        .minimumScaleFactor(0.75)
                        .foregroundStyle(isOn ? HG.ink : (fits ? HG.muted : HG.dim))
                        .opacity(fits || isOn ? 1 : 0.55)
                        .padding(.horizontal, 4)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .background {
                            if isOn { RoundedRectangle(cornerRadius: 10).fill(HG.accentSoft) }
                        }
                        .contentShape(Rectangle())
                }
                .buttonStyle(.row)
                .accessibilityAddTraits(isOn ? .isSelected : [])
                .accessibilityHint(hint(for: option, fits: fits))
            }
        }
        .padding(3)
        .background { RoundedRectangle(cornerRadius: 13).fill(HG.raised) }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Length.title)
    }

    private func hint(for option: Int, fits: Bool) -> String {
        guard !fits, let possible = scale.possible else { return "" }
        return Copy.Length.exceedsHint(ContextScale.label(possible))
    }
}

/// Places quick buttons in one row when every button fits at full touch width and legibility,
/// and stacks them vertically otherwise.
private struct ContextButtonsLayout: Layout {
    var spacing: CGFloat = 4
    var stacked = false
    var minWidth: CGFloat = ContextChooserModel.buttonMinWidth()

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        guard !subviews.isEmpty else { return .zero }
        let needs = subviews.map { $0.sizeThatFits(.unspecified).width }
        let gaps = spacing * CGFloat(max(0, subviews.count - 1))
        let ideal = (needs.map { max($0, minWidth) }.max() ?? 0) * CGFloat(subviews.count) + gaps
        let width = proposal.width.map { $0.isFinite ? $0 : ideal } ?? ideal
        if !stacked, let widths = ContextChooserModel.buttonWidths(needs, in: max(0, width - gaps), minWidth: minWidth) {
            let heights = zip(subviews, widths).map {
                $0.sizeThatFits(ProposedViewSize(width: $1, height: nil)).height
            }
            return CGSize(width: width, height: heights.max() ?? 0)
        }
        let heights = subviews.map { $0.sizeThatFits(ProposedViewSize(width: width, height: nil)).height }
        return CGSize(width: width, height: heights.reduce(0, +) + gaps)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard !subviews.isEmpty else { return }
        let needs = subviews.map { $0.sizeThatFits(.unspecified).width }
        let gaps = spacing * CGFloat(max(0, subviews.count - 1))
        if !stacked, let widths = ContextChooserModel.buttonWidths(needs, in: max(0, bounds.width - gaps), minWidth: minWidth) {
            var x = bounds.minX
            for (view, width) in zip(subviews, widths) {
                view.place(at: CGPoint(x: x, y: bounds.minY), proposal: ProposedViewSize(width: width, height: bounds.height))
                x += width + spacing
            }
            return
        }
        var y = bounds.minY
        for view in subviews {
            let height = view.sizeThatFits(ProposedViewSize(width: bounds.width, height: nil)).height
            view.place(at: CGPoint(x: bounds.minX, y: y), proposal: ProposedViewSize(width: bounds.width, height: height))
            y += height + spacing
        }
    }
}

/// Logarithmic slider with a dashed cap segment where this Mac runs out of room.
private struct ContextSlider: View {
    let scale: ContextScale
    let handlePlace: Double
    let isDragging: Bool
    let spokenValue: String
    let onDrag: (Double) -> Void
    let onEnd: (Bool) -> Void
    let onStep: (Int) -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private static let inset: CGFloat = 11
    private static let handleSize: CGFloat = 22
    private static let trackY: CGFloat = 22
    private static let sliderStart = 8192

    #if os(macOS)
    private static let axisFont = TypeStyle.macMonoSmall
    #else
    private static let axisFont = TypeStyle.monoSmall
    #endif

    var body: some View {
        let capPlace = ContextChooserModel.capPlace(for: scale)
        VStack(alignment: .leading, spacing: 0) {
            GeometryReader { proxy in
                let length = max(proxy.size.width - 2 * Self.inset, 1)
                let usableEnd = Self.inset + length * CGFloat(capPlace ?? 1)
                let handleX = Self.inset + length * CGFloat(handlePlace)
                ZStack(alignment: .topLeading) {
                    HG.rule
                        .frame(width: max(usableEnd - Self.inset, 0), height: 2)
                        .offset(x: Self.inset, y: Self.trackY - 1)
                    HG.muted
                        .frame(width: max(handleX - Self.inset, 0), height: 2)
                        .offset(x: Self.inset, y: Self.trackY - 1)
                    if let capPlace {
                        let capX = Self.inset + length * CGFloat(capPlace)
                        Path { path in
                            path.move(to: CGPoint(x: capX, y: Self.trackY))
                            path.addLine(to: CGPoint(x: Self.inset + length, y: Self.trackY))
                        }
                        .stroke(HG.dim, style: StrokeStyle(lineWidth: 1.5, lineCap: .round, dash: [3, 4]))

                        Path { path in
                            path.move(to: CGPoint(x: capX, y: Self.trackY - 5))
                            path.addLine(to: CGPoint(x: capX, y: Self.trackY + 5))
                        }
                        .stroke(HG.dim, style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
                    }
                    Circle()
                        .fill(HG.accent)
                        .frame(width: Self.handleSize, height: Self.handleSize)
                        .scaleEffect(isDragging ? 1.2 : 1)
                        .position(x: handleX, y: Self.trackY)
                    ContextSlideArea(inset: Self.inset, place: handlePlace, onMove: onDrag, onEnd: onEnd)
                }
                .animation(reduceMotion || isDragging ? nil : .snappy(duration: 0.2), value: handlePlace)
                .animation(reduceMotion ? nil : .snappy(duration: 0.16), value: isDragging)
            }
            .frame(height: 44)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(Copy.Length.title)
            .accessibilityValue(spokenValue)
            .accessibilityAdjustableAction { direction in
                switch direction {
                case .increment: onStep(1)
                case .decrement: onStep(-1)
                @unknown default: break
                }
            }
            #if os(macOS)
            .focusable(interactions: .activate)
            .onMoveCommand { direction in
                switch direction {
                case .right: onStep(1)
                case .left: onStep(-1)
                default: break
                }
            }
            #endif

            axisLabels(capPlace: capPlace)
                .accessibilityHidden(true)
        }
    }

    private func axisLabels(capPlace: Double?) -> some View {
        let possibleLabel: String? = {
            guard capPlace != nil, let possible = scale.possible, possible != Self.sliderStart else { return nil }
            return ContextScale.label(possible)
        }()
        return SliderLabelsLayout(inset: Self.inset, capPlace: capPlace) {
            Text(ContextScale.label(Self.sliderStart))
                .type(Self.axisFont)
                .foregroundStyle(HG.dim)
            Text(ContextScale.label(scale.end))
                .type(Self.axisFont)
                .foregroundStyle(HG.dim)
            if let possibleLabel {
                Text(possibleLabel)
                    .type(Self.axisFont)
                    .foregroundStyle(HG.muted)
            }
        }
    }
}

/// Places 8K at the left, the model's limit at the right, and an optional cap label under its mark
/// without colliding with either end.
private struct SliderLabelsLayout: Layout {
    let inset: CGFloat
    let capPlace: Double?
    private static let gap: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width.map { $0.isFinite ? $0 : 280 } ?? 280
        let sizes = subviews.map { $0.sizeThatFits(.unspecified) }
        let singleHeight = sizes.map(\.height).max() ?? 0
        guard sizes.count == 3 else { return CGSize(width: width, height: singleHeight) }
        let roomBetween = width - sizes[0].width - sizes[1].width - 2 * Self.gap
        if sizes[2].width <= roomBetween {
            return CGSize(width: width, height: singleHeight)
        }
        return CGSize(width: width, height: singleHeight + 2 + sizes[2].height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let sizes = subviews.map { $0.sizeThatFits(.unspecified) }
        guard sizes.count >= 2 else { return }
        subviews[0].place(at: CGPoint(x: bounds.minX, y: bounds.minY), proposal: ProposedViewSize(sizes[0]))
        subviews[1].place(at: CGPoint(x: bounds.maxX - sizes[1].width, y: bounds.minY), proposal: ProposedViewSize(sizes[1]))
        guard sizes.count == 3, let capPlace else { return }
        let trackLength = max(bounds.width - 2 * inset, 0)
        let capX = bounds.minX + inset + trackLength * CGFloat(capPlace)
        let minX = bounds.minX + sizes[0].width + Self.gap
        let maxX = bounds.maxX - sizes[1].width - Self.gap - sizes[2].width
        if minX <= maxX {
            let x = min(max(capX - sizes[2].width / 2, minX), maxX)
            subviews[2].place(at: CGPoint(x: x, y: bounds.minY), proposal: ProposedViewSize(sizes[2]))
        } else {
            let y = bounds.minY + max(sizes[0].height, sizes[1].height) + 2
            let x = min(max(capX - sizes[2].width / 2, bounds.minX), max(bounds.minX, bounds.maxX - sizes[2].width))
            subviews[2].place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(sizes[2]))
        }
    }
}

// MARK: - Loaded context tracking

/// Tracks loaded and requested conversation lengths across polls, reloads, unloads, and session
/// loads so stale responses never overwrite newer loads.
struct LoadedContextTracker: Equatable, Sendable {
    struct Entry: Equatable, Sendable {
        let modelID: String
        let length: Int?
        let wished: Int?
    }

    private(set) var epoch = 0
    private(set) var lastLoaded: Entry?
    /// `true` while a local load, unload, or session load is newer than the cached snapshot.
    private(set) var hasUnrefreshedChange = false
    /// `true` when status showed a model change whose `/api/models` fetch has not succeeded yet.
    private(set) var needsModelsSync = false

    func canApply(epoch captured: Int) -> Bool {
        captured == epoch
    }

    mutating func reset() {
        epoch += 1
        lastLoaded = nil
        hasUnrefreshedChange = false
        needsModelsSync = false
    }

    mutating func noteUnload() {
        epoch += 1
        lastLoaded = nil
        hasUnrefreshedChange = true
        needsModelsSync = true
    }

    mutating func noteLoad(modelID: String, actual: Int?, wished: Int) {
        epoch += 1
        let known = actual.flatMap { $0 > 0 ? $0 : nil }
        lastLoaded = Entry(modelID: modelID, length: known, wished: wished)
        hasUnrefreshedChange = true
        needsModelsSync = true
    }

    mutating func noteExternalModelLoad() {
        epoch += 1
        lastLoaded = nil
        hasUnrefreshedChange = true
        needsModelsSync = true
    }

    mutating func markModelsDirty() {
        needsModelsSync = true
    }

    mutating func applySnapshot(
        epoch captured: Int,
        status: ServerStatus?,
        models: [ModelInfo],
        modelsRefreshed: Bool
    ) {
        guard canApply(epoch: captured) else { return }
        if modelsRefreshed {
            needsModelsSync = false
            hasUnrefreshedChange = false
        } else if status != nil {
            hasUnrefreshedChange = false
        }
        reconcile(status: status, models: models, modelsRefreshed: modelsRefreshed)
    }

    /// Loaded conversation length for `id`, preferring fresher sources over stale cached ones.
    func loadedContext(of id: String, status: ServerStatus?, models: [ModelInfo]) -> Int? {
        if hasUnrefreshedChange {
            guard lastLoaded?.modelID == id, let known = lastLoaded?.length, known > 0 else { return nil }
            return known
        }
        if let known = reportedContext(of: id, status: status, models: models) {
            return known
        }
        if lastLoaded?.modelID == id, let known = lastLoaded?.length, known > 0 {
            return known
        }
        return nil
    }

    /// What this device last asked to load `id` with, for helpers that omit loaded lengths.
    func requestedContext(of id: String) -> Int? {
        lastLoaded?.modelID == id ? lastLoaded?.wished : nil
    }

    private func reportedContext(of id: String, status: ServerStatus?, models: [ModelInfo]) -> Int? {
        if status?.model?.modelID == id, let known = status?.model?.contextLength, known > 0 {
            return known
        }
        if !needsModelsSync,
           let known = models.first(where: { $0.id == id && $0.loaded })?.contextLength, known > 0 {
            return known
        }
        return nil
    }

    private mutating func reconcile(status: ServerStatus?, models: [ModelInfo], modelsRefreshed: Bool) {
        guard let last = lastLoaded else { return }
        let stillLoaded: Bool
        if modelsRefreshed {
            stillLoaded = models.contains { $0.id == last.modelID && $0.loaded }
                || status?.loadedModels.contains(last.modelID) == true
        } else if let status {
            stillLoaded = status.loadedModels.contains(last.modelID)
                || status.model?.modelID == last.modelID
        } else {
            stillLoaded = true
        }
        let reported = reportedContext(of: last.modelID, status: status, models: models)
        if !stillLoaded || (reported != nil && last.length != nil && reported != last.length) {
            lastLoaded = nil
            hasUnrefreshedChange = false
        }
    }
}

// MARK: - Slider gesture and iOS keyboard area

#if canImport(UIKit)
/// Turns a drag into a place along a line, 0...1, without stealing taps or vertical scrolling
/// from the page around it. Whoever has taken the knob keeps it, whichever way the finger goes.
private struct ContextSlideArea: UIViewRepresentable {
    let inset: CGFloat
    /// Where the knob is, 0...1.
    let place: Double
    let onMove: (Double) -> Void
    let onEnd: (Bool) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> UIView {
        let view = UIView()
        view.backgroundColor = .clear
        view.isAccessibilityElement = false
        let enabled = context.environment.isEnabled
        view.isUserInteractionEnabled = enabled
        let pan = UIPanGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.panned(_:)))
        pan.maximumNumberOfTouches = 1
        pan.isEnabled = enabled
        pan.delegate = context.coordinator
        view.addGestureRecognizer(pan)
        context.coordinator.pan = pan
        return view
    }

    func updateUIView(_ view: UIView, context: Context) {
        let enabled = context.environment.isEnabled
        context.coordinator.parent = self
        view.isUserInteractionEnabled = enabled
        if let pan = context.coordinator.pan, pan.isEnabled != enabled {
            context.coordinator.isUpdating = true
            pan.isEnabled = enabled
            context.coordinator.isUpdating = false
        }
    }

    @MainActor
    final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        var parent: ContextSlideArea
        weak var pan: UIPanGestureRecognizer?
        var isUpdating = false
        private var isTracking = false

        init(_ parent: ContextSlideArea) { self.parent = parent }

        func gestureRecognizerShouldBegin(_ recognizer: UIGestureRecognizer) -> Bool {
            guard recognizer === pan, let pan = recognizer as? UIPanGestureRecognizer, let view = pan.view else {
                return true
            }
            let translation = pan.translation(in: view), velocity = pan.velocity(in: view)
            let start = pan.location(in: view).x - translation.x
            return SlideArea.isOnKnob(start, place: parent.place, width: view.bounds.width, inset: parent.inset)
                || ContextChooserModel.isHorizontalSlide(translation: translation, velocity: velocity)
        }

        func gestureRecognizer(
            _ recognizer: UIGestureRecognizer,
            shouldBeRequiredToFailBy other: UIGestureRecognizer
        ) -> Bool {
            // Ancestor scroll-view and back-swipe pans wait for our direction check so sideways
            // drags belong to the slider and vertical drags fall through at once.
            recognizer === pan && other is UIPanGestureRecognizer && other.view !== recognizer.view
        }

        @objc func panned(_ recognizer: UIPanGestureRecognizer) {
            guard let view = recognizer.view else { return }
            let place = SlideArea.place(x: recognizer.location(in: view).x, width: view.bounds.width, inset: parent.inset)
            switch recognizer.state {
            case .began:
                isTracking = true
                parent.onMove(place)
            case .changed:
                guard isTracking else { return }
                parent.onMove(place)
            case .ended:
                guard isTracking else { return }
                isTracking = false
                parent.onMove(place)
                parent.onEnd(true)
            case .cancelled, .failed:
                guard isTracking else { return }
                isTracking = false
                if isUpdating {
                    let end = parent.onEnd
                    DispatchQueue.main.async { end(false) }
                } else {
                    parent.onEnd(false)
                }
            default:
                break
            }
        }
    }
}

/// The parts of a screen that belong to writing. A tap anywhere else puts the keyboard away.
@MainActor
final class WritingArea {
    fileprivate let views = NSHashTable<UIView>.weakObjects()

    func contains(_ touch: UITouch) -> Bool {
        var view = touch.view
        while let current = view {
            if current is UITextInput { return true }
            view = current.superview
        }
        return views.allObjects.contains {
            $0.window != nil && !$0.isHidden && $0.bounds.contains(touch.location(in: $0))
        }
    }
}

extension EnvironmentValues {
    @Entry var writingArea: WritingArea?
}

extension View {
    /// Taps in here leave the keyboard open.
    func keepsKeyboard() -> some View { modifier(KeepsKeyboard()) }
}

private struct KeepsKeyboard: ViewModifier {
    @Environment(\.writingArea) private var writing

    func body(content: Content) -> some View {
        content.background(Marker(writing: writing).accessibilityHidden(true))
    }

    private struct Marker: UIViewRepresentable {
        let writing: WritingArea?

        func makeUIView(context: Context) -> UIView {
            let view = UIView()
            view.isUserInteractionEnabled = false
            writing?.views.add(view)
            return view
        }

        func updateUIView(_ view: UIView, context: Context) { writing?.views.add(view) }
    }
}
#else
private struct ContextSlideArea: View {
    let inset: CGFloat
    let place: Double
    let onMove: (Double) -> Void
    let onEnd: (Bool) -> Void

    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
        GeometryReader { proxy in
            Color.clear
                .contentShape(Rectangle())
                .gesture(
                    DragGesture(minimumDistance: 0)
                        .onChanged {
                            guard isEnabled else { return }
                            onMove(SlideArea.place(x: $0.location.x, width: proxy.size.width, inset: inset))
                        }
                        .onEnded { _ in
                            guard isEnabled else { return }
                            onEnd(true)
                        }
                )
        }
    }
}
#endif

// MARK: - macOS text field and click-outside commit

private extension View {
    @ViewBuilder
    func ignoresLengthFieldCommitOnMac() -> some View {
        #if os(macOS)
        ignoresLengthFieldCommit()
        #else
        self
        #endif
    }
}

#if os(macOS)
/// Marks views whose mouse-downs set or replace the model or length directly, so a pending field
/// edit is cancelled instead of committed against stale state before the click runs.
final class LengthFieldArea {
    private let views = NSHashTable<NSView>.weakObjects()

    init() {}

    @MainActor
    func add(_ view: NSView) {
        views.add(view)
    }

    @MainActor
    func contains(windowPoint: NSPoint, in window: NSWindow) -> Bool {
        views.allObjects.contains { view in
            guard view.window === window, !view.isHiddenOrHasHiddenAncestor else { return false }
            let point = view.convert(windowPoint, from: nil)
            return view.bounds.contains(point)
        }
    }
}

private struct LengthFieldAreaKey: EnvironmentKey {
    static var defaultValue: LengthFieldArea? { nil }
}

extension EnvironmentValues {
    var lengthFieldArea: LengthFieldArea? {
        get { self[LengthFieldAreaKey.self] }
        set { self[LengthFieldAreaKey.self] = newValue }
    }
}

extension View {
    /// Shares a `LengthFieldArea` between sibling views (such as a list of models and `ContextChooser`).
    func lengthFieldScope(_ area: LengthFieldArea) -> some View {
        environment(\.lengthFieldArea, area)
    }

    /// Clicks inside this view cancel any pending length-field edit instead of committing it first.
    func ignoresLengthFieldCommit() -> some View {
        modifier(IgnoresLengthFieldCommit())
    }
}

private struct IgnoresLengthFieldCommit: ViewModifier {
    @Environment(\.lengthFieldArea) private var area

    func body(content: Content) -> some View {
        content.background(Marker(area: area).accessibilityHidden(true))
    }

    private struct Marker: NSViewRepresentable {
        let area: LengthFieldArea?

        func makeNSView(context: Context) -> PassthroughView {
            let view = PassthroughView()
            area?.add(view)
            return view
        }

        func updateNSView(_ view: PassthroughView, context: Context) {
            area?.add(view)
        }
    }

    private final class PassthroughView: NSView {
        override func hitTest(_ point: NSPoint) -> NSView? { nil }
    }
}

final class LengthTextField: NSTextField {
    var onFocus: (() -> Void)?
    var onWindowMouseDown: ((NSPoint, NSWindow) -> Void)?

    override func becomeFirstResponder() -> Bool {
        let accepted = super.becomeFirstResponder()
        if accepted { onFocus?() }
        return accepted
    }

    override func mouseDown(with event: NSEvent) {
        super.mouseDown(with: event)
        if currentEditor() != nil { onFocus?() }
    }

    func handleWindowMouseDown(at windowPoint: NSPoint, in window: NSWindow) {
        onWindowMouseDown?(windowPoint, window)
    }
}

/// Single-line mono field on macOS that commits synchronously on Return, Tab, window resign,
/// or mouse-down outside the field so sibling buttons (`Load`, `Reload`) read the new value.
private struct MacLengthField: NSViewRepresentable {
    struct Appearance: Equatable {
        let fontSize: CGFloat
        let alignment: NSTextAlignment
        let placeholder: String
        let ink: RGB
        let muted: RGB
    }

    @Binding var text: String
    let placeholder: String
    let isEditing: () -> Bool
    let fontSize: CGFloat
    let alignment: NSTextAlignment
    let focusRequest: Int
    let resignRequest: Int
    let ignoredArea: LengthFieldArea
    let onBeginEditing: () -> Void
    let onCommit: (String) -> String
    let onCancel: () -> String
    let onFocusChange: (Bool) -> Void

    private var appearance: Appearance {
        let palette = ColorStore.shared.palette
        return Appearance(
            fontSize: fontSize,
            alignment: alignment,
            placeholder: placeholder,
            ink: palette.ink,
            muted: palette.muted
        )
    }

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> LengthTextField {
        _ = HGFonts.register
        let field = LengthTextField()
        field.delegate = context.coordinator
        field.isBordered = false
        field.drawsBackground = false
        field.focusRingType = .none
        field.usesSingleLineMode = true
        field.lineBreakMode = .byTruncatingHead
        field.cell?.isScrollable = true
        field.cell?.wraps = false
        field.setAccessibilityLabel(Copy.Length.title)
        field.onFocus = { [weak coordinator = context.coordinator] in
            coordinator?.handleFocus()
        }
        field.onWindowMouseDown = { [weak coordinator = context.coordinator] point, window in
            coordinator?.handleWindowMouseDown(at: point, in: window)
        }
        context.coordinator.field = field
        applyAppearance(appearance, to: field, coordinator: context.coordinator)
        field.stringValue = text
        return field
    }

    func updateNSView(_ field: LengthTextField, context: Context) {
        field.setAccessibilityLabel(Copy.Length.title)
        let coordinator = context.coordinator
        coordinator.parent = self
        applyAppearance(appearance, to: field, coordinator: coordinator)
        if coordinator.resignRequest != resignRequest {
            coordinator.resignRequest = resignRequest
            if field.currentEditor() != nil {
                field.window?.makeFirstResponder(nil)
            }
        }
        if !isEditing(), field.stringValue != text {
            field.stringValue = text
        }
        if coordinator.focusRequest != focusRequest {
            coordinator.focusRequest = focusRequest
            if focusRequest > 0 {
                DispatchQueue.main.async {
                    field.window?.makeFirstResponder(field)
                }
            }
        }
    }

    func sizeThatFits(_ proposal: ProposedViewSize, nsView: LengthTextField, context: Context) -> CGSize? {
        let intrinsic = nsView.intrinsicContentSize
        let width = proposal.width.map { $0.isFinite ? $0 : intrinsic.width } ?? intrinsic.width
        let height = max(intrinsic.height, ceil(fontSize * 1.25))
        return CGSize(width: max(width, 0), height: height)
    }

    static func dismantleNSView(_ field: LengthTextField, coordinator: Coordinator) {
        coordinator.stopWatching()
    }

    @MainActor
    private func applyAppearance(_ next: Appearance, to field: NSTextField, coordinator: Coordinator) {
        guard coordinator.lastAppearance != next else { return }
        coordinator.lastAppearance = next
        let font = NSFont(name: "GeistMono-Regular", size: next.fontSize)
            ?? .monospacedSystemFont(ofSize: next.fontSize, weight: .regular)
        field.font = font
        field.alignment = next.alignment
        field.textColor = NSColor(HG.ink)
        let paragraph = NSMutableParagraphStyle()
        paragraph.alignment = next.alignment
        field.placeholderAttributedString = NSAttributedString(
            string: next.placeholder,
            attributes: [
                .font: font,
                .foregroundColor: NSColor(HG.muted),
                .paragraphStyle: paragraph,
            ]
        )
        field.invalidateIntrinsicContentSize()
    }

    @MainActor
    final class Coordinator: NSObject, NSTextFieldDelegate {
        var parent: MacLengthField
        var focusRequest = 0
        var resignRequest = 0
        var lastAppearance: Appearance?
        weak var field: LengthTextField?
        private var mouseMonitor: Any?
        private var isWatchingResign = false
        private var isFinishing = false

        init(_ parent: MacLengthField) { self.parent = parent }

        func handleFocus() {
            parent.onBeginEditing()
            parent.onFocusChange(true)
            if !isWatchingResign { startWatching() }
        }

        func controlTextDidBeginEditing(_ obj: Notification) {
            handleFocus()
        }

        func controlTextDidChange(_ obj: Notification) {
            guard let field else { return }
            parent.text = field.currentEditor()?.string ?? field.stringValue
        }

        func controlTextDidEndEditing(_ obj: Notification) {
            stopWatching()
            parent.onFocusChange(false)
            guard !isFinishing else { return }
            finish(commit: true, resign: false)
        }

        func control(_ control: NSControl, textView: NSTextView, doCommandBy commandSelector: Selector) -> Bool {
            if commandSelector == #selector(NSResponder.insertNewline(_:)) {
                finish(commit: true, resign: true)
                return true
            }
            if commandSelector == #selector(NSResponder.cancelOperation(_:)) {
                finish(commit: false, resign: true)
                return true
            }
            return false
        }

        private func startWatching() {
            stopWatching()
            guard let window = field?.window else { return }
            NotificationCenter.default.addObserver(
                self,
                selector: #selector(windowDidResignKey(_:)),
                name: NSWindow.didResignKeyNotification,
                object: window
            )
            isWatchingResign = true
            mouseMonitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] event in
                if let eventWindow = event.window {
                    self?.field?.handleWindowMouseDown(at: event.locationInWindow, in: eventWindow)
                }
                return event
            }
        }

        func stopWatching() {
            if let mouseMonitor {
                NSEvent.removeMonitor(mouseMonitor)
                self.mouseMonitor = nil
            }
            if isWatchingResign {
                NotificationCenter.default.removeObserver(self, name: NSWindow.didResignKeyNotification, object: nil)
                isWatchingResign = false
            }
        }

        @objc private func windowDidResignKey(_ note: Notification) {
            finish(commit: true, resign: true)
        }

        func handleWindowMouseDown(at windowPoint: NSPoint, in window: NSWindow) {
            guard let field, field.window === window, field.currentEditor() != nil || parent.isEditing() else { return }
            let local = field.convert(windowPoint, from: nil)
            // Keep editing when clicking inside the field itself (including its padded border).
            if field.bounds.insetBy(dx: -8, dy: -6).contains(local) { return }
            let discard = parent.ignoredArea.contains(windowPoint: windowPoint, in: window)
            finish(commit: !discard, resign: true)
        }

        private func finish(commit: Bool, resign: Bool) {
            guard !isFinishing else { return }
            isFinishing = true
            defer { isFinishing = false }
            stopWatching()
            let live = field?.currentEditor()?.string ?? field?.stringValue ?? parent.text
            let updated = commit ? parent.onCommit(live) : parent.onCancel()
            if resign, let field, field.currentEditor() != nil {
                field.window?.makeFirstResponder(nil)
            }
            field?.stringValue = updated
            parent.onFocusChange(false)
        }
    }
}
#endif

// MARK: - Context in one session

struct ConversationMeter: View {
    let client: APIClient
    let session: SessionSummary
    let working: Bool
    let messages: Int
    var mayChange = true
    @Environment(\.scenePhase) private var phase
    @State private var value: SessionContext?
    @State private var open = false
    @State private var pending = false
    @State private var failed = false
    @State private var generation = 0

    private var refreshID: String {
        "\(session.id) \(session.modelID) \(session.contextLength) \(phase == .active) \(working) \(working ? 0 : messages) \(open)"
    }

    var body: some View {
        ZStack {
            if let value {
                Button { open.toggle() } label: {
                    ContextGauge(value: value)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(Copy.ContextUse.hint(value.percent))
                .accessibilityValue(Copy.ContextUse.used(value.used, value.limit))
                #if os(macOS)
                .help(Copy.ContextUse.title + "\n" + Copy.ContextUse.used(value.used, value.limit))
                #endif
                .popover(isPresented: $open) {
                    #if os(macOS)
                    details(value).frame(width: 340).fixedSize(horizontal: false, vertical: true)
                    #else
                    ScrollView { details(value) }
                        .presentationDetents([.medium, .large])
                        .presentationDragIndicator(.visible)
                    #endif
                }
            }
        }
        .task(id: refreshID) {
            guard phase == .active else { return }
            repeat {
                await refresh()
                if !working && !open { return }
                do { try await Task.sleep(for: .seconds(6)) } catch { return }
            } while !Task.isCancelled
        }
    }

    private func details(_ reading: SessionContext) -> some View {
        ContextPanel(value: reading, busy: working || reading.busy, mayChange: mayChange,
                     pending: pending, failed: failed) { action in
            guard !pending, !working, mayChange else { return }
            pending = true
            generation += 1
            failed = false
            Task {
                defer { pending = false }
                do {
                    value = try await client.changeContext(id: session.id, action: action, revision: reading.revision)
                } catch {
                    failed = true
                    pending = false
                    await refresh()
                }
            }
        }
    }

    private func refresh() async {
        guard !pending else { return }
        generation += 1
        let request = generation
        do {
            let next = try await client.sessionContext(id: session.id)
            if request == generation, !Task.isCancelled { value = next }
        } catch {
            if request == generation, !Task.isCancelled, !open { value = nil }
        }
    }
}

struct ContextGauge: View {
    let value: SessionContext
    var body: some View {
        #if os(macOS)
        HStack(spacing: 5) {
            ring.frame(width: 15, height: 15)
            Text(verbatim: value.percent).type(Sized.note).monospacedDigit().foregroundStyle(HG.muted)
        }
        .frame(width: 60, height: 30).contentShape(Rectangle())
        #else
        ZStack {
            ring.frame(width: 34, height: 34)
            Text(verbatim: value.percent).font(.system(size: 10, weight: .medium)).monospacedDigit()
                .minimumScaleFactor(0.75).frame(width: 28).foregroundStyle(HG.ink)
        }
        .frame(width: 44, height: 44).contentShape(Rectangle())
        #endif
    }

    private var ring: some View {
        ZStack {
            Circle().stroke(HG.muted.opacity(0.25), lineWidth: 2.5)
            Circle().trim(from: 0, to: value.fraction)
                .stroke(value.fraction >= 0.95 ? HG.bad : HG.accentText, style: StrokeStyle(lineWidth: 2.5, lineCap: .round))
                .rotationEffect(.degrees(-90))
        }
    }
}

struct ContextPanel: View {
    let value: SessionContext
    var busy = false
    var mayChange = true
    var pending = false
    var failed = false
    let change: (SessionContext.Action) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text(Copy.ContextUse.title).type(Sized.strong)
                Spacer()
                Text(verbatim: value.percent).monospacedDigit().type(Sized.strong)
                    .foregroundStyle(value.fraction >= 0.95 ? HG.bad : HG.accentText)
            }
            VStack(alignment: .leading, spacing: 6) {
                ProgressView(value: value.fraction).progressViewStyle(.linear).tint(HG.accent)
                Text(Copy.ContextUse.used(value.used, value.limit)).type(Sized.row).monospacedDigit()
                Text(Copy.ContextUse.left(value.remaining) + " · " + (value.estimated ? Copy.ContextUse.estimated : Copy.ContextUse.reported))
                    .type(Sized.note).foregroundStyle(HG.muted)
            }
            Divider()
            VStack(alignment: .leading, spacing: 6) {
                if value.compacted { Text(Copy.ContextUse.done).type(Sized.strong) }
                Text(Copy.ContextUse.automatic)
                if value.canCompact || value.compacted { Text(Copy.ContextUse.purpose) }
                if busy {
                    Text(Copy.ContextUse.busy)
                } else if let predicted = value.compactEstimate {
                    Text(Copy.ContextUse.preview(predicted)).foregroundStyle(HG.accentText)
                } else if !value.compacted {
                    Text(Copy.ContextUse.short)
                }
                if failed { Text(Copy.ContextUse.failed).foregroundStyle(HG.bad) }
            }
            .type(Sized.note).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
            if mayChange {
                VStack(spacing: 8) {
                    if value.canCompact || !value.compacted {
                        Button { change(.compact) } label: {
                            Text(Copy.ContextUse.compact).type(Sized.strong).foregroundStyle(HG.onAccent)
                                .frame(maxWidth: .infinity, minHeight: Sized.rowHeight)
                                .background(Capsule().fill(HG.accent)).contentShape(Capsule())
                        }
                        .disabled(!value.canCompact)
                        .opacity(value.canCompact && !busy ? 1 : 0.45)
                    }
                    if value.compacted {
                        Button(Copy.ContextUse.restore) { change(.restore) }
                            .type(Sized.strong).foregroundStyle(HG.accentText)
                            .frame(maxWidth: .infinity, minHeight: Sized.rowHeight)
                    }
                }
                .buttonStyle(.plain).disabled(busy || pending)
            }
        }
        .padding(20).foregroundStyle(HG.ink)
    }
}
