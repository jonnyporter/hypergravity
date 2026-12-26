import Foundation
import Testing
@testable import Shared

struct ProjectGraphTests {
    private static let now = TimestampFormatter.parse("2026-12-26T15:00:00Z")!
    private static var utcCalendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        return calendar
    }

    private func makeGraph(
        pieces: [ProjectPiece],
        target: String? = "main",
        headline: String = "3 items not in main yet",
        moreLanded: Int = 0,
        lastMerge: WorkPiece.Commit? = nil,
        filter: String = "",
        foldState: ProjectGraph.GroupState = .init()
    ) -> ProjectGraph {
        let picture = ProjectPicture(
            path: "/Users/sam/Developer/harbor-api",
            name: "harbor-api",
            hasGit: true,
            target: target,
            headline: headline,
            pieces: pieces,
            moreLanded: moreLanded,
            lastMerge: lastMerge
        )
        return ProjectGraph(
            picture: picture,
            filter: filter,
            foldState: foldState,
            now: Self.now,
            calendar: Self.utcCalendar
        )
    }

    @Test func partitionsLostAndLandedAndOrdersGroups() {
        let lostLyingAround = ProjectPiece(id: "dropped:1", kind: .dropped, title: "Dropped fix", note: "4 lines missing", stage: .lost, liesAround: true)
        let landedCopy = ProjectPiece(id: "wt:1", kind: .folder, title: "Retry backoff", note: "In main", stage: .landed, liesAround: true, session: "s1", landedAt: "2026-12-26T14:00:00Z")
        let landedMain = ProjectPiece(id: "branch:done", kind: .branch, title: "Initial API", note: "In main", stage: .landed, liesAround: false, landedAt: "2026-12-20T10:00:00Z")
        let stash = ProjectPiece(id: "stash:0", kind: .stash, title: "Stash on main", note: "Only in stash", stage: .working, liesAround: true)
        let openCommit = ProjectPiece(id: "branch:rate", kind: .branch, title: "Rate limits", note: "2 commits", stage: .committed, liesAround: false)
        let openUnclear = ProjectPiece(id: "branch:old", kind: .branch, title: "Old import", note: "Unclear", stage: .unclear, liesAround: false)
        let saved = ProjectPiece(id: "saved:1", kind: .saved, title: "Saved state", note: "Only in saved state", stage: .committed, liesAround: true)

        let graph = makeGraph(pieces: [landedMain, stash, openCommit, saved, landedCopy, lostLyingAround, openUnclear])

        #expect(graph.lostRows.map(\.id) == ["dropped:1"])
        #expect(graph.openRows.map(\.id) == ["branch:rate", "branch:old"])
        #expect(graph.landedRows.map(\.id) == ["branch:done", "wt:1"])
        #expect(graph.allRows.map(\.id) == ["dropped:1", "branch:rate", "branch:old", "branch:done", "wt:1"])
        #expect(graph.cleanUpPieces.map(\.id) == ["stash:0", "saved:1", "wt:1"])
        #expect(!graph.cleanUpPieces.contains { $0.id == "dropped:1" })
    }

    @Test func distinguishesMainClashPeerClashAndCleanNodes() {
        let mainClashPiece = ProjectPiece(
            id: "wt:main",
            title: "Auth fix",
            note: "1 commit",
            stage: .committed,
            clash: .init(piece: "wt:peer", title: "Other work", files: ["other.py"]),
            mainClash: ["router.py", "auth.py"]
        )
        let peerClashPiece = ProjectPiece(
            id: "wt:peer",
            title: "Rate limits",
            note: "2 commits",
            stage: .committed,
            clash: .init(piece: "wt:router", title: "Router cleanup", files: ["router.py"])
        )
        let peerClashNoFiles = ProjectPiece(
            id: "wt:peer2",
            title: "Queue fix",
            note: "1 commit",
            stage: .working,
            clash: .init(piece: "wt:router", title: "Router cleanup", files: [])
        )
        let cleanCommitted = ProjectPiece(id: "wt:clean-c", title: "Tests", note: "1 commit", stage: .committed)
        let cleanWorking = ProjectPiece(id: "wt:clean-w", title: "CSV import", note: "1 file changed", stage: .working)
        let unclear = ProjectPiece(id: "wt:unclear", title: "Legacy", note: "Unclear", stage: .unclear)
        let lost = ProjectPiece(id: "wt:lost", title: "Billing webhook", note: "6 lines missing", stage: .lost)

        let graph = makeGraph(pieces: [lost, mainClashPiece, peerClashPiece, peerClashNoFiles, cleanCommitted, cleanWorking, unclear])
        let byID = Dictionary(uniqueKeysWithValues: graph.allRows.map { ($0.id, $0) })

        #expect(byID["wt:lost"]?.node == .branchLost)
        #expect(byID["wt:lost"]?.arm == .init(tone: .bad, isDashed: false))

        #expect(byID["wt:main"]?.node == .branchRing(tone: .bad, hasInnerDot: false))
        #expect(byID["wt:main"]?.arm == .init(tone: .bad, isDashed: false))
        #expect(byID["wt:main"]?.clash == .init(
            kind: .main,
            title: "main",
            files: ["router.py", "auth.py"],
            text: "Clashes with main: router.py, auth.py"
        ))

        #expect(byID["wt:peer"]?.node == .branchRing(tone: .ink, hasInnerDot: true))
        #expect(byID["wt:peer"]?.arm == .init(tone: .ink, isDashed: true))
        #expect(byID["wt:peer"]?.clash == .init(
            kind: .peer,
            title: "Router cleanup",
            files: ["router.py"],
            text: "Clashes with Router cleanup: router.py"
        ))

        #expect(byID["wt:peer2"]?.node == .branchRing(tone: .ink, hasInnerDot: true))
        #expect(byID["wt:peer2"]?.arm == .init(tone: .ink, isDashed: true))
        #expect(byID["wt:peer2"]?.clash?.text == "Clashes with Router cleanup")

        #expect(byID["wt:clean-c"]?.node == .branchRing(tone: .accent, hasInnerDot: false))
        #expect(byID["wt:clean-c"]?.arm == .init(tone: .accent, isDashed: false))
        #expect(byID["wt:clean-c"]?.clash == nil)

        #expect(byID["wt:clean-w"]?.node == .branchRing(tone: .ink, hasInnerDot: false))
        #expect(byID["wt:clean-w"]?.arm == .init(tone: .ink, isDashed: false))

        #expect(byID["wt:unclear"]?.node == .spineBrokenRing)
        #expect(byID["wt:unclear"]?.arm == nil)
    }

    @Test func highlightsRecentOrLastMergeLandedDotsAndTransitionsSpineTone() {
        let lastMerge = WorkPiece.Commit(id: "merge123", title: "Merge old", at: "2026-12-20T10:00:00Z")
        let recent = ProjectPiece(id: "l1", title: "Recent", note: "In main", stage: .landed, landedAt: "2026-12-26T10:00:00Z", tip: "other")
        let matchesTip = ProjectPiece(id: "l2", title: "Matches tip", note: "In main", stage: .landed, landedAt: "2026-12-20T10:00:00Z", tip: "merge123")
        let matchesAtNoTip = ProjectPiece(id: "l3", title: "Matches at", note: "In main", stage: .landed, landedAt: "2026-12-20T10:00:00Z")
        let matchesOffsetAt = ProjectPiece(id: "l4", title: "Matches offset", note: "In main", stage: .landed, landedAt: "2026-12-20T10:00:00+00:00")
        let wrongTipSameAt = ProjectPiece(id: "l5", title: "Wrong tip", note: "In main", stage: .landed, landedAt: "2026-12-20T10:00:00Z", tip: "different")
        let wrongAtNoTip = ProjectPiece(id: "l6", title: "Wrong at", note: "In main", stage: .landed, landedAt: "2026-12-20T10:01:00+00:00")
        let open = ProjectPiece(id: "o1", title: "Open", note: "1 commit", stage: .committed)

        let graph = makeGraph(
            pieces: [open, recent, matchesTip, matchesAtNoTip, matchesOffsetAt, wrongTipSameAt, wrongAtNoTip],
            lastMerge: lastMerge,
            foldState: .init(landedExpanded: true)
        )
        let rows = graph.allRows

        #expect(rows.map(\.node) == [
            .branchRing(tone: .accent, hasInnerDot: false),
            .spineDot(isRecent: true),
            .spineDot(isRecent: true),
            .spineDot(isRecent: true),
            .spineDot(isRecent: true),
            .spineDot(isRecent: false),
            .spineDot(isRecent: false),
        ])
        #expect(rows.map(\.spineAbove) == [.active, .active, .quiet, .quiet, .quiet, .quiet, .quiet])
        #expect(rows.map(\.spineBelow) == [.active, .quiet, .quiet, .quiet, .quiet, .quiet, .quiet])
        #expect(rows.map(\.hasRule) == [false, true, true, true, true, true, true])
        #expect(rows.allSatisfy { $0.arm == nil || $0.id == "o1" })
    }

    @Test func foldsAtOneFiveFortyAndTwoHundredAndSupportsThresholds() {
        // 1 piece
        let one = makeGraph(pieces: [ProjectPiece(id: "o1", title: "Only", stage: .committed)])
        #expect(one.allRows.count == 1)
        #expect(!one.showsFilter)
        #expect(one.lostFold == nil && one.openFold == nil && one.landedFold == nil && one.cleanUpFold == nil)
        #expect(one.allRows[0].spineAbove == .active)
        #expect(one.allRows[0].spineBelow == nil)

        // 5 pieces
        let fivePieces = [
            ProjectPiece(id: "l1", title: "Lost", stage: .lost),
            ProjectPiece(id: "o1", title: "Open 1", stage: .committed),
            ProjectPiece(id: "o2", title: "Open 2", stage: .working),
            ProjectPiece(id: "m1", title: "Landed 1", stage: .landed),
            ProjectPiece(id: "m2", title: "Landed 2", stage: .landed),
        ]
        let five = makeGraph(pieces: fivePieces)
        #expect(five.allRows.map(\.id) == ["l1", "o1", "o2", "m1", "m2"])
        #expect(!five.showsFilter)
        #expect(five.lostFold == nil && five.openFold == nil && five.landedFold == nil)

        // Exact filter threshold: 12 hidden, 13 shown
        let twelve = makeGraph(pieces: (0..<12).map { ProjectPiece(id: "c\($0)", title: "Item \($0)", stage: .committed) })
        let thirteen = makeGraph(pieces: (0..<13).map { ProjectPiece(id: "c\($0)", title: "Item \($0)", stage: .committed) })
        #expect(!twelve.showsFilter)
        #expect(thirteen.showsFilter)

        // Exact open threshold: 15 shown in full, 16 folded to 10
        let fifteenOpen = makeGraph(pieces: (0..<15).map { ProjectPiece(id: "o\($0)", title: "Open \($0)", stage: .committed) })
        let sixteenOpen = makeGraph(pieces: (0..<16).map { ProjectPiece(id: "o\($0)", title: "Open \($0)", stage: .committed) })
        #expect(fifteenOpen.openRows.count == 15 && fifteenOpen.openFold == nil)
        #expect(sixteenOpen.openRows.count == 10 && sixteenOpen.openFold?.title == "Show all 16")

        // Exact lost threshold: 20 shown in full, 21 folded to 20
        let twentyLost = makeGraph(pieces: (0..<20).map { ProjectPiece(id: "x\($0)", title: "Lost \($0)", stage: .lost) })
        let twentyOneLost = makeGraph(pieces: (0..<21).map { ProjectPiece(id: "x\($0)", title: "Lost \($0)", stage: .lost) })
        #expect(twentyLost.lostRows.count == 20 && twentyLost.lostFold == nil)
        #expect(twentyOneLost.lostRows.count == 20 && twentyOneLost.lostFold?.title == "Show all 21")

        // Exact landed and clean-up threshold: 5 shown in full, 6 folded to 5
        let fiveLanded = makeGraph(pieces: (0..<5).map { ProjectPiece(id: "m\($0)", title: "Main \($0)", stage: .landed) })
        let sixLanded = makeGraph(pieces: (0..<6).map { ProjectPiece(id: "m\($0)", title: "Main \($0)", stage: .landed) })
        #expect(fiveLanded.landedRows.count == 5 && fiveLanded.landedFold == nil)
        #expect(fiveLanded.landedRows.last?.spineBelow == nil)
        #expect(sixLanded.landedRows.count == 5 && sixLanded.landedFold?.title == "Show all 6")

        let fiveCleanUp = makeGraph(pieces: (0..<5).map { ProjectPiece(id: "s\($0)", kind: .stash, title: "Stash \($0)", stage: .working, liesAround: true) })
        let sixCleanUp = makeGraph(pieces: (0..<6).map { ProjectPiece(id: "s\($0)", kind: .stash, title: "Stash \($0)", stage: .working, liesAround: true) })
        #expect(fiveCleanUp.cleanUpPieces.count == 5 && fiveCleanUp.cleanUpFold == nil)
        #expect(sixCleanUp.cleanUpPieces.count == 5 && sixCleanUp.cleanUpFold?.title == "Show all 6")

        // 40 pieces: 2 lost, 10 open, 28 landed, plus 7 clean-up stashes
        var fortyPieces = (0..<2).map { ProjectPiece(id: "l\($0)", title: "Lost \($0)", stage: .lost) }
        fortyPieces += (0..<10).map { ProjectPiece(id: "o\($0)", title: "Open \($0)", stage: .committed) }
        fortyPieces += (0..<28).map { ProjectPiece(id: "m\($0)", title: "Main \($0)", stage: .landed) }
        fortyPieces += (0..<7).map { ProjectPiece(id: "s\($0)", kind: .stash, title: "Stash \($0)", stage: .working, liesAround: true) }

        let forty = makeGraph(pieces: fortyPieces)
        #expect(forty.showsFilter)
        #expect(forty.lostRows.count == 2 && forty.lostFold == nil)
        #expect(forty.openRows.count == 10 && forty.openFold == nil)
        #expect(forty.landedRows.count == 5 && forty.landedFold?.title == "Show all 28")
        #expect(forty.landedRows.last?.spineBelow == .quiet)
        #expect(forty.landedFold?.spineAbove == .quiet)
        #expect(forty.landedFold?.spineBelow == nil)
        #expect(forty.cleanUpPieces.count == 5 && forty.cleanUpFold?.title == "Show all 7")
        #expect(forty.moreLandedText == nil)

        // 200 pieces represented as 25 lost, 20 open, 100 landed, 55 moreLanded, 8 clean-up
        var twoHundredPieces = (0..<25).map { ProjectPiece(id: "l\($0)", title: "Lost \($0)", stage: .lost) }
        twoHundredPieces += (0..<20).map { ProjectPiece(id: "o\($0)", title: "Open \($0)", stage: .committed) }
        twoHundredPieces += (0..<100).map { ProjectPiece(id: "m\($0)", title: "Main \($0)", stage: .landed) }
        twoHundredPieces += (0..<8).map { ProjectPiece(id: "s\($0)", kind: .stash, title: "Stash \($0)", stage: .working, liesAround: true) }

        let twoHundred = makeGraph(pieces: twoHundredPieces, moreLanded: 55)
        #expect(twoHundred.showsFilter)
        #expect(twoHundred.lostRows.count == 20 && twoHundred.lostFold?.title == "Show all 25")
        #expect(twoHundred.openRows.count == 10 && twoHundred.openFold?.title == "Show all 20")
        #expect(twoHundred.landedRows.count == 5 && twoHundred.landedFold?.title == "Show all 100")
        #expect(twoHundred.cleanUpPieces.count == 5 && twoHundred.cleanUpFold?.title == "Show all 8")
        #expect(twoHundred.moreLandedText == "and 55 older in main")
        #expect(twoHundred.landedFold?.spineBelow == .quiet)

        var expanded = ProjectGraph.GroupState()
        expanded.toggle(.lost)
        expanded.toggle(.open)
        expanded.toggle(.landed)
        expanded.toggle(.cleanUp)
        let unfolded = makeGraph(pieces: twoHundredPieces, moreLanded: 55, foldState: expanded)
        #expect(unfolded.lostRows.count == 25 && unfolded.lostFold?.title == "Show fewer")
        #expect(unfolded.openRows.count == 20 && unfolded.openFold?.title == "Show fewer")
        #expect(unfolded.landedRows.count == 100 && unfolded.landedFold?.title == "Show fewer")
        #expect(unfolded.cleanUpPieces.count == 8 && unfolded.cleanUpFold?.title == "Show fewer")
    }

    @Test func filterMatchesFieldsUnfoldsMatchesAndKeepsFilterVisible() {
        var pieces = (0..<14).map { ProjectPiece(id: "m\($0)", title: "Merge \($0)", note: "In main", stage: .landed) }
        pieces.append(ProjectPiece(id: "match-clash", title: "Billing", note: "1 commit", stage: .committed, mainClash: ["stripe.py"]))
        pieces.append(ProjectPiece(id: "match-branch", title: "Cleanup", note: "1 commit", stage: .working, branch: "refactor-cache"))

        let filtered = makeGraph(pieces: pieces, moreLanded: 12, filter: "STRIPE")
        #expect(filtered.showsFilter)
        #expect(filtered.isFiltering)
        #expect(filtered.moreLandedText == nil)
        #expect(filtered.allRows.map(\.id) == ["match-clash"])

        let allMerges = makeGraph(pieces: pieces, moreLanded: 12, filter: "merge")
        #expect(allMerges.landedRows.count == 14)
        #expect(allMerges.landedFold == nil)

        let branchMatch = makeGraph(pieces: pieces, filter: "refactor-cache")
        #expect(branchMatch.allRows.map(\.id) == ["match-branch"])

        // When total graph pieces drop to 12 or fewer, the filter is hidden and inactive.
        let twelvePieces = (0..<12).map { ProjectPiece(id: "c\($0)", title: "Item \($0)", note: "In main", stage: .landed) }
        let inactiveFilter = makeGraph(pieces: twelvePieces, moreLanded: 4, filter: "stripe")
        #expect(!inactiveFilter.showsFilter)
        #expect(!inactiveFilter.isFiltering)
        #expect(inactiveFilter.landedRows.count == 5)
        #expect(inactiveFilter.landedFold?.title == "Show all 12")
        #expect(inactiveFilter.moreLandedText == "and 4 older in main")
    }

    @Test func detectsFirstScanOnlyBeforeAnyTargetPiecesOrOverflow() {
        let initial = ProjectPicture(path: "/Users/sam/app", hasGit: true, target: nil, headline: "Scanning project", isLooking: true)
        #expect(ProjectGraph.isFirstScan(initial))

        var withTarget = initial
        withTarget.target = "main"
        #expect(!ProjectGraph.isFirstScan(withTarget))

        var withPieces = initial
        withPieces.pieces = [ProjectPiece(id: "p1", title: "One", stage: .committed)]
        #expect(!ProjectGraph.isFirstScan(withPieces))

        var withOverflow = initial
        withOverflow.moreLanded = 3
        #expect(!ProjectGraph.isFirstScan(withOverflow))

        var done = initial
        done.isLooking = false
        #expect(!ProjectGraph.isFirstScan(done))
    }

    @Test func buildsVoiceOverLabelsValuesAndHints() {
        let landed = ProjectPiece(
            id: "m1",
            title: "Retry backoff",
            note: "In main",
            stage: .landed,
            landedAt: "2026-12-26T11:20:00Z"
        )
        let clash = ProjectPiece(
            id: "o1",
            title: "Rate limits",
            note: "2 commits",
            stage: .committed,
            clash: .init(piece: "o2", title: "Router cleanup", files: ["router.py"])
        )
        let lost = ProjectPiece(id: "l1", title: "Billing webhook", note: "6 lines missing", stage: .lost)
        let unclearEmptyNote = ProjectPiece(id: "u1", title: "Legacy", note: "", stage: .unclear)
        let clashOnly = ProjectPiece(id: "o2", title: "Cache", note: "", stage: .working, mainClash: ["cache.py"])

        let graph = makeGraph(
            pieces: [lost, clash, unclearEmptyNote, clashOnly, landed],
            target: "main",
            headline: "2 items not in main yet, 1 with missing lines"
        )
        #expect(graph.accessibilityLabel == "Work heading to main in harbor-api")
        #expect(graph.accessibilityValue == "2 items not in main yet, 1 with missing lines")

        let expectedTime = TimestampFormatter.short(
            TimestampFormatter.parse("2026-12-26T11:20:00Z")!,
            now: Self.now,
            calendar: Self.utcCalendar
        )
        #expect(graph.allRows[0].accessibilityLabel == "Billing webhook, missing lines")
        #expect(graph.allRows[0].accessibilityValue == "6 lines missing")
        #expect(graph.allRows[0].accessibilityHint == "Shows details")

        #expect(graph.allRows[1].accessibilityLabel == "Rate limits, committed")
        #expect(graph.allRows[1].accessibilityValue == "2 commits, Clashes with Router cleanup: router.py")

        #expect(graph.allRows[2].accessibilityLabel == "Legacy, unclear in main")
        #expect(graph.allRows[2].accessibilityValue == "")

        #expect(graph.allRows[3].accessibilityLabel == "Cache, in progress")
        #expect(graph.allRows[3].accessibilityValue == "Clashes with main: cache.py")

        #expect(graph.allRows[4].accessibilityLabel == "Retry backoff, in main")
        #expect(graph.allRows[4].accessibilityValue == "In main, \(expectedTime)")
    }

    @Test func validatesPortAndWebPageURLs() {
        #expect(ProjectGraph.portURL(for: 5173)?.absoluteString == "http://127.0.0.1:5173")
        #expect(ProjectGraph.portURL(for: 0) == nil)
        #expect(ProjectGraph.portURL(for: -1) == nil)
        #expect(ProjectGraph.portURL(for: 65536) == nil)
        #expect(ProjectGraph.portLinks(for: [0, 3000, 3000, 5173, 65536]).map(\.port) == [3000, 5173])
        #expect(ProjectGraph.portLinks(for: [3000, 5173]).map(\.url.absoluteString) == [
            "http://127.0.0.1:3000",
            "http://127.0.0.1:5173",
        ])

        #expect(ProjectGraph.webPageURL(projectPath: "/Users/sam/site", page: "index.html")?.path == "/Users/sam/site/index.html")
        #expect(ProjectGraph.webPageURL(projectPath: "/Users/sam/site", page: "docs/about.htm")?.path == "/Users/sam/site/docs/about.htm")
        #expect(ProjectGraph.webPageURL(projectPath: "", page: "index.html") == nil)
        #expect(ProjectGraph.webPageURL(projectPath: "site", page: "index.html") == nil)
        #expect(ProjectGraph.webPageURL(projectPath: "./site", page: "index.html") == nil)
        #expect(ProjectGraph.webPageURL(projectPath: "/Users/sam/site", page: "../secret.html") == nil)
        #expect(ProjectGraph.webPageURL(projectPath: "/Users/sam/site", page: "/etc/index.html") == nil)
        #expect(ProjectGraph.webPageURL(projectPath: "/Users/sam/site", page: "notes.txt") == nil)
        #expect(ProjectGraph.webPageURL(projectPath: "/Users/sam/site", page: "docs\\index.html") == nil)
        #expect(ProjectGraph.webPageURL(projectPath: "/Users/sam/site", page: "") == nil)
    }

    @Test func newCopyDraftsStayPlain() {
        let texts = [
            Copy.Project.showMissingLines,
            Copy.Project.scanning,
            Copy.Project.back,
            Copy.Project.webPages,
            Copy.Project.save,
            Copy.Project.saveChecks,
            Copy.Project.noMatches,
            Copy.Project.clashesWithTitle("Router cleanup"),
            Copy.Project.openPort(5173),
            Copy.Project.port(5173),
            Copy.Project.ports("5173, 5174"),
            Copy.Project.pid(4201),
            Copy.Project.offlineNote,
            Copy.Project.lastUpdated("1:40 PM"),
            Copy.Project.graphLabel("main", in: "harbor-api"),
            Copy.Project.pieceHint,
            Copy.Project.stageLost,
            Copy.Project.stageCommitted,
            Copy.Project.stageWorking,
            Copy.Project.stageUnclear("main"),
            Copy.Project.stageLanded("main"),
        ]
        for text in texts {
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
        }
    }
}
