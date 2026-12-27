import Foundation
import Observation
import SwiftUI

/// Headless state for read-only zip and tar archive listings and single-member previews.
@MainActor @Observable
final class ArchivePreviewModel {
    static let pageSize = 200
    static let maxPreviewEntryBytes: Int64 = 256 * 1024
    static let maxPreviewRatio: Int64 = 100

    let file: FileKey

    private(set) var format = ""
    private(set) var entries: [ArchiveEntry] = []
    private(set) var totalEntries = 0
    private(set) var isComplete = true
    private(set) var isExpanded = false
    private(set) var isLoading = false
    private(set) var isLoadingMore = false
    private(set) var hasLoadedOnce = false
    private(set) var isUnsupported = false
    private(set) var isOlderHelper = false
    private(set) var errorMessage: String?
    private(set) var loadMoreError: String?

    private(set) var selectedEntry: ArchiveEntry?
    private(set) var openedEntry: ArchiveEntryContent?
    private(set) var isOpeningEntry = false
    private(set) var entryError: String?

    @ObservationIgnored private let service: any FilesService
    @ObservationIgnored private var entryToken = 0

    init(file: FileKey, service: any FilesService) {
        self.file = file
        self.service = service
    }

    var visibleEntries: [ArchiveEntry] {
        isExpanded ? entries : Array(entries.prefix(Self.pageSize))
    }

    var isEmpty: Bool {
        hasLoadedOnce && errorMessage == nil && entries.isEmpty && totalEntries == 0
    }

    var hasMore: Bool {
        entries.count < totalEntries || (!isExpanded && entries.count > Self.pageSize)
    }

    var canShowFewer: Bool {
        isExpanded && entries.count > Self.pageSize
    }

    var footerText: String? {
        guard totalEntries > 0 else { return nil }
        return Copy.Docs.archiveItems(shown: visibleEntries.count, total: totalEntries)
    }

    private static func isCompressionRatioUnsafe(size: Int64, compressedSize: Int64?) -> Bool {
        guard let compressed = compressedSize, size > 0 else { return false }
        if compressed <= 0 { return true }
        return compressed <= Int64.max / maxPreviewRatio && size > compressed * maxPreviewRatio
    }

    static func canPreview(_ entry: ArchiveEntry) -> Bool {
        guard entry.isSafe, !entry.isDir, entry.size <= maxPreviewEntryBytes else { return false }
        return !isCompressionRatioUnsafe(size: entry.size, compressedSize: entry.compressedSize)
    }

    static func refusalMessage(for entry: ArchiveEntry) -> String? {
        if !entry.isSafe {
            return entry.unsafeReason == "bomb" ? Copy.Docs.entryTooLarge : Copy.Docs.unsafeEntry
        }
        if entry.isDir { return nil }
        if entry.size > maxPreviewEntryBytes { return Copy.Docs.entryTooLarge }
        if isCompressionRatioUnsafe(size: entry.size, compressedSize: entry.compressedSize) {
            return Copy.Docs.entryTooLarge
        }
        return nil
    }

    static func formatBytes(_ bytes: Int64) -> String {
        if AppLanguage.current != "en" { return AppLanguage.bytes(max(0, bytes), style: .file) }
        let formatter = ByteCountFormatter()
        formatter.countStyle = .file
        formatter.allowedUnits = [.useBytes, .useKB, .useMB, .useGB]
        return formatter.string(fromByteCount: max(0, bytes))
    }

    func loadInitial() async {
        guard !isLoading else { return }
        isLoading = true
        errorMessage = nil
        loadMoreError = nil
        isUnsupported = false
        isOlderHelper = false
        defer { isLoading = false }

        do {
            let page = try await service.archive(file, offset: 0, limit: Self.pageSize)
            guard !Task.isCancelled else { return }
            format = page.format
            entries = page.entries
            totalEntries = max(page.totalEntries, page.entries.count)
            isComplete = page.isComplete
            hasLoadedOnce = true
            isExpanded = false
        } catch {
            guard !error.isCancellation, !Task.isCancelled else { return }
            applyListingError(error)
        }
    }

    func showMore() async {
        if !isExpanded, entries.count > Self.pageSize {
            isExpanded = true
            return
        }
        guard entries.count < totalEntries, !isLoadingMore else { return }
        isLoadingMore = true
        loadMoreError = nil
        defer { isLoadingMore = false }

        do {
            let page = try await service.archive(file, offset: entries.count, limit: Self.pageSize)
            guard !Task.isCancelled else { return }
            if !page.format.isEmpty { format = page.format }
            let base = entries.count
            let reindexed = page.entries.enumerated().map { index, item in
                var copy = item
                copy.rowIndex = base + index
                return copy
            }
            entries.append(contentsOf: reindexed)
            totalEntries = max(totalEntries, page.totalEntries, entries.count)
            isComplete = page.isComplete
            isExpanded = true
        } catch {
            guard !error.isCancellation, !Task.isCancelled else { return }
            loadMoreError = PreviewError.message(for: error)
        }
    }

    func showFewer() {
        loadMoreError = nil
        isExpanded = false
    }

    func openEntry(_ entry: ArchiveEntry) async {
        if let reason = Self.refusalMessage(for: entry) {
            entryToken += 1
            isOpeningEntry = false
            selectedEntry = entry
            openedEntry = nil
            entryError = reason
            return
        }
        guard !entry.isDir else { return }

        entryToken += 1
        let token = entryToken
        selectedEntry = entry
        openedEntry = nil
        entryError = nil
        isOpeningEntry = true
        defer {
            if token == entryToken { isOpeningEntry = false }
        }

        do {
            let content = try await service.archiveEntry(file, member: entry.path)
            guard token == entryToken, !Task.isCancelled else { return }
            openedEntry = content
        } catch {
            guard token == entryToken, !error.isCancellation, !Task.isCancelled else { return }
            entryError = PreviewError.message(for: error)
        }
    }

    func closeEntry() {
        entryToken += 1
        selectedEntry = nil
        openedEntry = nil
        entryError = nil
        isOpeningEntry = false
    }

    private func applyListingError(_ error: Error) {
        if let apiError = error as? APIError, apiError.statusCode == 415 {
            isUnsupported = true
            isOlderHelper = false
            errorMessage = Copy.Docs.unsupportedArchive
            return
        }
        isUnsupported = false
        isOlderHelper = PreviewError.isRouteMissing(error)
        errorMessage = PreviewError.message(for: error)
    }
}

/// Read-only archive listing and safe single-member text previewer.
struct ArchivePreviewView: View {
    let file: FileKey
    let service: any FilesService
    var onOpenOutside: (() -> Void)?

    @State private var model: ArchivePreviewModel
    @State private var showsSpinner = false

    init(file: FileKey, service: any FilesService, onOpenOutside: (() -> Void)? = nil) {
        self.file = file
        self.service = service
        self.onOpenOutside = onOpenOutside
        _model = State(initialValue: ArchivePreviewModel(file: file, service: service))
    }

    var body: some View {
        VStack(spacing: 0) {
            if let entry = model.selectedEntry {
                entryView(entry)
            } else {
                listingView
            }
        }
        .background(HG.background)
        .task { await model.loadInitial() }
        .task(id: model.isLoading || model.isOpeningEntry) {
            guard model.isLoading || model.isOpeningEntry else {
                showsSpinner = false
                return
            }
            try? await Task.sleep(for: .milliseconds(400))
            if !Task.isCancelled, (model.isLoading || model.isOpeningEntry) {
                showsSpinner = true
            }
        }
    }

    @ViewBuilder
    private var listingView: some View {
        if let errorMessage = model.errorMessage {
            VStack(alignment: .leading, spacing: 12) {
                Text(errorMessage)
                    .type(Sized.row)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 16) {
                    if !model.isUnsupported && !model.isOlderHelper {
                        Button(Copy.Docs.tryAgain) {
                            Task { await model.loadInitial() }
                        }
                        .mainButton(isFilled: false, size: .small)
                    }
                    if let onOpenOutside {
                        Button(Copy.Docs.openInDefaultApp, .outside, action: onOpenOutside)
                            .plainButton(HG.accentText, isStrong: true)
                    }
                }
            }
            .padding(Sized.side)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        } else if model.isEmpty {
            Text(Copy.Docs.emptyArchive)
                .type(Sized.row)
                .foregroundStyle(HG.muted)
                .padding(Sized.side)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        } else if model.entries.isEmpty && showsSpinner {
            loadingView(Copy.Docs.openingDocument)
        } else if model.entries.isEmpty {
            Color.clear.frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(model.visibleEntries) { entry in
                        entryRow(entry)
                    }
                    if let loadMoreError = model.loadMoreError {
                        Rule()
                        HStack(spacing: 12) {
                            Text(loadMoreError)
                                .type(Sized.note)
                                .foregroundStyle(HG.bad)
                                .fixedSize(horizontal: false, vertical: true)
                            Spacer(minLength: 8)
                            Button(Copy.Docs.tryAgain) {
                                Task { await model.showMore() }
                            }
                            .plainButton(HG.accentText, isStrong: true)
                            .disabled(model.isLoadingMore)
                        }
                        .padding(.horizontal, Sized.side)
                        .padding(.vertical, 8)
                    }
                    if model.hasMore || model.canShowFewer {
                        Rule()
                        HStack(spacing: 18) {
                            if model.hasMore {
                                Button(Copy.Docs.showMore) {
                                    Task { await model.showMore() }
                                }
                                .plainButton(HG.accentText, isStrong: true)
                                .disabled(model.isLoadingMore)
                            }
                            if model.canShowFewer {
                                Button(Copy.Docs.showFewer) {
                                    model.showFewer()
                                }
                                .plainButton(HG.muted)
                            }
                        }
                        .padding(.horizontal, Sized.side)
                        .padding(.vertical, 8)
                    }
                }
            }
            if let footer = model.footerText {
                Rule()
                HStack(spacing: 8) {
                    Text(footer)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                    if model.isLoadingMore {
                        OrbitRing(size: 12, dotSize: 3.5, lineWidth: 1.1)
                    }
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, Sized.side)
                .padding(.vertical, 8)
            }
        }
    }

    private func entryRow(_ entry: ArchiveEntry) -> some View {
        let canOpen = ArchivePreviewModel.canPreview(entry)
        let note = rowNote(for: entry)
        return Button {
            Task { await model.openEntry(entry) }
        } label: {
            HStack(alignment: .top, spacing: 12) {
                RowText(
                    title: entry.path,
                    note: note,
                    titleColor: entry.isSafe ? HG.ink : HG.bad,
                    noteColor: entry.isSafe ? HG.muted : HG.bad
                )
                .truncationMode(.head)
                .help(entry.path)
            }
            .padding(.horizontal, Sized.side)
            .padding(.vertical, 8)
            .frame(maxWidth: .infinity, minHeight: Sized.rowHeight + 6, alignment: .leading)
            .overlay(alignment: .bottom) { Rule().opacity(0.6) }
        }
        .buttonStyle(.row)
        .disabled(entry.isDir && entry.isSafe)
        .accessibilityLabel(entry.path)
        .accessibilityValue(note)
        .accessibilityHint(canOpen ? Copy.Screen.labelOpensReadOnlyPreview : "")
    }

    private func rowNote(for entry: ArchiveEntry) -> String {
        if !entry.isSafe {
            return entry.unsafeReason == "bomb" ? Copy.Docs.entryTooLarge : Copy.Docs.unsafeEntry
        }
        var parts: [String] = []
        if !entry.isDir {
            parts.append(ArchivePreviewModel.formatBytes(entry.size))
            if let compressed = entry.compressedSize {
                parts.append("(\(ArchivePreviewModel.formatBytes(compressed)))")
            }
        }
        if let modifiedAt = entry.modifiedAt, !modifiedAt.isEmpty {
            let short = TimestampFormatter.short(modifiedAt)
            parts.append(short.isEmpty ? modifiedAt : short)
        }
        return parts.joined(separator: "  ")
    }

    private func entryView(_ entry: ArchiveEntry) -> some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Button(Copy.Docs.closeEntry) { model.closeEntry() }
                    .plainButton(HG.accentText, isStrong: true)
                Text(verbatim: entry.path)
                    .type(.monoSmall)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .truncationMode(.head)
                    .help(entry.path)
                Spacer(minLength: 0)
            }
            .padding(.horizontal, Sized.side)
            .padding(.vertical, 8)
            Rule()

            if model.isOpeningEntry {
                if showsSpinner {
                    loadingView(Copy.Docs.openingEntry)
                } else {
                    Color.clear.frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            } else if let entryError = model.entryError {
                Text(entryError)
                    .type(Sized.row)
                    .foregroundStyle(HG.bad)
                    .padding(Sized.side)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            } else if let content = model.openedEntry {
                if content.isSecretMasked || content.isTruncated {
                    VStack(alignment: .leading, spacing: 4) {
                        if content.isSecretMasked {
                            Text(Copy.Docs.secretMaskedNote).type(Sized.note).foregroundStyle(HG.muted)
                        }
                        if content.isTruncated {
                            Text(Copy.Docs.entryTruncated).type(Sized.note).foregroundStyle(HG.muted)
                        }
                    }
                    .padding(.horizontal, Sized.side)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    Rule()
                }
                ScrollView([.horizontal, .vertical]) {
                    Text(verbatim: content.content)
                        .type(.monoSmall)
                        .foregroundStyle(HG.ink)
                        .textSelection(.enabled)
                        .padding(Sized.side)
                        .frame(maxWidth: .infinity, alignment: .topLeading)
                }
                .background(HG.code)
            }
        }
    }

    private func loadingView(_ label: String) -> some View {
        HStack(spacing: 10) {
            OrbitRing(size: 16, dotSize: 4.5, lineWidth: 1.3)
            Text(label)
                .type(Sized.row)
                .foregroundStyle(HG.muted)
        }
        .padding(Sized.side)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}
