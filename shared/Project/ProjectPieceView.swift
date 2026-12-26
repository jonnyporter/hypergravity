import SwiftUI

/// View-independent facts, sections, and action rules for one piece of work in a project.
struct ProjectPieceWords: Equatable, Sendable {
    struct Fact: Equatable, Identifiable, Sendable {
        let title: String
        let value: String

        var id: String { title }
    }

    struct ClashSection: Equatable, Identifiable, Sendable {
        let id: String
        let title: String
        let files: [String]
        let isMain: Bool

        var heading: String {
            guard !files.isEmpty else { return Copy.Project.clashesWithTitle(title) }
            let fileText = files.count == 1 ? files[0] : CountWords.files(files.count)
            return Copy.Project.clashesWith(title, fileText)
        }
    }

    let title: String
    let note: String?
    let mark: StatusMark.Kind
    let stageLabel: String
    let facts: [Fact]
    let changeTotals: (added: Int, removed: Int)?
    let behindNote: String?
    let clashSections: [ClashSection]
    let lost: [WorkPiece.Lost]
    let showsLostUnknown: Bool
    let commits: [WorkPiece.Commit]
    let incompleteNote: String?
    let isEmptyPiece: Bool

    let sessionID: String?
    let canOpenSession: Bool
    let canMerge: Bool
    let mergeTitle: String
    let canRemoveCopy: Bool
    let folderPath: String?

    static func == (lhs: ProjectPieceWords, rhs: ProjectPieceWords) -> Bool {
        lhs.title == rhs.title &&
            lhs.note == rhs.note &&
            lhs.mark == rhs.mark &&
            lhs.stageLabel == rhs.stageLabel &&
            lhs.facts == rhs.facts &&
            lhs.changeTotals?.added == rhs.changeTotals?.added &&
            lhs.changeTotals?.removed == rhs.changeTotals?.removed &&
            lhs.behindNote == rhs.behindNote &&
            lhs.clashSections == rhs.clashSections &&
            lhs.lost == rhs.lost &&
            lhs.showsLostUnknown == rhs.showsLostUnknown &&
            lhs.commits == rhs.commits &&
            lhs.incompleteNote == rhs.incompleteNote &&
            lhs.isEmptyPiece == rhs.isEmptyPiece &&
            lhs.sessionID == rhs.sessionID &&
            lhs.canOpenSession == rhs.canOpenSession &&
            lhs.canMerge == rhs.canMerge &&
            lhs.mergeTitle == rhs.mergeTitle &&
            lhs.canRemoveCopy == rhs.canRemoveCopy &&
            lhs.folderPath == rhs.folderPath
    }

    @MainActor
    init(
        summary: ProjectPiece?,
        piece: WorkPiece?,
        targetBranch: String = "main",
        session: SessionSummary? = nil,
        now: Date = Date()
    ) {
        let branchName = Self.nonEmpty(targetBranch) ?? "main"
        let pieceBranch = Self.nonEmpty(piece?.branch) ?? Self.nonEmpty(summary?.branch)
        let resolvedFolder = Self.nonEmpty(piece?.folder) ?? Self.nonEmpty(summary?.folder)
        let resolvedTitle = Self.nonEmpty(summary?.title)
            ?? pieceBranch
            ?? resolvedFolder.map(PathWords.name)
            ?? Self.nonEmpty(piece?.id)
            ?? ""

        let matchedSession: SessionSummary?
        if let summary {
            if let expected = Self.nonEmpty(summary.session), session?.id == expected {
                matchedSession = session
            } else {
                matchedSession = nil
            }
        } else {
            matchedSession = session
        }

        title = resolvedTitle
        note = Self.nonEmpty(summary?.note)
        folderPath = resolvedFolder
        sessionID = Self.nonEmpty(matchedSession?.id) ?? Self.nonEmpty(summary?.session)
        canOpenSession = sessionID != nil
        if let matchedSession {
            canMerge = ProjectWork.isReadyToLand(matchedSession)
        } else {
            canMerge = false
        }
        mergeTitle = Copy.Project.landsByMerge(branchName)

        // Once the full piece loads, its state and lost lines override a stale project summary.
        let isLanded = piece.map { $0.state == .arrived && $0.lost.isEmpty } ?? (summary?.stage == .landed)
        let isLost = piece.map { $0.state == .lost || !$0.lost.isEmpty } ?? (summary?.stage == .lost)
        let isUnclear = piece.map { $0.state == .unclear } ?? (summary?.stage == .unclear)
        canRemoveCopy = summary?.kind == .folder &&
            isLanded &&
            summary?.liesAround == true &&
            Self.nonEmpty(summary?.session) != nil &&
            (matchedSession?.isInCopy ?? true)

        (mark, stageLabel) = Self.stageDisplay(summary: summary, piece: piece, branch: branchName)

        var builtFacts: [Fact] = []
        if let pieceBranch {
            builtFacts.append(Fact(title: Copy.Project.branch, value: pieceBranch))
        }
        if let resolvedFolder {
            builtFacts.append(Fact(title: Copy.Project.folder, value: PathWords.short(resolvedFolder)))
        }
        let landedAt = Self.nonEmpty(piece?.landedBy?.at) ?? Self.nonEmpty(summary?.landedAt)
        if let landedAt {
            let formatted = TimestampFormatter.short(landedAt, now: now)
            if !formatted.isEmpty {
                builtFacts.append(Fact(title: Copy.Main.merged, value: formatted))
            }
        }
        let openFiles = piece?.openFiles ?? summary?.openFiles ?? 0
        if openFiles > 0 {
            builtFacts.append(Fact(title: Copy.Project.uncommitted, value: CountWords.files(openFiles)))
        }
        if canRemoveCopy {
            builtFacts.append(Fact(title: Copy.Main.leftOver, value: Copy.Main.copyLeft))
        }
        facts = builtFacts

        if piece?.added != nil || piece?.removed != nil {
            let added = piece?.added ?? 0
            let removed = piece?.removed ?? 0
            changeTotals = (added > 0 || removed > 0) ? (added, removed) : nil
        } else {
            changeTotals = nil
        }

        let isNonCopyKind: Bool
        switch summary?.kind {
        case .stash?, .saved?, .dropped?: isNonCopyKind = true
        case .folder?, .branch?, .direct?, nil: isNonCopyKind = false
        }
        let hasCopy = !isNonCopyKind &&
            (summary?.kind == .folder || matchedSession?.isInCopy == true) &&
            matchedSession?.isInCopy != false
        if !isLanded, !isLost, !isUnclear, hasCopy, let behind = piece?.behind, behind > 0 {
            behindNote = Copy.Main.behindNote(behind, branchName)
        } else {
            behindNote = nil
        }

        // Preserve nil (unchecked) distinct from [] (checked, no clash).
        let mainClashFiles = piece?.clash ?? summary?.mainClash ?? []
        var clashes: [ClashSection] = []
        if !mainClashFiles.isEmpty {
            clashes.append(ClashSection(id: "main", title: branchName, files: mainClashFiles, isMain: true))
        }
        if let peer = summary?.clash, !peer.title.isEmpty || !peer.files.isEmpty {
            let peerTitle = Self.nonEmpty(peer.title) ?? Copy.Clash.someone
            clashes.append(ClashSection(id: "peer:\(peer.piece)", title: peerTitle, files: peer.files, isMain: false))
        }
        clashSections = clashes

        let resolvedLost = piece?.lost ?? []
        lost = resolvedLost
        showsLostUnknown = isLost && piece != nil && resolvedLost.isEmpty
        commits = piece?.commits ?? []

        let isComplete = piece?.isComplete ?? summary?.isComplete ?? true
        incompleteNote = isComplete ? nil : Copy.Project.incompleteNote
        isEmptyPiece = piece != nil &&
            commits.isEmpty &&
            resolvedLost.isEmpty &&
            !showsLostUnknown &&
            clashes.isEmpty &&
            changeTotals == nil
    }

    private static func stageDisplay(summary: ProjectPiece?, piece: WorkPiece?, branch: String) -> (StatusMark.Kind, String) {
        if let piece {
            if !piece.lost.isEmpty {
                return (.failed, Copy.Project.pieceStageLost)
            }
            switch piece.state {
            case .lost: return (.failed, Copy.Project.pieceStageLost)
            case .arrived: return (.arrived, Copy.Project.inBranch(branch))
            case .unclear: return (.unfinished, Copy.Project.pieceStageUnclear)
            case .open:
                if summary?.stage == .working {
                    return (.working, Copy.Project.pieceStageWorking)
                }
                return (.ready, Copy.Project.pieceStageCommitted)
            case .nothing: return (.done, "")
            }
        }
        switch summary?.stage {
        case .lost?: return (.failed, Copy.Project.pieceStageLost)
        case .committed?: return (.ready, Copy.Project.pieceStageCommitted)
        case .working?: return (.working, Copy.Project.pieceStageWorking)
        case .unclear?: return (.unfinished, Copy.Project.pieceStageUnclear)
        case .landed?: return (.arrived, Copy.Project.inBranch(branch))
        case nil: return (.done, "")
        }
    }

    private static func nonEmpty(_ raw: String?) -> String? {
        guard let raw, !raw.isEmpty else { return nil }
        return raw
    }
}

/// Detail view for one piece of work in a project, shared by the Mac side panel and iOS push screen.
struct ProjectPieceView: View {
    @ObservedObject var project: ProjectWork
    let pieceID: String
    var summary: ProjectPiece?
    var session: SessionSummary?
    /// Set when another filled button already stands on the same screen.
    var isQuiet = false
    var onOpenSession: ((String) -> Void)?
    var onMerge: ((SessionSummary) -> Void)?
    var onRemoveCopy: ((String) -> Void)?
    var onShowInFinder: ((String) -> Void)?
    var onOpenTerminal: ((String) -> Void)?

    @Environment(\.dynamicTypeSize) private var typeSize

    private var isCurrent: Bool { project.selectedPieceID == pieceID }
    private var loadedPiece: WorkPiece? { isCurrent ? project.selectedPiece : nil }
    private var pieceProblem: String? { isCurrent ? project.pieceProblem : nil }
    private var isLoading: Bool { isCurrent ? project.isLoadingPiece : true }
    private var targetBranch: String { project.picture?.target ?? "main" }

    var body: some View {
        let words = ProjectPieceWords(summary: summary, piece: loadedPiece, targetBranch: targetBranch, session: session)
        WorkPage {
            VStack(alignment: .leading, spacing: 0) {
                WorkHead(title: words.title, note: words.note)
                if !words.stageLabel.isEmpty {
                    WorkLine(mark: words.mark, title: words.stageLabel, hasRule: false)
                        .padding(.horizontal, Sized.side)
                        .padding(.top, 8)
                }
                if let incompleteNote = words.incompleteNote {
                    Text(incompleteNote)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, Sized.side)
                        .padding(.top, 6)
                }
                if isLoading {
                    loadingRow
                }
                if let behindNote = words.behindNote {
                    Text(verbatim: behindNote)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, Sized.side)
                        .padding(.top, 12)
                }
                if !words.facts.isEmpty || words.changeTotals != nil {
                    facts(words)
                }
                #if os(macOS)
                folderActions(words)
                #endif
                if !words.clashSections.isEmpty {
                    clashes(words.clashSections)
                }
                if !words.lost.isEmpty || words.showsLostUnknown {
                    lostSection(words)
                }
                if !words.commits.isEmpty {
                    commitList(words.commits)
                }
                if !isLoading, pieceProblem == nil, words.isEmptyPiece {
                    Text(Copy.Project.noCommitsYet)
                        .type(Sized.row)
                        .foregroundStyle(HG.muted)
                        .padding(.horizontal, Sized.side)
                        .padding(.top, 24)
                }
            }
        } foot: {
            footer(words)
        }
        .task(id: pieceID) {
            await project.loadPiece(id: pieceID)
        }
    }

    // MARK: - Sections

    private var loadingRow: some View {
        HStack(spacing: 12) {
            OrbitRing(size: 16, dotSize: 5)
            Text(Copy.Project.loadingDetails)
                .type(Sized.row)
                .foregroundStyle(HG.muted)
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 20)
        .accessibilityElement(children: .combine)
    }

    private func facts(_ words: ProjectPieceWords) -> some View {
        VStack(spacing: 0) {
            ForEach(words.facts) { fact in
                factRow(fact.title) {
                    Text(verbatim: fact.value)
                        .foregroundStyle(HG.ink)
                        .multilineTextAlignment(typeSize.isAccessibilitySize ? .leading : .trailing)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if let totals = words.changeTotals {
                factRow(Copy.Project.changes) {
                    ChangeCounts(added: totals.added, removed: totals.removed, style: Sized.fact)
                }
            }
            Rule()
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 20)
    }

    private func factRow<Value: View>(_ title: String, @ViewBuilder value: () -> Value) -> some View {
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).foregroundStyle(HG.muted)
                    value()
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 16) {
                    Text(title).foregroundStyle(HG.muted).fixedSize()
                    value().frame(maxWidth: .infinity, alignment: .trailing)
                }
            }
        }
        .type(Sized.row)
        .padding(.vertical, 8)
        .frame(minHeight: Sized.lineHeight)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
    }

    #if os(macOS)
    @ViewBuilder
    private func folderActions(_ words: ProjectPieceWords) -> some View {
        if let path = words.folderPath, onShowInFinder != nil || onOpenTerminal != nil {
            Flow(spacing: 18) {
                if let onShowInFinder {
                    Button(Copy.Files.showInFinder) { onShowInFinder(path) }
                        .plainButton()
                }
                if let onOpenTerminal {
                    Button(Copy.Project.openTerminal) { onOpenTerminal(path) }
                        .plainButton()
                }
            }
            .padding(.horizontal, Sized.side)
            .padding(.top, 6)
        }
    }
    #endif

    private func clashes(_ sections: [ProjectPieceWords.ClashSection]) -> some View {
        VStack(alignment: .leading, spacing: 20) {
            ForEach(sections) { section in
                VStack(alignment: .leading, spacing: 0) {
                    Text(verbatim: section.heading)
                        .type(Sized.note)
                        .foregroundStyle(section.isMain ? HG.bad : HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.bottom, 8)
                        .accessibilityAddTraits(.isHeader)
                    ForEach(section.files, id: \.self) { file in
                        Text(verbatim: file)
                            .type(Sized.mono)
                            .foregroundStyle(HG.ink)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.vertical, 8)
                            .frame(minHeight: Sized.lineHeight)
                            .overlay(alignment: .top) { Rule() }
                    }
                    if !section.files.isEmpty { Rule() }
                }
            }
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 24)
    }

    private func lostSection(_ words: ProjectPieceWords) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Project.missingLines)
                .padding(.horizontal, Sized.side)
                .padding(.bottom, 10)
            if !words.lost.isEmpty {
                VStack(alignment: .leading, spacing: 20) {
                    ForEach(words.lost) { LostLines(lost: $0) }
                }
            } else {
                Text(Copy.Main.linesUnknown)
                    .type(Sized.row)
                    .foregroundStyle(HG.muted)
                    .padding(.horizontal, Sized.side)
            }
        }
        .padding(.top, 24)
    }

    private func commitList(_ commits: [WorkPiece.Commit]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Main.commits).padding(.bottom, 8)
            ForEach(commits) { commit in
                commitRow(commit)
            }
            Rule()
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 28)
    }

    private func commitRow(_ commit: WorkPiece.Commit) -> some View {
        let meta = [String(commit.id.prefix(7)), commit.author, commit.at.map { TimestampFormatter.short($0) }]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
            .joined(separator: ", ")
        let hasCounts = commit.added > 0 || commit.removed > 0
        return Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    Text(verbatim: commit.title).type(Sized.row).foregroundStyle(HG.ink)
                    if !meta.isEmpty { Text(verbatim: meta).type(Sized.note).foregroundStyle(HG.muted) }
                    if hasCounts { ChangeCounts(added: commit.added, removed: commit.removed, style: Sized.fact) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(verbatim: commit.title).type(Sized.row).foregroundStyle(HG.ink)
                        if !meta.isEmpty { Text(verbatim: meta).type(Sized.note).foregroundStyle(HG.muted) }
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    if hasCounts { ChangeCounts(added: commit.added, removed: commit.removed, style: Sized.fact) }
                }
            }
        }
        .padding(.vertical, 8)
        .frame(minHeight: Sized.lineHeight)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
    }

    // MARK: - Footer actions

    @ViewBuilder
    private func footer(_ words: ProjectPieceWords) -> some View {
        let showsRemoveCopy = words.canRemoveCopy && !isLoading
        let isRemoving = words.sessionID.map { project.removingCopySessionIDs.contains($0) } == true
        let hasOpen = words.canOpenSession && onOpenSession != nil
        let hasButtons = words.canMerge || hasOpen || showsRemoveCopy || pieceProblem != nil
        let secondaryProblem = project.problem != nil && project.problem != pieceProblem ? project.problem : nil
        if pieceProblem != nil || project.landingProblem != nil || secondaryProblem != nil || hasButtons {
            VStack(alignment: .leading, spacing: 12) {
                if let pieceProblem { WorkProblem(text: pieceProblem) }
                if let landingProblem = project.landingProblem { WorkProblem(text: landingProblem) }
                if let secondaryProblem { WorkProblem(text: secondaryProblem) }
                if pieceProblem != nil {
                    WorkButtons {
                        if words.canOpenSession, let sessionID = words.sessionID, let onOpenSession {
                            Button(Copy.Project.openSession) { onOpenSession(sessionID) }
                        }
                    } main: {
                        Button(Copy.Files.tryAgain) { Task { await project.loadPiece(id: pieceID) } }
                            .mainButton(isFilled: false)
                            .disabled(isLoading)
                    }
                } else if words.canMerge, let matchedSession = session, words.sessionID == matchedSession.id {
                    WorkButtons {
                        if words.canOpenSession, let sessionID = words.sessionID, let onOpenSession {
                            Button(Copy.Project.openSession) { onOpenSession(sessionID) }
                        }
                        if showsRemoveCopy, let sessionID = words.sessionID {
                            removeCopyButton(sessionID: sessionID, isRemoving: isRemoving)
                        }
                    } main: {
                        Button(project.isMerging ? Copy.Project.merging : words.mergeTitle) {
                            if let onMerge {
                                onMerge(matchedSession)
                            } else {
                                Task { await project.mergeSession(matchedSession) }
                            }
                        }
                        .mainButton(isFilled: !isQuiet)
                        .disabled(project.isMerging)
                    }
                } else if hasOpen, let sessionID = words.sessionID, let onOpenSession {
                    WorkButtons {
                        if showsRemoveCopy {
                            removeCopyButton(sessionID: sessionID, isRemoving: isRemoving)
                        }
                    } main: {
                        Button(Copy.Project.openSession) { onOpenSession(sessionID) }
                            .mainButton(isFilled: false)
                    }
                } else if showsRemoveCopy, let sessionID = words.sessionID {
                    WorkButtons {} main: {
                        removeCopyButton(sessionID: sessionID, isRemoving: isRemoving)
                            .mainButton(isFilled: false)
                    }
                }
            }
        }
    }

    private func removeCopyButton(sessionID: String, isRemoving: Bool) -> some View {
        Button(isRemoving ? Copy.Project.removing : Copy.Project.removeCopy) {
            if let onRemoveCopy {
                onRemoveCopy(sessionID)
            } else {
                Task { await project.removeCopy(sessionID: sessionID) }
            }
        }
        .disabled(isRemoving)
    }
}
