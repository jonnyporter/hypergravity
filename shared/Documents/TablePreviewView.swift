import Foundation
import Observation
import SwiftUI

/// Headless state and 3-page LRU cache for streaming tables up to 200,000+ rows.
@MainActor @Observable
final class TablePreviewModel {
    nonisolated static let pageSize = 200
    static let maxCachedPages = 3
    static let maxCellChars = 2000
    static let maxEditableTextBytes = 2 * 1024 * 1024

    let file: FileKey
    let docMeta: DocumentMeta?
    let fileSize: Int

    private(set) var sheet: String
    private(set) var sheets: [String] = []
    private(set) var headers: [String] = []
    private(set) var totalRows = 0
    private(set) var totalCols = 0
    private(set) var isComplete = true
    private(set) var truncatedCells = 0
    private(set) var pages: [Int: TablePage] = [:]
    private(set) var pageOrder: [Int] = []
    private(set) var currentPageIndex = 0
    private(set) var visibleStartRow: Int?
    private(set) var visibleEndRow: Int?
    private(set) var isLoading = false
    private(set) var hasLoadedOnce = false
    private(set) var isOlderHelper = false
    private(set) var errorMessage: String?
    private(set) var editRefusal: String?

    @ObservationIgnored private let service: any FilesService
    @ObservationIgnored private var activeSheetToken = 0
    private(set) var pendingSheet: String?
    @ObservationIgnored private var inFlightPages: Set<Int> = []
    @ObservationIgnored private var loadTasks: [Int: Task<Void, Never>] = [:]
    @ObservationIgnored private var visibleRows: Set<Int> = []

    init(
        file: FileKey,
        service: any FilesService,
        docMeta: DocumentMeta? = nil,
        fileSize: Int = 0,
        initialSheet: String = ""
    ) {
        self.file = file
        self.service = service
        self.docMeta = docMeta
        self.fileSize = max(0, fileSize)
        self.sheet = initialSheet.isEmpty ? (docMeta?.sheets.first ?? "") : initialSheet
        self.sheets = docMeta?.sheets ?? []
        if let rows = docMeta?.rows, rows > 0 { self.totalRows = rows }
        if let cols = docMeta?.cols, cols > 0 { self.totalCols = cols }
    }

    var cachedPageIndices: [Int] { pageOrder }
    var pageCount: Int { totalRows > 0 ? ((totalRows - 1) / Self.pageSize) + 1 : 0 }
    var columnCount: Int { max(totalCols, headers.count) }
    var showsSheetSwitcher: Bool { sheets.count > 1 }
    var isEmpty: Bool { hasLoadedOnce && errorMessage == nil && totalRows == 0 }
    var canShowEditAsText: Bool { docMeta?.canEditAsText == true }

    var isTooLargeToEditAsText: Bool { fileSize > Self.maxEditableTextBytes }

    var footerText: String? {
        guard totalRows > 0 else { return nil }
        if let start = visibleStartRow, let end = visibleEndRow {
            let clampedStart = min(max(1, start + 1), totalRows)
            let clampedEnd = min(max(clampedStart, end + 1), totalRows)
            return Copy.Docs.rowsRange(start: clampedStart, end: clampedEnd, total: totalRows)
        }
        let start = min(max(1, currentPageIndex * Self.pageSize + 1), totalRows)
        let end = min(totalRows, (currentPageIndex + 1) * Self.pageSize)
        return Copy.Docs.rowsRange(start: start, end: end, total: totalRows)
    }

    static func pageIndex(forRow rowIndex: Int, pageSize: Int = TablePreviewModel.pageSize) -> Int {
        max(0, rowIndex) / max(1, pageSize)
    }

    static func clampedCell(_ value: String) -> String {
        guard value.count > maxCellChars else { return value }
        return String(value.prefix(maxCellChars)) + "…"
    }

    func row(at globalIndex: Int) -> [String]? {
        guard globalIndex >= 0 else { return nil }
        let idx = Self.pageIndex(forRow: globalIndex)
        guard let page = pages[idx] else { return nil }
        let local = globalIndex - page.offset
        guard local >= 0, local < page.rows.count else { return nil }
        return page.rows[local]
    }

    func header(at column: Int) -> String {
        guard column >= 0, column < headers.count else { return "" }
        let value = headers[column]
        return value.isEmpty ? "" : value
    }

    func canEditAsText() -> Bool {
        docMeta?.canEditAsText == true && !isTooLargeToEditAsText
    }

    func requestEditAsText(onEdit: () -> Void) {
        if isTooLargeToEditAsText {
            editRefusal = Copy.Docs.tooLargeToEditAsText
            return
        }
        guard canEditAsText() else { return }
        editRefusal = nil
        onEdit()
    }

    func loadInitial() async {
        await loadPage(0)
    }

    func retry() async {
        errorMessage = nil
        isOlderHelper = false
        if let pendingSheet {
            await loadPage(0, requestedSheet: pendingSheet, replacesSheet: true)
        } else {
            await loadPage(currentPageIndex)
        }
    }

    func selectSheet(_ newSheet: String) async {
        guard newSheet != sheet || errorMessage != nil || pendingSheet != nil else { return }
        if newSheet == sheet, pendingSheet != nil {
            cancelInFlight()
            activeSheetToken += 1
            pendingSheet = nil
            errorMessage = nil
            isOlderHelper = false
            return
        }
        cancelInFlight()
        activeSheetToken += 1
        pendingSheet = newSheet
        errorMessage = nil
        isOlderHelper = false
        await loadPage(0, requestedSheet: newSheet, replacesSheet: true)
    }

    func rowAppeared(_ globalIndex: Int) {
        guard globalIndex >= 0 else { return }
        visibleRows.insert(globalIndex)
        updateVisibleBounds()
        let pageIdx = Self.pageIndex(forRow: globalIndex)
        currentPageIndex = pageIdx
        if pages[pageIdx] != nil {
            touchLRU(pageIdx)
        } else if pendingSheet == nil, !inFlightPages.contains(pageIdx) {
            scheduleLoad(pageIdx, isPrefetch: false)
        }
        guard pendingSheet == nil else { return }

        let positionInPage = globalIndex % Self.pageSize
        if positionInPage >= Self.pageSize / 2 {
            let next = pageIdx + 1
            if (next < pageCount || !isComplete), pages[next] == nil, !inFlightPages.contains(next) {
                scheduleLoad(next, isPrefetch: true)
            }
        } else if positionInPage < Self.pageSize / 4, pageIdx > 0 {
            let prev = pageIdx - 1
            if pages[prev] == nil, !inFlightPages.contains(prev) {
                scheduleLoad(prev, isPrefetch: true)
            }
        }
    }

    func rowDisappeared(_ globalIndex: Int) {
        visibleRows.remove(globalIndex)
        updateVisibleBounds()
    }

    func loadMoreIfIncomplete() {
        guard pendingSheet == nil, !isComplete, !inFlightPages.contains(pageCount) else { return }
        scheduleLoad(pageCount, isPrefetch: true)
    }

    func loadPage(_ pageIndex: Int, requestedSheet: String? = nil, replacesSheet: Bool = false, isPrefetch: Bool = false) async {
        guard pageIndex >= 0 else { return }
        if !replacesSheet, pendingSheet != nil { return }
        if !replacesSheet, pages[pageIndex] != nil {
            touchLRU(pageIndex)
            return
        }
        guard !inFlightPages.contains(pageIndex) else { return }

        let token = activeSheetToken
        let targetSheet = requestedSheet ?? sheet
        inFlightPages.insert(pageIndex)
        if !isPrefetch { isLoading = true }

        defer {
            if token == activeSheetToken {
                inFlightPages.remove(pageIndex)
                loadTasks[pageIndex] = nil
                if inFlightPages.isEmpty { isLoading = false }
            }
        }

        do {
            let rawPage = try await service.table(
                file,
                sheet: targetSheet.isEmpty ? nil : targetSheet,
                offset: pageIndex * Self.pageSize,
                limit: Self.pageSize
            )
            guard token == activeSheetToken, !Task.isCancelled else { return }
            let sanitized = sanitize(rawPage, fallbackOffset: pageIndex * Self.pageSize)
            if replacesSheet {
                pages.removeAll()
                pageOrder.removeAll()
                pendingSheet = nil
                currentPageIndex = 0
                visibleRows.removeAll()
                visibleStartRow = nil
                visibleEndRow = nil
                if !targetSheet.isEmpty { sheet = targetSheet }
            }
            store(sanitized, for: pageIndex)
            if !sanitized.sheet.isEmpty { sheet = sanitized.sheet }
            if !sanitized.sheets.isEmpty { sheets = sanitized.sheets }
            if !sanitized.headers.isEmpty || replacesSheet { headers = sanitized.headers }
            totalRows = sanitized.totalRows
            totalCols = max(sanitized.totalCols, sanitized.headers.count)
            isComplete = sanitized.isComplete
            truncatedCells = sanitized.truncatedCells
            hasLoadedOnce = true
            isOlderHelper = false
            errorMessage = nil
        } catch {
            guard token == activeSheetToken, !error.isCancellation, !Task.isCancelled else { return }
            if isPrefetch { return }
            isOlderHelper = PreviewError.isRouteMissing(error)
            errorMessage = PreviewError.message(for: error)
        }
    }

    func cancelInFlight() {
        for task in loadTasks.values { task.cancel() }
        loadTasks.removeAll()
        inFlightPages.removeAll()
        isLoading = false
    }

    private func scheduleLoad(_ pageIndex: Int, isPrefetch: Bool) {
        let token = activeSheetToken
        let task = Task { [weak self] in
            guard let self, token == self.activeSheetToken else { return }
            await self.loadPage(pageIndex, isPrefetch: isPrefetch)
        }
        loadTasks[pageIndex] = task
    }

    private func sanitize(_ page: TablePage, fallbackOffset: Int) -> TablePage {
        var copy = page
        copy.offset = page.offset >= 0 ? page.offset : fallbackOffset
        copy.headers = page.headers.map(Self.clampedCell)
        copy.rows = page.rows.map { $0.map(Self.clampedCell) }
        return copy
    }

    private func store(_ page: TablePage, for pageIndex: Int) {
        pages[pageIndex] = page
        touchLRU(pageIndex)
        while pageOrder.count > Self.maxCachedPages {
            let evicted = pageOrder.removeFirst()
            if evicted != pageIndex {
                pages.removeValue(forKey: evicted)
            }
        }
    }

    private func touchLRU(_ pageIndex: Int) {
        pageOrder.removeAll { $0 == pageIndex }
        pageOrder.append(pageIndex)
    }

    private func updateVisibleBounds() {
        visibleStartRow = visibleRows.min()
        visibleEndRow = visibleRows.max()
    }
}

/// Virtualized spreadsheet and CSV/TSV viewer keeping at most 3 pages in RAM.
struct TablePreviewView: View {
    let file: FileKey
    let service: any FilesService
    var docMeta: DocumentMeta?
    var fileSize = 0
    var onEditAsText: (() -> Void)?

    @State private var model: TablePreviewModel
    @State private var showsSpinner = false
    @Environment(\.dynamicTypeSize) private var typeSize

    init(
        file: FileKey,
        service: any FilesService,
        docMeta: DocumentMeta? = nil,
        fileSize: Int = 0,
        onEditAsText: (() -> Void)? = nil
    ) {
        self.file = file
        self.service = service
        self.docMeta = docMeta
        self.fileSize = fileSize
        self.onEditAsText = onEditAsText
        _model = State(initialValue: TablePreviewModel(file: file, service: service, docMeta: docMeta, fileSize: fileSize))
    }

    private var sheetSelection: Binding<String> {
        Binding(
            get: { model.sheet },
            set: { next in Task { await model.selectSheet(next) } }
        )
    }

    /// As wide as what is in the column, within bounds, so that a cell stays on one line.
    private func columnWidth(_ col: Int) -> CGFloat {
        let sample = (0..<min(30, model.totalRows)).compactMap { model.row(at: $0) }
        let longest = sample.map { col < $0.count ? $0[col].count : 0 }.max() ?? 0
        let letters = max(longest, model.header(at: col).count)
        let scale: CGFloat = typeSize.isAccessibilitySize ? 1.5 : 1
        return min(300, max(64, CGFloat(letters) * 7.4 + 4)) * scale
    }

    private var rowNumberWidth: CGFloat {
        let digits = max(3, String(max(1, model.totalRows)).count)
        return CGFloat(digits) * (typeSize.isAccessibilitySize ? 12 : 9) + 20
    }

    var body: some View {
        VStack(spacing: 0) {
            if model.showsSheetSwitcher || (onEditAsText != nil && model.canShowEditAsText) {
                headerControls
                Rule()
            }
            if let editRefusal = model.editRefusal {
                statusBanner(editRefusal, isBad: true, showRetry: false)
                Rule()
            }
            if let errorMessage = model.errorMessage {
                statusBanner(errorMessage, isBad: true, showRetry: !model.isOlderHelper)
                Rule()
            }
            content
            if let footer = model.footerText {
                Rule()
                footerBar(footer)
            }
        }
        .background(HG.background)
        .task { await model.loadInitial() }
        .onDisappear { model.cancelInFlight() }
        .task(id: model.isLoading) {
            guard model.isLoading else {
                showsSpinner = false
                return
            }
            try? await Task.sleep(for: .milliseconds(400))
            if !Task.isCancelled, model.isLoading { showsSpinner = true }
        }
    }

    private var headerControls: some View {
        HStack(spacing: 12) {
            if model.showsSheetSwitcher {
                if model.sheets.count <= 4 && !typeSize.isAccessibilitySize {
                    SegmentRow(
                        label: Copy.Docs.sheets,
                        options: model.sheets,
                        selection: sheetSelection,
                        minHeight: 30
                    ) { $0 }
                } else {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            ForEach(model.sheets, id: \.self) { name in
                                let isOn = name == model.sheet
                                Button {
                                    Task { await model.selectSheet(name) }
                                } label: {
                                    Text(verbatim: name)
                                        .type(Sized.note)
                                        .lineLimit(1)
                                        .truncationMode(.middle)
                                        .foregroundStyle(isOn ? HG.ink : HG.muted)
                                        .padding(.horizontal, 10)
                                        .padding(.vertical, 6)
                                        .background {
                                            if isOn { RoundedRectangle(cornerRadius: 8).fill(HG.accentSoft) }
                                        }
                                }
                                .buttonStyle(.row)
                                .help(name)
                                .accessibilityAddTraits(isOn ? .isSelected : [])
                            }
                        }
                    }
                }
            } else {
                Spacer(minLength: 0)
            }
            if let onEditAsText, model.canShowEditAsText {
                Button(Copy.Docs.editAsText) {
                    model.requestEditAsText(onEdit: onEditAsText)
                }
                .plainButton(HG.accentText, isStrong: true)
                .fixedSize()
            }
        }
        .padding(.horizontal, Sized.side)
        .padding(.vertical, 8)
    }

    @ViewBuilder
    private var content: some View {
        if model.isEmpty {
            VStack(alignment: .leading, spacing: 12) {
                Text(Copy.Docs.emptySheet)
                    .type(Sized.row)
                    .foregroundStyle(HG.muted)
                if let onEditAsText, model.canShowEditAsText {
                    Button(Copy.Docs.editAsText) {
                        model.requestEditAsText(onEdit: onEditAsText)
                    }
                    .mainButton(isFilled: false, size: .small)
                }
            }
            .padding(Sized.side)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        } else if model.totalRows == 0 && showsSpinner && model.errorMessage == nil {
            loadingView
        } else if model.totalRows == 0 {
            Color.clear.frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            ScrollView(.horizontal) {
                ScrollView(.vertical) {
                    LazyVStack(alignment: .leading, spacing: 0, pinnedViews: [.sectionHeaders]) {
                        Section {
                            ForEach(0..<model.totalRows, id: \.self) { rowIndex in
                                dataRow(rowIndex)
                                    .onAppear { model.rowAppeared(rowIndex) }
                                    .onDisappear { model.rowDisappeared(rowIndex) }
                            }
                            if !model.isComplete {
                                Text(Copy.Docs.readingRows)
                                    .type(Sized.note)
                                    .foregroundStyle(HG.dim)
                                    .padding(.horizontal, 12)
                                    .padding(.vertical, 10)
                                    .onAppear { model.loadMoreIfIncomplete() }
                            }
                        } header: {
                            stickyHeader
                        }
                    }
                }
            }
            .background(HG.code)
        }
    }

    private var stickyHeader: some View {
        HStack(spacing: 0) {
            Text(Copy.Docs.rowColumn)
                .type(.monoSmall)
                .foregroundStyle(HG.dim)
                .frame(width: rowNumberWidth, alignment: .trailing)
                .padding(.trailing, 10)
                .padding(.vertical, 8)
            ForEach(0..<max(1, model.columnCount), id: \.self) { col in
                let title = model.header(at: col)
                Text(verbatim: title.isEmpty ? "\(col + 1)" : title)
                    .type(.monoSmall)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .frame(width: columnWidth(col), alignment: .leading)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 8)
                    .help(title)
                    .accessibilityLabel(title.isEmpty ? Copy.Screen.labelColumn("\(col + 1)") : title)
            }
        }
        .background(HG.raised)
        .overlay(alignment: .bottom) { Rule() }
    }

    private func dataRow(_ rowIndex: Int) -> some View {
        let cells = model.row(at: rowIndex)
        return HStack(alignment: .top, spacing: 0) {
            Text(verbatim: CountWords.number(rowIndex + 1))
                .type(.monoSmall)
                .foregroundStyle(HG.dim)
                .frame(width: rowNumberWidth, alignment: .trailing)
                .padding(.trailing, 10)
                .padding(.vertical, 6)
            ForEach(0..<max(1, model.columnCount), id: \.self) { col in
                let value = cells.flatMap { col < $0.count ? $0[col] : nil } ?? ""
                Text(verbatim: value)
                    .type(.monoSmall)
                    .foregroundStyle(cells == nil ? HG.dim : HG.ink)
                    .lineLimit(1)
                    .frame(width: columnWidth(col), alignment: .leading)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 6)
                    .textSelection(.enabled)
                    .help(value)
            }
        }
        .overlay(alignment: .bottom) { Rule().opacity(0.5) }
    }

    private var loadingView: some View {
        HStack(spacing: 10) {
            OrbitRing(size: 16, dotSize: 4.5, lineWidth: 1.3)
            Text(Copy.Docs.readingRows)
                .type(Sized.row)
                .foregroundStyle(HG.muted)
        }
        .padding(Sized.side)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private func statusBanner(_ text: String, isBad: Bool, showRetry: Bool) -> some View {
        HStack(spacing: 12) {
            Text(text)
                .type(Sized.note)
                .foregroundStyle(isBad ? HG.bad : HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            if showRetry {
                Button(Copy.Docs.tryAgain) {
                    Task { await model.retry() }
                }
                .plainButton(HG.accentText, isStrong: true)
            }
        }
        .padding(.horizontal, Sized.side)
        .padding(.vertical, 8)
    }

    private func footerBar(_ text: String) -> some View {
        HStack(spacing: 10) {
            Text(text)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
            if showsSpinner {
                OrbitRing(size: 12, dotSize: 3.5, lineWidth: 1.1)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, Sized.side)
        .padding(.vertical, 8)
    }
}
