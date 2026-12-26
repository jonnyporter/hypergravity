import SwiftUI

// MARK: - Split row layout

/// Groups side-by-side rows into 120-row blocks, breaking cleanly after lines with comments or an open editor.
struct SplitDiffLayout {
    enum Chunk: Identifiable {
        case rows(placeID: Int, [SplitRow])
        case comment(LineComment)
        case editor(DiffCommentAnchor)

        var id: String {
            switch self {
            case let .rows(placeID, rows):
                if let first = rows.first {
                    return "rows:\(placeID):\(first.id)"
                }
                return "rows:\(placeID):empty"
            case let .comment(comment):
                return "comment:\(comment.id)"
            case let .editor(anchor):
                return "editor:\(anchor.path):\(anchor.side.rawValue):\(anchor.line ?? -1):\(anchor.partID ?? "")"
            }
        }
    }

    struct Section: Identifiable {
        let place: DiffPlace
        let chunks: [Chunk]
        let headerEditor: DiffCommentAnchor?

        var id: Int { place.id }
    }

    let sections: [Section]
    let unmatchedComments: [LineComment]
    let unmatchedEditor: DiffCommentAnchor?

    static func tappedLine(y: CGFloat, pitch: CGFloat, in rows: [SplitRow], side: LineComment.Side) -> DiffLine? {
        guard pitch > 0, y >= 0 else { return nil }
        let index = Int(y / pitch)
        guard rows.indices.contains(index) else { return nil }
        let row = rows[index]
        guard !row.isGap else { return nil }
        let line = side == .old ? row.old : row.new
        guard let line, line.isCommentable else { return nil }
        // Context lines anchor under .new in the helper and layout, so left-side taps use the paired new-side number.
        if side == .old, line.kind == .context, let pairedNew = row.new, pairedNew.isCommentable {
            return pairedNew
        }
        return line
    }

    static func make(
        places: [DiffPlace],
        path: String?,
        partBindings: [Int: BoundPart] = [:],
        comments: [LineComment] = [],
        editing: DiffCommentAnchor? = nil
    ) -> SplitDiffLayout {
        let fileComments = path.map { target in comments.filter { $0.path == target } } ?? []
        var matchedCommentIDs: Set<String> = []
        var placedEditor = false
        var sections: [Section] = []

        // Build split rows once across all places so carried line offsets stay accurate in later hunks.
        let nonEmptyPlaces = places.filter { !$0.lines.isEmpty }
        let allRows = SplitRows.make(nonEmptyPlaces)
        var rowsByPlace: [[SplitRow]] = []
        var currentRows: [SplitRow] = []
        for row in allRows {
            if row.isGap {
                if !currentRows.isEmpty {
                    rowsByPlace.append(currentRows)
                    currentRows = []
                }
            } else {
                currentRows.append(row)
            }
        }
        if !currentRows.isEmpty {
            rowsByPlace.append(currentRows)
        }

        for (placeIndex, place) in nonEmptyPlaces.enumerated() {
            let rows = placeIndex < rowsByPlace.count ? rowsByPlace[placeIndex] : []
            var chunks: [Chunk] = []
            var pendingRows: [SplitRow] = []
            let bound = partBindings[place.id]

            func flushRows() {
                guard !pendingRows.isEmpty else { return }
                for start in stride(from: 0, to: pendingRows.count, by: DiffRowLayout.blockSize) {
                    let slice = Array(pendingRows[start..<min(start + DiffRowLayout.blockSize, pendingRows.count)])
                    chunks.append(.rows(placeID: place.id, slice))
                }
                pendingRows = []
            }

            for row in rows {
                pendingRows.append(row)
                guard !row.isGap else { continue }

                var rowComments: [LineComment] = []
                if let path {
                    // Context lines sit on both sides; match them once under .new to avoid duplicate rows.
                    if let oldLine = row.old, oldLine.kind == .removed {
                        rowComments += DiffCommentMatcher.comments(for: oldLine, path: path, in: fileComments)
                    }
                    if let newLine = row.new {
                        rowComments += DiffCommentMatcher.comments(for: newLine, path: path, in: fileComments)
                    }
                }

                let hasEditorHere: Bool = {
                    guard !placedEditor, let editing, let path, editing.path == path, let lineNumber = editing.line else {
                        return false
                    }
                    let matchesOld = row.old.map { $0.kind == .removed && $0.number == lineNumber && $0.commentSide == editing.side } ?? false
                    let matchesNew = row.new.map { $0.number == lineNumber && $0.commentSide == editing.side } ?? false
                    return matchesOld || matchesNew
                }()

                if !rowComments.isEmpty || hasEditorHere {
                    flushRows()
                    for comment in rowComments where matchedCommentIDs.insert(comment.id).inserted {
                        chunks.append(.comment(comment))
                    }
                    if hasEditorHere, let editing {
                        placedEditor = true
                        chunks.append(.editor(editing))
                    }
                }
            }
            flushRows()

            var headerEditor: DiffCommentAnchor?
            if !placedEditor, let editing, let path, editing.path == path,
               editing.line == nil, let bound, editing.partID == bound.target.partID {
                headerEditor = editing
                placedEditor = true
            }

            if !chunks.isEmpty || headerEditor != nil {
                sections.append(Section(place: place, chunks: chunks, headerEditor: headerEditor))
            }
        }

        let unmatched = fileComments.filter { !matchedCommentIDs.contains($0.id) }
        let unmatchedEditor: DiffCommentAnchor? = {
            guard !placedEditor, let editing, let path, editing.path == path else { return nil }
            return editing
        }()
        return SplitDiffLayout(
            sections: sections,
            unmatchedComments: unmatched,
            unmatchedEditor: unmatchedEditor
        )
    }
}

// MARK: - Side by side lines

private struct DiffItemHeightsKey: PreferenceKey {
    static var defaultValue: [String: CGFloat] = [:]

    static func reduce(value: inout [String: CGFloat], nextValue: () -> [String: CGFloat]) {
        value.merge(nextValue()) { _, latest in latest }
    }
}

private enum DiffOverlayItem: Identifiable {
    case partHeader(id: String, bound: BoundPart, place: DiffPlace, hasTopRule: Bool)
    case sectionRule(id: String)
    case splitRows(id: String, rows: [SplitRow], excluded: Bool, bound: BoundPart?, anchorOffset: Int?, anchorID: String?)
    case unifiedLines(id: String, lines: [DiffLine?], excluded: Bool, bound: BoundPart?, anchorOffset: Int?, anchorID: String?)
    case comment(id: String, comment: LineComment, label: String)
    case editor(id: String, anchor: DiffCommentAnchor)

    var id: String {
        switch self {
        case .partHeader(let id, _, _, _),
             .sectionRule(let id),
             .splitRows(let id, _, _, _, _, _),
             .unifiedLines(let id, _, _, _, _, _),
             .comment(let id, _, _),
             .editor(let id, _):
            return id
        }
    }
}

/// Changed lines drawn in two equal halves with a thin rule between them. Each half scrolls
/// sideways together across all hunks.
struct SplitDiffLines: View {
    let places: [DiffPlace]
    var language: CodeLanguage?
    var path: String?
    /// Canonical server hunk bindings keyed by `DiffPlace.id`.
    var partBindings: [Int: BoundPart] = [:]
    var comments: [LineComment] = []
    var partActions: DiffPartActions?
    var sidePadding: CGFloat = Sized.side
    /// Optional shared store so unsaved drafts survive resizing, layout switches, and collapsing files.
    var externalDraftStore: Binding<DiffCommentDraftStore>?
    var scrollTarget: ChangesTarget?
    var onCommentFocusChange: ((String, Bool) -> Void)?

    @ScaledMetric(relativeTo: .footnote) private var pitch: CGFloat = 21
    @ScaledMetric(relativeTo: .footnote) private var numberWidth: CGFloat = 42
    @ScaledMetric(relativeTo: .footnote) private var signWidth: CGFloat = 22
    @State private var width: CGFloat = 0
    @State private var localDraftStore = DiffCommentDraftStore()
    @State private var itemHeights: [String: CGFloat] = [:]

    /// Rows are drawn in blocks, so a long file does not become one view per line.
    private struct Block: Identifiable {
        let id: Int
        let rows: ArraySlice<SplitRow>
    }

    private var draftStoreBinding: Binding<DiffCommentDraftStore> {
        externalDraftStore ?? $localDraftStore
    }

    private var activeDraftStore: DiffCommentDraftStore {
        draftStoreBinding.wrappedValue
    }

    private var hasInteractiveContent: Bool {
        let hasEditorHere = path != nil && activeDraftStore.editing?.path == path
        return !partBindings.isEmpty || !comments.isEmpty || hasEditorHere || partActions?.onCreateComment != nil
    }

    var body: some View {
        Group {
            if hasInteractiveContent {
                interactiveBody
            } else {
                compactBody
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background {
            GeometryReader { proxy in
                Color.clear
                    .onAppear { width = proxy.size.width }
                    .onChange(of: proxy.size.width) { _, new in width = new }
            }
        }
        .onChange(of: path) { _, newPath in
            draftStoreBinding.wrappedValue.switchPath(to: newPath)
        }
        .onPreferenceChange(DiffItemHeightsKey.self) { next in
            if next != itemHeights { itemHeights = next }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Screen.labelChangedLines)
    }

    private var compactBody: some View {
        let rows = SplitRows.make(places)
        let blocks = stride(from: 0, to: rows.count, by: DiffRowLayout.blockSize).map {
            Block(id: $0, rows: rows[$0..<min($0 + DiffRowLayout.blockSize, rows.count)])
        }
        let numbers = numberColumnWidth(for: rows)
        let halfWidth = max(0, (width - 1) / 2)

        return HStack(alignment: .top, spacing: 1) {
            half(.old, blocks: blocks, numberWidth: numbers, minWidth: halfWidth)
            half(.new, blocks: blocks, numberWidth: numbers, minWidth: halfWidth)
        }
        .overlay {
            HG.rule
                .frame(width: 1)
                .accessibilityHidden(true)
        }
    }

    private var interactiveBody: some View {
        let layout = SplitDiffLayout.make(
            places: places, path: path, partBindings: partBindings, comments: comments, editing: activeDraftStore.editing
        )
        let allRows = layout.sections.flatMap { section in
            section.chunks.flatMap { chunk -> [SplitRow] in
                if case let .rows(_, rows) = chunk { return rows }
                return []
            }
        }
        let numbers = numberColumnWidth(for: allRows)
        let halfWidth = max(0, (width - 1) / 2)
        let items = displayItems(from: layout)

        // Code chunks sit in one horizontal ScrollView per side so multi-hunk diffs scroll together;
        // full-width headers, comments, and editors sit in a non-scrolling overlay matched by measured height.
        return ZStack(alignment: .topLeading) {
            HStack(alignment: .top, spacing: 1) {
                interactiveHalf(.old, items: items, numberWidth: numbers, minWidth: halfWidth)
                interactiveHalf(.new, items: items, numberWidth: numbers, minWidth: halfWidth)
            }
            .overlay {
                HG.rule
                    .frame(width: 1)
                    .accessibilityHidden(true)
            }

            VStack(alignment: .leading, spacing: 0) {
                ForEach(items) { item in
                    switch item {
                    case .partHeader(_, let bound, let place, let hasTopRule):
                        DiffPartHeader(
                            bound: bound,
                            place: place,
                            hasTopRule: hasTopRule,
                            partActions: partActions,
                            sidePadding: sidePadding
                        ) { anchor in
                            draftStoreBinding.wrappedValue.open(anchor)
                        }
                        .measureHeight(id: item.id)
                    case .sectionRule:
                        Rule().measureHeight(id: item.id)
                    case .splitRows(_, let rows, _, _, let anchorOffset, let anchorID):
                        rowSpacer(height: pitch * CGFloat(rows.count), anchorOffset: anchorOffset, anchorID: anchorID, pitch: pitch)
                    case .unifiedLines:
                        EmptyView()
                    case .comment(_, let comment, let label):
                        SplitCommentRow(
                            comment: comment,
                            label: label,
                            isInReach: partActions?.isInReach ?? true,
                            sidePadding: sidePadding,
                            onUpdate: partActions?.onUpdateComment,
                            onDelete: partActions?.onDeleteComment,
                            onFocusChange: onCommentFocusChange
                        )
                        .measureHeight(id: item.id)
                    case .editor(_, let anchor):
                        SplitCommentEditorView(
                            anchor: anchor,
                            draftStore: draftStoreBinding,
                            partActions: partActions,
                            sidePadding: sidePadding,
                            onFocusChange: onCommentFocusChange
                        )
                        .measureHeight(id: item.id)
                    }
                }
            }
        }
    }

    private func displayItems(from layout: SplitDiffLayout) -> [DiffOverlayItem] {
        var items: [DiffOverlayItem] = []
        var placedAnchor = false
        let targetID = scrollTarget.map(ChangesScrollAnchor.lineID)

        for (index, section) in layout.sections.enumerated() {
            let bound = partBindings[section.place.id]
            if let bound {
                items.append(.partHeader(id: "header:\(section.place.id)", bound: bound, place: section.place, hasTopRule: index > 0))
            } else if index > 0 {
                items.append(.sectionRule(id: "rule:\(section.place.id)"))
            }
            if let headerEditor = section.headerEditor {
                items.append(.editor(id: "headerEditor:\(section.place.id):\(headerEditor.partID ?? "")", anchor: headerEditor))
            }
            for chunk in section.chunks {
                switch chunk {
                case let .rows(_, rows):
                    var anchorOffset: Int?
                    var anchorID: String?
                    if !placedAnchor, let path,
                       let offset = ChangesScrollAnchor.matchingSplitRowOffset(in: rows, path: path, target: scrollTarget) {
                        placedAnchor = true
                        anchorOffset = offset
                        anchorID = targetID
                    }
                    items.append(.splitRows(
                        id: chunk.id,
                        rows: rows,
                        excluded: bound?.part.excluded == true,
                        bound: bound,
                        anchorOffset: anchorOffset,
                        anchorID: anchorID
                    ))
                case let .comment(comment):
                    items.append(.comment(id: chunk.id, comment: comment, label: Copy.Changes.comment))
                case let .editor(anchor):
                    items.append(.editor(id: chunk.id, anchor: anchor))
                }
            }
        }
        for comment in layout.unmatchedComments {
            items.append(.comment(
                id: "unmatchedComment:\(comment.id)",
                comment: comment,
                label: comment.line.map(Copy.Changes.commentOnLine) ?? Copy.Changes.comment
            ))
        }
        if let unmatchedEditor = layout.unmatchedEditor {
            items.append(.editor(
                id: "unmatchedEditor:\(unmatchedEditor.path):\(unmatchedEditor.side.rawValue):\(unmatchedEditor.line ?? -1)",
                anchor: unmatchedEditor
            ))
        }
        return items
    }

    private func interactiveHalf(
        _ side: SplitSide,
        items: [DiffOverlayItem],
        numberWidth: CGFloat,
        minWidth: CGFloat
    ) -> some View {
        Sideways {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(items) { item in
                    switch item {
                    case .splitRows(_, let rows, let excluded, let bound, _, _):
                        SplitDiffBlock(
                            rows: rows,
                            side: side,
                            pitch: pitch,
                            numberWidth: numberWidth,
                            signWidth: signWidth,
                            minWidth: minWidth,
                            language: language,
                            onTapLine: lineTapHandler(bound: bound)
                        )
                        .opacity(excluded ? 0.55 : 1)
                    case .unifiedLines:
                        EmptyView()
                    case .partHeader, .sectionRule, .comment, .editor:
                        Color.clear
                            .frame(minWidth: minWidth)
                            .frame(height: max(0, itemHeights[item.id] ?? 0))
                            .accessibilityHidden(true)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func numberColumnWidth(for rows: [SplitRow]) -> CGFloat {
        let maxNumber = rows.reduce(0) { best, row in
            max(best, row.old?.number ?? 0, row.new?.number ?? 0)
        }
        let digits = String(maxNumber).count
        return max(numberWidth, CGFloat(digits) * numberWidth * 0.2 + numberWidth * 0.3)
    }

    private func half(_ side: SplitSide, blocks: [Block], numberWidth: CGFloat, minWidth: CGFloat) -> some View {
        Sideways {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(blocks) { block in
                    SplitDiffBlock(
                        rows: Array(block.rows),
                        side: side,
                        pitch: pitch,
                        numberWidth: numberWidth,
                        signWidth: signWidth,
                        minWidth: minWidth,
                        language: language
                    )
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func lineTapHandler(bound: BoundPart?) -> ((DiffLine) -> Void)? {
        guard let path, partActions?.onCreateComment != nil else { return nil }
        return { line in
            guard let anchor = DiffCommentAnchor.forLine(path: path, line: line, boundPart: bound) else { return }
            draftStoreBinding.wrappedValue.open(anchor)
        }
    }
}

/// Single-column Step 3 diff sharing `SplitDiffLines`' draft store binding, horizontal scroll sync, and scroll anchors.
struct UnifiedDiffLines: View {
    let places: [DiffPlace]
    var language: CodeLanguage?
    var path: String
    var partBindings: [Int: BoundPart] = [:]
    var comments: [LineComment] = []
    var partActions: DiffPartActions?
    var sidePadding: CGFloat = Sized.side
    @Binding var externalDraftStore: DiffCommentDraftStore
    var scrollTarget: ChangesTarget?
    var onCommentFocusChange: ((String, Bool) -> Void)?

    @ScaledMetric(relativeTo: .footnote) private var pitch: CGFloat = 21
    @ScaledMetric(relativeTo: .footnote) private var numberWidth: CGFloat = 42
    @ScaledMetric(relativeTo: .footnote) private var signWidth: CGFloat = 22
    @State private var width: CGFloat = 0
    @State private var itemHeights: [String: CGFloat] = [:]

    var body: some View {
        let layout = DiffRowLayout.make(
            places: places, path: path, partBindings: partBindings, comments: comments, editing: externalDraftStore.editing
        )
        let highest = layout.sections.flatMap { $0.place.lines.compactMap(\.number) }.max() ?? 0
        let numbers = DiffLines.numberWidth(highest, at: numberWidth)
        let items = displayItems(from: layout)

        return ZStack(alignment: .topLeading) {
            Sideways {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(items) { item in
                    switch item {
                    case .unifiedLines(_, let lines, let excluded, let bound, _, _):
                        DiffBlock(
                            lines: lines,
                            pitch: pitch,
                            numberWidth: numbers,
                            signWidth: signWidth,
                            minWidth: width,
                            language: language,
                            onTapLine: lineTapHandler(bound: bound)
                        )
                        .opacity(excluded ? 0.55 : 1)
                    case .splitRows:
                        EmptyView()
                    case .partHeader, .sectionRule, .comment, .editor:
                        Color.clear
                            .frame(minWidth: width)
                            .frame(height: max(0, itemHeights[item.id] ?? 0))
                            .accessibilityHidden(true)
                    }
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            VStack(alignment: .leading, spacing: 0) {
                ForEach(items) { item in
                    switch item {
                    case .partHeader(_, let bound, let place, let hasTopRule):
                        DiffPartHeader(
                            bound: bound,
                            place: place,
                            hasTopRule: hasTopRule,
                            partActions: partActions,
                            sidePadding: sidePadding
                        ) { anchor in
                            externalDraftStore.open(anchor)
                        }
                        .measureHeight(id: item.id)
                    case .sectionRule:
                        Rule().measureHeight(id: item.id)
                    case .unifiedLines(_, let lines, _, _, let anchorOffset, let anchorID):
                        rowSpacer(height: pitch * CGFloat(lines.count), anchorOffset: anchorOffset, anchorID: anchorID, pitch: pitch)
                    case .splitRows:
                        EmptyView()
                    case .comment(_, let comment, let label):
                        SplitCommentRow(
                            comment: comment,
                            label: label,
                            isInReach: partActions?.isInReach ?? true,
                            sidePadding: sidePadding,
                            onUpdate: partActions?.onUpdateComment,
                            onDelete: partActions?.onDeleteComment,
                            onFocusChange: onCommentFocusChange
                        )
                        .measureHeight(id: item.id)
                    case .editor(_, let anchor):
                        SplitCommentEditorView(
                            anchor: anchor,
                            draftStore: $externalDraftStore,
                            partActions: partActions,
                            sidePadding: sidePadding,
                            onFocusChange: onCommentFocusChange
                        )
                        .measureHeight(id: item.id)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background {
            GeometryReader { proxy in
                Color.clear
                    .onAppear { width = proxy.size.width }
                    .onChange(of: proxy.size.width) { _, new in width = new }
            }
        }
        .onChange(of: path) { _, newPath in
            externalDraftStore.switchPath(to: newPath)
        }
        .onPreferenceChange(DiffItemHeightsKey.self) { next in
            if next != itemHeights { itemHeights = next }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Screen.labelChangedLines)
    }

    private func displayItems(from layout: DiffRowLayout) -> [DiffOverlayItem] {
        var items: [DiffOverlayItem] = []
        var placedAnchor = false
        let targetID = scrollTarget.map(ChangesScrollAnchor.lineID)

        for (index, section) in layout.sections.enumerated() {
            let bound = partBindings[section.place.id]
            if let bound {
                items.append(.partHeader(id: "header:\(section.place.id)", bound: bound, place: section.place, hasTopRule: index > 0))
            } else if index > 0 {
                items.append(.sectionRule(id: "rule:\(section.place.id)"))
            }
            if let headerEditor = section.headerEditor {
                items.append(.editor(id: "headerEditor:\(section.place.id):\(headerEditor.partID ?? "")", anchor: headerEditor))
            }
            for chunk in section.chunks {
                switch chunk {
                case let .lines(lines):
                    var anchorOffset: Int?
                    var anchorID: String?
                    if !placedAnchor,
                       let offset = ChangesScrollAnchor.matchingUnifiedLineOffset(in: lines, path: path, target: scrollTarget) {
                        placedAnchor = true
                        anchorOffset = offset
                        anchorID = targetID
                    }
                    items.append(.unifiedLines(
                        id: chunk.id,
                        lines: lines,
                        excluded: bound?.part.excluded == true,
                        bound: bound,
                        anchorOffset: anchorOffset,
                        anchorID: anchorID
                    ))
                case let .comment(comment):
                    items.append(.comment(id: chunk.id, comment: comment, label: Copy.Changes.comment))
                case let .editor(anchor):
                    items.append(.editor(id: chunk.id, anchor: anchor))
                }
            }
        }
        for comment in layout.unmatchedComments {
            items.append(.comment(
                id: "unmatchedComment:\(comment.id)",
                comment: comment,
                label: comment.line.map(Copy.Changes.commentOnLine) ?? Copy.Changes.comment
            ))
        }
        if let unmatchedEditor = layout.unmatchedEditor {
            items.append(.editor(
                id: "unmatchedEditor:\(unmatchedEditor.path):\(unmatchedEditor.side.rawValue):\(unmatchedEditor.line ?? -1)",
                anchor: unmatchedEditor
            ))
        }
        return items
    }

    private func lineTapHandler(bound: BoundPart?) -> ((DiffLine) -> Void)? {
        guard partActions?.onCreateComment != nil else { return nil }
        return { line in
            guard let anchor = DiffCommentAnchor.forLine(path: path, line: line, boundPart: bound) else { return }
            externalDraftStore.open(anchor)
        }
    }
}

private func rowSpacer(height: CGFloat, anchorOffset: Int?, anchorID: String?, pitch: CGFloat) -> some View {
    Group {
        if let anchorOffset, let anchorID {
            // Use real VStack frames instead of .offset so ScrollViewProxy lands on the target line.
            VStack(alignment: .leading, spacing: 0) {
                Color.clear.frame(height: CGFloat(anchorOffset) * pitch)
                Color.clear.frame(height: pitch).id(anchorID)
                Spacer(minLength: 0)
            }
            .frame(height: height)
        } else {
            Color.clear.frame(height: height)
        }
    }
    .allowsHitTesting(false)
    .accessibilityHidden(true)
}

extension View {
    fileprivate func measureHeight(id: String) -> some View {
        background {
            GeometryReader { proxy in
                Color.clear.preference(key: DiffItemHeightsKey.self, value: [id: proxy.size.height])
            }
        }
    }
}

private struct DiffPartHeader: View {
    let bound: BoundPart
    let place: DiffPlace
    let hasTopRule: Bool
    let partActions: DiffPartActions?
    let sidePadding: CGFloat
    let onComment: (DiffCommentAnchor) -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let header = bound.part.header.isEmpty ? place.header : bound.part.header
        let isInReach = partActions?.isInReach ?? true
        let isBusy = partActions?.inFlightPartIDs.contains(bound.target.partID) == true
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 12))

        layout {
            HStack(spacing: 8) {
                Text(verbatim: header)
                    .type(.monoSmall)
                    .foregroundStyle(HG.muted)
                    .lineLimit(1)
                    .truncationMode(.tail)
                if bound.part.excluded {
                    Text(Copy.Changes.leftOutPart)
                        .type(Sized.note)
                        .foregroundStyle(HG.dim)
                        .lineLimit(1)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if let actions = partActions {
                Flow(spacing: 14, lineSpacing: 4) {
                    if let onTakeBack = actions.onTakeBackPart {
                        Button(Copy.Changes.takeBack) { onTakeBack(bound.target) }
                            .plainButton(HG.muted)
                            .disabled(!isInReach || isBusy || !bound.target.canUndo)
                    }
                    if let onSetIncluded = actions.onSetPartIncluded {
                        Button(bound.part.excluded ? Copy.Changes.include : Copy.Changes.leaveOut) {
                            onSetIncluded(bound.target, bound.part.excluded)
                        }
                        .plainButton(isBusy ? HG.dim : HG.muted)
                        .disabled(!isInReach || isBusy)
                    }
                    if actions.onCreateComment != nil {
                        Button(Copy.Changes.comment) {
                            onComment(DiffCommentAnchor.forPart(bound, lines: place.lines))
                        }
                        .plainButton(HG.muted)
                        .disabled(!isInReach)
                    }
                }
            }
        }
        .padding(.horizontal, sidePadding)
        .padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(HG.code)
        .overlay(alignment: .top) { if hasTopRule { Rule() } }
        .overlay(alignment: .bottom) { Rule() }
    }
}

private struct SplitCommentEditorView: View {
    let anchor: DiffCommentAnchor
    @Binding var draftStore: DiffCommentDraftStore
    let partActions: DiffPartActions?
    let sidePadding: CGFloat
    var onFocusChange: ((String, Bool) -> Void)?

    @Environment(\.dynamicTypeSize) private var typeSize
    @FocusState private var isFocused: Bool

    private var focusKey: String {
        "editor:\(anchor.path):\(anchor.side.rawValue):\(anchor.line ?? -1):\(anchor.partID ?? "")"
    }

    var body: some View {
        let text = draftStore.text(for: anchor)
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let isSaving = draftStore.isSaving(anchor)
        let draftError = draftStore.error(for: anchor)
        let textBinding = Binding(
            get: { draftStore.text(for: anchor) },
            set: { draftStore.setText($0, for: anchor) }
        )
        let isInReach = partActions?.isInReach ?? true
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
            : AnyLayout(HStackLayout(spacing: 14))
        VStack(alignment: .leading, spacing: 8) {
            if let line = anchor.line {
                Text(Copy.Changes.commentOnLine(line)).type(Sized.note).foregroundStyle(HG.muted)
            }
            TextField(Copy.Changes.commentPlaceholder, text: textBinding, axis: .vertical)
                .textFieldStyle(.plain)
                .lineLimit(1...6)
                .type(Sized.row)
                .foregroundStyle(HG.ink)
                .focused($isFocused)
                .padding(.horizontal, 12)
                .padding(.vertical, 10)
                .codeSurface()
                .disabled(isSaving)
            if let draftError { WorkProblem(text: draftError) }
            layout {
                Button(isSaving ? Copy.Changes.commentSaving : Copy.Changes.commentSave) {
                    guard let onCreate = partActions?.onCreateComment, !trimmed.isEmpty, !isSaving else { return }
                    draftStore.beginSave(anchor)
                    Task {
                        let error = await onCreate(anchor, trimmed)
                        draftStore.finishSave(anchor, error: error)
                    }
                }
                .plainButton(HG.accentText, isStrong: true)
                .disabled(!isInReach || isSaving || trimmed.isEmpty)
                Button(Copy.Changes.commentCancel) {
                    draftStore.cancel(anchor)
                }
                .plainButton(HG.muted)
                .disabled(isSaving)
            }
        }
        .padding(.horizontal, sidePadding)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(HG.code)
        .overlay(alignment: .top) { Rule() }
        .onAppear { isFocused = true }
        .onChange(of: isFocused) { _, focused in onFocusChange?(focusKey, focused) }
        .onDisappear { onFocusChange?(focusKey, false) }
    }
}

private enum SplitSide {
    case old, new

    var commentSide: LineComment.Side {
        self == .old ? .old : .new
    }

    func line(in row: SplitRow) -> DiffLine? {
        switch self {
        case .old: return row.old
        case .new: return row.new
        }
    }
}

private struct SplitDiffBlock: View {
    let rows: [SplitRow]
    let side: SplitSide
    let pitch: CGFloat
    let numberWidth: CGFloat
    let signWidth: CGFloat
    let minWidth: CGFloat
    let language: CodeLanguage?
    var onTapLine: ((DiffLine) -> Void)?
    @Environment(\.showLineOrigin) private var showLineOrigin

    var body: some View {
        let added = HG.addedBack
        let removed = HG.removedBack
        let empty = HG.raised.opacity(0.5)
        HStack(alignment: .top, spacing: 0) {
            column(numbers, alignment: .trailing)
                .frame(width: numberWidth, alignment: .trailing)
                .contentShape(Rectangle())
            column(signs, alignment: .center).frame(width: signWidth)
            column(code, alignment: .leading).padding(.trailing, 20)
        }
        .frame(minWidth: minWidth, alignment: .leading)
        .frame(height: pitch * CGFloat(rows.count), alignment: .top)
        .contentShape(Rectangle())
        .simultaneousGesture(
            SpatialTapGesture(coordinateSpace: .local).onEnded { value in
                guard let line = SplitDiffLayout.tappedLine(y: value.location.y, pitch: pitch, in: rows, side: side.commentSide)
                else { return }
                if NSEvent.modifierFlags.contains(.option), let showLineOrigin {
                    if let number = line.currentLine { showLineOrigin(number) }
                    return
                }
                onTapLine?(line)
            },
            including: onTapLine == nil && showLineOrigin == nil ? .none : .all
        )
        .background(alignment: .topLeading) {
            Canvas { context, size in
                for (index, row) in rows.enumerated() {
                    if row.isGap { continue }
                    let color: Color
                    if let line = side.line(in: row) {
                        switch line.kind {
                        case .added: color = added
                        case .removed: color = removed
                        case .context, .note: continue
                        }
                    } else {
                        color = empty
                    }
                    // Half a point of overlap, so no hairline shows between two rows.
                    let rect = CGRect(x: 0, y: CGFloat(index) * pitch, width: size.width, height: pitch + 0.5)
                    context.fill(Path(rect), with: .color(color))
                }
            }
        }
        .accessibilityChildren {
            ForEach(rows) { row in
                if let line = side.line(in: row) {
                    let tapLine = (side == .old && line.kind == .context) ? (row.new ?? line) : line
                    if let onTapLine, tapLine.isCommentable {
                        Button(spoken(line)) { onTapLine(tapLine) }
                    } else {
                        Text(spoken(line))
                    }
                }
            }
        }
    }

    private func column(_ text: AttributedString, alignment: TextAlignment) -> some View {
        SplitMonoColumn(text: text, pitch: pitch, alignment: alignment)
    }

    private func join(_ part: (SplitRow) -> (String, Color)) -> AttributedString {
        var result = AttributedString()
        for (index, row) in rows.enumerated() {
            let (string, color) = part(row)
            var piece = AttributedString((string.isEmpty ? " " : string) + (index + 1 < rows.count ? "\n" : ""))
            piece.foregroundColor = color
            result += piece
        }
        return result
    }

    private var numbers: AttributedString {
        let quiet = HG.dim, onColor = HG.muted
        return join { row in
            if row.isGap { return ("···", quiet) }
            guard let line = side.line(in: row) else { return ("", quiet) }
            let isChanged = line.kind == .added || line.kind == .removed
            return (line.number.map(String.init) ?? "", isChanged ? onColor : quiet)
        }
    }

    private var signs: AttributedString {
        let added = HG.added, removed = HG.removed
        return join { row in
            switch side.line(in: row)?.kind {
            case .added: return ("+", added)
            case .removed: return ("-", removed)
            default: return ("", added)
            }
        }
    }

    private var code: AttributedString {
        let ink = HG.ink, muted = HG.muted, dim = HG.dim
        var reader = CodeText(language, isOnColor: true), result = AttributedString()
        for (index, row) in rows.enumerated() {
            let line = side.line(in: row), text = line?.text.replacingOccurrences(of: "\t", with: "    ") ?? ""
            let read = reader.line(text, ink)
            var piece = AttributedString(text.isEmpty ? " " : text)
            piece.foregroundColor = line?.kind == .context ? muted : dim
            result += !text.isEmpty && (line?.kind == .added || line?.kind == .removed) ? read : piece
            if index + 1 < rows.count { result += AttributedString("\n") }
        }
        return result
    }

    private func spoken(_ line: DiffLine) -> String {
        switch line.kind {
        case .added: return Copy.Changes.added(line.text)
        case .removed: return Copy.Changes.removed(line.text)
        case .context, .note: return line.text
        }
    }
}

private struct SplitCommentRow: View {
    let comment: LineComment
    let label: String
    let isInReach: Bool
    let sidePadding: CGFloat
    let onUpdate: ((LineComment, String) async -> String?)?
    let onDelete: ((LineComment) async -> String?)?
    var onFocusChange: ((String, Bool) -> Void)?

    @Environment(\.dynamicTypeSize) private var typeSize
    @FocusState private var isFocused: Bool
    @State private var isEditing = false
    @State private var editText = ""
    @State private var error: String?
    @State private var isBusy = false

    private var canInteract: Bool { onUpdate != nil || onDelete != nil }
    private var focusKey: String { "comment:\(comment.id)" }

    var body: some View {
        let trimmed = editText.trimmingCharacters(in: .whitespacesAndNewlines)
        let actionLayout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
            : AnyLayout(HStackLayout(spacing: 14))
        return VStack(alignment: .leading, spacing: 6) {
            if isEditing {
                Text(label).type(Sized.note).foregroundStyle(HG.muted)
                if onUpdate != nil {
                    TextField(Copy.Changes.commentPlaceholder, text: $editText, axis: .vertical)
                        .textFieldStyle(.plain)
                        .lineLimit(1...6)
                        .type(Sized.row)
                        .foregroundStyle(HG.ink)
                        .focused($isFocused)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 10)
                        .codeSurface()
                        .disabled(isBusy)
                } else {
                    Text(verbatim: comment.body)
                        .type(Sized.row)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let error { WorkProblem(text: error) }
                actionLayout {
                    if let onUpdate {
                        Button(isBusy ? Copy.Changes.commentSaving : Copy.Changes.commentSave) {
                            guard !trimmed.isEmpty, !isBusy else { return }
                            isBusy = true
                            Task {
                                let failure = await onUpdate(comment, trimmed)
                                isBusy = false
                                if let failure {
                                    error = failure
                                } else {
                                    isEditing = false
                                    error = nil
                                }
                            }
                        }
                        .plainButton(HG.accentText, isStrong: true)
                        .disabled(!isInReach || isBusy || trimmed.isEmpty)
                    }
                    Button(Copy.Changes.commentCancel) {
                        isEditing = false
                        error = nil
                    }
                    .plainButton(HG.muted)
                    .disabled(isBusy)
                    if let onDelete {
                        Button(Copy.Changes.commentRemove) {
                            guard !isBusy else { return }
                            isBusy = true
                            Task {
                                let failure = await onDelete(comment)
                                isBusy = false
                                if let failure {
                                    error = failure
                                } else {
                                    isEditing = false
                                    error = nil
                                }
                            }
                        }
                        .plainButton(HG.bad)
                        .disabled(!isInReach || isBusy)
                    }
                }
            } else {
                Button {
                    editText = comment.body
                    error = nil
                    isEditing = true
                    isFocused = true
                } label: {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(label).type(Sized.note).foregroundStyle(HG.muted)
                        Text(verbatim: comment.body)
                            .type(Sized.row)
                            .foregroundStyle(HG.ink)
                            .multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .buttonStyle(.row)
                .disabled(!canInteract)
                .accessibilityHint(canInteract ? Copy.Changes.commentEditHint : "")
                if let error { WorkProblem(text: error) }
            }
        }
        .padding(.horizontal, sidePadding)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(HG.code)
        .overlay(alignment: .top) { Rule() }
        .onChange(of: isFocused) { _, focused in onFocusChange?(focusKey, focused) }
        .onDisappear { onFocusChange?(focusKey, false) }
    }
}

/// Text whose lines stand exactly `pitch` apart.
private struct SplitMonoColumn: View {
    let text: AttributedString
    let pitch: CGFloat
    let alignment: TextAlignment

    @ScaledMetric(relativeTo: .footnote) private var natural: CGFloat = 13 * 1.3

    var body: some View {
        Text(text)
            .font(TypeStyle.monoSmall.font)
            .lineSpacing(max(0, pitch - natural))
            .multilineTextAlignment(alignment)
            .fixedSize()
            .textSelection(.enabled)
            .padding(.top, max(0, pitch - natural) / 2)
    }
}
