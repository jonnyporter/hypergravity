import SwiftUI

/// The line above each part of a changed file: where it is, and what can be done with it.
struct PartHead: View {
    let bound: BoundPart
    let place: DiffPlace
    let hasTopRule: Bool
    let actions: DiffPartActions?
    let sidePadding: CGFloat
    let onComment: (DiffCommentAnchor) -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 12))
        layout {
            HStack(spacing: 8) { spot }.frame(maxWidth: .infinity, alignment: .leading)
            if let actions { HStack(spacing: 0) { buttons(actions) }.fixedSize() }
        }
        .padding(.leading, sidePadding)
        // The picture ends where the text of the page ends, a finger may touch around it.
        .padding(.trailing, max(0, sidePadding - (Sized.iconSide - Sized.iconSmall) / 2))
        .padding(.vertical, 2)
        .frame(maxWidth: .infinity, minHeight: Sized.iconSide, alignment: .leading)
        .background { HG.code }
        .overlay(alignment: .top) { if hasTopRule { Rule() } }
        .overlay(alignment: .bottom) { Rule() }
    }

    @ViewBuilder private var spot: some View {
        let spot = PartSpot(bound.part.header.isEmpty ? place.header : bound.part.header)
        if let line = spot.line {
            Text(Copy.Review.noteOnLine(line)).type(Sized.note).foregroundStyle(HG.muted).lineLimit(1).layoutPriority(2)
        }
        if bound.part.excluded {
            Text(Copy.Changes.leftOutPart).type(Sized.note).foregroundStyle(HG.ink).lineLimit(1).layoutPriority(1)
        }
        if !spot.inside.isEmpty {
            Text(verbatim: spot.inside).type(.monoSmall).foregroundStyle(HG.dim).lineLimit(1).truncationMode(.tail)
        }
    }

    @ViewBuilder private func buttons(_ actions: DiffPartActions) -> some View {
        let isBusy = actions.inFlightPartIDs.contains(bound.target.partID), isOut = bound.part.excluded
        if let onTakeBack = actions.onTakeBackPart {
            IconButton(.undo, Copy.Changes.takeBack, size: Sized.iconSmall) { onTakeBack(bound.target) }
                .disabled(!actions.isInReach || isBusy || !bound.target.canUndo)
        }
        if actions.onCreateComment != nil {
            IconButton(.talk, Copy.Changes.comment, size: Sized.iconSmall) {
                onComment(DiffCommentAnchor.forPart(bound, lines: place.lines))
            }
            .disabled(!actions.isInReach)
        }
        if let onSetIncluded = actions.onSetPartIncluded {
            // Lit as long as the part goes along into the commit.
            IconButton(.check, isOut ? Copy.Changes.include : Copy.Changes.leaveOut, size: Sized.iconSmall,
                       color: isOut ? HG.dim : HG.accentText) { onSetIncluded(bound.target, isOut) }
                .disabled(!actions.isInReach || isBusy)
        }
    }
}

/// "@@ -10,7 +10,9 @@ func parse()" says nothing to most people. This is the line where the part begins now, and
/// what it stands in.
struct PartSpot: Equatable {
    var line: Int?
    var inside = ""

    init(_ header: String) {
        guard header.hasPrefix("@@"), let end = header.dropFirst(2).range(of: " @@") else {
            inside = header.trimmingCharacters(in: .whitespaces)
            return
        }
        let ranges = header[..<end.lowerBound].split(separator: " ")
        func start(_ sign: Character) -> Int? {
            guard let range = ranges.last(where: { $0.first == sign }),
                  let line = Int(range.dropFirst().prefix(while: \.isNumber)), line > 0 else { return nil }
            return line
        }
        line = start("+") ?? start("-")
        inside = header[end.upperBound...].drop { $0 == "@" }.trimmingCharacters(in: .whitespaces)
    }
}
