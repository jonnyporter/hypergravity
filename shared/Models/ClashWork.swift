import Foundation

/// Both sides of a clash, for the page that shows them.
@MainActor
final class ClashWork: ObservableObject {
    /// `nil` until they have been fetched.
    @Published private(set) var detail: ClashDetail?
    @Published private(set) var problem: String?
    /// Which of several others is shown.
    @Published var chosen: String?

    private let sessionID: String
    private let client: APIClient

    init(sessionID: String, client: APIClient) {
        self.sessionID = sessionID
        self.client = client
    }

    /// The other sides, the one with main first.
    static func others(_ work: Work?) -> [Work.Clash.Other] {
        let all = work?.clash?.with ?? []
        return all.filter { $0.isMain && $0.kind == .lines } + all.filter { !$0.isMain && $0.kind == .lines }
            + all.filter { $0.kind != .lines }
    }

    func other(in work: Work?) -> Work.Clash.Other? {
        let others = Self.others(work)
        return others.first { $0.key == chosen } ?? others.first
    }

    func look(at other: Work.Clash.Other?) async {
        guard let other else { return }
        // Different lines of one file join by themselves, and work that belongs to no session
        // cannot be asked for.
        guard other.kind == .lines, other.isMain || other.sessionID != nil else {
            detail = ClashDetail(wholeFiles: other.files)
            return
        }
        do {
            let new = try await client.fetchClash(sessionID: sessionID, with: other.isMain ? nil : other.sessionID)
            if new != detail { detail = new }
            problem = nil
        } catch {
            guard !error.isCancellation else { return }
            problem = error.localizedDescription
        }
    }
}

extension Work.Clash.Other {
    /// Tells the others of one session apart.
    var key: String { isMain ? "main" : sessionID ?? title }

    /// "Date formats, in main", or only "main" where nobody knows whose work it was.
    func label(_ branch: String) -> String {
        if isMain { return title.isEmpty || title == branch ? branch : Copy.Clash.label(title, in: branch) }
        return title.isEmpty ? Copy.Clash.someone : title
    }
}

/// What the page about a clash says, and which lines differ.
struct ClashWords: Equatable, Sendable {
    /// One side of a place.
    struct Side: Equatable, Sendable {
        let lines: [DiffLine]
        /// Said in place of the lines where there are none.
        let words: String?
    }

    /// One spot where both sides changed the same lines.
    struct Place: Equatable, Identifiable, Sendable {
        let id: Int
        /// Lines that both still have, just above and below.
        let above: [DiffLine]
        let below: [DiffLine]
        /// What both started from. Empty when both added something at the same place.
        let base: [DiffLine]
        let ours: Side
        let theirs: Side

        var highestNumber: Int {
            (above + below + base + ours.lines + theirs.lines).compactMap(\.number).max() ?? 0
        }
    }

    struct File: Equatable, Identifiable, Sendable {
        let path: String
        /// Its name, with as many folders as it takes to tell it from others of that name.
        let name: String
        /// None where it clashes as a whole.
        let places: [Place]

        var id: String { path }
    }

    let title: String
    /// What is going to happen, or that nothing has to.
    let note: String?
    /// In the order they came, those that clash as a whole last.
    let files: [File]

    init(_ detail: ClashDetail, with other: Work.Clash.Other, branch: String) {
        var order: [String] = []
        var places: [String: [Place]] = [:]
        for (index, place) in detail.places.enumerated() {
            if places[place.path] == nil { order.append(place.path) }
            places[place.path, default: []].append(Self.read(place, id: index))
        }
        let whole = detail.wholeFiles.filter { places[$0] == nil }
        let names = Self.names(order + whole)
        let withPlaces = order.map { path in
            let sorted = (places[path] ?? []).sorted { ($0.firstNumber ?? .max, $0.id) < ($1.firstNumber ?? .max, $1.id) }
            return File(path: path, name: names[path] ?? path, places: sorted)
        }
        files = withPlaces + whole.map { File(path: $0, name: names[$0] ?? $0, places: []) }

        guard other.kind == .lines else {
            title = Copy.Clash.sameFile(files.count == 1 ? files[0].name : CountWords.files(files.count))
            note = Copy.Clash.sameFileNote
            return
        }
        guard !files.isEmpty else {
            (title, note) = (Copy.Clash.gone, nil)
            return
        }
        let count = detail.places.count
        let words = [
            withPlaces.isEmpty ? nil : withPlaces.count == 1
                ? Copy.Clash.places(count, in: withPlaces[0].name) : Copy.Clash.places(count, files: withPlaces.count),
            whole.isEmpty ? nil : whole.count == 1 ? Copy.Clash.whole(names[whole[0]] ?? whole[0]) : Copy.Clash.whole(whole.count),
        ].compactMap { $0 }
        title = words.count == 2 ? Copy.Clash.both(words[0], words[1]) : words[0]
        note = other.isMain ? Copy.Clash.fixNote(branch) : Copy.Clash.laterNote(branch)
    }

    // MARK: - Which lines differ

    private static func read(_ raw: ClashDetail.Place, id: Int) -> Place {
        let ourEdges = edges(raw.ours, raw.base)
        let theirEdges = edges(raw.theirs, raw.base)
        let ourStart = raw.ourStart.map { $0 + raw.before.count }
        // Only what both sides kept did not change.
        let base = lines(raw.base, from: nil, as: .removed, top: min(ourEdges.top, theirEdges.top), bottom: min(ourEdges.bottom, theirEdges.bottom))
        return Place(
            id: id,
            above: lines(raw.before, from: raw.ourStart, as: .context),
            below: lines(raw.after, from: ourStart.map { $0 + raw.ours.count }, as: .context),
            base: base,
            ours: side(raw.ours, raw.base, ourEdges, from: ourStart),
            theirs: side(raw.theirs, raw.base, theirEdges, from: raw.theirStart.map { $0 + raw.before.count })
        )
    }

    private static func side(_ text: [String], _ base: [String], _ edges: (top: Int, bottom: Int), from start: Int?) -> Side {
        Side(
            lines: lines(text, from: start, as: .added, top: edges.top, bottom: edges.bottom),
            words: text.isEmpty ? (base.isEmpty ? Copy.Clash.unchanged : Copy.Clash.removed) : nil
        )
    }

    /// So many lines at the top and at the bottom are as they were before.
    private static func lines(_ text: [String], from start: Int?, as kind: DiffLine.Kind, top: Int = 0, bottom: Int = 0) -> [DiffLine] {
        text.enumerated().map { index, line in
            let isKept = index < top || index >= text.count - bottom
            return DiffLine(id: index, kind: isKept ? .context : kind, text: line, number: start.map { $0 + index })
        }
    }

    private static func edges(_ side: [String], _ base: [String]) -> (top: Int, bottom: Int) {
        let most = min(side.count, base.count)
        let top = zip(side, base).prefix { $0 == $1 }.count
        let bottom = zip(side.reversed(), base.reversed()).prefix(most - top).prefix { $0 == $1 }.count
        return (top, bottom)
    }

    // MARK: - Names

    /// The name of each file, with folders before it where two would look the same.
    private static func names(_ paths: [String]) -> [String: String] {
        let parts = paths.map { $0.split(separator: "/") }
        return Dictionary(zip(paths, parts).map { path, own in
            let count = (1...max(1, own.count)).first { count in parts.filter { $0.suffix(count) == own.suffix(count) }.count == 1 }
            return (path, count.map { own.suffix($0).joined(separator: "/") } ?? path)
        }, uniquingKeysWith: { first, _ in first })
    }
}

private extension ClashWords.Place {
    var firstNumber: Int? { (above + ours.lines + below + theirs.lines).lazy.compactMap(\.number).first }
}
