import SwiftUI

private enum GraphMetrics {
    static let trackWidth: CGFloat = 44
    static let trackGap: CGFloat = 12
    static let spineX: CGFloat = 12
    static let spineStroke: CGFloat = 2
    static let branchX: CGFloat = 34
    static let nodeDiameter: CGFloat = 10
    static let haloDiameter: CGFloat = 14
    static let haloStroke: CGFloat = 1.25
    static let ringStroke: CGFloat = 1.75
    static let innerDotDiameter: CGFloat = 4
    static let armStroke: CGFloat = 1.5
    static let armBend: CGFloat = 6
    static let topCapHeight: CGFloat = 8
    #if os(macOS)
    static let rowMinHeight: CGFloat = 48
    static let nodeY: CGFloat = 20
    #else
    static let rowMinHeight: CGFloat = 56
    static let nodeY: CGFloat = 22
    #endif
}

/// Vertical main-branch timeline with lost, open, and landed pieces.
struct ProjectGraphView: View {
    let graph: ProjectGraph
    @Binding var filter: String
    @Binding var foldState: ProjectGraph.GroupState
    let onSelectPiece: (String) -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if graph.showsFilter {
                filterField
                    .padding(.bottom, 16)
            }

            VStack(alignment: .leading, spacing: 0) {
                Text(verbatim: graph.target)
                    .type(Sized.mono)
                    .foregroundStyle(HG.muted)
                    .padding(.leading, GraphMetrics.spineX)
                    .padding(.bottom, 4)
                    .accessibilityAddTraits(.isHeader)

                if graph.allRows.isEmpty && graph.moreLandedText == nil {
                    Text(Copy.Project.noMatches)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .padding(.leading, GraphMetrics.spineX)
                        .padding(.top, 8)
                } else {
                    topCap
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(graph.lostRows) { row in
                            graphRow(row)
                        }
                        if let fold = graph.lostFold {
                            foldRow(fold)
                        }
                        ForEach(graph.openRows) { row in
                            graphRow(row)
                        }
                        if let fold = graph.openFold {
                            foldRow(fold)
                        }
                        ForEach(graph.landedRows) { row in
                            graphRow(row)
                        }
                        if let fold = graph.landedFold {
                            foldRow(fold)
                        }
                        if let more = graph.moreLandedText {
                            moreLandedRow(more)
                        }
                    }
                }
            }
            .accessibilityElement(children: .contain)
            .accessibilityLabel(graph.accessibilityLabel)
            .accessibilityValue(graph.accessibilityValue)
        }
    }

    private var filterField: some View {
        TextField(Copy.Project.filterPlaceholder, text: $filter)
            .textFieldStyle(.plain)
            .type(Sized.row)
            .foregroundStyle(HG.ink)
            .autocorrectionDisabled()
            #if os(iOS)
            .textInputAutocapitalization(.never)
            #endif
            .padding(.horizontal, 12)
            .padding(.vertical, Sized.fieldPadding)
            .codeSurface()
    }

    private var topCap: some View {
        Canvas { context, size in
            var line = Path()
            line.move(to: CGPoint(x: GraphMetrics.spineX, y: 0))
            line.addLine(to: CGPoint(x: GraphMetrics.spineX, y: size.height + 0.5))
            context.stroke(line, with: .color(color(for: .active)), lineWidth: GraphMetrics.spineStroke)
        }
        .frame(width: GraphMetrics.trackWidth, height: GraphMetrics.topCapHeight)
        .accessibilityHidden(true)
    }

    private func graphRow(_ row: ProjectGraph.Row) -> some View {
        Button { onSelectPiece(row.piece.id) } label: {
            HStack(alignment: .top, spacing: GraphMetrics.trackGap) {
                trackCanvas(row)
                    .frame(width: GraphMetrics.trackWidth)
                    .frame(maxHeight: .infinity)
                    .accessibilityHidden(true)

                VStack(alignment: .leading, spacing: 2) {
                    if typeSize.isAccessibilitySize {
                        titleText(row)
                        if !row.piece.note.isEmpty { noteText(row) }
                        if let time = row.trailingTime { timeText(time) }
                        if let clash = row.clash { clashText(clash) }
                    } else {
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            titleText(row)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            if let time = row.trailingTime { timeText(time) }
                        }
                        if !row.piece.note.isEmpty { noteText(row) }
                        if let clash = row.clash { clashText(clash) }
                    }
                }
                .padding(.vertical, 8)
                .frame(maxWidth: .infinity, minHeight: GraphMetrics.rowMinHeight, alignment: .topLeading)
                .overlay(alignment: .top) {
                    if row.hasRule { Rule() }
                }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .accessibilityLabel(row.accessibilityLabel)
        .accessibilityValue(row.accessibilityValue)
        .accessibilityHint(row.accessibilityHint)
    }

    private func titleText(_ row: ProjectGraph.Row) -> some View {
        let isOlderLanded: Bool
        if case let .spineDot(isRecent) = row.node {
            isOlderLanded = !isRecent
        } else {
            isOlderLanded = false
        }
        return Text(verbatim: row.piece.title)
            .type(row.piece.stage == .landed ? Sized.row : Sized.strong)
            .foregroundStyle(isOlderLanded ? HG.muted : HG.ink)
            .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func noteText(_ row: ProjectGraph.Row) -> some View {
        Text(verbatim: row.piece.note)
            .type(Sized.note)
            .foregroundStyle(row.piece.stage == .lost ? HG.bad : HG.muted)
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func clashText(_ clash: ProjectGraph.ClashInfo) -> some View {
        Text(verbatim: clash.text)
            .type(Sized.note)
            .foregroundStyle(clash.kind == .main ? HG.bad : HG.muted)
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func timeText(_ time: String) -> some View {
        Text(verbatim: time)
            .type(Sized.note)
            .foregroundStyle(HG.muted)
            .fixedSize()
    }

    private func foldRow(_ fold: ProjectGraph.FoldControl) -> some View {
        HStack(alignment: .center, spacing: GraphMetrics.trackGap) {
            spineCanvas(above: fold.spineAbove, below: fold.spineBelow)
                .frame(width: GraphMetrics.trackWidth)
                .frame(maxHeight: .infinity)
                .accessibilityHidden(true)

            Button(fold.title) { foldState.toggle(fold.group) }
                .plainButton()
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .overlay(alignment: .top) {
                    if fold.hasRule { Rule() }
                }
        }
    }

    private func moreLandedRow(_ text: String) -> some View {
        HStack(alignment: .center, spacing: GraphMetrics.trackGap) {
            spineCanvas(above: .quiet, below: nil)
                .frame(width: GraphMetrics.trackWidth)
                .frame(maxHeight: .infinity)
                .accessibilityHidden(true)

            Text(verbatim: text)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
                .padding(.vertical, 10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .overlay(alignment: .top) { Rule() }
        }
    }

    private func spineCanvas(above: ProjectGraph.LineTone?, below: ProjectGraph.LineTone?) -> some View {
        Canvas { context, size in
            let midY = size.height / 2
            if let above {
                let endY = (below == above) ? size.height + 0.5 : midY
                var path = Path()
                path.move(to: CGPoint(x: GraphMetrics.spineX, y: -0.5))
                path.addLine(to: CGPoint(x: GraphMetrics.spineX, y: endY))
                context.stroke(path, with: .color(color(for: above)), lineWidth: GraphMetrics.spineStroke)
            }
            if let below, above != below {
                var path = Path()
                path.move(to: CGPoint(x: GraphMetrics.spineX, y: midY))
                path.addLine(to: CGPoint(x: GraphMetrics.spineX, y: size.height + 0.5))
                context.stroke(path, with: .color(color(for: below)), lineWidth: GraphMetrics.spineStroke)
            }
        }
    }

    private func trackCanvas(_ row: ProjectGraph.Row) -> some View {
        Canvas { context, size in
            let spineX = GraphMetrics.spineX
            let branchX = GraphMetrics.branchX
            let nodeY = min(GraphMetrics.nodeY, size.height / 2)
            let bend = min(GraphMetrics.armBend, nodeY)
            let radius = GraphMetrics.nodeDiameter / 2
            let haloRadius = GraphMetrics.haloDiameter / 2

            if let above = row.spineAbove {
                let endY: CGFloat
                if row.spineBelow != nil {
                    endY = nodeY
                } else if row.arm != nil {
                    endY = nodeY - bend
                } else {
                    endY = nodeY
                }
                var path = Path()
                path.move(to: CGPoint(x: spineX, y: -0.5))
                path.addLine(to: CGPoint(x: spineX, y: endY))
                context.stroke(path, with: .color(color(for: above)), lineWidth: GraphMetrics.spineStroke)
            }

            if let below = row.spineBelow {
                var path = Path()
                path.move(to: CGPoint(x: spineX, y: nodeY))
                path.addLine(to: CGPoint(x: spineX, y: size.height + 0.5))
                context.stroke(path, with: .color(color(for: below)), lineWidth: GraphMetrics.spineStroke)
            }

            if let arm = row.arm {
                let armEndX: CGFloat
                if case .branchLost = row.node {
                    armEndX = branchX - haloRadius
                } else {
                    armEndX = branchX - radius
                }
                var path = Path()
                path.move(to: CGPoint(x: spineX, y: nodeY - bend))
                path.addQuadCurve(
                    to: CGPoint(x: spineX + bend, y: nodeY),
                    control: CGPoint(x: spineX, y: nodeY)
                )
                path.addLine(to: CGPoint(x: armEndX, y: nodeY))
                let style = arm.isDashed
                    ? StrokeStyle(lineWidth: GraphMetrics.armStroke, lineCap: .butt, lineJoin: .round, dash: [3, 3])
                    : StrokeStyle(lineWidth: GraphMetrics.armStroke, lineCap: .round, lineJoin: .round)
                context.stroke(path, with: .color(color(for: arm.tone)), style: style)
            }

            switch row.node {
            case let .spineDot(isRecent):
                let rect = CGRect(
                    x: spineX - radius,
                    y: nodeY - radius,
                    width: GraphMetrics.nodeDiameter,
                    height: GraphMetrics.nodeDiameter
                )
                context.fill(Path(ellipseIn: rect), with: .color(isRecent ? HG.ink : HG.muted))

            case .spineBrokenRing:
                let rect = CGRect(
                    x: spineX - radius,
                    y: nodeY - radius,
                    width: GraphMetrics.nodeDiameter,
                    height: GraphMetrics.nodeDiameter
                )
                context.fill(Path(ellipseIn: rect), with: .color(HG.background))
                let style = StrokeStyle(lineWidth: GraphMetrics.ringStroke, lineCap: .butt)
                context.stroke(brokenArc(center: CGPoint(x: spineX, y: nodeY), radius: radius, start: 0.07, end: 0.43), with: .color(HG.muted), style: style)
                context.stroke(brokenArc(center: CGPoint(x: spineX, y: nodeY), radius: radius, start: 0.57, end: 0.93), with: .color(HG.muted), style: style)

            case let .branchRing(tone, hasInnerDot):
                let rect = CGRect(
                    x: branchX - radius,
                    y: nodeY - radius,
                    width: GraphMetrics.nodeDiameter,
                    height: GraphMetrics.nodeDiameter
                )
                let ring = Path(ellipseIn: rect)
                context.fill(ring, with: .color(HG.background))
                context.stroke(ring, with: .color(color(for: tone)), lineWidth: GraphMetrics.ringStroke)
                if hasInnerDot {
                    let dotRadius = GraphMetrics.innerDotDiameter / 2
                    let dotRect = CGRect(
                        x: branchX - dotRadius,
                        y: nodeY - dotRadius,
                        width: GraphMetrics.innerDotDiameter,
                        height: GraphMetrics.innerDotDiameter
                    )
                    context.fill(Path(ellipseIn: dotRect), with: .color(HG.muted))
                }

            case .branchLost:
                let haloRect = CGRect(
                    x: branchX - haloRadius,
                    y: nodeY - haloRadius,
                    width: GraphMetrics.haloDiameter,
                    height: GraphMetrics.haloDiameter
                )
                let halo = Path(ellipseIn: haloRect)
                context.fill(halo, with: .color(HG.background))
                context.stroke(halo, with: .color(HG.bad), lineWidth: GraphMetrics.haloStroke)

                let dotRect = CGRect(
                    x: branchX - radius,
                    y: nodeY - radius,
                    width: GraphMetrics.nodeDiameter,
                    height: GraphMetrics.nodeDiameter
                )
                context.fill(Path(ellipseIn: dotRect), with: .color(HG.bad))
            }
        }
    }

    private func brokenArc(center: CGPoint, radius: CGFloat, start: Double, end: Double) -> Path {
        // Matches StatusMark.unfinished: trimmed 0.07..0.43 and 0.57..0.93 rotated by 90 degrees.
        let startAngle = Angle.degrees(start * 360 + 90)
        let endAngle = Angle.degrees(end * 360 + 90)
        var path = Path()
        path.addArc(center: center, radius: radius, startAngle: startAngle, endAngle: endAngle, clockwise: false)
        return path
    }

    private func color(for tone: ProjectGraph.LineTone) -> Color {
        switch tone {
        case .active: return HG.muted
        case .quiet: return HG.rule
        case .accent: return HG.accent
        case .ink: return HG.ink
        case .bad: return HG.bad
        }
    }
}
