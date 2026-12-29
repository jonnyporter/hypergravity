import SwiftUI

/// Everything in the folder that is not committed yet, with read-first ordering, second-agent
/// review, whitespace folding, find, line comments, server-hunk controls, and fine marks.
struct ChangesScreen: View {
    @ObservedObject var chat: ChatModel
    @ObservedObject private var git: GitWork
    @ObservedObject private var multi: MultiRepoSessionModel

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @EnvironmentObject private var tipJar: TipJarManager
    @Environment(\.windowFit) private var fit
    @State private var whyTarget: WhyLineTarget?
    @Environment(\.openURL) private var openURL
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.verticalSizeClass) private var heightClass
    @Environment(\.bottomSpace) private var bottomSpace

    /// There is a message one can go back to.
    @State private var canRestore = false
    @State private var openPath: String?
    @State private var openStartsExpanded = false
    @State private var isFinding = false
    @State private var findQuery = ""
    @FocusState private var findFocused: Bool
    @State private var expandedBuckets: Set<ReviewBucket> = []
    @State private var showsAllReviewNotes = false
    @State private var takingBack: TakeBackItem?
    @State private var confirmingReview: ChatModel.ReviewTarget?
    @State private var goesOn = false
    @State private var cachedFilterKey: FilterKey?
    @State private var cachedOrderedFiles: [ChangedFileItem] = []
    @State private var cachedFilteredFiles: [ChangedFileItem] = []
    @State private var cachedBuckets: [(bucket: ReviewBucket, files: [ChangedFileItem])] = []

    private struct FilterKey: Equatable {
        let revision: UInt64
        let supportsStep3: Bool
        let isFinding: Bool
        let query: String
    }

    private static let inlineLimit = 20

    init(chat: ChatModel) {
        self.chat = chat
        git = chat.git
        multi = MultiRepoSessionModel.shared(for: chat)
    }

    private var showsMultiRepo: Bool {
        multi.showsMultiRepoChanges
    }

    private var answer: WorkspaceChangesResponse? { chat.changesResponse }
    private var supportsStep3: Bool { chat.supportsStep3Changes }
    private var currentReview: ChangeReview? { chat.currentReview }
    private var isBottomInPage: Bool {
        typeSize.isAccessibilitySize || heightClass == .compact
    }

    private var trimmedFind: String {
        findQuery.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var currentFilterKey: FilterKey {
        FilterKey(
            revision: chat.changesRevision,
            supportsStep3: supportsStep3,
            isFinding: isFinding,
            query: trimmedFind
        )
    }

    private var orderedFiles: [ChangedFileItem] {
        if cachedFilterKey == currentFilterKey { return cachedOrderedFiles }
        return computeOrderedFiles()
    }

    private var filteredFiles: [ChangedFileItem] {
        if cachedFilterKey == currentFilterKey { return cachedFilteredFiles }
        return computeFilteredFiles(from: computeOrderedFiles())
    }

    private func computeOrderedFiles() -> [ChangedFileItem] {
        guard let answer else { return [] }
        guard supportsStep3 else { return answer.files }
        return ReviewOrder.sort(answer.files, guardFindings: answer.guardFindings, readFirst: answer.readFirst)
    }

    private func computeFilteredFiles(from files: [ChangedFileItem]) -> [ChangedFileItem] {
        guard isFinding, !trimmedFind.isEmpty, let answer else { return files }
        return files.filter { file in
            file.path.localizedCaseInsensitiveContains(trimmedFind)
                || file.diff.localizedCaseInsensitiveContains(trimmedFind)
                || answer.comments.contains { $0.path == file.path && $0.body.localizedCaseInsensitiveContains(trimmedFind) }
        }
    }

    private func computeBuckets(from files: [ChangedFileItem], answer: WorkspaceChangesResponse) -> [(bucket: ReviewBucket, files: [ChangedFileItem])] {
        let grouped = Dictionary(grouping: files) { file in
            ReviewOrder.bucket(for: file, guardFindings: answer.guardFindings, readFirst: answer.readFirst)
        }
        return [ReviewBucket.blocked, .flagged, .other, .fine, .folded].compactMap { bucket in
            guard let items = grouped[bucket], !items.isEmpty else { return nil }
            return (bucket, items)
        }
    }

    private func refreshFileCache() {
        let key = currentFilterKey
        guard key != cachedFilterKey else { return }
        let ordered = computeOrderedFiles()
        let filtered = computeFilteredFiles(from: ordered)
        cachedOrderedFiles = ordered
        cachedFilteredFiles = filtered
        if supportsStep3, let answer {
            cachedBuckets = computeBuckets(from: filtered, answer: answer)
        } else {
            cachedBuckets = []
        }
        cachedFilterKey = key
    }

    private var showsFindButton: Bool {
        supportsStep3 && answer?.isGitRepo == true && answer?.files.isEmpty == false
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: chat.session.title, isQuiet: true) {
                if !showsMultiRepo, showsFindButton {
                    IconButton(isFinding ? .close : .search, isFinding ? Copy.Changes.closeFind : Copy.Changes.find) {
                        isFinding.toggle()
                        if isFinding {
                            findFocused = true
                        } else {
                            findQuery = ""
                            findFocused = false
                        }
                    }
                    .atEdge(.trailing)
                }
            }
            .frame(maxWidth: fit.pageWidth)
            .frame(maxWidth: .infinity, alignment: .trailing)
            .overlay(alignment: .leading) {
                // Half open, the head stands over the page alone, so the list beside it gets its own.
                if fit.fold != nil, let width = fit.sidebar, !showsMultiRepo, !filteredFiles.isEmpty {
                    ListHead(title: Copy.Files.title).frame(width: width)
                }
            }

            ChangeRange(session: chat.session, client: chat.client) {
                if showsMultiRepo {
                    let files = multi.repos.flatMap(\.files)
                    if !files.isEmpty { readSummary(.init(files: files)) }
                    MultiRepoChangesContent(chat: chat, model: multi, canRestore: canRestore)
                } else {
                    ScrollViewReader { proxy in
                        ReadingColumns {
                            changeIndex(proxy)
                        } detail: {
                            VStack(spacing: 0) {
                                ScrollView {
                                    VStack(alignment: .leading, spacing: 0) {
                                        heading
                                        if let findings = answer?.guardFindings, !findings.isEmpty {
                                            ForEach(findings.prefix(3)) { finding in
                                                Button { openFile(finding.path, expanded: true, proxy: proxy) } label: {
                                                    TestComparison(finding: finding).padding(.vertical, 6)
                                                }
                                                .buttonStyle(.row)
                                                .accessibilityHint(finding.fact)
                                            }
                                            .task(id: findings) {
                                                await chat.client.sawTests(findings.map(\.id), sessionID: chat.session.id)
                                            }
                                        }
                                        notices
                                        if isFinding, showsFindButton {
                                            findBar
                                        }
                                        if let answer {
                                            if supportsStep3, answer.isGitRepo, !answer.files.isEmpty {
                                                reviewSummary(answer, proxy: proxy)
                                            }
                                            if !answer.files.isEmpty { readSummary(answer) }
                                            fileList(answer, proxy: proxy)
                                            if answer.isGitRepo, canRestore {
                                                Button { navigator.open(.chatRestore(chat)) } label: {
                                                    LinkRowLabel(
                                                        title: Copy.Restore.name, note: Copy.Screen.labelBackToBeforeAnEarlierMessage,
                                                        hasRule: !filteredFiles.isEmpty && filteredFiles.last?.path != openPath
                                                    )
                                                }
                                                .buttonStyle(.row)
                                                .padding(.horizontal, Space.side)
                                                .accessibilityElement(children: .combine)
                                                .accessibilityAddTraits(.isButton)
                                            }
                                        }
                                        if isBottomInPage {
                                            bottomActions
                                                .padding(.horizontal, Space.side)
                                                .padding(.top, 24)
                                        }
                                    }
                                    .frame(maxWidth: ScreenWidth.column, alignment: .leading)
                                    .frame(maxWidth: .infinity)
                                    .padding(.bottom, 24)
                                    .goesOnBelow($goesOn, room: 24)
                                }
                                .scrollBounceBehavior(.basedOnSize)
                                .scrollDismissesKeyboard(.interactively)
                                .pullForNews { await load() }

                                if !isBottomInPage {
                                    bottomActions
                                        .padding(.horizontal, Space.side)
                                        .padding(.top, 10)
                                        .padding(.bottom, bottomSpace)
                                        .frame(maxWidth: ScreenWidth.column)
                                        .frame(maxWidth: .infinity)
                                        .ruledOff(goesOn)
                                }
                            }
                        }
                        .onAppear {
                            applyFocus(proxy: proxy)
                        }
                        .onChange(of: chat.changesUpdatedAt) { _, _ in
                            applyFocus(proxy: proxy)
                        }
                    }
                }
            }
            .frame(maxWidth: showsMultiRepo ? fit.pageWidth : nil)
            .frame(maxWidth: .infinity, alignment: .trailing)
            .id(chat.session.id)
        }
        .screen()
        .environment(\.isMacInReach, chat.isInReach)
        .onChange(of: currentFilterKey, initial: true) { _, _ in
            refreshFileCache()
        }
        .task {
            async let agents: () = appState.lookForAgents()
            if chat.work?.isMultiRepo == true {
                canRestore = !RestoreWork.messages(chat.socket.messages).isEmpty
                await multi.loadChanges()
                if !multi.showsMultiRepoChanges {
                    await load(silent: chat.changesResponse != nil)
                }
            } else {
                await load(silent: chat.changesResponse != nil)
            }
            _ = await agents
        }
        .onChange(of: chat.work?.isMultiRepo) { _, isMulti in
            if isMulti == true { Task { await multi.loadChanges() } }
        }
        .onChange(of: chat.work?.changes) { _, _ in
            // ChatModel.onWorkUpdated already triggers a silent refreshChanges() for single-repo sessions.
            canRestore = !RestoreWork.messages(chat.socket.messages).isEmpty
            if chat.work?.isMultiRepo == true {
                Task { await multi.loadChanges() }
            }
        }
        .onChange(of: chat.changesUpdatedAt) { _, _ in
            syncAfterChangesUpdate()
        }
        .sheet(item: $takingBack) { item in
            TakeBackPartSheet(chat: chat, item: item)
        }
        .sheet(item: $confirmingReview) { target in
            ReviewConfirmSheet(chat: chat, target: target)
        }
    }

    private func readSummary(_ answer: WorkspaceChangesResponse) -> some View {
        let playback = SpeechPlayback.shared
        return VStack(alignment: .leading, spacing: 4) {
            ReadAloudControl(target: .changes(sessionID: chat.session.id), title: Copy.Speaking.readSummary) {
                playback.toggleChanges(files: VoiceControlsModel.fileChanges(from: answer), sessionID: chat.session.id)
            }
            if let error = playback.error { WorkProblem(text: error.message) }
        }
        .padding(.horizontal, Space.side)
    }

    // MARK: - Heading and notices

    private var heading: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .type(.headline)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Group {
                if let note { note }
                if let left = chat.work?.changes?.leftOut, left.files > 0 {
                    Text(Copy.Changes.leftOut(left.files, left.places ?? []))
                }
            }
            .type(.small)
            .foregroundStyle(HG.muted)
            if !chat.isInReach, answer != nil {
                offlineRow
            } else if let problem = chat.changesProblem {
                ProblemText(problem)
                ButtonPair {
                    Button(Copy.Changes.tryAgain) { Task { await load() } }
                        .buttonStyle(.pill(.outlined, height: 48))
                    if !chat.isInReach {
                        Button(Copy.Changes.connection) { navigator.open(.connection) }
                            .buttonStyle(.pill(.outlined, height: 48))
                    }
                }
                .padding(.top, 8)
            }
        }
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, Space.side)
        .padding(.top, 12)
        .padding(.bottom, 16)
    }

    private var offlineRow: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let updatedAt = chat.changesUpdatedAt {
                Text(Copy.Changes.asOf(updatedAt.formatted(Date.FormatStyle(date: .omitted, time: .shortened).locale(AppLanguage.locale))))
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
            }
            Flow(spacing: 16, lineSpacing: 4) {
                Button(Copy.Changes.tryAgain) {
                    chat.socket.reconnectNow()
                    Task { await load() }
                }
                    .plainButton(HG.accentText)
                Button(Copy.Changes.connection) { navigator.open(.connection) }
                    .plainButton()
            }
        }
        .padding(.top, 4)
    }

    @ViewBuilder
    private var notices: some View {
        if let problem = chat.changesActionProblem {
            NoticeLine(text: problem, isProblem: true) { chat.changesActionProblem = nil }
                .padding(.horizontal, Space.side)
                .padding(.bottom, 8)
        }
        if chat.removedComment != nil {
            let layout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                : AnyLayout(HStackLayout(spacing: 12))
            layout {
                Text(Copy.Changes.commentRemoved)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Flow(spacing: 14, lineSpacing: 4) {
                    Button(Copy.Changes.undoPart, .undo) {
                        Task { await chat.restoreRemovedComment() }
                    }
                    .plainButton(HG.accentText, isStrong: true)
                    .disabled(!chat.isInReach || chat.isRestoringComment)
                    IconButton(.close, Copy.Changes.dismiss, size: Sized.iconSmall) { chat.dismissRemovedComment() }
                        .disabled(chat.isRestoringComment)
                        .atEdge(.trailing, of: Sized.iconSmall)
                }
                .fixedSize(horizontal: !typeSize.isAccessibilitySize, vertical: true)
            }
            .padding(.horizontal, Space.side)
            .padding(.bottom, 8)
            .accessibilityElement(children: .contain)
        }
    }

    private var findBar: some View {
        HStack(spacing: 8) {
            TextField(
                "", text: $findQuery,
                prompt: Text(Copy.Review.findPlaceholder).foregroundStyle(HG.dim)
            )
            .textFieldStyle(.plain)
            .type(.body)
            .foregroundStyle(HG.ink)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .submitLabel(.search)
            .focused($findFocused)
            .accessibilityLabel(Copy.Changes.find)
            if !findQuery.isEmpty {
                IconButton(.close, Copy.Review.clear, size: Sized.iconSmall) {
                    findQuery = ""
                    findFocused = true
                }
                .atEdge(.trailing, of: Sized.iconSmall)
            }
        }
        .padding(.horizontal, 14)
        .frame(minHeight: 44)
        .background { RoundedRectangle(cornerRadius: 12).fill(HG.raised) }
        .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(findFocused ? HG.accent : HG.rule, lineWidth: 1).allowsHitTesting(false) }
        .padding(.horizontal, Space.side)
        .padding(.bottom, 12)
    }

    // MARK: - Read first and second-agent review

    private func reviewSummary(_ answer: WorkspaceChangesResponse, proxy: ScrollViewProxy) -> some View {
        let actionLayout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
            : AnyLayout(Flow(spacing: 16, lineSpacing: 4))
        return VStack(alignment: .leading, spacing: Sized.blockGap) {
            if let readFirst = answer.readFirst {
                let firstCount = readFirstLineCount(readFirst)
                if firstCount > 0, readFirst.total > 0 {
                    let line = Copy.Review.readFirst(first: firstCount, total: readFirst.total)
                    if let firstPlace = readFirst.places.first,
                       answer.files.contains(where: { $0.path == firstPlace.path }) {
                        Button {
                            openFile(firstPlace.path, expanded: true, proxy: proxy)
                        } label: {
                            Text(line)
                                .type(Sized.note)
                                .foregroundStyle(HG.muted)
                                .multilineTextAlignment(.leading)
                                .frame(maxWidth: .infinity, minHeight: 32, alignment: .leading)
                        }
                        .buttonStyle(.row)
                        .accessibilityHint(Copy.Review.readFirstHint(firstPlace.path))
                    } else {
                        Text(line)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                }
                let touches = readFirst.touchLabels
                if !touches.isEmpty {
                    Text(touches.joined(separator: ", "))
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            actionLayout {
                reviewActionButton(answer)
                Button(chat.ignoreSpace ? Copy.Changes.showSpaces : Copy.Changes.hideSpaces) {
                    Task { await chat.setIgnoreSpace(!chat.ignoreSpace) }
                }
                .plainButton()
                .disabled(!chat.isInReach || chat.isReloadingSpaces)
            }

            if let problem = chat.reviewProblem {
                WorkProblem(text: problem)
            }

            if let review = currentReview {
                reviewNote(review, tree: answer.tree, proxy: proxy)
            }
        }
        .padding(.horizontal, Space.side)
        .padding(.bottom, 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .bottom) { Rule() }
    }

    @ViewBuilder
    private func reviewActionButton(_ answer: WorkspaceChangesResponse) -> some View {
        let review = currentReview
        if review?.state == .running {
            let layout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
                : AnyLayout(HStackLayout(alignment: .center, spacing: 8))
            layout {
                HStack(spacing: 8) {
                    StatusMark(kind: .working, size: 12)
                    Text(Copy.Review.reviewing)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Button(Copy.Review.stop, .stop) {
                    Task { await chat.cancelReview() }
                }
                .plainButton(HG.bad)
                .disabled(!chat.isInReach || chat.isReviewBusy)
            }
        } else if let reader = chat.socket.asked?.with {
            // One button checks both: what was asked for, and the code. An older helper only reviews.
            VStack(alignment: .leading, spacing: 0) {
                Button(Copy.Finished.check) {
                    Task { await chat.socket.checkAsked() }
                }
                .plainButton(HG.accentText)
                .disabled(!chat.isInReach || chat.socket.asked?.asked?.state == "running")
                Text(Copy.Finished.reads(reader.name))
                    .type(Sized.note)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else if let target = chat.reviewTarget {
            let isStale = review?.isOutOfDate(for: answer.tree) == true
            Button(isStale ? Copy.Review.reviewAgain : target.buttonTitle) {
                confirmingReview = target
            }
            .plainButton(HG.accentText)
            .disabled(!chat.isInReach || chat.isReviewBusy)
        } else {
            Text(Copy.Review.noAgent)
                .type(Sized.note)
                .foregroundStyle(HG.dim)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    @ViewBuilder
    private func reviewNote(_ review: ChangeReview, tree: String?, proxy: ScrollViewProxy) -> some View {
        let isStale = review.isOutOfDate(for: tree)
        switch review.state {
        case .idle, .running:
            EmptyView()
        case .failed:
            Text(review.summary.isEmpty ? Copy.Review.reviewFailed : review.summary)
                .type(Sized.note)
                .foregroundStyle(HG.bad)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 4)
                .overlay(alignment: .top) { Rule() }
        case .cancelled:
            Text(Copy.Review.reviewCancelled)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
                .padding(.top, 4)
                .overlay(alignment: .top) { Rule() }
        case .done:
            if !review.summary.isEmpty || !review.notes.isEmpty {
                let shownNotes = showsAllReviewNotes ? review.notes : Array(review.notes.prefix(Self.inlineLimit))
                let hiddenNotes = max(0, review.notes.count - shownNotes.count)
                VStack(alignment: .leading, spacing: 6) {
                    if isStale {
                        Text(Copy.Review.stale)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                    if !review.summary.isEmpty {
                        Text(verbatim: review.summary)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    ForEach(shownNotes) { note in
                        Button {
                            if chat.changesResponse?.files.contains(where: { $0.path == note.path }) == true {
                                openFile(note.path, expanded: true, proxy: proxy)
                            }
                        } label: {
                            VStack(alignment: .leading, spacing: 1) {
                                Text(verbatim: note.line.map { "\(note.path):\($0)" } ?? note.path)
                                    .type(.monoSmall)
                                    .foregroundStyle(HG.muted)
                                    .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .truncationMode(.head)
                                Text(verbatim: note.text)
                                    .type(Sized.note)
                                    .foregroundStyle(HG.ink)
                                    .multilineTextAlignment(.leading)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                        }
                        .buttonStyle(.row)
                    }
                    if hiddenNotes > 0 {
                        Button(Copy.Review.showMore(hiddenNotes)) { showsAllReviewNotes = true }
                            .plainButton()
                    }
                }
                .padding(.top, 10)
                .opacity(isStale ? 0.6 : 1)
                .overlay(alignment: .top) { Rule() }
            }
        }
    }

    // MARK: - File list

    @ViewBuilder
    private func fileList(_ answer: WorkspaceChangesResponse, proxy: ScrollViewProxy) -> some View {
        let files = filteredFiles
        if isFinding, !trimmedFind.isEmpty, files.isEmpty {
            Text(Copy.Changes.noMatches)
                .type(.small)
                .foregroundStyle(HG.muted)
                .padding(.horizontal, Space.side)
                .padding(.vertical, 16)
        } else if supportsStep3 {
            let grouped = cachedFilterKey == currentFilterKey ? cachedBuckets : computeBuckets(from: files, answer: answer)
            ForEach(grouped, id: \.bucket) { group in
                if grouped.count > 1 || group.bucket != .other {
                    SectionLabel(bucketTitle(group.bucket))
                        .padding(.horizontal, Space.side)
                        .padding(.top, group.bucket == grouped.first?.bucket ? 14 : 20)
                        .padding(.bottom, 4)
                }
                let isExpanded = expandedBuckets.contains(group.bucket)
                let visible = isExpanded ? group.files : Array(group.files.prefix(Self.inlineLimit))
                let hidden = max(0, group.files.count - visible.count)
                ForEach(Array(visible.enumerated()), id: \.element.id) { index, file in
                    fileRow(
                        file,
                        answer: answer,
                        hasRule: index > 0 && visible[index - 1].path != openPath,
                        proxy: proxy
                    )
                }
                if hidden > 0 {
                    Button(Copy.Review.showMore(hidden)) { expandedBuckets.insert(group.bucket) }
                        .plainButton()
                        .padding(.horizontal, Space.side)
                }
            }
        } else {
            ForEach(Array(files.enumerated()), id: \.element.id) { index, file in
                fileRow(
                    file,
                    answer: answer,
                    hasRule: index > 0 && files[index - 1].path != openPath,
                    proxy: proxy
                )
            }
        }
    }

    private func fileRow(_ file: ChangedFileItem, answer: WorkspaceChangesResponse, hasRule: Bool, proxy: ScrollViewProxy) -> some View {
        let isOpen = file.path == openPath
        let fileComments = answer.comments.filter { $0.path == file.path }
        let fileFindings = answer.guardFindings.filter { $0.path == file.path }
        let fileNotes = (currentReview?.notes ?? []).filter { $0.path == file.path }
        let isReviewStale = currentReview?.isOutOfDate(for: answer.tree) == true
        let reason = rowReason(for: file, answer: answer, findings: fileFindings)

        return FileRow(
            file: file,
            isOpen: isOpen,
            hasRule: hasRule,
            reasonText: reason.text,
            reasonIsBad: reason.isBad,
            supportsStep3: supportsStep3,
            startsExpanded: isOpen && openStartsExpanded,
            isInReach: chat.isInReach,
            inFlightPartIDs: chat.inFlightPartIDs,
            isFineBusy: chat.inFlightFinePaths.contains(file.path),
            comments: fileComments,
            guardFindings: fileFindings,
            reviewNotes: fileNotes,
            isReviewStale: isReviewStale,
            onToggle: {
                openStartsExpanded = false
                openPath = isOpen ? nil : file.path
            },
            onShowFile: { navigator.open(.chatFile(chat, path: file.path)) },
            onTakeBackPart: { target in
                takingBack = TakeBackItem(
                    target: target,
                    fileName: file.fileName,
                    header: file.parts.first(where: { $0.id == target.partID })?.header ?? ""
                )
            },
            onSetPartIncluded: { target, included in
                Task { await chat.setPartIncluded(target, included: included) }
            },
            onCreateComment: { anchor, body in
                await chat.createComment(anchor, body: body)
            },
            onUpdateComment: { comment, body in
                await chat.updateComment(comment, body: body)
            },
            onDeleteComment: { comment in
                await chat.deleteComment(comment)
            },
            onToggleFine: {
                let targetFine = file.isFine != true
                Task {
                    let ok = await chat.setFileFine(file, fine: targetFine)
                    if ok, targetFine, openPath == file.path {
                        openPath = nil
                        openStartsExpanded = false
                    }
                }
            }
        )
        .lineHistory(enabled: chat.isInReach) { line in
            whyTarget = WhyLineTarget(
                path: chat.session.copyOf ?? chat.session.workspacePath,
                file: file.path, line: line, sessionID: chat.session.id
            )
        }
        .id(file.path)
    }

    private func bucketedFiles(_ files: [ChangedFileItem], answer: WorkspaceChangesResponse) -> [(bucket: ReviewBucket, files: [ChangedFileItem])] {
        let grouped = Dictionary(grouping: files) { file in
            ReviewOrder.bucket(for: file, guardFindings: answer.guardFindings, readFirst: answer.readFirst)
        }
        return [ReviewBucket.blocked, .flagged, .other, .fine, .folded].compactMap { bucket in
            guard let items = grouped[bucket], !items.isEmpty else { return nil }
            return (bucket, items)
        }
    }

    private func bucketTitle(_ bucket: ReviewBucket) -> String {
        switch bucket {
        case .blocked: return Copy.Review.blockedBucket
        case .flagged: return Copy.Review.flaggedBucket
        case .other: return Copy.Review.otherBucket
        case .fine, .folded: return Copy.Review.fineBucket
        }
    }

    private func rowReason(for file: ChangedFileItem, answer: WorkspaceChangesResponse, findings: [GuardFinding]) -> (text: String?, isBad: Bool) {
        let clearCount = findings.filter(\.clear).count
        if clearCount > 0 {
            return (Copy.Checks.blocked(clearCount), true)
        }
        let foldedWhy = answer.readFirst?.folded.first(where: { $0.path == file.path }).map { Copy.Review.folded($0.why) }
        if file.isFine == true {
            if let foldedWhy { return (Copy.Review.fineWithReason(foldedWhy), false) }
            return (Copy.Changes.isFine, false)
        }
        if let readFirst = answer.readFirst {
            let touchLabels = readFirst.touches.filter { $0.path == file.path }.map(\.label)
            if !touchLabels.isEmpty {
                var seen: Set<String> = []
                let unique = touchLabels.filter { seen.insert($0).inserted }
                return (unique.joined(separator: ", "), false)
            }
            if let place = readFirst.places.first(where: { $0.path == file.path }), !place.reason.isEmpty {
                return (place.reason, false)
            }
            if let foldedWhy {
                return (foldedWhy, false)
            }
        }
        return (nil, false)
    }

    private func readFirstLineCount(_ readFirst: ReadFirst) -> Int {
        struct Key: Hashable {
            let path: String
            let side: String
        }
        var byPlace: [Key: [ClosedRange<Int>]] = [:]
        for place in readFirst.places {
            let low = min(place.first, place.last)
            let high = max(place.first, place.last)
            byPlace[Key(path: place.path, side: place.side), default: []].append(low...high)
        }
        var sum = 0
        for ranges in byPlace.values {
            let sorted = ranges.sorted { ($0.lowerBound, $0.upperBound) < ($1.lowerBound, $1.upperBound) }
            guard var current = sorted.first else { continue }
            for next in sorted.dropFirst() {
                if next.lowerBound <= current.upperBound + 1 {
                    current = current.lowerBound...max(current.upperBound, next.upperBound)
                } else {
                    sum += current.upperBound - current.lowerBound + 1
                    current = next
                }
            }
            sum += current.upperBound - current.lowerBound + 1
        }
        return readFirst.total > 0 ? min(sum, readFirst.total) : sum
    }

    // MARK: - Bottom actions

    @ViewBuilder
    private var bottomActions: some View {
        if let answer, answer.isGitRepo {
            if !answer.files.isEmpty {
                if chat.work?.reason == .testsBent, let fix = chat.work?.offers(.fixChecks) {
                    VStack(spacing: 10) {
                        Button(fix.title) { navigator.take(fix, in: chat) }
                            .buttonStyle(.pill(.filled))
                            .disabled(!chat.isInReach || chat.running != nil)
                        ButtonPair(spacing: 12) {
                            Button(ChoiceWords.askAgent) { navigator.ask(ChoiceWords.aboutChanges, in: chat) }
                                .buttonStyle(.pill(.outlined))
                            Button(Copy.Screen.labelCommit) { navigator.open(.chatCommit(chat)) }
                                .buttonStyle(.pill(.outlined))
                                .disabled(!chat.isInReach)
                        }
                    }
                } else {
                    ButtonPair(spacing: 12) {
                        Button(ChoiceWords.askAgent) { navigator.ask(ChoiceWords.aboutChanges, in: chat) }
                            .buttonStyle(.pill(.outlined))
                        Button(Copy.Screen.labelCommit) { navigator.open(.chatCommit(chat)) }
                            .buttonStyle(.pill())
                            .disabled(!chat.isInReach)
                    }
                }
            } else if let state = git.state {
                next(state)
            }
        }
    }

    /// Everything is committed. What is left is on the next page, or there is nothing to press.
    @ViewBuilder
    private func next(_ state: GitState) -> some View {
        let action: (title: String, isMerge: Bool)? = {
            switch state.next(hasChanges: false) {
            case .push: return (Copy.Screen.labelPush, false)
            case .pullRequest: return (Copy.Screen.labelOpenPullRequest, false)
            case let .bringBack(into: branch): return (Copy.Screen.labelMergeInto("\(branch)"), true)
            case .branch, .commit, .nothing: return nil
            }
        }()
        if let action {
            Button(action.title) { navigator.open(.chatCommit(chat)) }
                .buttonStyle(.pill(.outlined))
                .disabled(action.isMerge && !chat.isInReach)
        } else if let made = state.pullRequest, let page = URL(string: made.url) {
            Button(Copy.Screen.labelPullRequest("\(made.number)")) { openURL(page) }.buttonStyle(.pill(.outlined))
        }
    }

    private var title: String {
        guard let answer else { return chat.changesProblem == nil ? Copy.Changes.checking : Copy.Screen.labelCouldnTLoadChanges }
        if !answer.isGitRepo { return Copy.Screen.labelNoGitHere }
        if answer.files.isEmpty { return Copy.Screen.labelNoChanges }
        return Copy.Screen.labelChanged("\(CountWords.files(answer.files.count))")
    }

    private func withCode(_ value: String, _ message: (String) -> String) -> Text {
        let marker = "\u{FFFC}"
        let parts = message(marker).components(separatedBy: marker)
        guard parts.count == 2 else { return Text(message(value)) }
        return Text(parts[0]) + Text.code(value) + Text(parts[1])
    }

    private var note: Text? {
        guard let answer else { return nil }
        guard answer.isGitRepo else {
            return withCode(PathWords.short(chat.session.workspacePath), Copy.Screen.labelHypergravityShowsChangesWithGit)
        }
        if answer.files.isEmpty {
            guard let branch = answer.branch else { return Text(Copy.Screen.labelAllChangesAreCommitted) }
            return withCode(branch, Copy.Screen.labelAllChangesAreCommittedTo)
        }
        let diffs = answer.files.map { FileDiff.cached($0.diff) }
        let sum = CountWords.changes(added: diffs.reduce(0) { $0 + $1.added }, removed: diffs.reduce(0) { $0 + $1.removed })
        guard let branch = answer.branch else { return Text(Copy.Screen.labelUncommittedChanges("\(sum)")) }
        return withCode(branch) { Copy.Screen.labelUncommittedChangesOn($0, sum) }
    }

    private func load(silent: Bool = false) async {
        let loaded = await chat.refreshChanges(silent: silent)
        canRestore = !RestoreWork.messages(chat.socket.messages).isEmpty
        if let answer = chat.changesResponse {
            if loaded {
                chat.clearChangesFocusIfMissing(in: answer.files)
            }
            syncAfterChangesUpdate()
        }
    }

    private func syncAfterChangesUpdate() {
        canRestore = !RestoreWork.messages(chat.socket.messages).isEmpty
        refreshFileCache()
        guard let answer = chat.changesResponse else { return }
        if answer.files.isEmpty {
            isFinding = false
            findQuery = ""
            findFocused = false
        }
        if openPath == nil || !answer.files.contains(where: { $0.path == openPath }) {
            openPath = orderedFiles.first?.path
            openStartsExpanded = false
        }
        if answer.isGitRepo, answer.files.isEmpty {
            Task { await git.look() }
        }
    }

    /// The changed files at a glance, beside the one that is open.
    private func changeIndex(_ proxy: ScrollViewProxy) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(Array(filteredFiles.enumerated()), id: \.offset) { _, file in
                    let isOpen = file.path == openPath
                    let diff = FileDiff.cached(file.diff)
                    let folder = (file.path as NSString).deletingLastPathComponent
                    Button { openFile(file.path, expanded: false, proxy: proxy) } label: {
                        HStack(spacing: 14) {
                            VStack(alignment: .leading, spacing: 1) {
                                Text(verbatim: file.fileName)
                                    .type(.mono)
                                    .foregroundStyle(HG.ink)
                                    .truncationMode(.middle)
                                if !folder.isEmpty {
                                    Text(verbatim: folder)
                                        .type(.label)
                                        .foregroundStyle(HG.muted)
                                        .truncationMode(.head)
                                }
                            }
                            .lineLimit(1)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            ChangeCounts(added: diff.added, removed: diff.removed)
                        }
                        .frame(minHeight: 58)
                        .padding(.horizontal, Space.side)
                        .background { if isOpen { HG.raised } }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.row)
                    .accessibilityElement(children: .combine)
                    .accessibilityAddTraits(isOpen ? [.isButton, .isSelected] : .isButton)
                }
            }
        }
    }

    private func applyFocus(proxy: ScrollViewProxy) {
        guard let answer = chat.changesResponse,
              let focus = chat.consumeChangesFocus(ifPresentIn: answer.files) else { return }
        openFile(focus.path, expanded: focus.line != nil, proxy: proxy)
    }

    private func openFile(_ path: String, expanded: Bool, proxy: ScrollViewProxy) {
        var needsLayout = false
        if isFinding, !trimmedFind.isEmpty, !filteredFiles.contains(where: { $0.path == path }) {
            isFinding = false
            findQuery = ""
            findFocused = false
            needsLayout = true
        }
        if supportsStep3, let answer, let file = answer.files.first(where: { $0.path == path }) {
            let bucket = ReviewOrder.bucket(for: file, guardFindings: answer.guardFindings, readFirst: answer.readFirst)
            let bucketFiles = orderedFiles.filter {
                ReviewOrder.bucket(for: $0, guardFindings: answer.guardFindings, readFirst: answer.readFirst) == bucket
            }
            if let index = bucketFiles.firstIndex(where: { $0.path == path }), index >= Self.inlineLimit,
               expandedBuckets.insert(bucket).inserted {
                needsLayout = true
            }
        }
        openPath = path
        openStartsExpanded = expanded
        if needsLayout {
            Task { @MainActor in
                await Task.yield()
                withAnimation(reduceMotion ? nil : .default) { proxy.scrollTo(path, anchor: .top) }
            }
        } else {
            withAnimation(reduceMotion ? nil : .default) { proxy.scrollTo(path, anchor: .top) }
        }
    }
}

// MARK: - File row and open file

struct FileRow: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    let file: ChangedFileItem
    let isOpen: Bool
    let hasRule: Bool
    let reasonText: String?
    let reasonIsBad: Bool
    let supportsStep3: Bool
    let startsExpanded: Bool
    let isInReach: Bool
    let inFlightPartIDs: Set<String>
    let isFineBusy: Bool
    let comments: [LineComment]
    let guardFindings: [GuardFinding]
    let reviewNotes: [ChangeReview.Note]
    let isReviewStale: Bool
    let onToggle: () -> Void
    let onShowFile: () -> Void
    let onTakeBackPart: (PartActionTarget) -> Void
    let onSetPartIncluded: (PartActionTarget, Bool) -> Void
    let onCreateComment: (DiffCommentAnchor, String) async -> String?
    let onUpdateComment: (LineComment, String) async -> String?
    let onDeleteComment: (LineComment) async -> String?
    let onToggleFine: () -> Void

    var body: some View {
        let diff = FileDiff.cached(file.diff)
        VStack(spacing: 0) {
            Button(action: onToggle) {
                let layout = typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                    : AnyLayout(HStackLayout(spacing: 14))
                layout {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(verbatim: isOpen ? file.path : file.fileName)
                            .type(.mono)
                            .foregroundStyle(HG.ink)
                            .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
                            .fixedSize(horizontal: false, vertical: true)
                            .truncationMode(isOpen ? .head : .middle)
                        if !isOpen {
                            Text(reasonText ?? note(diff))
                                .type(.label)
                                .foregroundStyle(reasonIsBad ? HG.bad : HG.muted)
                                .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    ChangeCounts(added: diff.added, removed: diff.removed)
                }
                .frame(minHeight: isOpen ? 48 : 58)
                .overlay(alignment: .top) { if hasRule, !isOpen { Rule() } }
                .padding(.horizontal, Space.side)
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityValue(isOpen ? Copy.Files.isOpen : Copy.Files.isClosed)
            .accessibilityHint(isOpen ? Copy.Screen.labelHidesChanges : Copy.Screen.labelShowsChanges)
            if isOpen {
                OpenFile(
                    file: file,
                    diff: diff,
                    supportsStep3: supportsStep3,
                    startsExpanded: startsExpanded,
                    isInReach: isInReach,
                    inFlightPartIDs: inFlightPartIDs,
                    isFineBusy: isFineBusy,
                    comments: comments,
                    guardFindings: guardFindings,
                    reviewNotes: reviewNotes,
                    isReviewStale: isReviewStale,
                    onShowFile: onShowFile,
                    onTakeBackPart: onTakeBackPart,
                    onSetPartIncluded: onSetPartIncluded,
                    onCreateComment: onCreateComment,
                    onUpdateComment: onUpdateComment,
                    onDeleteComment: onDeleteComment,
                    onToggleFine: onToggleFine
                )
            }
        }
        .background { if isOpen { HG.code } }
        .overlay(alignment: .top) { if isOpen { Rule() } }
        .overlay(alignment: .bottom) { if isOpen { Rule() } }
    }

    private func note(_ diff: FileDiff) -> String {
        var what: String
        let status = file.status.trimmingCharacters(in: .whitespaces)
        if status == "??" || status.contains("A") {
            what = Copy.Screen.labelNew
        } else if status.contains("D") {
            what = Copy.Screen.labelDeleted
        } else if status.contains("R") {
            what = Copy.Screen.labelRenamed
        } else {
            what = diff.stops.count > 1 ? Copy.Screen.labelChangedInPlaces("\(CountWords.number(diff.stops.count))") : Copy.Screen.labelChanged2
        }
        if file.isOwn == false { what = Copy.Changes.byOthers(what) }
        return file.parentDir.isEmpty ? what : Copy.Screen.labelIn("\(what)", "\(file.parentDir)")
    }
}

/// The lines of the open file. For Step 3 helpers, renders canonical `diff.places` with server-hunk
/// actions and inline comments while keeping `diff.stops` strictly for navigating between places.
private struct OpenFile: View {
    let file: ChangedFileItem
    let diff: FileDiff
    let supportsStep3: Bool
    let startsExpanded: Bool
    let isInReach: Bool
    let inFlightPartIDs: Set<String>
    let isFineBusy: Bool
    let comments: [LineComment]
    let guardFindings: [GuardFinding]
    let reviewNotes: [ChangeReview.Note]
    let isReviewStale: Bool
    let onShowFile: () -> Void
    let onTakeBackPart: (PartActionTarget) -> Void
    let onSetPartIncluded: (PartActionTarget, Bool) -> Void
    let onCreateComment: (DiffCommentAnchor, String) async -> String?
    let onUpdateComment: (LineComment, String) async -> String?
    let onDeleteComment: (LineComment) async -> String?
    let onToggleFine: () -> Void

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var index = 0
    @State private var showsAll: Bool
    @State private var showsAllFindings = false
    @State private var showsAllNotes = false

    private let legacyLimit = 24
    private let step3Limit = 120
    private let inlineCap = 20

    init(
        file: ChangedFileItem,
        diff: FileDiff,
        supportsStep3: Bool,
        startsExpanded: Bool,
        isInReach: Bool,
        inFlightPartIDs: Set<String>,
        isFineBusy: Bool,
        comments: [LineComment],
        guardFindings: [GuardFinding],
        reviewNotes: [ChangeReview.Note],
        isReviewStale: Bool,
        onShowFile: @escaping () -> Void,
        onTakeBackPart: @escaping (PartActionTarget) -> Void,
        onSetPartIncluded: @escaping (PartActionTarget, Bool) -> Void,
        onCreateComment: @escaping (DiffCommentAnchor, String) async -> String?,
        onUpdateComment: @escaping (LineComment, String) async -> String?,
        onDeleteComment: @escaping (LineComment) async -> String?,
        onToggleFine: @escaping () -> Void
    ) {
        self.file = file
        self.diff = diff
        self.supportsStep3 = supportsStep3
        self.startsExpanded = startsExpanded
        self.isInReach = isInReach
        self.inFlightPartIDs = inFlightPartIDs
        self.isFineBusy = isFineBusy
        self.comments = comments
        self.guardFindings = guardFindings
        self.reviewNotes = reviewNotes
        self.isReviewStale = isReviewStale
        self.onShowFile = onShowFile
        self.onTakeBackPart = onTakeBackPart
        self.onSetPartIncluded = onSetPartIncluded
        self.onCreateComment = onCreateComment
        self.onUpdateComment = onUpdateComment
        self.onDeleteComment = onDeleteComment
        self.onToggleFine = onToggleFine
        _showsAll = State(initialValue: startsExpanded)
    }

    var body: some View {
        let bindings = supportsStep3 ? DiffPartBinder.bind(places: diff.places, in: file) : [:]
        let usesStep3Diff = supportsStep3 && (!bindings.isEmpty || !comments.isEmpty || file.contentHash != nil)

        VStack(alignment: .leading, spacing: 0) {
            if !guardFindings.isEmpty {
                findingsList
            }
            if !reviewNotes.isEmpty {
                notesList
            }
            if !file.docLines.isEmpty {
                documentLines
            }
            if usesStep3Diff {
                step3Diff(bindings: bindings)
            } else {
                legacyDiff
            }
            fileActions(usesStep3Diff: usesStep3Diff)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .onChange(of: startsExpanded) { _, expanded in
            if expanded { showsAll = true }
        }
        .onChange(of: diff.stops.count) { _, count in
            if index >= count { index = 0 }
        }
    }

    @ViewBuilder
    private var findingsList: some View {
        let ordered = guardFindings.filter(\.clear) + guardFindings.filter { !$0.clear }
        let shown = showsAllFindings ? ordered : Array(ordered.prefix(inlineCap))
        let hidden = max(0, ordered.count - shown.count)
        VStack(alignment: .leading, spacing: 6) {
            ForEach(shown) { finding in
                VStack(alignment: .leading, spacing: 2) {
                    Text(finding.clear ? Copy.Checks.guardBlockedLabel : Copy.Checks.guardWarningLabel)
                        .type(Sized.note)
                        .foregroundStyle(finding.isWarning ? HG.bad : HG.muted)
                    if !finding.fact.isEmpty {
                        Text(verbatim: finding.fact)
                            .type(Sized.note)
                            .foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            if hidden > 0 {
                Button(Copy.Review.showMore(hidden)) { showsAllFindings = true }
                    .plainButton()
            }
        }
        .padding(.horizontal, Space.side)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .bottom) { Rule() }
    }

    @ViewBuilder
    private var notesList: some View {
        let shown = showsAllNotes ? reviewNotes : Array(reviewNotes.prefix(inlineCap))
        let hidden = max(0, reviewNotes.count - shown.count)
        VStack(alignment: .leading, spacing: 6) {
            ForEach(shown) { note in
                VStack(alignment: .leading, spacing: 1) {
                    if let line = note.line {
                        Text(Copy.Review.noteOnLine(line))
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                    Text(verbatim: note.text)
                        .type(Sized.note)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if hidden > 0 {
                Button(Copy.Review.showMore(hidden)) { showsAllNotes = true }
                    .plainButton()
            }
        }
        .padding(.horizontal, Space.side)
        .padding(.vertical, 8)
        .opacity(isReviewStale ? 0.6 : 1)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .bottom) { Rule() }
    }

    @ViewBuilder
    private func step3Diff(bindings: [Int: BoundPart]) -> some View {
        if diff.places.isEmpty {
            emptyDiffText
        } else {
            let lineTotal = diff.lineCount
            let isCut = !showsAll && lineTotal > step3Limit + 4
            let actions = DiffPartActions(
                isInReach: isInReach,
                inFlightPartIDs: inFlightPartIDs,
                onTakeBackPart: onTakeBackPart,
                onSetPartIncluded: onSetPartIncluded,
                onCreateComment: onCreateComment,
                onUpdateComment: onUpdateComment,
                onDeleteComment: onDeleteComment
            )
            DiffLines(
                places: diff.places,
                limit: isCut ? step3Limit : nil,
                language: .of(path: file.path),
                path: file.path,
                partBindings: bindings,
                comments: comments,
                partActions: actions,
                sidePadding: Space.side
            )
            .padding(.top, 2)
            .padding(.bottom, isCut ? 0 : 10)
            if isCut {
                Button(Copy.Screen.labelShowMoreLines("\(CountWords.number(lineTotal - step3Limit))")) { showsAll = true }
                    .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    .padding(.horizontal, Space.side)
            }
        }
    }

    @ViewBuilder
    private var legacyDiff: some View {
        let place = diff.stops.indices.contains(index) ? diff.stops[index] : nil
        if let place {
            let isCut = !showsAll && place.lines.count > legacyLimit + 4
            DiffLines(places: [place], limit: isCut ? legacyLimit : nil, language: .of(path: file.path))
                .id("\(index) \(showsAll)")
                .padding(.top, 2)
                .padding(.bottom, isCut ? 0 : 14)
            if isCut {
                Button(Copy.Screen.labelShowMoreLines("\(place.lines.count - legacyLimit)")) { showsAll = true }
                    .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                    .padding(.horizontal, Space.side)
            }
        } else {
            emptyDiffText
        }
    }

    private var documentLines: some View {
        VStack(alignment: .leading, spacing: 4) {
            ForEach(Array(file.docLines.enumerated()), id: \.offset) { _, line in
                Text(verbatim: line)
                    .type(.small)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, Space.side)
        .padding(.top, 4)
        .padding(.bottom, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private var emptyDiffText: some View {
        // The sentences of a document say what changed.
        if file.docLines.isEmpty {
            Text(Copy.Screen.labelNoLineChangesToShowForThis)
                .type(.small)
                .foregroundStyle(HG.muted)
                .padding(.horizontal, Space.side)
                .padding(.bottom, 14)
        }
    }

    @ViewBuilder
    private func fileActions(usesStep3Diff: Bool) -> some View {
        let hasFile = !file.status.contains("D")
        // Clear guard findings must be fixed and re-run rather than marked fine.
        let hasClearFinding = guardFindings.contains(where: \.clear)
        let canMarkFine = supportsStep3 && !(file.contentHash ?? "").isEmpty && (!hasClearFinding || file.isFine == true)
        // Step 3 renders all diff places together and DiffLines has no stop scroll anchors yet.
        let showsStops = !usesStep3Diff && diff.stops.count > 1
        if hasFile || canMarkFine || showsStops {
            let layout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0))
                : AnyLayout(HStackLayout(spacing: 14))
            layout {
                if hasFile {
                    Button(Copy.Screen.labelShowFullFile, action: onShowFile)
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                }
                if canMarkFine {
                    Button(file.isFine == true ? Copy.Changes.unmark : Copy.Changes.fine, action: onToggleFine)
                        .plainButton(isFineBusy ? HG.dim : HG.muted)
                        .disabled(!isInReach || isFineBusy)
                }
                if !typeSize.isAccessibilitySize {
                    Spacer(minLength: 0)
                }
                if showsStops {
                    let safeIndex = diff.stops.indices.contains(index) ? index : 0
                    Button {
                        index = (safeIndex + 1) % diff.stops.count
                        showsAll = usesStep3Diff
                    } label: {
                        HStack(spacing: 8) {
                            Text(Copy.Screen.labelOfPlaces("\(CountWords.number(safeIndex + 1))", "\(CountWords.number(diff.stops.count))"))
                            Chevron().foregroundStyle(HG.dim)
                        }
                    }
                    .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
                    .accessibilityValue(diff.stops[safeIndex].lines.first?.number.map(Copy.Review.noteOnLine) ?? "")
                    .accessibilityHint(Copy.Screen.labelShowsNextChange)
                }
            }
            .padding(.horizontal, Space.side)
            .frame(minHeight: 46)
            .overlay(alignment: .top) { Rule() }
        }
    }
}

// MARK: - Sheets

private struct TakeBackItem: Identifiable {
    let target: PartActionTarget
    let fileName: String
    let header: String

    var id: String { "\(target.path)::\(target.partID)" }
}

private struct TakeBackPartSheet: View {
    @ObservedObject var chat: ChatModel
    let item: TakeBackItem

    @Environment(\.dismiss) private var dismiss
    @State private var phase: Phase = .confirm

    private enum Phase {
        case confirm
        case takingBack
        case done(undoRef: String?)
        case undoing(undoRef: String)
        case undone
        case failed(wasUndoing: Bool, undoRef: String?, message: String)
    }

    private var isBusy: Bool {
        switch phase {
        case .takingBack, .undoing: return true
        default: return false
        }
    }

    var body: some View {
        BottomSheet(title: title) {
            SheetText(note)
            if !item.header.isEmpty, case .confirm = phase {
                let spot = PartSpot(item.header)
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    if let line = spot.line { Text(Copy.Review.noteOnLine(line)).type(Sized.note) }
                    if !spot.inside.isEmpty { Text(verbatim: spot.inside).type(.monoSmall).lineLimit(2) }
                }
                .foregroundStyle(HG.muted)
                .padding(.top, 10)
            }
            actions
                .padding(.top, 26)
        }
        .interactiveDismissDisabled(isBusy)
    }

    private var title: String {
        switch phase {
        case .confirm: return Copy.Changes.takeBackAsk(item.fileName)
        case .takingBack: return Copy.Changes.takeBackWorking
        case .done: return Copy.Changes.takeBackDone
        case .undoing: return Copy.Changes.undoingPart
        case .undone: return Copy.Changes.takeBackUndone
        case let .failed(wasUndoing, _, _): return wasUndoing ? Copy.Restore.couldNotUndo : Copy.Changes.takeBackFailed
        }
    }

    private var note: String {
        switch phase {
        case .confirm: return Copy.Changes.takeBackNote
        case .takingBack, .undoing: return Copy.Restore.workingNote
        case let .done(undoRef):
            return (undoRef?.isEmpty == false) ? Copy.Changes.takeBackDoneNote : Copy.Changes.takeBackDoneNoteNoUndo
        case .undone: return Copy.Changes.takeBackUndoneNote
        case let .failed(_, _, message): return message
        }
    }

    @ViewBuilder
    private var actions: some View {
        switch phase {
        case .confirm:
            VStack(spacing: 12) {
                Button(Copy.Changes.takeBack) { takeBack() }
                    .buttonStyle(.pill(.removing))
                    .disabled(!chat.isInReach || !item.target.canUndo)
                Button(Copy.Changes.commentCancel) { dismiss() }
                    .buttonStyle(.pill(.outlined))
            }
        case .takingBack, .undoing:
            EmptyView()
        case let .done(undoRef):
            VStack(spacing: 12) {
                if let undoRef, !undoRef.isEmpty {
                    Button(Copy.Changes.undoPart, .undo) { undo(undoRef) }
                        .buttonStyle(.pill(.outlined))
                        .disabled(!chat.isInReach)
                }
                Button(Copy.Changes.done) { dismiss() }
                    .buttonStyle(.pill(.outlined))
            }
        case .undone:
            Button(Copy.Changes.done) { dismiss() }
                .buttonStyle(.pill(.outlined))
        case let .failed(wasUndoing, undoRef, _):
            VStack(spacing: 12) {
                if wasUndoing, let undoRef, !undoRef.isEmpty {
                    Button(Copy.Changes.tryAgain) { undo(undoRef) }
                        .buttonStyle(.pill(.outlined))
                        .disabled(!chat.isInReach)
                }
                Button(Copy.Changes.close) { dismiss() }
                    .buttonStyle(.pill(.outlined))
            }
        }
    }

    private func takeBack() {
        phase = .takingBack
        Task {
            switch await chat.undoPart(item.target) {
            case let .success(answer):
                phase = .done(undoRef: answer.undoRef)
            case let .failure(message):
                phase = .failed(wasUndoing: false, undoRef: nil, message: message)
            }
        }
    }

    private func undo(_ undoRef: String) {
        phase = .undoing(undoRef: undoRef)
        Task {
            if let error = await chat.restorePartUndo(undoRef) {
                phase = .failed(wasUndoing: true, undoRef: undoRef, message: error)
            } else {
                phase = .undone
            }
        }
    }
}

private struct ReviewConfirmSheet: View {
    @ObservedObject var chat: ChatModel
    let target: ChatModel.ReviewTarget

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        BottomSheet(title: target.sheetTitle) {
            SheetText(target.sheetNote)
            VStack(spacing: 12) {
                Button(Copy.Review.startReview) {
                    dismiss()
                    Task { await chat.startReview(target: target) }
                }
                .buttonStyle(.pill(.filled))
                .disabled(!chat.isInReach || chat.isReviewBusy)
                Button(Copy.Agreed.cancel) { dismiss() }
                    .buttonStyle(.pill(.outlined))
            }
            .padding(.top, 26)
        }
    }
}
