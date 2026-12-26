import SwiftUI

private struct LineOriginAction: EnvironmentKey {
    static var defaultValue: (@MainActor (Int) -> Void)? { nil }
}

extension EnvironmentValues {
    var showLineOrigin: (@MainActor (Int) -> Void)? {
        get { self[LineOriginAction.self] }
        set { self[LineOriginAction.self] = newValue }
    }
}

extension View {
    func lineHistory(enabled: Bool, action: @escaping @MainActor (Int) -> Void) -> some View {
        environment(\.showLineOrigin, enabled ? action : nil)
    }
}

// MARK: - Reading a diff

/// One line of a change.
struct DiffLine: Identifiable, Equatable, Sendable {
    enum Kind: Sendable { case added, removed, context, note }

    let id: Int
    let kind: Kind
    /// Without its leading sign, which is drawn on its own.
    private let content: String
    var text: String { kind == .note ? Copy.Transcript.labelNoLineBreakAtEndOfFile : content }

    init(id: Int, kind: Kind, text: String, number: Int?) {
        self.id = id
        self.kind = kind
        self.content = text
        self.number = number
    }
    /// In the new file, or in the old one for removed lines.
    let number: Int?

    /// Side used when matching or creating a line comment on this line.
    var commentSide: LineComment.Side? {
        switch kind {
        case .removed: return .old
        case .added, .context: return .new
        case .note: return nil
        }
    }

    var currentLine: Int? {
        guard commentSide == .new, let number, number > 0 else { return nil }
        return number
    }

    var isCommentable: Bool { commentSide != nil && number != nil }

    /// For VoiceOver, which sees no colours.
    var spoken: String {
        switch kind {
        case .added: return Copy.Changes.added(text)
        case .removed: return Copy.Changes.removed(text)
        case .context, .note: return text
        }
    }
}

/// A stretch of changed lines with the lines around it.
struct DiffPlace: Identifiable, Equatable, Sendable {
    /// A preview needs only its visible rows, including gaps between places.
    static func rows(_ places: some Sequence<DiffPlace>, limit: Int?) -> [DiffLine?] {
        let maximum = limit ?? Int.max
        guard maximum > 0 else { return [] }
        var rows: [DiffLine?] = []
        for place in places {
            if !rows.isEmpty { rows.append(nil) }
            for line in place.lines.prefix(maximum - rows.count) { rows.append(line) }
            if rows.count == maximum { break }
        }
        return rows
    }

    let id: Int
    var lines: [DiffLine]
    var header: String = ""
    var oldStart: Int?
    var oldCount: Int?
    var newStart: Int?
    var newCount: Int?
    /// True for client-split navigation chunks in `FileDiff.stops`, which must never carry part actions.
    var isClientStop = false
}

/// A unified diff of one file, without git's own header lines.
struct FileDiff: Equatable, Sendable {
    private(set) var places: [DiffPlace] = []
    private(set) var added = 0
    private(set) var removed = 0
    /// The same lines cut between changes that lie apart, for looking at one change at a time.
    private(set) var stops: [DiffPlace] = []
    /// The old side was empty.
    private(set) var isNewFile = false

    var isEmpty: Bool { places.isEmpty }
    /// Where the file looks different now, for a page that opens there.
    var firstLine: Int? {
        let lines = places.first?.lines ?? []
        guard let first = lines.firstIndex(where: { $0.kind == .added || $0.kind == .removed }) else { return nil }
        return lines[first...].first { $0.kind == .added || $0.kind == .context }?.number ?? lines[first].number
    }
    var lineCount: Int { places.reduce(0) { $0 + $1.lines.count } }

    init(_ diff: String) {
        var oldNumber = 0
        var newNumber = 0
        var isInsidePlace = false
        var nextID = 0

        func append(_ kind: DiffLine.Kind, _ text: some StringProtocol, _ number: Int?) {
            // Lines outside any place come from a diff without @@ marks.
            if places.isEmpty { places.append(DiffPlace(id: 0, lines: [])) }
            places[places.count - 1].lines.append(DiffLine(id: nextID, kind: kind, text: String(text), number: number))
            nextID += 1
        }

        var source = diff.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
        if source.last?.isEmpty == true { source.removeLast() }

        for line in source {
            if line.hasPrefix("@@") {
                // @@ -12,7 +12,9 @@
                let parts = line.split(separator: " ")
                let oldRange = parts.count > 1 ? Self.startAndCount(parts[1]) : nil
                let newRange = parts.count > 2 ? Self.startAndCount(parts[2]) : nil
                oldNumber = oldRange?.start ?? 0
                newNumber = newRange?.start ?? 0
                isInsidePlace = true
                places.append(DiffPlace(
                    id: places.count,
                    lines: [],
                    header: String(line),
                    oldStart: oldRange?.start,
                    oldCount: oldRange?.count,
                    newStart: newRange?.start,
                    newCount: newRange?.count
                ))
            } else if line.hasPrefix("diff --git") {
                isInsidePlace = false
            } else if !isInsidePlace, Self.isHeader(line) {
                if line.hasPrefix("--- /dev/null") || line.hasPrefix("new file mode") { isNewFile = true }
            } else if line.hasPrefix("\\") {
                append(.note, "", nil)
            } else if line.hasPrefix("+") {
                append(.added, line.dropFirst(), isInsidePlace ? newNumber : nil)
                newNumber += 1
                added += 1
            } else if line.hasPrefix("-") {
                append(.removed, line.dropFirst(), isInsidePlace ? oldNumber : nil)
                oldNumber += 1
                removed += 1
            } else {
                append(.context, line.hasPrefix(" ") ? line.dropFirst() : line, isInsidePlace ? newNumber : nil)
                oldNumber += 1
                newNumber += 1
            }
        }
        places.removeAll { $0.lines.isEmpty }
        for place in places {
            for lines in Self.cut(place.lines) {
                stops.append(DiffPlace(id: stops.count, lines: lines, isClientStop: true))
            }
        }
    }

    /// Cuts in the middle of every stretch of four or more unchanged lines with changes on both
    /// sides. Git puts such changes into one place when they are close together.
    private static func cut(_ lines: [DiffLine]) -> [[DiffLine]] {
        var pieces: [[DiffLine]] = []
        var start = 0
        var lastChange: Int?
        for (index, line) in lines.enumerated() where line.kind == .added || line.kind == .removed {
            if let last = lastChange, index - last > 4 {
                let middle = last + 1 + (index - last - 1) / 2
                pieces.append(Array(lines[start..<middle]))
                start = middle
            }
            lastChange = index
        }
        pieces.append(Array(lines[start...]))
        return pieces
    }

    private static let headerStarts = [
        "+++ ", "--- ", "index ", "new file mode", "deleted file mode", "old mode", "new mode",
        "similarity index", "rename from", "rename to",
    ]

    private static func isHeader(_ line: Substring) -> Bool {
        headerStarts.contains { line.hasPrefix($0) }
    }

    private static func startAndCount(_ range: Substring) -> (start: Int, count: Int)? {
        guard range.hasPrefix("-") || range.hasPrefix("+") else { return nil }
        let parts = range.dropFirst().split(separator: ",", maxSplits: 1)
        guard let startRaw = parts.first, let start = Int(startRaw) else { return nil }
        let count = parts.count > 1 ? (Int(parts[1]) ?? 1) : 1
        return (start, count)
    }

    // Diffs are read again on every redraw of a list, so the last ones are kept.
    private final class Entry: NSObject {
        let value: FileDiff
        init(_ value: FileDiff) { self.value = value }
    }

    private static let cache: NSCache<NSString, Entry> = {
        let cache = NSCache<NSString, Entry>()
        cache.countLimit = 64
        return cache
    }()

    static func cached(_ diff: String) -> FileDiff {
        let key = diff as NSString
        if let entry = cache.object(forKey: key) { return entry.value }
        let value = FileDiff(diff)
        cache.setObject(Entry(value), forKey: key)
        return value
    }
}

// MARK: - Parts and line comments

/// A canonical server hunk verified to belong to a file and matched to one diff place.
struct BoundPart: Equatable, Sendable {
    let part: FilePart
    let target: PartActionTarget
}

/// Anchor for a new line comment, carrying canonical `partID` when opened inside a bound server hunk.
struct DiffCommentAnchor: Equatable, Hashable, Sendable {
    let path: String
    let line: Int?
    let side: LineComment.Side
    let excerpt: String
    let partID: String?

    func draft(body: String) -> LineCommentDraft {
        LineCommentDraft(path: path, line: line, side: side, excerpt: excerpt, body: body)
    }

    static func forLine(path: String, line: DiffLine, boundPart: BoundPart? = nil) -> DiffCommentAnchor? {
        guard let number = line.number, let side = line.commentSide else { return nil }
        return DiffCommentAnchor(path: path, line: number, side: side, excerpt: line.text, partID: boundPart?.target.partID)
    }

    static func forPart(_ bound: BoundPart, lines: [DiffLine]) -> DiffCommentAnchor {
        let preferred = lines.first { ($0.kind == .added || $0.kind == .removed) && $0.isCommentable }
            ?? lines.first { $0.isCommentable }
        if let preferred, let anchor = forLine(path: bound.target.path, line: preferred, boundPart: bound) {
            return anchor
        }
        return DiffCommentAnchor(path: bound.target.path, line: nil, side: .new, excerpt: "", partID: bound.target.partID)
    }
}

/// Tracks the active editor anchor, unsaved drafts, errors, and in-flight saves per anchor.
struct DiffCommentDraftStore: Equatable, Sendable {
    var editing: DiffCommentAnchor?
    private(set) var drafts: [DiffCommentAnchor: String] = [:]
    private(set) var errors: [DiffCommentAnchor: String] = [:]
    private(set) var saving: Set<DiffCommentAnchor> = []

    func text(for anchor: DiffCommentAnchor) -> String { drafts[anchor] ?? "" }
    func error(for anchor: DiffCommentAnchor) -> String? { errors[anchor] }
    func isSaving(_ anchor: DiffCommentAnchor) -> Bool { saving.contains(anchor) }

    /// Switches the open editor without discarding unsaved draft text for other anchors.
    mutating func open(_ anchor: DiffCommentAnchor) {
        editing = anchor
    }

    mutating func setText(_ text: String, for anchor: DiffCommentAnchor) {
        drafts[anchor] = text
    }

    mutating func cancel(_ anchor: DiffCommentAnchor) {
        guard !saving.contains(anchor) else { return }
        drafts.removeValue(forKey: anchor)
        errors.removeValue(forKey: anchor)
        if editing == anchor { editing = nil }
    }

    /// Hides any editor belonging to another file while keeping unsaved drafts and in-flight saves.
    mutating func switchPath(to newPath: String?) {
        if let current = editing, current.path != newPath {
            editing = nil
        }
    }

    mutating func beginSave(_ anchor: DiffCommentAnchor) {
        saving.insert(anchor)
        errors.removeValue(forKey: anchor)
    }

    mutating func finishSave(_ anchor: DiffCommentAnchor, error: String?) {
        saving.remove(anchor)
        if let error {
            errors[anchor] = error
        } else {
            drafts.removeValue(forKey: anchor)
            errors.removeValue(forKey: anchor)
            if editing == anchor { editing = nil }
        }
    }
}

/// Actions for canonical server parts and line comments inside `DiffLines` and `DiffView`.
struct DiffPartActions {
    var isInReach = true
    var inFlightPartIDs: Set<String> = []
    var onTakeBackPart: ((PartActionTarget) -> Void)?
    var onSetPartIncluded: ((PartActionTarget, Bool) -> Void)?
    /// Return nil on success, or an error sentence to keep the draft open and visible.
    var onCreateComment: ((DiffCommentAnchor, String) async -> String?)?
    var onUpdateComment: ((LineComment, String) async -> String?)?
    var onDeleteComment: ((LineComment) async -> String?)?
}

/// Matches parsed Git diff places and line comments strictly to canonical server `FilePart.id`s,
/// never to client-split `FileDiff.stops`.
enum DiffPartBinder {
    private static func span(start: Int, count: Int) -> ClosedRange<Int> {
        count > 0 ? start...(start + count - 1) : start...start
    }

    private static func overlaps(_ place: DiffPlace, _ part: FilePart) -> Bool {
        guard let oldStart = place.oldStart, let oldCount = place.oldCount,
              let newStart = place.newStart, let newCount = place.newCount else { return false }
        return span(start: oldStart, count: oldCount).overlaps(span(start: part.oldStart, count: part.oldCount))
            && span(start: newStart, count: newCount).overlaps(span(start: part.newStart, count: part.newCount))
    }

    static func bind(places: [DiffPlace], in file: ChangedFileItem) -> [Int: BoundPart] {
        guard !file.parts.isEmpty else { return [:] }
        let eligiblePlaces = places.filter {
            !$0.isClientStop && $0.oldStart != nil && $0.oldCount != nil && $0.newStart != nil && $0.newCount != nil
        }
        guard !eligiblePlaces.isEmpty else { return [:] }

        var bound: [Int: BoundPart] = [:]
        var usedPartIDs: Set<String> = []

        func attach(_ place: DiffPlace, _ part: FilePart) {
            guard let target = PartActionTarget(file: file, part: part) else { return }
            bound[place.id] = BoundPart(part: part, target: target)
            usedPartIDs.insert(part.id)
        }

        // Exact header range match first so omitted hunks under ignore_space never shift bindings.
        for place in eligiblePlaces {
            let exact = file.parts.filter { part in
                !part.id.isEmpty && !usedPartIDs.contains(part.id)
                    && part.oldStart == place.oldStart && part.oldCount == place.oldCount
                    && part.newStart == place.newStart && part.newCount == place.newCount
            }
            if exact.count == 1 { attach(place, exact[0]) }
        }

        // Require a one-to-one overlap so a canonical hunk split by ignore_space=true
        // never attaches actions to only one slice.
        let unboundPlaces = eligiblePlaces.filter { bound[$0.id] == nil }
        let unusedParts = file.parts.filter { !$0.id.isEmpty && !usedPartIDs.contains($0.id) }
        var pairs: [(DiffPlace, FilePart)] = []
        for place in unboundPlaces {
            let matchingParts = unusedParts.filter { overlaps(place, $0) }
            guard matchingParts.count == 1 else { continue }
            let part = matchingParts[0]
            let matchingPlaces = unboundPlaces.filter { overlaps($0, part) }
            guard matchingPlaces.count == 1 else { continue }
            pairs.append((place, part))
        }
        for (place, part) in pairs {
            attach(place, part)
        }

        return bound
    }

    /// Resolves a line comment to its unique canonical server hunk on `file`.
    static func part(for comment: LineComment, in file: ChangedFileItem) -> PartActionTarget? {
        guard comment.path == file.path, let line = comment.line, !file.parts.isEmpty else { return nil }
        let matches = file.parts.filter { part in
            guard !part.id.isEmpty else { return false }
            switch comment.side {
            case .old:
                return part.oldCount > 0 && (part.oldStart...(part.oldStart + part.oldCount - 1)).contains(line)
            case .new, .context:
                return part.newCount > 0 && (part.newStart...(part.newStart + part.newCount - 1)).contains(line)
            }
        }
        guard matches.count == 1 else { return nil }
        return PartActionTarget(file: file, part: matches[0])
    }
}

/// Associates line comments with visible diff lines without dropping unmatched comments.
enum DiffCommentMatcher {
    static func comments(for line: DiffLine, path: String, in comments: [LineComment]) -> [LineComment] {
        guard let number = line.number, let side = line.commentSide else { return [] }
        return comments.filter {
            $0.path == path && $0.line == number && ($0.side == side || (line.kind == .context && $0.side == .context))
        }
    }
}

/// Groups diff lines into 120-line blocks, breaking cleanly after lines with comments or an open editor.
struct DiffRowLayout: Equatable, Sendable {
    static let blockSize = 120

    enum Chunk: Identifiable, Equatable, Sendable {
        case lines([DiffLine?])
        case comment(LineComment)
        case editor(DiffCommentAnchor)

        var id: String {
            switch self {
            case let .lines(lines):
                if let first = lines.compactMap({ $0?.id }).first {
                    return "lines:\(first)"
                }
                return "lines:empty"
            case let .comment(comment):
                return "comment:\(comment.id)"
            case let .editor(anchor):
                return "editor:\(anchor.path):\(anchor.side.rawValue):\(anchor.line ?? -1):\(anchor.partID ?? "")"
            }
        }
    }

    struct Section: Identifiable, Equatable, Sendable {
        let place: DiffPlace
        let chunks: [Chunk]
        let headerEditor: DiffCommentAnchor?

        var id: Int { place.id }
    }

    let sections: [Section]
    let unmatchedComments: [LineComment]
    let unmatchedEditor: DiffCommentAnchor?

    static func make(
        places: [DiffPlace],
        path: String?,
        limit: Int? = nil,
        partBindings: [Int: BoundPart] = [:],
        comments: [LineComment] = [],
        editing: DiffCommentAnchor? = nil
    ) -> DiffRowLayout {
        let fileComments = path.map { target in comments.filter { $0.path == target } } ?? []
        var matchedCommentIDs: Set<String> = []
        var placedEditor = false
        var remaining = limit ?? Int.max
        var sections: [Section] = []

        for place in places where remaining > 0 {
            var chunks: [Chunk] = []
            var pendingLines: [DiffLine?] = []
            let bound = partBindings[place.id]

            func flushLines() {
                guard !pendingLines.isEmpty else { return }
                for start in stride(from: 0, to: pendingLines.count, by: blockSize) {
                    chunks.append(.lines(Array(pendingLines[start..<min(start + blockSize, pendingLines.count)])))
                }
                pendingLines = []
            }

            for line in place.lines {
                guard remaining > 0 else { break }
                remaining -= 1
                pendingLines.append(line)

                let lineComments = path.map { DiffCommentMatcher.comments(for: line, path: $0, in: fileComments) } ?? []
                let hasEditorHere: Bool = {
                    guard !placedEditor, let editing, let path, editing.path == path else { return false }
                    return editing.line != nil && editing.line == line.number && editing.side == line.commentSide
                }()

                if !lineComments.isEmpty || hasEditorHere {
                    flushLines()
                    for comment in lineComments {
                        matchedCommentIDs.insert(comment.id)
                        chunks.append(.comment(comment))
                    }
                    if hasEditorHere, let editing {
                        placedEditor = true
                        chunks.append(.editor(editing))
                    }
                }
            }
            flushLines()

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
        return DiffRowLayout(
            sections: sections,
            unmatchedComments: unmatched,
            unmatchedEditor: unmatchedEditor
        )
    }
}

// MARK: - Counts

/// "+12 -3" in the two colours of changed lines.
struct ChangeCounts: View {
    let added: Int
    let removed: Int
    var style: TypeStyle = .monoSmall

    var body: some View {
        var text = Text("")
        if added > 0 || removed == 0 { text = Text(verbatim: "+\(added)").foregroundStyle(HG.added) }
        if removed > 0 {
            let part = Text(verbatim: "-\(removed)").foregroundStyle(HG.removed)
            text = added > 0 ? text + Text(verbatim: " ") + part : part
        }
        return text
            .type(style)
            .lineLimit(1)
            .fixedSize()
            .accessibilityLabel(CountWords.changes(added: added, removed: removed))
    }
}

// MARK: - The lines

/// Changed lines with numbers and signs. Added and removed lines carry their sign as well as
/// their colour. Long lines scroll sideways together.
struct DiffLines: View {
    let places: [DiffPlace]
    /// How many lines to show, or `nil` for all of them.
    var limit: Int?
    var language: CodeLanguage?
    var path: String?
    /// Canonical server hunk bindings keyed by `DiffPlace.id`.
    var partBindings: [Int: BoundPart] = [:]
    var comments: [LineComment] = []
    var partActions: DiffPartActions?
    var sidePadding: CGFloat = Sized.side

    @Environment(\.dynamicTypeSize) private var typeSize
    @ScaledMetric(relativeTo: .footnote) private var pitch: CGFloat = 21
    @ScaledMetric(relativeTo: .footnote) private var numberWidth: CGFloat = 42
    @ScaledMetric(relativeTo: .footnote) private var signWidth: CGFloat = 22
    @State private var width: CGFloat = 0
    @State private var draftStore = DiffCommentDraftStore()

    /// Room for the highest number.
    static func numberWidth(_ highest: Int, at usual: CGFloat) -> CGFloat {
        max(usual, CGFloat(String(highest).count) * usual * 0.2 + usual * 0.3)
    }

    /// Lines are drawn in blocks, so a long file does not become one view per line.
    private struct Block: Identifiable {
        let id: Int
        let lines: ArraySlice<DiffLine?>
    }

    private var hasInteractiveContent: Bool {
        let hasEditorHere = path != nil && draftStore.editing?.path == path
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
            draftStore.switchPath(to: newPath)
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Screen.labelChangedLines)
    }

    private var compactBody: some View {
        let rows = DiffPlace.rows(places, limit: limit)
        let blocks = stride(from: 0, to: rows.count, by: DiffRowLayout.blockSize).map {
            Block(id: $0, lines: rows[$0..<min($0 + DiffRowLayout.blockSize, rows.count)])
        }
        let numbers = Self.numberWidth(rows.compactMap { $0?.number }.max() ?? 0, at: numberWidth)

        return Sideways {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(blocks) { block in
                    DiffBlock(lines: Array(block.lines), pitch: pitch, numberWidth: numbers, signWidth: signWidth, minWidth: width, language: language)
                }
            }
        }
    }

    private var interactiveBody: some View {
        let layout = DiffRowLayout.make(
            places: places, path: path, limit: limit, partBindings: partBindings, comments: comments, editing: draftStore.editing
        )
        let highest = layout.sections.flatMap { $0.place.lines.compactMap(\.number) }.max() ?? 0
        let numbers = Self.numberWidth(highest, at: numberWidth)

        return LazyVStack(alignment: .leading, spacing: 0) {
            ForEach(Array(layout.sections.enumerated()), id: \.element.id) { index, section in
                let bound = partBindings[section.place.id]
                if let bound {
                    partHeader(bound: bound, place: section.place, hasTopRule: index > 0)
                } else if index > 0 {
                    Rule()
                }
                if let headerEditor = section.headerEditor {
                    commentEditor(headerEditor).id(headerEditor)
                }
                ForEach(section.chunks) { chunk in
                    switch chunk {
                    case let .lines(lines):
                        Sideways {
                            DiffBlock(
                                lines: lines, pitch: pitch, numberWidth: numbers, signWidth: signWidth,
                                minWidth: width, language: language,
                                onTapLine: lineTapHandler(bound: bound)
                            )
                        }
                        .opacity(bound?.part.excluded == true ? 0.55 : 1)
                    case let .comment(comment):
                        DiffCommentRow(
                            comment: comment,
                            label: Copy.Changes.comment,
                            isInReach: partActions?.isInReach ?? true,
                            sidePadding: sidePadding,
                            onUpdate: partActions?.onUpdateComment,
                            onDelete: partActions?.onDeleteComment
                        )
                    case let .editor(anchor):
                        commentEditor(anchor)
                    }
                }
            }
            ForEach(layout.unmatchedComments) { comment in
                DiffCommentRow(
                    comment: comment,
                    label: comment.line.map(Copy.Changes.commentOnLine) ?? Copy.Changes.comment,
                    isInReach: partActions?.isInReach ?? true,
                    sidePadding: sidePadding,
                    onUpdate: partActions?.onUpdateComment,
                    onDelete: partActions?.onDeleteComment
                )
            }
            if let unmatchedEditor = layout.unmatchedEditor {
                commentEditor(unmatchedEditor).id(unmatchedEditor)
            }
        }
    }

    private func lineTapHandler(bound: BoundPart?) -> ((DiffLine) -> Void)? {
        guard let path, partActions?.onCreateComment != nil else { return nil }
        return { line in
            guard let anchor = DiffCommentAnchor.forLine(path: path, line: line, boundPart: bound) else { return }
            draftStore.open(anchor)
        }
    }

    private func partHeader(bound: BoundPart, place: DiffPlace, hasTopRule: Bool) -> some View {
        let header = bound.part.header.isEmpty ? place.header : bound.part.header
        let isInReach = partActions?.isInReach ?? true
        let isBusy = partActions?.inFlightPartIDs.contains(bound.target.partID) == true
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 12))

        return layout {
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
                            draftStore.open(DiffCommentAnchor.forPart(bound, lines: place.lines))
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

    private func commentEditor(_ anchor: DiffCommentAnchor) -> some View {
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
        return VStack(alignment: .leading, spacing: 8) {
            if let line = anchor.line {
                Text(Copy.Changes.commentOnLine(line)).type(Sized.note).foregroundStyle(HG.muted)
            }
            TextField(Copy.Changes.commentPlaceholder, text: textBinding, axis: .vertical)
                .textFieldStyle(.plain)
                .lineLimit(1...6)
                .type(Sized.row)
                .foregroundStyle(HG.ink)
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
    }
}

private struct DiffCommentRow: View {
    let comment: LineComment
    let label: String
    let isInReach: Bool
    let sidePadding: CGFloat
    let onUpdate: ((LineComment, String) async -> String?)?
    let onDelete: ((LineComment) async -> String?)?

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var isEditing = false
    @State private var editText = ""
    @State private var error: String?
    @State private var isBusy = false

    private var canInteract: Bool { onUpdate != nil || onDelete != nil }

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
    }
}

/// Code that is wider than the screen scrolls sideways. A shade at the right edge says that it
/// goes on there.
struct Sideways<Content: View>: View {
    @ViewBuilder let content: Content

    @State private var goesOn = false

    var body: some View {
        ScrollView(.horizontal) {
            content.onGeometryChange(for: Bool.self) { proxy in
                guard let seen = proxy.bounds(of: .scrollView(axis: .horizontal)) else { return false }
                return seen.maxX < proxy.size.width - 1
            } action: { goesOn = $0 }
        }
        .scrollIndicators(.hidden)
        .overlay(alignment: .trailing) {
            if goesOn {
                LinearGradient(colors: [HG.code.opacity(0), HG.code], startPoint: .leading, endPoint: .trailing)
                    .frame(width: 32)
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
            }
        }
    }
}

/// Some lines with their numbers and signs, at least as wide as what they scroll in.
struct DiffBlock: View {
    let lines: [DiffLine?]
    let pitch: CGFloat
    let numberWidth: CGFloat
    let signWidth: CGFloat
    let minWidth: CGFloat
    var language: CodeLanguage?
    var onTapLine: ((DiffLine) -> Void)?
    @Environment(\.showLineOrigin) private var showLineOrigin

    nonisolated static func tappedLine(y: CGFloat, pitch: CGFloat, in lines: [DiffLine?]) -> DiffLine? {
        guard pitch > 0, y >= 0 else { return nil }
        let index = Int(y / pitch)
        guard lines.indices.contains(index), let line = lines[index], line.isCommentable else { return nil }
        return line
    }

    var body: some View {
        let added = HG.addedBack
        let removed = HG.removedBack
        HStack(alignment: .top, spacing: 0) {
            column(numbers)
                .frame(width: numberWidth, alignment: .trailing)
                .contentShape(Rectangle())
            column(signs).frame(width: signWidth)
            column(code).padding(.trailing, 20)
        }
        .frame(minWidth: minWidth, alignment: .leading)
        .frame(height: pitch * CGFloat(lines.count), alignment: .top)
        .contentShape(Rectangle())
        .simultaneousGesture(
            SpatialTapGesture(coordinateSpace: .local).onEnded { value in
                guard let line = Self.tappedLine(y: value.location.y, pitch: pitch, in: lines) else { return }
                #if os(macOS)
                if NSEvent.modifierFlags.contains(.option), let showLineOrigin {
                    if let number = line.currentLine { showLineOrigin(number) }
                    return
                }
                #endif
                onTapLine?(line)
            },
            including: onTapLine == nil && showLineOrigin == nil ? .none : .all
        )
        #if os(iOS)
        .simultaneousGesture(
            LongPressGesture().simultaneously(with: DragGesture(minimumDistance: 0))
                .onEnded { value in
                    guard value.first == true, let point = value.second?.startLocation,
                          let number = Self.tappedLine(y: point.y, pitch: pitch, in: lines)?.currentLine else { return }
                    showLineOrigin?(number)
                },
            including: showLineOrigin == nil ? .none : .all
        )
        #endif
        .background(alignment: .topLeading) {
            Canvas { context, size in
                for (row, line) in lines.enumerated() {
                    let color: Color
                    switch line?.kind {
                    case .added: color = added
                    case .removed: color = removed
                    default: continue
                    }
                    // Half a point of overlap, so no hairline shows between two rows.
                    let rect = CGRect(x: 0, y: CGFloat(row) * pitch, width: size.width, height: pitch + 0.5)
                    context.fill(Path(rect), with: .color(color))
                }
            }
        }
        .accessibilityChildren {
            ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                if let line {
                    if let onTapLine, line.isCommentable {
                        Button(line.spoken) { onTapLine(line) }
                    } else {
                        Text(line.spoken)
                    }
                }
            }
        }
    }

    private func column(_ text: AttributedString) -> some View {
        MonoColumn(text: text, pitch: pitch)
    }

    private func join(_ part: (DiffLine?) -> (String, Color)) -> AttributedString {
        var result = AttributedString()
        for (index, line) in lines.enumerated() {
            let (string, color) = part(line)
            var piece = AttributedString((string.isEmpty ? " " : string) + (index + 1 < lines.count ? "\n" : ""))
            piece.foregroundColor = color
            result += piece
        }
        return result
    }

    private var numbers: AttributedString {
        let quiet = HG.dim, onColor = HG.muted
        return join { line in
            guard let line else { return ("···", quiet) }
            let isChanged = line.kind == .added || line.kind == .removed
            return (line.number.map(String.init) ?? "", isChanged ? onColor : quiet)
        }
    }

    private var signs: AttributedString {
        let added = HG.added, removed = HG.removed
        return join { line in
            switch line?.kind {
            case .added: return ("+", added)
            case .removed: return ("-", removed)
            default: return ("", added)
            }
        }
    }

    /// What changed is in colour, what stands around it is quiet. Each side is read for itself.
    private var code: AttributedString {
        let ink = HG.ink, muted = HG.muted, dim = HG.dim
        var old = CodeText(language, isOnColor: true), new = CodeText(language, isOnColor: true), result = AttributedString()
        for (index, line) in lines.enumerated() {
            let text = line?.text.replacingOccurrences(of: "\t", with: "    ") ?? ""
            var piece: AttributedString
            switch line?.kind {
            case .added: piece = new.line(text, ink)
            case .removed: piece = old.line(text, ink)
            case .context, .note, nil:
                piece = AttributedString(text)
                piece.foregroundColor = line?.kind == .context ? muted : dim
                // Between two places something is left out, so both begin anew.
                if line == nil { (old, new) = (CodeText(language, isOnColor: true), CodeText(language, isOnColor: true)) } else { _ = (old.line(text, muted), new.line(text, muted)) }
            }
            if text.isEmpty { piece = AttributedString(" ") }
            result += piece
            if index + 1 < lines.count { result += AttributedString("\n") }
        }
        return result
    }
}

/// Text whose lines stand exactly `pitch` apart.
private struct MonoColumn: View {
    let text: AttributedString
    let pitch: CGFloat

    @ScaledMetric(relativeTo: .footnote) private var natural: CGFloat = 13 * 1.3

    var body: some View {
        Text(text)
            .font(TypeStyle.monoSmall.font)
            .lineSpacing(max(0, pitch - natural))
            .multilineTextAlignment(.leading)
            .fixedSize()
            .textSelection(.enabled)
            .padding(.top, max(0, pitch - natural) / 2)
    }
}

// MARK: - One file

/// A file's change: its name, how much, and the lines. Long changes end with a button that
/// says how much more there is, so nothing is cut without a word.
struct DiffView: View {
    let path: String
    let diff: FileDiff
    var limit = 14
    /// Off where the lines run from edge to edge of the screen.
    var isBox = true
    var file: ChangedFileItem?
    var comments: [LineComment] = []
    var partActions: DiffPartActions?

    @State private var showsAll = false

    var body: some View {
        let isCut = !showsAll && diff.lineCount > limit + 3
        let bindings = file.map { DiffPartBinder.bind(places: diff.places, in: $0) } ?? [:]
        let content = VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 12) {
                FileLink(spot: FileSpot(path: path, line: diff.firstLine)) {
                    Text(verbatim: path)
                        .type(.monoSmall)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                        .truncationMode(.head)
                }
                Spacer(minLength: 0)
                ChangeCounts(added: diff.added, removed: diff.removed)
            }
            .padding(.horizontal, isBox ? 14 : Space.side)
            .padding(.vertical, 11)
            DiffLines(
                places: diff.places,
                limit: isCut ? limit : nil,
                language: .of(path: path),
                path: path,
                partBindings: bindings,
                comments: comments,
                partActions: partActions,
                sidePadding: isBox ? 14 : Space.side
            )
            .padding(.top, 4)
            .padding(.bottom, isCut ? 8 : 14)
            if isCut {
                Rule()
                Button(Copy.Screen.labelShowAllLines("\(diff.lineCount)")) { showsAll = true }
                    .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    .padding(.horizontal, isBox ? 14 : Space.side)
            }
        }
        if isBox {
            content.codeSurface()
        } else {
            content
                .background(HG.code)
                .overlay(alignment: .top) { Rule() }
                .overlay(alignment: .bottom) { Rule() }
        }
    }
}
