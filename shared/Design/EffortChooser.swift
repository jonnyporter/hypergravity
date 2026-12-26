import SwiftUI

/// Layout decisions for `EffortChooser`, kept out of SwiftUI views so every level count and width
/// can be tested directly.
enum EffortChooserModel {
    enum Form: Equatable, Sendable {
        case none
        case row
        case twoRows
    }

    struct GridMetrics: Equatable, Sendable {
        let columns: Int
        let rows: Int
        let cellWidth: CGFloat
    }

    /// At most four levels sit in one `SegmentRow`; five or more always take two equal-sized rows.
    static let maxRowCount = 4
    static let spacing: CGFloat = 4
    static let buttonHorizontalPadding: CGFloat = 4
    static let buttonMinHeight: CGFloat = 44
    static let containerPadding: CGFloat = 3

    /// Minimum width of a button on one row: 44 pt for touch on iPhone, unconstrained on Mac.
    static func buttonMinWidth(for device: AgentInfo.Device = .this) -> CGFloat {
        device == .mac ? 0 : 44
    }

    /// Reserved outer height of the chooser's button area so switching between 1-row and 2-row
    /// models keeps everything below stationary, moving only when a model has no levels (`0`).
    static func slotHeight(
        for count: Int,
        rowHeight: CGFloat = buttonMinHeight,
        spacing: CGFloat = spacing
    ) -> CGFloat {
        guard count > 0 else { return 0 }
        return rowHeight * 2 + spacing + containerPadding * 2
    }

    /// Form for `needs` (each button's natural full-font width) inside `width`.
    /// Up to four levels stay in one row only when every label fits at full font and `minWidth`;
    /// otherwise they take the two-row form.
    static func form(
        for needs: [CGFloat],
        in width: CGFloat,
        spacing: CGFloat = spacing,
        minWidth: CGFloat = buttonMinWidth()
    ) -> Form {
        guard !needs.isEmpty else { return .none }
        guard needs.count <= maxRowCount else { return .twoRows }
        guard width.isFinite else { return .row }
        let gaps = spacing * CGFloat(max(0, needs.count - 1))
        let usable = max(0, width - gaps)
        guard usable > 0 else { return .twoRows }
        let widths = SegmentLayout.widths(needs, in: usable)
        let fitsAtFullFont = zip(widths, needs).allSatisfy { assigned, need in
            assigned + 0.5 >= max(need, minWidth)
        }
        return fitsAtFullFont ? .row : .twoRows
    }

    /// Column count for the equal-sized multi-row grid: 2x2 for 4, 3+2 for 5, 3+3 for 6, 4+3 for 7.
    static func columns(for count: Int) -> Int {
        guard count > 0 else { return 0 }
        if count == 1 { return 1 }
        return min(4, (count + 1) / 2)
    }

    static func gridMetrics(count: Int, in width: CGFloat, spacing: CGFloat = spacing) -> GridMetrics {
        let cols = columns(for: count)
        guard cols > 0 else { return GridMetrics(columns: 0, rows: 0, cellWidth: 0) }
        let rows = (count + cols - 1) / cols
        let gaps = spacing * CGFloat(max(0, cols - 1))
        let cellWidth = max(0, (width - gaps) / CGFloat(cols))
        return GridMetrics(columns: cols, rows: rows, cellWidth: cellWidth)
    }
}

/// Thinking effort chooser shared by iPhone and Mac.
/// Uses a single `SegmentRow`-style row for up to four levels when every word fits at full font,
/// switches automatically to equal-sized buttons in two rows for five or more (or when four do not
/// fit on one line), and renders nothing when the model has no levels.
/// Marks the nearest available level without mutating `effort` until a person taps a button.
struct EffortChooser: View {
    let options: [ReasoningEffort]
    @Binding var effort: ReasoningEffort
    var label: String = Copy.Models.thinkingEffort
    /// Room for two rows of them, so what follows does not move when another agent is shown.
    var keepsSlot = true

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var tapCount = 0

    #if os(macOS)
    private static let headingSpacing: CGFloat = 8
    #else
    private static let headingSpacing: CGFloat = 6
    #endif

    var body: some View {
        if !options.isEmpty {
            let marked = effort.nearest(in: options)
            VStack(alignment: .leading, spacing: Self.headingSpacing) {
                Text(label)
                    .type(Sized.note)
                    .foregroundStyle(HG.dim)
                    .accessibilityAddTraits(.isHeader)
                EffortButtonsLayout(stacked: typeSize.isAccessibilitySize) {
                    ForEach(options) { option in
                        let isOn = option == marked
                        Button {
                            if effort != option {
                                effort = option
                                tapCount += 1
                            }
                        } label: {
                            Text(option.word)
                                .type(.label)
                                .lineLimit(1)
                                .minimumScaleFactor(0.75)
                                .foregroundStyle(isOn ? HG.ink : HG.muted)
                                .padding(.horizontal, EffortChooserModel.buttonHorizontalPadding)
                                .frame(maxWidth: .infinity, minHeight: EffortChooserModel.buttonMinHeight)
                                .background {
                                    if isOn { RoundedRectangle(cornerRadius: 10).fill(HG.accentSoft) }
                                }
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.row)
                        .accessibilityAddTraits(isOn ? .isSelected : [])
                    }
                }
                .sensoryFeedback(.selection, trigger: tapCount)
                .padding(EffortChooserModel.containerPadding)
                .background { RoundedRectangle(cornerRadius: 13).fill(HG.raised) }
                .frame(
                    minHeight: typeSize.isAccessibilitySize || !keepsSlot ? nil : EffortChooserModel.slotHeight(for: options.count),
                    alignment: .top
                )
                .accessibilityElement(children: .contain)
                .accessibilityLabel(label)
            }
        }
    }
}

private struct EffortButtonsLayout: Layout {
    var spacing: CGFloat = EffortChooserModel.spacing
    var stacked = false
    var minWidth: CGFloat = EffortChooserModel.buttonMinWidth()

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        guard !subviews.isEmpty else { return .zero }
        let needs = subviews.map { $0.sizeThatFits(.unspecified).width }
        let count = subviews.count
        let singleGaps = spacing * CGFloat(max(0, count - 1))
        let idealSingle = (needs.map { max($0, minWidth) }.max() ?? 0) * CGFloat(count) + singleGaps
        let width = proposal.width.map { $0.isFinite ? $0 : idealSingle } ?? idealSingle

        if stacked {
            let heights = subviews.map { $0.sizeThatFits(ProposedViewSize(width: width, height: nil)).height }
            return CGSize(width: width, height: heights.reduce(0, +) + singleGaps)
        }

        switch EffortChooserModel.form(for: needs, in: width, spacing: spacing, minWidth: minWidth) {
        case .none:
            return .zero
        case .row:
            let widths = SegmentLayout.widths(needs, in: max(0, width - singleGaps))
            let heights = zip(subviews, widths).map {
                $0.sizeThatFits(ProposedViewSize(width: $1, height: nil)).height
            }
            return CGSize(width: width, height: heights.max() ?? 0)
        case .twoRows:
            let metrics = EffortChooserModel.gridMetrics(count: count, in: width, spacing: spacing)
            let cellHeight = subviews.map {
                $0.sizeThatFits(ProposedViewSize(width: metrics.cellWidth, height: nil)).height
            }.max() ?? 0
            let totalHeight = cellHeight * CGFloat(metrics.rows) + spacing * CGFloat(max(0, metrics.rows - 1))
            return CGSize(width: width, height: totalHeight)
        }
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard !subviews.isEmpty else { return }
        if stacked {
            var y = bounds.minY
            for view in subviews {
                let height = view.sizeThatFits(ProposedViewSize(width: bounds.width, height: nil)).height
                view.place(at: CGPoint(x: bounds.minX, y: y), proposal: ProposedViewSize(width: bounds.width, height: height))
                y += height + spacing
            }
            return
        }

        let needs = subviews.map { $0.sizeThatFits(.unspecified).width }
        let count = subviews.count
        switch EffortChooserModel.form(for: needs, in: bounds.width, spacing: spacing, minWidth: minWidth) {
        case .none:
            return
        case .row:
            let gaps = spacing * CGFloat(max(0, count - 1))
            let widths = SegmentLayout.widths(needs, in: max(0, bounds.width - gaps))
            var x = bounds.minX
            for (view, width) in zip(subviews, widths) {
                view.place(at: CGPoint(x: x, y: bounds.minY), proposal: ProposedViewSize(width: width, height: bounds.height))
                x += width + spacing
            }
        case .twoRows:
            let metrics = EffortChooserModel.gridMetrics(count: count, in: bounds.width, spacing: spacing)
            let cellHeight = subviews.map {
                $0.sizeThatFits(ProposedViewSize(width: metrics.cellWidth, height: nil)).height
            }.max() ?? 0
            for (index, view) in subviews.enumerated() {
                let row = index / metrics.columns
                let col = index % metrics.columns
                let x = bounds.minX + CGFloat(col) * (metrics.cellWidth + spacing)
                let y = bounds.minY + CGFloat(row) * (cellHeight + spacing)
                view.place(
                    at: CGPoint(x: x, y: y),
                    proposal: ProposedViewSize(width: metrics.cellWidth, height: cellHeight)
                )
            }
        }
    }
}
