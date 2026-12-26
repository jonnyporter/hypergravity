import SwiftUI

/// View-independent row grouping, scroll policy, and 44 pt tap-target rules for `TerminalKeyBar`.
struct TerminalKeyBarLayout: Equatable, Sendable {
    static let minTargetSize: CGFloat = 44
    static let rowSpacing: CGFloat = 4
    static let keySpacing: CGFloat = 2
    static let horizontalPadding: CGFloat = 4
    static let verticalPadding: CGFloat = 6

    static var rows: [[TerminalKey]] {
        [TerminalKey.firstRow, TerminalKey.secondRow]
    }

    let isAccessibilitySize: Bool
    let keyMinWidth: CGFloat
    let keyMinHeight: CGFloat
    let usesScrollableRows: Bool

    init(isAccessibilitySize: Bool, availableWidth: CGFloat? = nil) {
        self.isAccessibilitySize = isAccessibilitySize
        self.keyMinWidth = Self.minTargetSize
        self.keyMinHeight = Self.minTargetSize
        if isAccessibilitySize {
            self.usesScrollableRows = true
        } else if let availableWidth {
            let maxCount = Self.rows.map(\.count).max() ?? 0
            self.usesScrollableRows = availableWidth < Self.minimumRowWidth(forCount: maxCount)
        } else {
            self.usesScrollableRows = false
        }
    }

    static func minimumRowWidth(forCount count: Int) -> CGFloat {
        guard count > 0 else { return 0 }
        let keys = CGFloat(count) * minTargetSize
        let gaps = CGFloat(count - 1) * keySpacing
        return keys + gaps + (horizontalPadding * 2)
    }

    static func isArmed(_ key: TerminalKey, in model: TerminalKeyBarModel) -> Bool {
        switch key {
        case .ctrl: return model.ctrlArmed
        case .alt: return model.altArmed
        default: return false
        }
    }

    static func isEnabled(_ key: TerminalKey, isInputEnabled: Bool) -> Bool {
        isInputEnabled
    }
}

/// Two-row bar of terminal keys missing from the iPhone keyboard, keeping 44 pt tap targets and
/// switching both rows to horizontal scrolling at accessibility text sizes or narrow widths.
struct TerminalKeyBar: View {
    @Binding var model: TerminalKeyBarModel
    var isInputEnabled = true
    let onAction: (TerminalKeyBarModel.Action) -> Void

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var barWidth: CGFloat = 0
    @State private var tapCount = 0

    private var layout: TerminalKeyBarLayout {
        TerminalKeyBarLayout(
            isAccessibilitySize: typeSize.isAccessibilitySize,
            availableWidth: barWidth > 0 ? barWidth : nil
        )
    }

    var body: some View {
        let current = layout
        VStack(spacing: TerminalKeyBarLayout.rowSpacing) {
            ForEach(Array(TerminalKeyBarLayout.rows.enumerated()), id: \.offset) { _, keys in
                row(keys, layout: current)
            }
        }
        .padding(.vertical, TerminalKeyBarLayout.verticalPadding)
        .frame(maxWidth: .infinity)
        .background(HG.raised)
        .overlay(alignment: .top) { Rule() }
        .overlay(alignment: .bottom) { Rule() }
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { barWidth = $0 }
        .sensoryFeedback(.selection, trigger: tapCount)
    }

    @ViewBuilder
    private func row(_ keys: [TerminalKey], layout: TerminalKeyBarLayout) -> some View {
        if layout.usesScrollableRows {
            ScrollView(.horizontal) {
                HStack(spacing: TerminalKeyBarLayout.keySpacing) {
                    ForEach(keys, id: \.self) { key in
                        keyButton(key, layout: layout)
                    }
                }
                .padding(.horizontal, TerminalKeyBarLayout.horizontalPadding)
            }
            .scrollIndicators(.hidden)
        } else {
            HStack(spacing: TerminalKeyBarLayout.keySpacing) {
                ForEach(keys, id: \.self) { key in
                    keyButton(key, layout: layout)
                }
            }
            .padding(.horizontal, TerminalKeyBarLayout.horizontalPadding)
        }
    }

    private func keyButton(_ key: TerminalKey, layout: TerminalKeyBarLayout) -> some View {
        let isArmed = TerminalKeyBarLayout.isArmed(key, in: model)
        let isEnabled = TerminalKeyBarLayout.isEnabled(key, isInputEnabled: isInputEnabled)
        return Button {
            tapCount += 1
            let action = model.press(key)
            if action != .none {
                onAction(action)
            }
        } label: {
            Text(verbatim: key.label)
                .type(key.usesMonoStyle ? .monoSmall : .label)
                .lineLimit(1)
                .foregroundStyle(isArmed ? HG.ink : HG.muted)
                .padding(.horizontal, layout.usesScrollableRows ? 10 : 2)
                .frame(
                    minWidth: layout.keyMinWidth,
                    maxWidth: layout.usesScrollableRows ? nil : .infinity,
                    minHeight: layout.keyMinHeight
                )
                .background {
                    if isArmed {
                        RoundedRectangle(cornerRadius: 8).fill(HG.accentSoft)
                    }
                }
                .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .disabled(!isEnabled)
        .opacity(isEnabled ? 1 : 0.45)
        .accessibilityLabel(key.spokenLabel)
        .accessibilityAddTraits(isArmed ? .isSelected : [])
    }
}

private extension TerminalKey {
    var usesMonoStyle: Bool {
        switch self {
        case .pipe, .tilde, .slash, .dash, .ctrlC, .ctrlD, .ctrlZ:
            return true
        case .escape, .tab, .ctrl, .alt, .left, .right, .up, .down, .keyboard:
            return false
        }
    }
}
