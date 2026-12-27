import SwiftUI

/// The facts about the work of a session, in one line under its title. Each one opens what is
/// behind it.
struct FactLine: View {
    let facts: [WorkFact]
    let onOpen: (WorkPlace) -> Void

    var body: some View {
        Flow(spacing: 16, lineSpacing: Sized.factLines) {
            ForEach(facts) { fact in
                if let place = fact.opens {
                    Button { onOpen(place) } label: { words(fact) }
                        .buttonStyle(.row)
                        .accessibilityHint(place.hint)
                } else {
                    words(fact)
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Fact.all)
    }

    private func words(_ fact: WorkFact) -> some View {
        Group {
            switch fact.words {
            case let .lines(added, removed): ChangeCounts(added: added, removed: removed, style: Sized.fact)
            case let .text(text):
                Text(text)
                    .accessibilityLabel(fact.inFull ?? text)
                    .type(Sized.note)
                    .foregroundStyle(fact.tone == .bad ? HG.bad : fact.tone == .strong ? HG.ink : HG.muted)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
        }
        .frame(minHeight: Sized.factHeight)
        .contentShape(Rectangle().inset(by: Sized.factReach))
    }
}

extension WorkPlace {
    fileprivate var hint: String {
        switch self {
        case .changes: return Copy.Fact.opensChanges
        case .checks: return Copy.Fact.opensChecks
        case .clash: return Copy.Fact.opensClash
        case .main: return Copy.Fact.opensMain
        }
    }
}

/// Side by side from the left, and on to the next line where there is no room. In a line,
/// a lower box stands at the middle of the highest one.
struct Flow: Layout {
    var spacing: CGFloat = 16
    var lineSpacing: CGFloat = 0
    /// Every line ends at the right edge.
    var isTrailing = false

    /// The places of boxes of these sizes, and how high all of it gets.
    static func places(_ sizes: [CGSize], in width: CGFloat, spacing: CGFloat, lineSpacing: CGFloat,
                       isTrailing: Bool = false) -> (points: [CGPoint], size: CGSize) {
        var points: [CGPoint] = [], lines: [Range<Int>] = []
        var (x, y, lineHeight, widest) = (CGFloat(0), CGFloat(0), CGFloat(0), CGFloat(0))
        var first = 0
        func center() {
            for index in first..<points.count { points[index].y += (lineHeight - sizes[index].height) / 2 }
            lines.append(first..<points.count)
            first = points.count
        }
        for size in sizes {
            if x > 0, x + size.width > width + 0.5 {
                center()
                (x, y) = (0, y + lineHeight + lineSpacing)
                lineHeight = 0
            }
            points.append(CGPoint(x: x, y: y))
            widest = max(widest, x + size.width)
            x += size.width + spacing
            lineHeight = max(lineHeight, size.height)
        }
        center()
        for line in lines where isTrailing && !line.isEmpty {
            let left = widest - points[line.upperBound - 1].x - sizes[line.upperBound - 1].width
            for index in line { points[index].x += left }
        }
        return (points, CGSize(width: widest, height: y + lineHeight))
    }

    private func sizes(_ subviews: Subviews, in width: CGFloat) -> [CGSize] {
        subviews.map { view in
            let size = view.sizeThatFits(.unspecified)
            return size.width > width ? view.sizeThatFits(ProposedViewSize(width: width, height: nil)) : size
        }
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width ?? .infinity
        return Self.places(sizes(subviews, in: width), in: width, spacing: spacing, lineSpacing: lineSpacing).size
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let sizes = sizes(subviews, in: bounds.width)
        let places = Self.places(sizes, in: bounds.width, spacing: spacing, lineSpacing: lineSpacing, isTrailing: isTrailing).points
        for (index, view) in subviews.enumerated() {
            view.place(at: CGPoint(x: bounds.minX + places[index].x, y: bounds.minY + places[index].y), proposal: ProposedViewSize(sizes[index]))
        }
    }
}
