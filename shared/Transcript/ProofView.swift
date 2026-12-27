import AVFoundation
import AVKit
import ImageIO
import SwiftUI

/// Pure display state for `ProofView`, keeping platform and privacy rules testable without a view.
struct ProofDisplayState: Equatable, Sendable {
    enum Kind: Equatable, Sendable {
        case empty
        case macOnly
        case loadingMetadata
        case comparison
        case single
        case recordingOnly
    }

    static let staleOpacity: Double = 0.55

    #if os(iOS)
    static let currentIsPhone = true
    #else
    static let currentIsPhone = false
    #endif

    let kind: Kind
    let beforeURL: String?
    let afterURL: String?
    let recordingURL: String?
    let isStale: Bool
    let hadSignIn: Bool
    let isPhone: Bool
    let capturedAt: String?

    var isEmpty: Bool { kind == .empty }
    var showsMacOnlyNotice: Bool { kind == .macOnly }
    var showsSignInWarning: Bool { hadSignIn && !isPhone && kind != .empty }
    var hasRecording: Bool { !showsMacOnlyNotice && recordingURL != nil }
    var shouldLoadMedia: Bool { !showsMacOnlyNotice && (beforeURL != nil || afterURL != nil || recordingURL != nil) }
    var contentOpacity: Double { isStale ? Self.staleOpacity : 1.0 }
    var staleText: String? { isStale && !showsMacOnlyNotice && kind != .empty ? Copy.Proof.stale : nil }

    var signInText: String? {
        if showsMacOnlyNotice { return Copy.Proof.macOnly }
        if showsSignInWarning { return Copy.Proof.signInWarn }
        return nil
    }

    var captureButtonTitle: String {
        isStale ? Copy.Proof.captureAgain : Copy.Proof.capture
    }

    init(
        proof: ProofSummary?,
        status: ProofStatus? = nil,
        checksHasProof: Bool = false,
        checksProofStale: Bool = false,
        isPhone: Bool = Self.currentIsPhone
    ) {
        self.isPhone = isPhone
        // Fail closed when WebSocket status reports sign-in or staleness ahead of cached CheckList metadata.
        let hadSignIn = (proof?.hadSignIn ?? false) || (status?.hadSignIn ?? false)
        self.hadSignIn = hadSignIn
        isStale = (proof?.isStale ?? false) || (status?.proofStale ?? false) || checksProofStale
        capturedAt = proof?.capturedAt

        if let proof {
            if proof.hasAnyArtifact {
                if isPhone && hadSignIn {
                    kind = .macOnly
                    beforeURL = nil
                    afterURL = nil
                    recordingURL = nil
                } else {
                    beforeURL = proof.beforeURL
                    afterURL = proof.afterURL
                    recordingURL = proof.recordingURL
                    if beforeURL != nil && afterURL != nil {
                        kind = .comparison
                    } else if beforeURL != nil || afterURL != nil {
                        kind = .single
                    } else {
                        kind = .recordingOnly
                    }
                }
            } else {
                kind = .empty
                beforeURL = nil
                afterURL = nil
                recordingURL = nil
            }
            return
        }

        beforeURL = nil
        afterURL = nil
        recordingURL = nil
        let hasProof = status?.hasProof ?? checksHasProof
        if hasProof && isPhone && hadSignIn {
            kind = .macOnly
        } else if hasProof {
            kind = .loadingMetadata
        } else {
            kind = .empty
        }
    }
}

/// Divider position state for the `Before` / `After` proof comparison slider.
struct ProofSliderState: Equatable, Sendable {
    static let defaultPosition: Double = 0.5
    static let step: Double = 0.05

    private(set) var position: Double

    var beforePercent: Int { Int((position * 100).rounded()) }
    var afterPercent: Int { 100 - beforePercent }
    var accessibilityValue: String {
        Copy.Proof.sliderValue(before: beforePercent, after: afterPercent)
    }

    init(position: Double = Self.defaultPosition) {
        self.position = Self.clamp(position)
    }

    mutating func set(_ value: Double) {
        position = Self.clamp(value)
    }

    mutating func stepForward() {
        let next = ((position + Self.step) * 100).rounded() / 100
        position = Self.clamp(next)
    }

    mutating func stepBackward() {
        let next = ((position - Self.step) * 100).rounded() / 100
        position = Self.clamp(next)
    }

    static func position(atX x: CGFloat, width: CGFloat) -> Double {
        SlideArea.place(x: x, width: width, inset: 0)
    }

    static func clamp(_ value: Double) -> Double {
        guard !value.isNaN else { return defaultPosition }
        return min(max(value, 0), 1)
    }
}

/// Validation, image downsampling, and owner-only temp file handling for proof artifacts.
enum ProofMedia {
    static let maxMediaBytes = 20 * 1024 * 1024
    static let maxBase64DataURLLength = ((maxMediaBytes + 2) / 3) * 4 + 256
    static let maxImagePixelEdge = 2048

    enum MediaError: Error, Equatable, Sendable {
        case invalidSize
        case invalidFormat
        case writeFailed
    }

    enum Source: Equatable, Sendable {
        case dataURL
        case remote
        case missingLoader
        case invalid
    }

    static func resolveImageSource(_ path: String, hasLoader: Bool) -> Source {
        if isImageDataURL(path) { return .dataURL }
        guard isValidArtifactPath(path) else { return .invalid }
        return hasLoader ? .remote : .missingLoader
    }

    static func resolveRecordingSource(_ path: String, hasLoader: Bool) -> Source {
        guard isValidArtifactPath(path) else { return .invalid }
        return hasLoader ? .remote : .missingLoader
    }

    /// Accepts only exact `/api/sessions/{id}/proof/{artifact_id}` paths without traversal or whitespace.
    static func isValidArtifactPath(_ raw: String) -> Bool {
        guard raw.hasPrefix("/"),
              !raw.hasPrefix("//"),
              !raw.contains("\\"),
              !raw.contains("?"),
              !raw.contains("#"),
              raw.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !raw.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return false
        }
        let segments = raw.dropFirst().split(separator: "/", omittingEmptySubsequences: false)
        guard segments.count == 5,
              segments[0] == "api",
              segments[1] == "sessions",
              segments[3] == "proof" else {
            return false
        }
        return isSafeSegment(String(segments[2])) && isSafeSegment(String(segments[4]))
    }

    static func isImageDataURL(_ raw: String) -> Bool {
        guard raw.utf8.count <= maxBase64DataURLLength,
              let comma = raw.firstIndex(of: ",") else {
            return false
        }
        let header = raw[..<comma].lowercased()
        guard header.hasPrefix("data:image/"), header.hasSuffix(";base64") else {
            return false
        }
        let afterPrefix = header.dropFirst("data:image/".count)
        guard let semicolon = afterPrefix.firstIndex(of: ";") else { return false }
        return !afterPrefix[..<semicolon].isEmpty
    }

    static func isMP4Data(_ data: Data) -> Bool {
        guard data.count >= 8 else { return false }
        let start = data.startIndex
        return data[data.index(start, offsetBy: 4)..<data.index(start, offsetBy: 8)] == Data("ftyp".utf8)
    }

    static func decodeImageDataURL(_ raw: String, maxPixelSize: Int = maxImagePixelEdge) -> PlatformImage? {
        guard isImageDataURL(raw), let comma = raw.firstIndex(of: ",") else { return nil }
        let base64 = String(raw[raw.index(after: comma)...])
        guard let data = Data(base64Encoded: base64, options: .ignoreUnknownCharacters) else { return nil }
        return decodeImage(from: data, maxPixelSize: maxPixelSize)
    }

    static func decodeImage(from data: Data, maxPixelSize: Int = maxImagePixelEdge) -> PlatformImage? {
        guard !data.isEmpty, data.count <= maxMediaBytes else { return nil }
        let sourceOptions: [CFString: Any] = [kCGImageSourceShouldCache: false]
        guard let source = CGImageSourceCreateWithData(data as CFData, sourceOptions as CFDictionary) else {
            return nil
        }
        let thumbOptions: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: max(1, maxPixelSize),
        ]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, thumbOptions as CFDictionary) else {
            return nil
        }
        return PlatformImage.make(image)
    }

    /// Writes proof recording bytes to a private `0600` temp file outside the project folder.
    static func writeTempRecording(_ data: Data, directory: URL = FileManager.default.temporaryDirectory) throws -> URL {
        guard !data.isEmpty, data.count <= maxMediaBytes else {
            throw MediaError.invalidSize
        }
        guard isMP4Data(data) else {
            throw MediaError.invalidFormat
        }
        let url = directory.appendingPathComponent("hg-proof-\(UUID().uuidString).mp4")
        let created = FileManager.default.createFile(
            atPath: url.path,
            contents: data,
            attributes: [.posixPermissions: NSNumber(value: 0o600)]
        )
        guard created else { throw MediaError.writeFailed }
        return url
    }

    private static func isSafeSegment(_ raw: String) -> Bool {
        guard let decoded = raw.removingPercentEncoding,
              !decoded.isEmpty,
              decoded != ".",
              decoded != "..",
              !decoded.contains("/"),
              !decoded.contains("\\"),
              !decoded.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return false
        }
        return true
    }
}

/// Wraps a sendable proof media fetcher so it passes cleanly across SwiftUI views.
struct ProofMediaLoader: Sendable {
    let fetch: @Sendable (String) async throws -> Data

    init(_ fetch: @escaping @Sendable (String) async throws -> Data) {
        self.fetch = fetch
    }
}

/// Before-and-after proof section for `ChecksView` and standalone route from Preview.
struct ProofView: View {
    let proof: ProofSummary?
    var status: ProofStatus? = nil
    var checksHasProof = false
    var checksProofStale = false
    var isStandalone = false
    var isUnsupported = false
    var isBusy = false
    var problem: String? = nil
    var isQuiet = false
    var loadMedia: ProofMediaLoader? = nil
    var onSaveBefore: (() -> Void)? = nil
    var onCapture: (() -> Void)? = nil

    @State private var slider = ProofSliderState()
    @State private var beforeImage: PlatformImage?
    @State private var afterImage: PlatformImage?
    @State private var beforeFailed = false
    @State private var afterFailed = false
    @State private var isLoadingImages = false
    @State private var imageLoadGeneration: UInt64 = 0

    private var display: ProofDisplayState {
        ProofDisplayState(
            proof: proof,
            status: status,
            checksHasProof: checksHasProof,
            checksProofStale: checksProofStale
        )
    }

    private var mediaKey: String {
        let state = display
        return [
            state.shouldLoadMedia ? "1" : "0",
            loadMedia != nil ? "1" : "0",
            state.beforeURL ?? "",
            state.afterURL ?? "",
        ].joined(separator: "|")
    }

    var body: some View {
        let state = display
        Group {
            if isStandalone {
                WorkPage {
                    VStack(alignment: .leading, spacing: 0) {
                        WorkHead(title: Copy.Proof.title, note: standaloneNote(state))
                        if !isUnsupported && !state.showsMacOnlyNotice {
                            standaloneBody(state)
                                .padding(.horizontal, Sized.side)
                                .padding(.top, 20)
                        }
                    }
                } foot: {
                    VStack(alignment: .leading, spacing: 12) {
                        if let problem { WorkProblem(text: problem) }
                        if !isUnsupported && !state.showsMacOnlyNotice {
                            buttons(state)
                        }
                    }
                }
            } else if !state.isEmpty {
                embeddedBody(state)
                    .padding(.horizontal, Sized.side)
            }
        }
        .task(id: mediaKey) {
            await loadImages(for: display)
        }
        .onChange(of: state.isEmpty) { _, empty in
            if empty { slider = ProofSliderState() }
        }
    }

    private func standaloneNote(_ state: ProofDisplayState) -> String? {
        if isUnsupported { return Copy.Preview.updateMac }
        if state.showsMacOnlyNotice { return Copy.Proof.macOnly }
        if state.isEmpty { return Copy.Proof.emptyNote }
        return state.capturedAt.flatMap {
            let formatted = TimestampFormatter.short($0)
            return formatted.isEmpty ? nil : formatted
        }
    }

    @ViewBuilder
    private func standaloneBody(_ state: ProofDisplayState) -> some View {
        if state.isEmpty {
            Text(Copy.Proof.empty)
                .type(Sized.row)
                .foregroundStyle(HG.muted)
        } else {
            content(state)
        }
    }

    private func embeddedBody(_ state: ProofDisplayState) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Rule()
            SectionLabel(Copy.Proof.title, trailing: state.capturedAt.flatMap {
                let formatted = TimestampFormatter.short($0)
                return formatted.isEmpty ? nil : formatted
            })
            if let problem { WorkProblem(text: problem) }
            content(state)
            buttons(state)
        }
    }

    @ViewBuilder
    private func content(_ state: ProofDisplayState) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if let staleText = state.staleText {
                Text(staleText)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let signInText = state.signInText {
                Text(signInText)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !state.showsMacOnlyNotice {
                media(state)
            }
        }
    }

    @ViewBuilder
    private func media(_ state: ProofDisplayState) -> some View {
        switch state.kind {
        case .empty, .macOnly:
            EmptyView()
        case .loadingMetadata:
            Text(Copy.Proof.loading)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
        case .comparison, .single:
            imageContent(state)
            if let recordingURL = state.recordingURL, state.hasRecording {
                ProofRecordingPlayer(sourcePath: recordingURL, isDimmed: state.isStale, loadMedia: loadMedia)
            }
        case .recordingOnly:
            if let recordingURL = state.recordingURL, state.hasRecording {
                ProofRecordingPlayer(sourcePath: recordingURL, isDimmed: state.isStale, loadMedia: loadMedia)
            }
        }
    }

    @ViewBuilder
    private func imageContent(_ state: ProofDisplayState) -> some View {
        if let beforeImage, let afterImage {
            ProofComparisonView(before: beforeImage, after: afterImage, slider: $slider, isDimmed: state.isStale)
        } else if let afterImage {
            VStack(alignment: .leading, spacing: 6) {
                ProofSingleImage(label: Copy.Proof.after, image: afterImage, isDimmed: state.isStale)
                if beforeFailed {
                    Text(Copy.Proof.loadFailed)
                        .type(Sized.note)
                        .foregroundStyle(HG.bad)
                }
            }
        } else if let beforeImage {
            VStack(alignment: .leading, spacing: 6) {
                ProofSingleImage(label: Copy.Proof.before, image: beforeImage, isDimmed: state.isStale)
                if afterFailed {
                    Text(Copy.Proof.loadFailed)
                        .type(Sized.note)
                        .foregroundStyle(HG.bad)
                }
            }
        } else if isLoadingImages {
            Text(Copy.Proof.loading)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
        } else if beforeFailed || afterFailed {
            Text(Copy.Proof.loadFailed)
                .type(Sized.note)
                .foregroundStyle(HG.bad)
        }
    }

    @ViewBuilder
    private func buttons(_ state: ProofDisplayState) -> some View {
        if onSaveBefore != nil || onCapture != nil {
            WorkButtons {
                if let onSaveBefore {
                    Button(Copy.Proof.saveBefore, action: onSaveBefore).disabled(isBusy)
                }
            } main: {
                if let onCapture {
                    Button(state.captureButtonTitle, action: onCapture)
                        .mainButton(isFilled: !isQuiet)
                        .disabled(isBusy)
                }
            }
        }
    }

    private func loadImages(for state: ProofDisplayState) async {
        imageLoadGeneration &+= 1
        let generation = imageLoadGeneration
        beforeImage = nil
        afterImage = nil
        beforeFailed = false
        afterFailed = false
        guard state.shouldLoadMedia, state.beforeURL != nil || state.afterURL != nil else {
            isLoadingImages = false
            return
        }
        isLoadingImages = true

        async let loadedBefore = loadImage(state.beforeURL)
        async let loadedAfter = loadImage(state.afterURL)
        let (beforeResult, afterResult) = await (loadedBefore, loadedAfter)
        guard !Task.isCancelled, imageLoadGeneration == generation else { return }
        beforeImage = beforeResult.image
        beforeFailed = beforeResult.failed
        afterImage = afterResult.image
        afterFailed = afterResult.failed
        isLoadingImages = false
    }

    private func loadImage(_ path: String?) async -> (image: PlatformImage?, failed: Bool) {
        guard let path else { return (nil, false) }
        switch ProofMedia.resolveImageSource(path, hasLoader: loadMedia != nil) {
        case .dataURL:
            let decoded = await Task.detached(priority: .userInitiated) {
                ProofMedia.decodeImageDataURL(path)
            }.value
            guard !Task.isCancelled else { return (nil, false) }
            return (decoded, decoded == nil)
        case .invalid, .missingLoader:
            return (nil, true)
        case .remote:
            break
        }
        guard let loadMedia else { return (nil, true) }
        do {
            let data = try await loadMedia.fetch(path)
            guard !Task.isCancelled else { return (nil, false) }
            let decoded = await Task.detached(priority: .userInitiated) {
                ProofMedia.decodeImage(from: data)
            }.value
            guard !Task.isCancelled else { return (nil, false) }
            return (decoded, decoded == nil)
        } catch {
            if error.isCancellation { return (nil, false) }
            return (nil, true)
        }
    }
}

private struct ProofComparisonView: View {
    let before: PlatformImage
    let after: PlatformImage
    @Binding var slider: ProofSliderState
    let isDimmed: Bool

    @State private var isDragging = false
    @State private var frameSize: CGSize = .zero

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Image(platformImage: after)
                .resizable()
                .scaledToFit()
                .frame(maxWidth: .infinity)
                .overlay(alignment: .leading) {
                    let hasSize = frameSize.width > 0 && frameSize.height > 0
                    let width = frameSize.width
                    let splitX = width * slider.position
                    ZStack(alignment: .leading) {
                        Image(platformImage: before)
                            .resizable()
                            .scaledToFit()
                            .frame(
                                width: hasSize ? frameSize.width : nil,
                                height: hasSize ? frameSize.height : nil
                            )
                            .frame(maxWidth: hasSize ? nil : .infinity, maxHeight: hasSize ? nil : .infinity)
                            .background(HG.code)
                            .mask(alignment: .leading) {
                                Rectangle()
                                    .frame(width: max(0, splitX))
                                    .frame(maxHeight: .infinity)
                            }
                        Rectangle()
                            .fill(isDragging ? HG.accent : HG.ink)
                            .frame(width: 1)
                            .frame(maxHeight: .infinity)
                            .offset(x: max(0, min(splitX, max(0, width - 1))))
                    }
                    .clipped()
                    .allowsHitTesting(false)
                }
                .overlay(alignment: .topLeading) { ProofCornerLabel(text: Copy.Proof.before) }
                .overlay(alignment: .topTrailing) { ProofCornerLabel(text: Copy.Proof.after) }
                .opacity(isDimmed ? ProofDisplayState.staleOpacity : 1)
                .overlay {
                    SlideArea(inset: 0, grip: .knob(slider.position)) { value in
                        isDragging = true
                        slider.set(value)
                    } onEnd: { _ in
                        isDragging = false
                    }
                }
                .background(HG.code)
                .clipShape(RoundedRectangle(cornerRadius: 8))
                .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
                .onGeometryChange(for: CGSize.self) { $0.size } action: { frameSize = $0 }
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(Copy.Proof.sliderLabel)
                .accessibilityValue(slider.accessibilityValue)
                .accessibilityAdjustableAction { direction in
                    switch direction {
                    case .increment: slider.stepForward()
                    case .decrement: slider.stepBackward()
                    @unknown default: break
                    }
                }
                #if os(macOS)
                .focusable(interactions: .activate)
                .onMoveCommand { direction in
                    switch direction {
                    case .left: slider.stepBackward()
                    case .right: slider.stepForward()
                    default: break
                    }
                }
                #endif

            ViewThatFits(in: .horizontal) {
                HStack(spacing: 12) {
                    beforeButton
                    Spacer(minLength: 0)
                    afterButton
                }
                VStack(alignment: .leading, spacing: 0) {
                    beforeButton
                    afterButton
                }
            }
        }
    }

    private var beforeButton: some View {
        let isSelected = slider.position >= 0.99
        return Button(Copy.Proof.before) { slider.set(1) }
            .buttonStyle(ProofStepButtonStyle(isSelected: isSelected))
            .accessibilityAddTraits(isSelected ? .isSelected : [])
    }

    private var afterButton: some View {
        let isSelected = slider.position <= 0.01
        return Button(Copy.Proof.after) { slider.set(0) }
            .buttonStyle(ProofStepButtonStyle(isSelected: isSelected))
            .accessibilityAddTraits(isSelected ? .isSelected : [])
    }
}

private struct ProofSingleImage: View {
    let label: String
    let image: PlatformImage
    let isDimmed: Bool

    var body: some View {
        Image(platformImage: image)
            .resizable()
            .scaledToFit()
            .frame(maxWidth: .infinity)
            .overlay(alignment: .topLeading) { ProofCornerLabel(text: label) }
            .opacity(isDimmed ? ProofDisplayState.staleOpacity : 1)
            .background(HG.code)
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(label)
    }
}

private struct ProofCornerLabel: View {
    let text: String

    var body: some View {
        Text(text)
            .type(.monoSmall)
            .foregroundStyle(HG.ink)
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(HG.background, in: RoundedRectangle(cornerRadius: 4))
            .padding(8)
            .accessibilityHidden(true)
    }
}

private struct ProofStepButtonStyle: ButtonStyle {
    let isSelected: Bool

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .type(Sized.note)
            .foregroundStyle(isSelected ? HG.ink : HG.muted)
            .frame(minWidth: 44, minHeight: 44)
            .contentShape(Rectangle())
            .opacity(configuration.isPressed ? 0.55 : 1)
    }
}

private struct ProofRecordingPlayer: View {
    let sourcePath: String
    let isDimmed: Bool
    let loadMedia: ProofMediaLoader?

    @State private var player: AVPlayer?
    @State private var tempURL: URL?
    @State private var statusObservation: NSKeyValueObservation?
    @State private var failed = false
    @State private var isLoading = false
    @State private var loadGeneration: UInt64 = 0

    private var taskKey: String {
        "\(sourcePath)|\(loadMedia != nil ? "1" : "0")"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if player != nil || failed || isLoading {
                Text(Copy.Proof.recording)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .accessibilityAddTraits(.isHeader)
            }
            if let player {
                VideoPlayer(player: player)
                    .frame(maxWidth: .infinity, minHeight: 180, maxHeight: 320)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                    .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
                    .opacity(isDimmed ? ProofDisplayState.staleOpacity : 1)
            } else if failed {
                Text(Copy.Proof.loadFailed)
                    .type(Sized.note)
                    .foregroundStyle(HG.bad)
            } else if isLoading {
                Text(Copy.Proof.loading)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
            }
        }
        .task(id: taskKey) { await load() }
        .onDisappear { cleanup() }
    }

    private func load() async {
        cleanup()
        let generation = loadGeneration
        failed = false
        switch ProofMedia.resolveRecordingSource(sourcePath, hasLoader: loadMedia != nil) {
        case .invalid, .missingLoader, .dataURL:
            failed = true
            return
        case .remote:
            break
        }
        guard let loadMedia else {
            failed = true
            return
        }
        isLoading = true
        do {
            let data = try await loadMedia.fetch(sourcePath)
            guard !Task.isCancelled, loadGeneration == generation else { return }
            let url = try await Task.detached(priority: .userInitiated) {
                try ProofMedia.writeTempRecording(data)
            }.value
            guard !Task.isCancelled, loadGeneration == generation else {
                try? FileManager.default.removeItem(at: url)
                return
            }
            isLoading = false
            let item = AVPlayerItem(url: url)
            let newPlayer = AVPlayer(playerItem: item)
            tempURL = url
            player = newPlayer
            let expectedURL = url
            statusObservation = item.observe(\.status, options: [.initial, .new]) { observed, _ in
                guard observed.status == .failed else { return }
                Task { @MainActor in
                    guard tempURL == expectedURL else { return }
                    failed = true
                    cleanup()
                }
            }
        } catch {
            guard !Task.isCancelled, loadGeneration == generation else { return }
            isLoading = false
            if !error.isCancellation { failed = true }
        }
    }

    private func cleanup() {
        loadGeneration &+= 1
        isLoading = false
        statusObservation?.invalidate()
        statusObservation = nil
        player?.pause()
        player = nil
        if let tempURL {
            try? FileManager.default.removeItem(at: tempURL)
            self.tempURL = nil
        }
    }
}
