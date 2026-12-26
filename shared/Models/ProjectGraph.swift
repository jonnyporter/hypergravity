import Foundation

/// View-independent layout, folding, clash classification, and VoiceOver text for a project's
/// main-branch picture and `To clean up` list.
struct ProjectGraph: Equatable, Sendable {
    static let filterThreshold = 12
    static let lostLimit = 20
    static let openFoldThreshold = 15
    static let openLimit = 10
    static let landedLimit = 5
    static let cleanUpLimit = 5
    static let recentWindow: TimeInterval = 86_400

    enum LineTone: Equatable, Sendable {
        /// HG.muted
        case active
        /// HG.rule
        case quiet
        /// HG.accent
        case accent
        /// HG.ink
        case ink
        /// HG.bad
        case bad
    }

    enum NodeShape: Equatable, Sendable {
        /// 10 pt filled circle on the spine (`x = 12`).
        case spineDot(isRecent: Bool)
        /// 10 pt broken ring on the spine (`x = 12`), matching `StatusMark.unfinished`.
        case spineBrokenRing
        /// 10 pt open ring on the branch (`x = 34`), background fill, 1.75 pt stroke.
        case branchRing(tone: LineTone, hasInnerDot: Bool)
        /// 10 pt filled `HG.bad` dot inside a 14 pt concentric halo ring (`x = 34`).
        case branchLost
    }

    struct Arm: Equatable, Sendable {
        let tone: LineTone
        let isDashed: Bool
    }

    struct ClashInfo: Equatable, Sendable {
        enum Kind: Equatable, Sendable {
            case main
            case peer
        }

        let kind: Kind
        let title: String
        let files: [String]
        let text: String
    }

    enum FoldGroup: Equatable, Sendable {
        case lost
        case open
        case landed
        case cleanUp
    }

    struct FoldControl: Equatable, Sendable {
        let group: FoldGroup
        let totalCount: Int
        let isExpanded: Bool
        let spineAbove: LineTone?
        let spineBelow: LineTone?
        let hasRule: Bool

        var title: String {
            isExpanded ? Copy.List.fewer : Copy.List.all(totalCount)
        }
    }

    struct GroupState: Equatable, Sendable {
        var lostExpanded = false
        var openExpanded = false
        var landedExpanded = false
        var cleanUpExpanded = false

        mutating func toggle(_ group: FoldGroup) {
            switch group {
            case .lost: lostExpanded.toggle()
            case .open: openExpanded.toggle()
            case .landed: landedExpanded.toggle()
            case .cleanUp: cleanUpExpanded.toggle()
            }
        }
    }

    struct Row: Equatable, Identifiable, Sendable {
        let piece: ProjectPiece
        let node: NodeShape
        let arm: Arm?
        let spineAbove: LineTone?
        let spineBelow: LineTone?
        let clash: ClashInfo?
        let trailingTime: String?
        let hasRule: Bool
        let accessibilityLabel: String
        let accessibilityValue: String
        let accessibilityHint: String

        var id: String { piece.id }
    }

    struct PortLink: Equatable, Identifiable, Sendable {
        let port: Int
        let url: URL

        var id: Int { port }
    }

    let target: String
    let totalGraphPieces: Int
    let showsFilter: Bool
    let isFiltering: Bool
    let lostRows: [Row]
    let lostFold: FoldControl?
    let openRows: [Row]
    let openFold: FoldControl?
    let landedRows: [Row]
    let landedFold: FoldControl?
    let moreLandedText: String?
    let cleanUpPieces: [ProjectPiece]
    let cleanUpFold: FoldControl?
    let accessibilityLabel: String
    let accessibilityValue: String

    var allRows: [Row] { lostRows + openRows + landedRows }

    init(
        picture: ProjectPicture,
        filter: String = "",
        foldState: GroupState = GroupState(),
        now: Date = Date(),
        calendar: Calendar = .current
    ) {
        let target = (picture.target?.isEmpty == false ? picture.target : nil) ?? "main"
        let trimmedFilter = filter.trimmingCharacters(in: .whitespacesAndNewlines)

        var allLost: [ProjectPiece] = []
        var allOpen: [ProjectPiece] = []
        var allLanded: [ProjectPiece] = []
        var allCleanUp: [ProjectPiece] = []

        for piece in picture.pieces {
            // Freshly landed copies stay on the main spine and also appear in To clean up.
            if piece.liesAround && piece.stage != .lost {
                allCleanUp.append(piece)
            }
            switch piece.stage {
            case .lost:
                allLost.append(piece)
            case .landed:
                allLanded.append(piece)
            case .committed, .working, .unclear:
                if !piece.liesAround {
                    allOpen.append(piece)
                }
            }
        }

        let totalGraphPieces = allLost.count + allOpen.count + allLanded.count
        let showsFilter = totalGraphPieces > Self.filterThreshold
        // Ignore any query when the filter field is hidden so items cannot vanish with no way to clear it.
        let isFiltering = showsFilter && !trimmedFilter.isEmpty
        self.target = target
        self.totalGraphPieces = totalGraphPieces
        self.showsFilter = showsFilter
        self.isFiltering = isFiltering
        let moreLandedText = picture.moreLanded > 0 && !isFiltering
            ? Copy.Project.moreInMain(picture.moreLanded, target)
            : nil
        self.moreLandedText = moreLandedText
        self.accessibilityLabel = Copy.Project.graphLabel(target, in: picture.name)
        self.accessibilityValue = picture.headline

        let matchingLost = isFiltering ? allLost.filter { Self.matches($0, query: trimmedFilter) } : allLost
        let matchingOpen = isFiltering ? allOpen.filter { Self.matches($0, query: trimmedFilter) } : allOpen
        let matchingLanded = isFiltering ? allLanded.filter { Self.matches($0, query: trimmedFilter) } : allLanded

        let lostSlice = Self.folded(
            matchingLost,
            threshold: Self.lostLimit,
            limit: Self.lostLimit,
            isExpanded: foldState.lostExpanded,
            allowFold: !isFiltering
        )
        let openSlice = Self.folded(
            matchingOpen,
            threshold: Self.openFoldThreshold,
            limit: Self.openLimit,
            isExpanded: foldState.openExpanded,
            allowFold: !isFiltering
        )
        let landedSlice = Self.folded(
            matchingLanded,
            threshold: Self.landedLimit,
            limit: Self.landedLimit,
            isExpanded: foldState.landedExpanded,
            allowFold: !isFiltering
        )
        let cleanUpSlice = Self.folded(
            allCleanUp,
            threshold: Self.cleanUpLimit,
            limit: Self.cleanUpLimit,
            isExpanded: foldState.cleanUpExpanded,
            allowFold: true
        )

        self.cleanUpPieces = cleanUpSlice.visible
        self.cleanUpFold = cleanUpSlice.needsControl
            ? FoldControl(
                group: .cleanUp,
                totalCount: allCleanUp.count,
                isExpanded: foldState.cleanUpExpanded,
                spineAbove: nil,
                spineBelow: nil,
                hasRule: !cleanUpSlice.visible.isEmpty
            )
            : nil

        let hasLandedRows = !landedSlice.visible.isEmpty
        let hasAfterOpen = hasLandedRows || landedSlice.needsControl || moreLandedText != nil
        let hasAfterLost = !openSlice.visible.isEmpty || openSlice.needsControl || hasAfterOpen

        var seenContent = false
        var seenFirstLanded = false

        func buildRows(_ pieces: [ProjectPiece], hasMoreAfterGroup: Bool) -> [Row] {
            var rows: [Row] = []
            rows.reserveCapacity(pieces.count)
            for (index, piece) in pieces.enumerated() {
                let isFirstLanded = piece.stage == .landed && !seenFirstLanded
                let spineAbove: LineTone = seenFirstLanded ? .quiet : .active
                if isFirstLanded { seenFirstLanded = true }
                let hasBelow = index + 1 < pieces.count || hasMoreAfterGroup
                let spineBelow: LineTone? = hasBelow ? (seenFirstLanded ? .quiet : .active) : nil
                let hasRule = seenContent
                seenContent = true

                rows.append(Self.makeRow(
                    piece: piece,
                    target: target,
                    lastMerge: picture.lastMerge,
                    spineAbove: spineAbove,
                    spineBelow: spineBelow,
                    hasRule: hasRule,
                    now: now,
                    calendar: calendar
                ))
            }
            return rows
        }

        let builtLost = buildRows(lostSlice.visible, hasMoreAfterGroup: lostSlice.needsControl || hasAfterLost)
        let builtLostFold: FoldControl? = lostSlice.needsControl
            ? FoldControl(
                group: .lost,
                totalCount: matchingLost.count,
                isExpanded: foldState.lostExpanded,
                spineAbove: .active,
                spineBelow: hasAfterLost ? .active : nil,
                hasRule: seenContent
            )
            : nil
        if builtLostFold != nil { seenContent = true }

        let builtOpen = buildRows(openSlice.visible, hasMoreAfterGroup: openSlice.needsControl || hasAfterOpen)
        let builtOpenFold: FoldControl? = openSlice.needsControl
            ? FoldControl(
                group: .open,
                totalCount: matchingOpen.count,
                isExpanded: foldState.openExpanded,
                spineAbove: .active,
                spineBelow: hasAfterOpen ? .active : nil,
                hasRule: seenContent
            )
            : nil
        if builtOpenFold != nil { seenContent = true }

        let builtLanded = buildRows(landedSlice.visible, hasMoreAfterGroup: landedSlice.needsControl || moreLandedText != nil)
        let builtLandedFold: FoldControl? = landedSlice.needsControl
            ? FoldControl(
                group: .landed,
                totalCount: matchingLanded.count,
                isExpanded: foldState.landedExpanded,
                spineAbove: .quiet,
                spineBelow: moreLandedText != nil ? .quiet : nil,
                hasRule: seenContent
            )
            : nil

        self.lostRows = builtLost
        self.lostFold = builtLostFold
        self.openRows = builtOpen
        self.openFold = builtOpenFold
        self.landedRows = builtLanded
        self.landedFold = builtLandedFold
    }

    // MARK: - Scan state and safe URLs

    static func isFirstScan(_ picture: ProjectPicture) -> Bool {
        picture.isLooking && picture.target == nil && picture.pieces.isEmpty && picture.moreLanded == 0
    }

    static func portURL(for port: Int) -> URL? {
        guard (1...65535).contains(port) else { return nil }
        return URL(string: "http://127.0.0.1:\(port)")
    }

    static func portLinks(for ports: [Int]) -> [PortLink] {
        var seen: Set<Int> = []
        var links: [PortLink] = []
        for port in ports where seen.insert(port).inserted {
            if let url = portURL(for: port) {
                links.append(PortLink(port: port, url: url))
            }
        }
        return links
    }

    static func webPageURL(projectPath: String, page: String) -> URL? {
        guard !projectPath.isEmpty,
              projectPath.hasPrefix("/"),
              !projectPath.contains("\0") else {
            return nil
        }
        let trimmed = page.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              !trimmed.hasPrefix("/"),
              !trimmed.contains("\\"),
              !trimmed.contains("\0") else {
            return nil
        }
        let segments = trimmed.split(separator: "/", omittingEmptySubsequences: false)
        guard !segments.contains(where: { $0.isEmpty || $0 == "." || $0 == ".." }) else {
            return nil
        }
        let root = URL(fileURLWithPath: projectPath, isDirectory: true).standardizedFileURL
        let file = root.appendingPathComponent(trimmed).standardizedFileURL
        let rootPrefix = root.path.hasSuffix("/") ? root.path : root.path + "/"
        let ext = file.pathExtension.lowercased()
        guard file.path.hasPrefix(rootPrefix), ext == "html" || ext == "htm" else {
            return nil
        }
        return file
    }

    // MARK: - Helpers

    private static func folded<T>(
        _ items: [T],
        threshold: Int,
        limit: Int,
        isExpanded: Bool,
        allowFold: Bool
    ) -> (visible: [T], needsControl: Bool) {
        guard allowFold, items.count > threshold else {
            return (items, false)
        }
        return (isExpanded ? items : Array(items.prefix(limit)), true)
    }

    private static func matches(_ piece: ProjectPiece, query: String) -> Bool {
        let needle = query.lowercased()
        var fields: [String] = [piece.title, piece.note]
        if let branch = piece.branch { fields.append(branch) }
        if let folder = piece.folder { fields.append(folder) }
        if let clash = piece.clash {
            fields.append(clash.title)
            fields.append(contentsOf: clash.files)
        }
        fields.append(contentsOf: piece.mainClash)
        return fields.contains { $0.lowercased().contains(needle) }
    }

    private static func makeRow(
        piece: ProjectPiece,
        target: String,
        lastMerge: WorkPiece.Commit?,
        spineAbove: LineTone?,
        spineBelow: LineTone?,
        hasRule: Bool,
        now: Date,
        calendar: Calendar
    ) -> Row {
        let node: NodeShape
        let arm: Arm?
        let clash: ClashInfo?

        switch piece.stage {
        case .landed:
            node = .spineDot(isRecent: isRecentLanded(piece, lastMerge: lastMerge, now: now))
            arm = nil
            clash = nil
        case .unclear:
            node = .spineBrokenRing
            arm = nil
            clash = nil
        case .lost:
            node = .branchLost
            arm = Arm(tone: .bad, isDashed: false)
            clash = nil
        case .committed, .working:
            if !piece.mainClash.isEmpty {
                let text = Copy.Project.clashesWith(target, piece.mainClash.joined(separator: ", "))
                clash = ClashInfo(kind: .main, title: target, files: piece.mainClash, text: text)
                node = .branchRing(tone: .bad, hasInnerDot: false)
                arm = Arm(tone: .bad, isDashed: false)
            } else if let peer = piece.clash {
                let text = peer.files.isEmpty
                    ? Copy.Project.clashesWithTitle(peer.title)
                    : Copy.Project.clashesWith(peer.title, peer.files.joined(separator: ", "))
                clash = ClashInfo(kind: .peer, title: peer.title, files: peer.files, text: text)
                node = .branchRing(tone: .ink, hasInnerDot: true)
                arm = Arm(tone: .ink, isDashed: true)
            } else {
                let tone: LineTone = piece.stage == .committed ? .accent : .ink
                clash = nil
                node = .branchRing(tone: tone, hasInnerDot: false)
                arm = Arm(tone: tone, isDashed: false)
            }
        }

        let trailingTime: String?
        if piece.stage == .landed, let raw = piece.landedAt, let date = TimestampFormatter.parse(raw) {
            trailingTime = TimestampFormatter.short(date, now: now, calendar: calendar)
        } else {
            trailingTime = nil
        }

        let label = "\(piece.title), \(stageWords(piece.stage, target: target))"
        let value = [piece.note, clash?.text, trailingTime]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
            .joined(separator: ", ")

        return Row(
            piece: piece,
            node: node,
            arm: arm,
            spineAbove: spineAbove,
            spineBelow: spineBelow,
            clash: clash,
            trailingTime: trailingTime,
            hasRule: hasRule,
            accessibilityLabel: label,
            accessibilityValue: value,
            accessibilityHint: Copy.Project.pieceHint
        )
    }

    private static func isRecentLanded(_ piece: ProjectPiece, lastMerge: WorkPiece.Commit?, now: Date) -> Bool {
        if let lastMerge {
            if let tip = piece.tip, !tip.isEmpty, !lastMerge.id.isEmpty, tip == lastMerge.id {
                return true
            }
            if piece.tip == nil,
               let landedAt = piece.landedAt, !landedAt.isEmpty,
               let mergeAt = lastMerge.at, !mergeAt.isEmpty {
                if let landedDate = TimestampFormatter.parse(landedAt),
                   let mergeDate = TimestampFormatter.parse(mergeAt) {
                    if landedDate == mergeDate { return true }
                } else if landedAt == mergeAt {
                    return true
                }
            }
        }
        guard let landedAt = piece.landedAt, let date = TimestampFormatter.parse(landedAt) else {
            return false
        }
        return now.timeIntervalSince(date) <= recentWindow
    }

    private static func stageWords(_ stage: ProjectPiece.Stage, target: String) -> String {
        switch stage {
        case .lost: return Copy.Project.stageLost
        case .committed: return Copy.Project.stageCommitted
        case .working: return Copy.Project.stageWorking
        case .unclear: return Copy.Project.stageUnclear(target)
        case .landed: return Copy.Project.stageLanded(target)
        }
    }
}
