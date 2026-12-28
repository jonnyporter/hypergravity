import Foundation
import Observation
import PDFKit
import SwiftUI
#if os(macOS)
import AppKit
import QuickLookUI
#else
import QuickLook
import UIKit
#endif

/// Decides whether a preview opens directly, streams automatically, asks first, or refuses.
enum PreviewDownloadPolicy {
    enum Decision: Equatable, Sendable {
        case useLocalFile
        case autoDownload
        case confirmDownload(sizeBytes: Int64)
        case tooLarge(sizeBytes: Int64)
    }

    static func decide(hasLocalFile: Bool, sizeBytes: Int64) -> Decision {
        if hasLocalFile { return .useLocalFile }
        let safeSize = max(0, sizeBytes)
        if safeSize > RawDownloadPolicy.hardCapBytes {
            return .tooLarge(sizeBytes: safeSize)
        }
        if safeSize > RawDownloadPolicy.autoDownloadLimitBytes {
            return .confirmDownload(sizeBytes: safeSize)
        }
        return .autoDownload
    }
}

/// Headless state for PDF and Office/slide previews backed by a local file or streamed temp file.
@MainActor @Observable
final class DocumentPreviewModel {
    let file: FileKey
    let kind: OpenedFile.Kind
    let localURL: URL?
    let fileSize: Int64

    private(set) var resolvedURL: URL?
    private(set) var needsConfirmationBytes: Int64?
    private(set) var isTooLarge = false
    private(set) var isDownloading = false
    private(set) var downloadedBytes: Int64 = 0
    private(set) var totalBytes: Int64?
    private(set) var showsCancel = false
    private(set) var isCancelled = false
    private(set) var isOlderHelper = false
    private(set) var errorMessage: String?

    private(set) var currentPage = 1
    private(set) var totalPages = 0
    private(set) var isPasswordProtected = false
    private(set) var isCurrentPageBlank = false

    @ObservationIgnored private let service: any FilesService
    @ObservationIgnored private var ownedTempFile: OwnedTempFile?
    @ObservationIgnored private var downloadTask: Task<Void, Never>?
    @ObservationIgnored private var cancelDelayTask: Task<Void, Never>?

    init(
        file: FileKey,
        kind: OpenedFile.Kind,
        service: any FilesService,
        localURL: URL? = nil,
        fileSize: Int64 = 0,
        pageCount: Int? = nil
    ) {
        self.file = file
        self.kind = kind
        self.service = service
        self.localURL = localURL
        self.fileSize = max(0, fileSize)
        self.totalPages = max(0, pageCount ?? 0)
    }

    var pageLabel: String? {
        guard kind == .pdf, totalPages > 0, !isPasswordProtected else { return nil }
        return Copy.Docs.pageOf(current: min(max(1, currentPage), totalPages), total: totalPages)
    }

    var progressText: String? {
        guard isDownloading, downloadedBytes > 0 else { return nil }
        let done = ArchivePreviewModel.formatBytes(downloadedBytes)
        let total = totalBytes.map { ArchivePreviewModel.formatBytes($0) }
        return Copy.Docs.downloaded(done, of: total)
    }

    var confirmationButtonTitle: String? {
        guard let bytes = needsConfirmationBytes else { return nil }
        return Copy.Docs.download(ArchivePreviewModel.formatBytes(bytes))
    }

    var restartButtonTitle: String {
        fileSize > 0 ? Copy.Docs.download(ArchivePreviewModel.formatBytes(fileSize)) : Copy.Docs.tryAgain
    }

    func prepare() {
        isCancelled = false
        let decision = PreviewDownloadPolicy.decide(hasLocalFile: localURL != nil, sizeBytes: fileSize)
        switch decision {
        case .useLocalFile:
            resolvedURL = localURL
            errorMessage = nil
        case .autoDownload:
            startDownload()
        case let .confirmDownload(bytes):
            needsConfirmationBytes = bytes
            errorMessage = nil
        case .tooLarge:
            isTooLarge = true
            errorMessage = Copy.Docs.previewTooLarge
        }
    }

    func confirmDownload() {
        guard needsConfirmationBytes != nil || errorMessage != nil, !isTooLarge else { return }
        needsConfirmationBytes = nil
        startDownload()
    }

    func startDownload() {
        cancelDownload(recordCancelled: false)
        cleanupTempFile()
        errorMessage = nil
        isCancelled = false
        isOlderHelper = false
        isPasswordProtected = false
        downloadedBytes = 0
        totalBytes = fileSize > 0 ? fileSize : nil
        isDownloading = true
        showsCancel = false

        cancelDelayTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(5))
            guard !Task.isCancelled, let self, self.isDownloading else { return }
            self.showsCancel = true
        }

        let file = file
        let service = service
        let expected = fileSize > 0 ? fileSize : nil
        let reportProgress: @MainActor @Sendable (Int64, Int64?) -> Void = { [weak self] done, total in
            guard let self, self.isDownloading else { return }
            self.downloadedBytes = done
            if let total, total > 0 { self.totalBytes = total }
        }
        downloadTask = Task { [weak self] in
            do {
                let url = try await service.downloadRaw(file, expectedSize: expected) { done, total in
                    Task { @MainActor in reportProgress(done, total) }
                }
                guard let self else {
                    PreviewTempFile.remove(url)
                    return
                }
                if Task.isCancelled {
                    PreviewTempFile.remove(url)
                    return
                }
                self.ownedTempFile = OwnedTempFile(url: url)
                self.resolvedURL = url
                self.finishDownload()
            } catch {
                guard let self, !error.isCancellation, !Task.isCancelled else { return }
                self.finishDownload()
                self.isOlderHelper = PreviewError.isRouteMissing(error)
                self.errorMessage = PreviewError.message(for: error)
            }
        }
    }

    func cancelDownload(recordCancelled: Bool = true) {
        let wasDownloading = isDownloading
        downloadTask?.cancel()
        downloadTask = nil
        cancelDelayTask?.cancel()
        cancelDelayTask = nil
        isDownloading = false
        showsCancel = false
        if recordCancelled, wasDownloading, resolvedURL == nil {
            isCancelled = true
        }
    }

    func cleanup() {
        cancelDownload(recordCancelled: false)
        isCancelled = false
        cleanupTempFile()
    }

    func updatePDFState(currentPage: Int, totalPages: Int, isLocked: Bool, isReadable: Bool, isBlankPage: Bool) {
        if isLocked {
            isPasswordProtected = true
            errorMessage = Copy.Docs.passwordProtectedPDF
            self.totalPages = 0
            return
        }
        if !isReadable {
            errorMessage = Copy.Docs.couldNotOpenFile
            self.totalPages = 0
            return
        }
        isPasswordProtected = false
        self.totalPages = max(0, totalPages)
        self.currentPage = min(max(1, currentPage), max(1, totalPages))
        isCurrentPageBlank = isBlankPage
    }

    private func finishDownload() {
        cancelDelayTask?.cancel()
        cancelDelayTask = nil
        downloadTask = nil
        isDownloading = false
        showsCancel = false
    }

    private func cleanupTempFile() {
        resolvedURL = nil
        ownedTempFile = nil
    }
}

/// Renders PDFs with `PDFKit` and Office/slide documents with Quick Look.
struct DocumentPreviewView: View {
    let file: FileKey
    let kind: OpenedFile.Kind
    let service: any FilesService
    var localURL: URL?
    var fileSize: Int64 = 0
    var pageCount: Int?
    var onOpenOutside: (() -> Void)?

    @State private var model: DocumentPreviewModel

    init(
        file: FileKey,
        kind: OpenedFile.Kind,
        service: any FilesService,
        localURL: URL? = nil,
        fileSize: Int64 = 0,
        pageCount: Int? = nil,
        onOpenOutside: (() -> Void)? = nil
    ) {
        self.file = file
        self.kind = kind
        self.service = service
        self.localURL = localURL
        self.fileSize = fileSize
        self.pageCount = pageCount
        self.onOpenOutside = onOpenOutside
        _model = State(
            initialValue: DocumentPreviewModel(
                file: file,
                kind: kind,
                service: service,
                localURL: localURL,
                fileSize: fileSize,
                pageCount: pageCount
            )
        )
    }

    var body: some View {
        VStack(spacing: 0) {
            bodyContent
            if model.pageLabel != nil || model.isCurrentPageBlank {
                Rule()
                HStack(spacing: 12) {
                    if let pageLabel = model.pageLabel {
                        Text(pageLabel).type(Sized.note).foregroundStyle(HG.muted)
                    }
                    if model.isCurrentPageBlank {
                        Text(Copy.Docs.blankPDFPage).type(Sized.note).foregroundStyle(HG.muted)
                    }
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, Sized.side)
                .padding(.vertical, 8)
            }
        }
        .background(HG.background)
        .onAppear { model.prepare() }
        .onDisappear { model.cleanup() }
    }

    @ViewBuilder
    private var bodyContent: some View {
        if let errorMessage = model.errorMessage {
            VStack(alignment: .leading, spacing: Sized.blockGap) {
                Text(errorMessage)
                    .type(Sized.row)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 16) {
                    if !model.isTooLarge && !model.isOlderHelper && !model.isPasswordProtected {
                        Button(Copy.Docs.tryAgain) { model.startDownload() }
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
        } else if let buttonTitle = model.confirmationButtonTitle {
            VStack(alignment: .leading, spacing: Sized.blockGap) {
                Text(Copy.Docs.loadingPreview)
                    .type(Sized.row)
                    .foregroundStyle(HG.muted)
                HStack(spacing: 14) {
                    Button(buttonTitle) { model.confirmDownload() }
                        .mainButton(isFilled: false, size: .small)
                    if let onOpenOutside {
                        Button(Copy.Docs.openInDefaultApp, .outside, action: onOpenOutside)
                            .plainButton(HG.muted)
                    }
                }
            }
            .padding(Sized.side)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        } else if model.isDownloading {
            VStack(alignment: .leading, spacing: Sized.blockGap) {
                opening
                if let progress = model.progressText {
                    Text(verbatim: progress).type(Sized.note).foregroundStyle(HG.dim)
                }
                if model.showsCancel {
                    Button(Copy.Docs.cancel) { model.cancelDownload() }
                        .plainButton(HG.muted)
                }
            }
            .padding(Sized.side)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        } else if let url = model.resolvedURL {
            if kind == .pdf {
                PDFKitPreviewView(url: url) { current, total, isLocked, isReadable, isBlank in
                    model.updatePDFState(
                        currentPage: current,
                        totalPages: total,
                        isLocked: isLocked,
                        isReadable: isReadable,
                        isBlankPage: isBlank
                    )
                }
            } else {
                QuickLookPreviewView(url: url)
                    .background { Text(Copy.Docs.loadingPreview).type(Sized.note).foregroundStyle(HG.muted).accessibilityHidden(true) }
                Rule()
                Text(verbatim: file.name)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .padding(.horizontal, Sized.side)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        } else if model.isCancelled {
            VStack(alignment: .leading, spacing: Sized.blockGap) {
                Button(model.restartButtonTitle) { model.startDownload() }
                    .mainButton(isFilled: false, size: .small)
                if let onOpenOutside {
                    Button(Copy.Docs.openInDefaultApp, .outside, action: onOpenOutside)
                        .plainButton(HG.muted)
                }
            }
            .padding(Sized.side)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        } else {
            opening.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private var opening: some View {
        HStack(spacing: 10) {
            OrbitRing(size: 16, dotSize: 4.5, lineWidth: 1.3).accessibilityHidden(true)
            Text(Copy.Docs.openingDocument).type(Sized.row).foregroundStyle(HG.muted)
        }
    }
}

// MARK: - Platform PDFKit and Quick Look adapters

#if os(macOS)
private struct PDFKitPreviewView: NSViewRepresentable {
    let url: URL
    let onState: (Int, Int, Bool, Bool, Bool) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onState: onState) }

    func makeNSView(context: Context) -> PDFView {
        let view = PDFView()
        view.autoScales = true
        view.displayMode = .singlePageContinuous
        view.displayDirection = .vertical
        let bg = ColorStore.shared.palette.code
        view.backgroundColor = NSColor(srgbRed: CGFloat(bg.red), green: CGFloat(bg.green), blue: CGFloat(bg.blue), alpha: 1)
        context.coordinator.attach(to: view)
        context.coordinator.load(url, into: view)
        return view
    }

    func updateNSView(_ view: PDFView, context: Context) {
        context.coordinator.onState = onState
        if context.coordinator.loadedURL != url {
            context.coordinator.load(url, into: view)
        }
    }

    static func dismantleNSView(_ view: PDFView, coordinator: Coordinator) {
        coordinator.detach()
        view.document = nil
    }

    final class Coordinator {
        var onState: (Int, Int, Bool, Bool, Bool) -> Void
        var loadedURL: URL?
        private weak var pdfView: PDFView?
        private var observer: NSObjectProtocol?

        init(onState: @escaping (Int, Int, Bool, Bool, Bool) -> Void) {
            self.onState = onState
        }

        func attach(to view: PDFView) {
            pdfView = view
            observer = NotificationCenter.default.addObserver(
                forName: .PDFViewPageChanged,
                object: view,
                queue: .main
            ) { [weak self] _ in
                self?.reportCurrentPage()
            }
        }

        func detach() {
            if let observer { NotificationCenter.default.removeObserver(observer) }
            observer = nil
        }

        func load(_ url: URL, into view: PDFView) {
            loadedURL = url
            guard let document = PDFDocument(url: url) else {
                view.document = nil
                DispatchQueue.main.async { [onState] in onState(0, 0, false, false, false) }
                return
            }
            if document.isLocked {
                view.document = nil
                DispatchQueue.main.async { [onState] in onState(0, 0, true, false, false) }
                return
            }
            view.document = document
            reportCurrentPage()
        }

        private func reportCurrentPage() {
            guard let view = pdfView, let document = view.document else { return }
            let total = document.pageCount
            let page = view.currentPage ?? document.page(at: 0)
            let index = page.map { document.index(for: $0) + 1 } ?? 1
            let text = page?.string?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            DispatchQueue.main.async { [onState] in
                onState(index, total, false, true, total > 0 && text.isEmpty)
            }
        }
    }
}

private struct QuickLookPreviewView: NSViewRepresentable {
    let url: URL

    func makeNSView(context: Context) -> QLPreviewView {
        let view = QLPreviewView(frame: .zero, style: .normal) ?? QLPreviewView()
        view.autostarts = true
        view.previewItem = url as NSURL
        return view
    }

    func updateNSView(_ view: QLPreviewView, context: Context) {
        if (view.previewItem?.previewItemURL) != url {
            view.previewItem = url as NSURL
        }
    }

    static func dismantleNSView(_ view: QLPreviewView, coordinator: ()) {
        view.previewItem = nil
    }
}
#else
private struct PDFKitPreviewView: UIViewRepresentable {
    let url: URL
    let onState: (Int, Int, Bool, Bool, Bool) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(onState: onState) }

    func makeUIView(context: Context) -> PDFView {
        let view = PDFView()
        view.autoScales = true
        view.displayMode = .singlePageContinuous
        view.displayDirection = .vertical
        let bg = ColorStore.shared.palette.code
        view.backgroundColor = UIColor(red: CGFloat(bg.red), green: CGFloat(bg.green), blue: CGFloat(bg.blue), alpha: 1)
        context.coordinator.attach(to: view)
        context.coordinator.load(url, into: view)
        return view
    }

    func updateUIView(_ view: PDFView, context: Context) {
        context.coordinator.onState = onState
        if context.coordinator.loadedURL != url {
            context.coordinator.load(url, into: view)
        }
    }

    static func dismantleUIView(_ view: PDFView, coordinator: Coordinator) {
        coordinator.detach()
        view.document = nil
    }

    final class Coordinator {
        var onState: (Int, Int, Bool, Bool, Bool) -> Void
        var loadedURL: URL?
        private weak var pdfView: PDFView?
        private var observer: NSObjectProtocol?

        init(onState: @escaping (Int, Int, Bool, Bool, Bool) -> Void) {
            self.onState = onState
        }

        func attach(to view: PDFView) {
            pdfView = view
            observer = NotificationCenter.default.addObserver(
                forName: .PDFViewPageChanged,
                object: view,
                queue: .main
            ) { [weak self] _ in
                self?.reportCurrentPage()
            }
        }

        func detach() {
            if let observer { NotificationCenter.default.removeObserver(observer) }
            observer = nil
        }

        func load(_ url: URL, into view: PDFView) {
            loadedURL = url
            guard let document = PDFDocument(url: url) else {
                view.document = nil
                DispatchQueue.main.async { [onState] in onState(0, 0, false, false, false) }
                return
            }
            if document.isLocked {
                view.document = nil
                DispatchQueue.main.async { [onState] in onState(0, 0, true, false, false) }
                return
            }
            view.document = document
            reportCurrentPage()
        }

        private func reportCurrentPage() {
            guard let view = pdfView, let document = view.document else { return }
            let total = document.pageCount
            let page = view.currentPage ?? document.page(at: 0)
            let index = page.map { document.index(for: $0) + 1 } ?? 1
            let text = page?.string?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            DispatchQueue.main.async { [onState] in
                onState(index, total, false, true, total > 0 && text.isEmpty)
            }
        }
    }
}

private struct QuickLookPreviewView: UIViewControllerRepresentable {
    let url: URL

    func makeCoordinator() -> Coordinator { Coordinator(url: url) }

    func makeUIViewController(context: Context) -> QLPreviewController {
        let controller = QLPreviewController()
        controller.dataSource = context.coordinator
        return controller
    }

    func updateUIViewController(_ controller: QLPreviewController, context: Context) {
        if context.coordinator.url != url {
            context.coordinator.url = url
            controller.reloadData()
        }
    }

    final class Coordinator: NSObject, QLPreviewControllerDataSource {
        var url: URL

        init(url: URL) { self.url = url }

        func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }

        func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem {
            url as NSURL
        }
    }
}
#endif

// MARK: - A file that is shown and not typed in

/// Which viewer a file gets that is not typed in.
enum FilePreview: Equatable, Sendable {
    case document, table, archive
    case media(isVideo: Bool)

    init?(_ kind: OpenedFile.Kind) {
        switch kind {
        case .pdf, .document: self = .document
        case .table: self = .table
        case .archive: self = .archive
        case .audio: self = .media(isVideo: false)
        case .video: self = .media(isVideo: true)
        case .text, .env, .secret, .picture, .binary, .large: return nil
        }
    }
}

/// The viewer for one opened file, the same on the Mac and the iPhone.
struct FilePreviewView: View {
    let preview: FilePreview
    let file: FileKey
    let opened: OpenedFile
    let service: any FilesService
    /// The file itself, when it lies on this device.
    var localURL: URL?
    var onOpenOutside: (() -> Void)?
    var onEditAsText: (() -> Void)?

    var body: some View {
        Group {
            switch preview {
            case .document:
                DocumentPreviewView(
                    file: file, kind: opened.kind, service: service, localURL: localURL,
                    fileSize: Int64(opened.size), pageCount: opened.docMeta?.pages, onOpenOutside: onOpenOutside
                )
            case .table:
                TablePreviewView(file: file, service: service, docMeta: opened.docMeta, fileSize: opened.size, onEditAsText: onEditAsText)
            case .archive:
                ArchivePreviewView(file: file, service: service, onOpenOutside: onOpenOutside)
            case .media(let isVideo):
                MediaPreviewView(
                    file: file, isVideo: isVideo, service: service, localURL: localURL, fileSize: Int64(opened.size),
                    durationSeconds: opened.docMeta?.durationSeconds, onOpenOutside: onOpenOutside
                )
            }
        }
        // A file that was written anew is read anew.
        .id(file.path + "\n" + opened.version)
    }
}
