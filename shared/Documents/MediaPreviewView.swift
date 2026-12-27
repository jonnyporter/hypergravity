import AVFoundation
import AVKit
import Foundation
import Observation
import SwiftUI
import UniformTypeIdentifiers

struct MediaChunkRequest: Equatable, Sendable {
    let start: Int64
    let length: Int
}

/// Plans <= 2 MB byte-range reads and maps media extensions/MIME types to UTI strings.
enum MediaRangePlanner {
    static let maxChunkBytes = RawDownloadPolicy.mediaRangeChunkBytes
    static let customScheme = "hg-media"

    static func customURL(for path: String) -> URL {
        let ext = PreviewTempFile.sanitizedExtension((path as NSString).pathExtension)
        let name = ext.isEmpty ? "media" : "media\(ext)"
        return URL(string: "\(customScheme)://preview/\(name)") ?? URL(string: "\(customScheme)://preview/media")!
    }

    static func nextChunk(
        cursor: Int64,
        requestedEnd: Int64?,
        knownTotal: Int64?,
        maxChunkBytes: Int = maxChunkBytes
    ) -> MediaChunkRequest? {
        guard cursor >= 0, maxChunkBytes > 0 else { return nil }
        var upper = cursor + Int64(maxChunkBytes)
        if let requestedEnd {
            upper = min(upper, requestedEnd)
        }
        if let knownTotal {
            upper = min(upper, knownTotal)
        }
        guard upper > cursor else { return nil }
        let length = Int(min(upper - cursor, Int64(maxChunkBytes)))
        return length > 0 ? MediaChunkRequest(start: cursor, length: length) : nil
    }

    static func contentTypeIdentifier(fileExtension: String?, mimeType: String?) -> String? {
        if let mimeType {
            let cleaned = mimeType.split(separator: ";").first.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) } ?? ""
            if !cleaned.isEmpty, let type = UTType(mimeType: cleaned) {
                return type.identifier
            }
        }
        if let fileExtension {
            let cleaned = fileExtension.trimmingCharacters(in: CharacterSet(charactersIn: ". \t\r\n")).lowercased()
            if !cleaned.isEmpty, let type = UTType(filenameExtension: cleaned) {
                return type.identifier
            }
        }
        return nil
    }
}

/// Coordinates cancellable range-fetch tasks so seeking or closing stops in-flight requests.
final class RelayMediaFetchCoordinator: @unchecked Sendable {
    typealias RangeFetcher = @Sendable (_ start: Int64, _ length: Int) async throws -> RawByteRange

    private enum Entry {
        case pending
        case running(Task<Void, Never>)
        case cancelled
    }

    private let fetcher: RangeFetcher
    private let lock = NSLock()
    private var entries: [Int: Entry] = [:]
    private var nextID = 0
    private var knownTotal: Int64?
    private var knownContentType: String?

    init(
        knownTotal: Int64? = nil,
        fileExtension: String? = nil,
        fetcher: @escaping RangeFetcher
    ) {
        self.fetcher = fetcher
        self.knownTotal = (knownTotal ?? 0) > 0 ? knownTotal : nil
        self.knownContentType = MediaRangePlanner.contentTypeIdentifier(fileExtension: fileExtension, mimeType: nil)
    }

    var activeCount: Int {
        lock.lock()
        defer { lock.unlock() }
        return entries.values.reduce(0) { count, entry in
            if case .cancelled = entry { return count }
            return count + 1
        }
    }

    var contentMetadata: (totalSize: Int64?, contentType: String?) {
        lock.lock()
        defer { lock.unlock() }
        return (knownTotal, knownContentType)
    }

    @discardableResult
    func start(
        offset: Int64,
        requestedLength: Int?,
        requestsAllToEnd: Bool,
        needsMetadata: Bool = false,
        onMetadata: @escaping @Sendable (_ totalSize: Int64?, _ contentType: String?) -> Void,
        onData: @escaping @Sendable (Data) -> Void,
        onFinish: @escaping @Sendable (Error?) -> Void
    ) -> Int {
        lock.lock()
        nextID += 1
        let id = nextID
        entries[id] = .pending
        lock.unlock()

        let task = Task { [weak self] in
            defer { self?.remove(id) }
            func finish(_ error: Error?) {
                self?.remove(id)
                onFinish(error)
            }
            guard let self else {
                onFinish(CancellationError())
                return
            }
            if Task.isCancelled || self.isCancelled(id) {
                finish(CancellationError())
                return
            }
            var cursor = max(0, offset)
            let requestedEnd: Int64?
            if requestsAllToEnd {
                requestedEnd = nil
            } else if let requestedLength, requestedLength > 0 {
                requestedEnd = cursor + Int64(requestedLength)
            } else {
                requestedEnd = cursor
            }

            var didSendMetadata = false
            func sendMetadataOnce(total: Int64?, contentType: String?) {
                guard needsMetadata, !didSendMetadata else { return }
                didSendMetadata = true
                onMetadata(total, contentType)
            }

            let initial = self.contentMetadata
            if initial.totalSize != nil && initial.contentType != nil {
                sendMetadataOnce(total: initial.totalSize, contentType: initial.contentType)
            }

            do {
                if needsMetadata, (initial.totalSize == nil || initial.contentType == nil), requestedEnd == cursor {
                    let probe = try await self.fetcher(0, 1)
                    try Task.checkCancellation()
                    if self.isCancelled(id) {
                        finish(CancellationError())
                        return
                    }
                    let updated = self.recordMetadata(total: probe.totalSize, mimeType: probe.contentType)
                    sendMetadataOnce(total: updated.totalSize, contentType: updated.contentType)
                    finish(nil)
                    return
                }
                while !Task.isCancelled && !self.isCancelled(id) {
                    let meta = self.contentMetadata
                    guard let chunkReq = MediaRangePlanner.nextChunk(
                        cursor: cursor,
                        requestedEnd: requestedEnd,
                        knownTotal: meta.totalSize
                    ) else {
                        sendMetadataOnce(total: meta.totalSize, contentType: meta.contentType)
                        finish(nil)
                        return
                    }
                    let slice = try await self.fetcher(chunkReq.start, chunkReq.length)
                    try Task.checkCancellation()
                    if self.isCancelled(id) {
                        finish(CancellationError())
                        return
                    }
                    let updated = self.recordMetadata(total: slice.totalSize, mimeType: slice.contentType)
                    sendMetadataOnce(total: updated.totalSize, contentType: updated.contentType)
                    if !slice.data.isEmpty {
                        onData(slice.data)
                        cursor += Int64(slice.data.count)
                    } else {
                        finish(nil)
                        return
                    }
                    if let total = updated.totalSize, cursor >= total {
                        finish(nil)
                        return
                    }
                    if let requestedEnd, cursor >= requestedEnd {
                        finish(nil)
                        return
                    }
                    if slice.data.count < chunkReq.length {
                        finish(nil)
                        return
                    }
                }
                finish(CancellationError())
            } catch {
                finish(error)
            }
        }

        var shouldCancel = false
        lock.lock()
        switch entries[id] {
        case .pending:
            entries[id] = .running(task)
        case .cancelled:
            entries.removeValue(forKey: id)
            shouldCancel = true
        case .running, nil:
            break
        }
        lock.unlock()
        if shouldCancel { task.cancel() }
        return id
    }

    func cancel(_ id: Int) {
        lock.lock()
        let taskToCancel: Task<Void, Never>?
        switch entries[id] {
        case .pending:
            entries[id] = .cancelled
            taskToCancel = nil
        case let .running(task):
            entries.removeValue(forKey: id)
            taskToCancel = task
        case .cancelled, nil:
            taskToCancel = nil
        }
        lock.unlock()
        taskToCancel?.cancel()
    }

    func cancelAll() {
        lock.lock()
        var toCancel: [Task<Void, Never>] = []
        for (id, entry) in entries {
            switch entry {
            case .pending:
                entries[id] = .cancelled
            case let .running(task):
                entries.removeValue(forKey: id)
                toCancel.append(task)
            case .cancelled:
                break
            }
        }
        lock.unlock()
        for task in toCancel { task.cancel() }
    }

    private func isCancelled(_ id: Int) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if case .cancelled = entries[id] { return true }
        return false
    }

    private func remove(_ id: Int) {
        lock.lock()
        entries.removeValue(forKey: id)
        lock.unlock()
    }

    private func recordMetadata(total: Int64?, mimeType: String?) -> (totalSize: Int64?, contentType: String?) {
        lock.lock()
        defer { lock.unlock() }
        if let total, total >= 0 { knownTotal = total }
        if let mapped = MediaRangePlanner.contentTypeIdentifier(fileExtension: nil, mimeType: mimeType) {
            knownContentType = mapped
        }
        return (knownTotal, knownContentType)
    }
}

/// Bridges `AVAssetResourceLoaderDelegate` to `GET /api/files/raw` `Range` requests (<= 2 MB).
final class RelayMediaResourceLoader: NSObject, AVAssetResourceLoaderDelegate, @unchecked Sendable {
    let queue = DispatchQueue(label: "net.oovra.hypergravity.media-loader")

    private let coordinator: RelayMediaFetchCoordinator
    private let onError: @Sendable (RelayMediaResourceLoader, Error) -> Void
    private let lock = NSLock()
    private var requestIDs: [ObjectIdentifier: Int] = [:]

    init(
        file: FileKey,
        service: any FilesService,
        knownSize: Int64?,
        fileExtension: String?,
        onError: @escaping @Sendable (RelayMediaResourceLoader, Error) -> Void
    ) {
        self.onError = onError
        self.coordinator = RelayMediaFetchCoordinator(
            knownTotal: knownSize,
            fileExtension: fileExtension
        ) { start, length in
            try await service.rawRange(file, start: start, length: length)
        }
    }

    func cancelAll() {
        coordinator.cancelAll()
        lock.lock()
        requestIDs.removeAll()
        lock.unlock()
    }

    func resourceLoader(
        _ resourceLoader: AVAssetResourceLoader,
        shouldWaitForLoadingOfRequestedResource loadingRequest: AVAssetResourceLoadingRequest
    ) -> Bool {
        let key = ObjectIdentifier(loadingRequest)
        let dataRequest = loadingRequest.dataRequest
        let offset = dataRequest?.requestedOffset ?? 0
        let requestedLength = dataRequest.map { $0.requestedLength }
        let requestsAll = dataRequest?.requestsAllDataToEndOfResource ?? false

        let id = coordinator.start(
            offset: offset,
            requestedLength: requestedLength,
            requestsAllToEnd: requestsAll,
            needsMetadata: loadingRequest.contentInformationRequest != nil,
            onMetadata: { [weak self] totalSize, contentType in
                guard let self else { return }
                self.queue.async {
                    guard !loadingRequest.isCancelled, !loadingRequest.isFinished else { return }
                    guard let info = loadingRequest.contentInformationRequest else { return }
                    info.isByteRangeAccessSupported = true
                    if let contentType { info.contentType = contentType }
                    if let totalSize { info.contentLength = totalSize }
                }
            },
            onData: { [weak self] chunk in
                guard let self else { return }
                self.queue.async {
                    guard !loadingRequest.isCancelled, !loadingRequest.isFinished else { return }
                    loadingRequest.dataRequest?.respond(with: chunk)
                }
            },
            onFinish: { [weak self, queue] error in
                self?.removeRequest(key)
                queue.async { [weak self] in
                    guard !loadingRequest.isFinished, !loadingRequest.isCancelled else { return }
                    if let error {
                        if let self, !error.isCancellation {
                            self.onError(self, error)
                        }
                        loadingRequest.finishLoading(with: error)
                    } else {
                        loadingRequest.finishLoading()
                    }
                }
            }
        )

        lock.lock()
        requestIDs[key] = id
        lock.unlock()
        return true
    }

    func resourceLoader(
        _ resourceLoader: AVAssetResourceLoader,
        didCancel loadingRequest: AVAssetResourceLoadingRequest
    ) {
        let key = ObjectIdentifier(loadingRequest)
        lock.lock()
        let id = requestIDs.removeValue(forKey: key)
        lock.unlock()
        if let id { coordinator.cancel(id) }
    }

    private func removeRequest(_ key: ObjectIdentifier) {
        lock.lock()
        requestIDs.removeValue(forKey: key)
        lock.unlock()
    }
}

/// Headless media playback state. Never auto-plays.
@MainActor @Observable
final class MediaPreviewModel {
    let file: FileKey
    let isVideo: Bool
    let localURL: URL?
    let fileSize: Int64
    private(set) var durationSeconds: Double?
    private(set) var player: AVPlayer?
    private(set) var hasUserStarted = false
    private(set) var isPlaying = false
    private(set) var isLoading = false
    private(set) var isOlderHelper = false
    private(set) var errorMessage: String?

    @ObservationIgnored private let service: any FilesService
    @ObservationIgnored private(set) var loader: RelayMediaResourceLoader?
    @ObservationIgnored private var statusObservation: NSKeyValueObservation?
    @ObservationIgnored private var durationObservation: NSKeyValueObservation?
    @ObservationIgnored private var metadataTask: Task<Void, Never>?

    init(
        file: FileKey,
        isVideo: Bool,
        service: any FilesService,
        localURL: URL? = nil,
        fileSize: Int64 = 0,
        durationSeconds: Double? = nil
    ) {
        self.file = file
        self.isVideo = isVideo
        self.service = service
        self.localURL = localURL
        self.fileSize = max(0, fileSize)
        self.durationSeconds = durationSeconds
        if localURL == nil && max(0, fileSize) > RawDownloadPolicy.hardCapBytes {
            self.errorMessage = Copy.Docs.previewTooLarge
        }
    }

    var isTooLargeRemote: Bool {
        localURL == nil && fileSize > RawDownloadPolicy.hardCapBytes
    }

    var metadataText: String {
        var parts: [String] = []
        if let durationSeconds, durationSeconds.isFinite, durationSeconds > 0 {
            parts.append(DurationFormatter.clock(seconds: durationSeconds))
        }
        if fileSize > 0 {
            parts.append(ArchivePreviewModel.formatBytes(fileSize))
        }
        return parts.joined(separator: "  ")
    }

    func loadLocalMetadataIfAvailable() {
        guard let localURL, durationSeconds == nil else { return }
        metadataTask?.cancel()
        metadataTask = Task { [weak self] in
            let asset = AVURLAsset(url: localURL)
            guard let loaded = try? await asset.load(.duration) else { return }
            let seconds = loaded.seconds
            guard !Task.isCancelled, seconds.isFinite, seconds > 0 else { return }
            self?.durationSeconds = seconds
        }
    }

    func startPlayback() {
        if isTooLargeRemote {
            errorMessage = Copy.Docs.previewTooLarge
            return
        }
        errorMessage = nil
        isOlderHelper = false
        hasUserStarted = true

        if let player {
            player.play()
            isPlaying = true
            return
        }

        let item: AVPlayerItem
        if let localURL {
            item = AVPlayerItem(url: localURL)
        } else {
            let ext = (file.path as NSString).pathExtension
            let asset = AVURLAsset(url: MediaRangePlanner.customURL(for: file.path))
            let newLoader = RelayMediaResourceLoader(
                file: file,
                service: service,
                knownSize: fileSize > 0 ? fileSize : nil,
                fileExtension: ext
            ) { [weak self] source, error in
                Task { @MainActor [weak self] in
                    self?.handleError(error, from: source)
                }
            }
            asset.resourceLoader.setDelegate(newLoader, queue: newLoader.queue)
            loader = newLoader
            item = AVPlayerItem(asset: asset)
        }

        isLoading = true
        statusObservation = item.observe(\.status, options: [.new]) { [weak self] observed, _ in
            Task { @MainActor [weak self] in
                guard let self, self.player?.currentItem === observed else { return }
                switch observed.status {
                case .readyToPlay:
                    self.isLoading = false
                case .failed:
                    self.tearDownPlayback()
                    if self.errorMessage == nil {
                        self.errorMessage = Copy.Docs.couldNotOpenFile
                    }
                default:
                    break
                }
            }
        }
        durationObservation = item.observe(\.duration, options: [.new]) { [weak self] observed, _ in
            let seconds = observed.duration.seconds
            guard seconds.isFinite, seconds > 0 else { return }
            Task { @MainActor [weak self] in
                guard let self, self.player?.currentItem === observed else { return }
                self.durationSeconds = seconds
            }
        }

        let newPlayer = AVPlayer(playerItem: item)
        player = newPlayer
        newPlayer.play()
        isPlaying = true
    }

    func stop() {
        metadataTask?.cancel()
        metadataTask = nil
        tearDownPlayback()
    }

    private func tearDownPlayback() {
        statusObservation?.invalidate()
        statusObservation = nil
        durationObservation?.invalidate()
        durationObservation = nil
        player?.pause()
        player?.replaceCurrentItem(with: nil)
        player = nil
        loader?.cancelAll()
        loader = nil
        isPlaying = false
        isLoading = false
    }

    func handleError(_ error: Error, from sourceLoader: RelayMediaResourceLoader) {
        guard loader === sourceLoader else { return }
        tearDownPlayback()
        isOlderHelper = PreviewError.isRouteMissing(error)
        errorMessage = PreviewError.message(for: error)
    }
}

/// Native `AVPlayer` preview that streams remote ranges on demand and never auto-plays.
struct MediaPreviewView: View {
    let file: FileKey
    let isVideo: Bool
    let service: any FilesService
    var localURL: URL?
    var fileSize: Int64 = 0
    var durationSeconds: Double?
    var onOpenOutside: (() -> Void)?

    @State private var model: MediaPreviewModel
    @State private var showsSpinner = false

    init(
        file: FileKey,
        isVideo: Bool,
        service: any FilesService,
        localURL: URL? = nil,
        fileSize: Int64 = 0,
        durationSeconds: Double? = nil,
        onOpenOutside: (() -> Void)? = nil
    ) {
        self.file = file
        self.isVideo = isVideo
        self.service = service
        self.localURL = localURL
        self.fileSize = fileSize
        self.durationSeconds = durationSeconds
        self.onOpenOutside = onOpenOutside
        _model = State(
            initialValue: MediaPreviewModel(
                file: file,
                isVideo: isVideo,
                service: service,
                localURL: localURL,
                fileSize: fileSize,
                durationSeconds: durationSeconds
            )
        )
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if let player = model.player, model.errorMessage == nil {
                VideoPlayer(player: player)
                    .frame(minHeight: isVideo ? 240 : 72, maxHeight: isVideo ? 460 : 96)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
            } else if !model.isTooLargeRemote && !model.isOlderHelper {
                idlePlaceholder
            }

            if let errorMessage = model.errorMessage {
                Text(errorMessage)
                    .type(Sized.note)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
            }

            HStack(spacing: 16) {
                if !model.metadataText.isEmpty {
                    Text(verbatim: model.metadataText)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                }
                if showsSpinner {
                    HStack(spacing: 6) {
                        OrbitRing(size: 12, dotSize: 3.5, lineWidth: 1.1)
                        Text(Copy.Docs.loadingPreview).type(Sized.note).foregroundStyle(HG.muted)
                    }
                }
                Spacer(minLength: 0)
                if let onOpenOutside {
                    Button(Copy.Docs.openInDefaultApp, .outside, action: onOpenOutside)
                        .plainButton(HG.accentText, isStrong: true)
                }
            }
        }
        .padding(Sized.side)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(HG.background)
        .onAppear { model.loadLocalMetadataIfAvailable() }
        .onDisappear { model.stop() }
        .task(id: model.isLoading) {
            guard model.isLoading else {
                showsSpinner = false
                return
            }
            try? await Task.sleep(for: .milliseconds(400))
            if !Task.isCancelled, model.isLoading { showsSpinner = true }
        }
    }

    private var idlePlaceholder: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(Copy.Docs.pressPlay)
                .type(Sized.row)
                .foregroundStyle(HG.muted)
            Button(Copy.Docs.play, .play) { model.startPlayback() }
                .mainButton(isFilled: false, size: .small)
        }
        .padding(16)
        .frame(maxWidth: .infinity, minHeight: isVideo ? 180 : 88, alignment: .leading)
        .background(HG.code)
        .overlay(alignment: .top) { Rule() }
        .overlay(alignment: .bottom) { Rule() }
    }
}
