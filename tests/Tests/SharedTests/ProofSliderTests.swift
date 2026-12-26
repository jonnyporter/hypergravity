import CoreGraphics
import Foundation
import ImageIO
import Testing
import UniformTypeIdentifiers
@testable import Shared

struct ProofSliderTests {
    // MARK: - Proof display states

    @Test func emptyAndOlderHelperStatesProduceNoProof() {
        let missing = ProofDisplayState(proof: nil, status: nil, isPhone: false)
        #expect(missing.isEmpty)
        #expect(missing.kind == .empty)
        #expect(!missing.shouldLoadMedia)
        #expect(!missing.showsMacOnlyNotice)
        #expect(missing.staleText == nil)
        #expect(missing.signInText == nil)
        #expect(missing.contentOpacity == 1.0)
        #expect(missing.captureButtonTitle == Copy.Proof.capture)

        let emptySummary = ProofDisplayState(proof: ProofSummary(), isPhone: true)
        #expect(emptySummary.isEmpty)
        #expect(!emptySummary.shouldLoadMedia)
    }

    @Test func loadingMetadataUsesStatusAndChecksFallbacks() {
        let fromStatus = ProofDisplayState(
            proof: nil,
            status: ProofStatus(hasProof: true, proofStale: true, hadSignIn: false),
            isPhone: false
        )
        #expect(fromStatus.kind == .loadingMetadata)
        #expect(fromStatus.isStale)
        #expect(fromStatus.staleText == Copy.Proof.stale)
        #expect(fromStatus.contentOpacity == ProofDisplayState.staleOpacity)
        #expect(fromStatus.captureButtonTitle == Copy.Proof.captureAgain)

        let fromChecks = ProofDisplayState(
            proof: nil,
            status: nil,
            checksHasProof: true,
            checksProofStale: false,
            isPhone: false
        )
        #expect(fromChecks.kind == .loadingMetadata)
        #expect(!fromChecks.isStale)
        #expect(fromChecks.contentOpacity == 1.0)
    }

    @Test func comparisonSingleAndRecordingModes() {
        let pair = ProofSummary(
            beforeURL: "/api/sessions/s1/proof/p_before",
            afterURL: "/api/sessions/s1/proof/p_after",
            recordingURL: "/api/sessions/s1/proof/p_rec",
            isStale: false,
            hadSignIn: false
        )
        let comparison = ProofDisplayState(proof: pair, isPhone: true)
        #expect(comparison.kind == .comparison)
        #expect(comparison.hasRecording)
        #expect(comparison.shouldLoadMedia)
        #expect(!comparison.showsMacOnlyNotice)
        #expect(comparison.contentOpacity == 1.0)

        let afterOnly = ProofSummary(afterURL: "/api/sessions/s1/proof/p_after", isStale: true)
        let singleAfter = ProofDisplayState(
            proof: afterOnly,
            status: ProofStatus(hasProof: true, proofStale: false),
            isPhone: false
        )
        #expect(singleAfter.kind == .single)
        #expect(singleAfter.isStale)
        #expect(singleAfter.staleText == Copy.Proof.stale)
        #expect(singleAfter.contentOpacity == ProofDisplayState.staleOpacity)

        let newerStatusFailsClosed = ProofDisplayState(
            proof: ProofSummary(beforeURL: "/api/sessions/s1/proof/p_before", isStale: false, hadSignIn: false),
            status: ProofStatus(hasProof: true, proofStale: true, hadSignIn: true),
            checksHasProof: true,
            checksProofStale: false,
            isPhone: false
        )
        #expect(newerStatusFailsClosed.kind == .single)
        #expect(newerStatusFailsClosed.isStale)
        #expect(newerStatusFailsClosed.hadSignIn)
        #expect(newerStatusFailsClosed.staleText == Copy.Proof.stale)
        #expect(newerStatusFailsClosed.signInText == Copy.Proof.signInWarn)
        #expect(newerStatusFailsClosed.contentOpacity == ProofDisplayState.staleOpacity)

        let phoneStatusFailsClosed = ProofDisplayState(
            proof: ProofSummary(
                beforeURL: "/api/sessions/s1/proof/p_before",
                afterURL: "/api/sessions/s1/proof/p_after",
                isStale: false,
                hadSignIn: false
            ),
            status: ProofStatus(hasProof: true, proofStale: true, hadSignIn: true),
            isPhone: true
        )
        #expect(phoneStatusFailsClosed.kind == .macOnly)
        #expect(phoneStatusFailsClosed.showsMacOnlyNotice)
        #expect(!phoneStatusFailsClosed.shouldLoadMedia)
        #expect(phoneStatusFailsClosed.beforeURL == nil)
        #expect(phoneStatusFailsClosed.afterURL == nil)
        #expect(phoneStatusFailsClosed.signInText == Copy.Proof.macOnly)

        let checksStaleFailsClosed = ProofDisplayState(
            proof: ProofSummary(beforeURL: "/api/sessions/s1/proof/p_before", isStale: false),
            checksHasProof: true,
            checksProofStale: true,
            isPhone: false
        )
        #expect(checksStaleFailsClosed.isStale)
        #expect(checksStaleFailsClosed.contentOpacity == ProofDisplayState.staleOpacity)

        let recordingOnly = ProofDisplayState(
            proof: ProofSummary(recordingURL: "/api/sessions/s1/proof/p_rec"),
            isPhone: false
        )
        #expect(recordingOnly.kind == .recordingOnly)
        #expect(recordingOnly.hasRecording)
        #expect(recordingOnly.shouldLoadMedia)
    }

    @Test func signedInProofsStayMacOnlyOnPhoneAndWarnOnMac() {
        let secretProof = ProofSummary(
            beforeURL: "/api/sessions/s1/proof/p_before",
            afterURL: "/api/sessions/s1/proof/p_after",
            recordingURL: "/api/sessions/s1/proof/p_rec",
            isStale: true,
            hadSignIn: true
        )

        let phone = ProofDisplayState(proof: secretProof, isPhone: true)
        #expect(phone.kind == .macOnly)
        #expect(phone.showsMacOnlyNotice)
        #expect(!phone.shouldLoadMedia)
        #expect(!phone.hasRecording)
        #expect(phone.beforeURL == nil)
        #expect(phone.afterURL == nil)
        #expect(phone.recordingURL == nil)
        #expect(phone.signInText == Copy.Proof.macOnly)
        #expect(phone.staleText == nil)

        let phoneFromStatus = ProofDisplayState(
            proof: nil,
            status: ProofStatus(hasProof: true, proofStale: false, hadSignIn: true),
            isPhone: true
        )
        #expect(phoneFromStatus.kind == .macOnly)
        #expect(!phoneFromStatus.shouldLoadMedia)
        #expect(phoneFromStatus.signInText == Copy.Proof.macOnly)

        let mac = ProofDisplayState(proof: secretProof, isPhone: false)
        #expect(mac.kind == .comparison)
        #expect(!mac.showsMacOnlyNotice)
        #expect(mac.showsSignInWarning)
        #expect(mac.shouldLoadMedia)
        #expect(mac.hasRecording)
        #expect(mac.signInText == Copy.Proof.signInWarn)
        #expect(mac.staleText == Copy.Proof.stale)
        #expect(mac.contentOpacity == ProofDisplayState.staleOpacity)
    }

    // MARK: - Slider math

    @Test func proofSliderClampsStepsAndMapsCoordinates() {
        var slider = ProofSliderState()
        #expect(slider.position == 0.5)
        #expect(slider.beforePercent == 50)
        #expect(slider.afterPercent == 50)
        #expect(slider.accessibilityValue == "50% Before, 50% After")

        slider.stepForward()
        #expect(slider.position == 0.55)
        #expect(slider.accessibilityValue == "55% Before, 45% After")

        slider.stepBackward()
        slider.stepBackward()
        #expect(slider.position == 0.45)

        for _ in 0..<25 { slider.stepForward() }
        #expect(slider.position == 1.0)
        #expect(slider.accessibilityValue == "100% Before, 0% After")

        for _ in 0..<25 { slider.stepBackward() }
        #expect(slider.position == 0.0)
        #expect(slider.accessibilityValue == "0% Before, 100% After")

        #expect(ProofSliderState.clamp(-0.4) == 0.0)
        #expect(ProofSliderState.clamp(1.7) == 1.0)
        #expect(ProofSliderState.clamp(.nan) == 0.5)
        #expect(ProofSliderState.clamp(.infinity) == 1.0)
        #expect(ProofSliderState.clamp(-.infinity) == 0.0)

        #expect(ProofSliderState.position(atX: 0, width: 200) == 0.0)
        #expect(ProofSliderState.position(atX: 100, width: 200) == 0.5)
        #expect(ProofSliderState.position(atX: 250, width: 200) == 1.0)
        #expect(ProofSliderState.position(atX: -10, width: 200) == 0.0)
        #expect(ProofSliderState.position(atX: 40, width: 0) == 0.0)
    }

    // MARK: - Media validation and private temp recordings

    @Test func proofMediaValidatesArtifactPathsAndRejectsTraversal() {
        #expect(ProofMedia.isValidArtifactPath("/api/sessions/s1/proof/p_before"))
        #expect(ProofMedia.isValidArtifactPath("/api/sessions/s%201/proof/p_rec"))
        #expect(!ProofMedia.isValidArtifactPath(""))
        #expect(!ProofMedia.isValidArtifactPath("https://evil.example/api/sessions/s1/proof/p1"))
        #expect(!ProofMedia.isValidArtifactPath("file:///etc/passwd"))
        #expect(!ProofMedia.isValidArtifactPath("//api/sessions/s1/proof/p1"))
        #expect(!ProofMedia.isValidArtifactPath("/api/sessions/../proof/p1"))
        #expect(!ProofMedia.isValidArtifactPath("/api/sessions/s1/proof/%2e%2e"))
        #expect(!ProofMedia.isValidArtifactPath("/api/sessions/s1/proof/a%2fb"))
        #expect(!ProofMedia.isValidArtifactPath("/api/sessions/s1/proof/a%5cb"))
        #expect(!ProofMedia.isValidArtifactPath("/api/sessions/s1/proof/a\\b"))
        #expect(!ProofMedia.isValidArtifactPath("/api/sessions/s1/proof/p1?token=x"))
        #expect(!ProofMedia.isValidArtifactPath("/api/sessions/s1/proof/p1#top"))
        #expect(!ProofMedia.isValidArtifactPath("/api/sessions/s1/proof/p1/extra"))
        #expect(!ProofMedia.isValidArtifactPath("/api/sessions/s1/checks"))
        #expect(!ProofMedia.isValidArtifactPath("/api/sessions/s1/proof/p1\n"))
    }

    @Test func proofMediaWritesPrivateTempRecordingAndDecodesImages() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("hg-proof-test-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }

        #expect(throws: ProofMedia.MediaError.invalidSize) {
            try ProofMedia.writeTempRecording(Data(), directory: dir)
        }
        #expect(throws: ProofMedia.MediaError.invalidSize) {
            try ProofMedia.writeTempRecording(Data(count: ProofMedia.maxMediaBytes + 1), directory: dir)
        }
        #expect(throws: ProofMedia.MediaError.invalidFormat) {
            try ProofMedia.writeTempRecording(Data("<html>error</html>".utf8), directory: dir)
        }
        #expect(ProofMedia.resolveImageSource("/api/sessions/s1/proof/p_before", hasLoader: false) == .missingLoader)
        #expect(ProofMedia.resolveImageSource("/api/sessions/s1/proof/p_before", hasLoader: true) == .remote)
        #expect(ProofMedia.resolveImageSource("data:image/png;base64,AA==", hasLoader: false) == .dataURL)
        #expect(ProofMedia.resolveImageSource("https://evil.example/a.png", hasLoader: true) == .invalid)
        #expect(ProofMedia.resolveRecordingSource("/api/sessions/s1/proof/p_rec", hasLoader: false) == .missingLoader)
        #expect(ProofMedia.resolveRecordingSource("/api/sessions/s1/proof/p_rec", hasLoader: true) == .remote)
        #expect(ProofMedia.resolveRecordingSource("data:image/png;base64,AA==", hasLoader: true) == .invalid)

        let sample = Data([0x00, 0x00, 0x00, 0x18, 0x66, 0x74, 0x79, 0x70])
        let sliced = Data([0xFF, 0xEE] + sample).dropFirst(2)
        #expect(ProofMedia.isMP4Data(sample))
        #expect(ProofMedia.isMP4Data(sliced))
        let tempURL = try ProofMedia.writeTempRecording(sample, directory: dir)
        let attrs = try FileManager.default.attributesOfItem(atPath: tempURL.path)
        let perms = (attrs[.posixPermissions] as? NSNumber)?.intValue
        #expect(perms == 0o600)
        #expect(try Data(contentsOf: tempURL) == sample)

        let png = try makeTestPNG()
        #expect(ProofMedia.decodeImage(from: png) != nil)
        #expect(ProofMedia.decodeImage(from: Data("not-an-image".utf8)) == nil)

        let dataURL = "data:image/png;base64,\(png.base64EncodedString())"
        #expect(ProofMedia.isImageDataURL(dataURL))
        #expect(ProofMedia.decodeImageDataURL(dataURL) != nil)
        #expect(ProofMedia.isImageDataURL("data:image/png;charset=utf-8;base64,\(png.base64EncodedString())"))
        #expect(!ProofMedia.isImageDataURL("data:image/svg+xml,<svg></svg>"))
        #expect(!ProofMedia.isImageDataURL("data:image/png,rawbytes"))
        #expect(!ProofMedia.isImageDataURL("data:image/;base64,AA=="))
        #expect(!ProofMedia.isImageDataURL("https://evil.example/pic.png"))
        #expect(!ProofMedia.isImageDataURL("data:text/plain;base64,SGVsbG8="))
        let oversized = "data:image/png;base64," + String(repeating: "A", count: ProofMedia.maxBase64DataURLLength)
        #expect(!ProofMedia.isImageDataURL(oversized))
        #expect(ProofMedia.decodeImageDataURL(oversized) == nil)
    }

    // MARK: - PinLineModel and PinGroupModel

    @Test func pinLineSplitsClickableSourceAndBuildsFileSpotURL() throws {
        let pin = PreviewPin(
            id: "pin_4a",
            kind: .dom,
            label: "The button Save, Checkout.tsx:41",
            sourceFile: "src/Checkout.tsx",
            sourceLine: 41,
            imageDataURL: "data:image/png;base64,AA=="
        )
        let model = PinLineModel(pin)
        #expect(!model.isFallback)
        #expect(model.leadText == "The button Save")
        #expect(model.separator == ", ")
        #expect(model.sourceLabel == "Checkout.tsx:41")
        #expect(model.spot == FileSpot(path: "src/Checkout.tsx", line: 41))
        #expect(model.imageDataURL == "data:image/png;base64,AA==")

        let linked = model.attributed(linked: true)
        let links = linked.runs.compactMap(\.link)
        #expect(links.count == 1)
        let decodedSpot = try #require(FileSpot(links[0]))
        #expect(decodedSpot == FileSpot(path: "src/Checkout.tsx", line: 41))

        let unlinked = model.attributed(linked: false)
        #expect(unlinked.runs.compactMap(\.link).isEmpty)
    }

    @Test func pinLineHandlesSeparateSourceLabelAndExactSourceLabel() {
        let separate = PreviewPin(
            id: "pin_sep",
            label: "Save button",
            sourceFile: "src/Checkout.tsx",
            sourceLine: 41
        )
        let separateModel = PinLineModel(separate)
        #expect(separateModel.leadText == "Save button")
        #expect(separateModel.sourceLabel == "Checkout.tsx:41")
        #expect(separateModel.fullLabel == "Save button, Checkout.tsx:41")
        #expect(separateModel.compactLabel == "Save button, Checkout.tsx:41")

        let exact = PreviewPin(
            id: "pin_exact",
            label: "Checkout.tsx:41",
            sourceFile: "src/Checkout.tsx",
            sourceLine: 41
        )
        let exactModel = PinLineModel(exact)
        #expect(exactModel.leadText.isEmpty)
        #expect(exactModel.separator.isEmpty)
        #expect(exactModel.sourceLabel == "Checkout.tsx:41")
        #expect(exactModel.spot == FileSpot(path: "src/Checkout.tsx", line: 41))
    }

    @Test func pinLineTruncatesLongLabelsAndHandlesFallbacksSafely() {
        let longLabel = PreviewPin(
            id: "pin_long",
            label: "The button with an extremely long accessible label inside the checkout footer, Checkout.tsx:41",
            sourceFile: "src/Checkout.tsx",
            sourceLine: 41
        )
        let longModel = PinLineModel(longLabel)
        #expect(longModel.compactLabel.count <= PreviewPin.maxLabelLength)
        #expect(longModel.compactLabel.hasSuffix(", Checkout.tsx:41"))
        #expect(longModel.sourceLabel == "Checkout.tsx:41")
        #expect(longModel.fullLabel == longLabel.label)

        let longFile = "src/AVeryLongComponentNameThatExceedsTheSixtyCharacterLimitByQuiteALot.tsx"
        let longFilePin = PreviewPin(id: "pin_file", label: "Save", sourceFile: longFile, sourceLine: 12)
        let longFileModel = PinLineModel(longFilePin)
        #expect(longFileModel.sourceLabel == "AVeryLongComponentNameThatExceedsTheSixtyCharacterLimitByQuiteALot.tsx:12")
        #expect(longFileModel.spot == FileSpot(path: longFile, line: 12))

        let fallback = PreviewPin(
            id: "pin_fb",
            kind: .simulator,
            label: "",
            role: "button",
            text: "Save",
            rect: [10, 20, 96, 44],
            imageDataURL: "https://evil.example/crop.png"
        )
        let fallbackModel = PinLineModel(fallback)
        #expect(fallbackModel.isFallback)
        #expect(fallbackModel.leadText == "The button “Save”, 96 by 44")
        #expect(fallbackModel.sourceLabel == nil)
        #expect(fallbackModel.spot == nil)
        #expect(fallbackModel.imageDataURL == nil)

        let bare = PreviewPin(id: "pin_bare", kind: .simulator, label: "")
        let bareModel = PinLineModel(bare)
        #expect(bareModel.isFallback)
        #expect(bareModel.leadText == "element")
        #expect(bareModel.spot == nil)

        let controlPath = PreviewPin(id: "pin_ctrl", label: "Save", sourceFile: "src/Check\nout.tsx", sourceLine: 4)
        let controlModel = PinLineModel(controlPath)
        #expect(controlModel.spot == nil)
        #expect(controlModel.sourceLabel == nil)

        let svgPin = PreviewPin(id: "pin_svg", label: "Icon", imageDataURL: "data:image/svg+xml,<svg></svg>")
        #expect(PinLineModel(svgPin).imageDataURL == nil)
    }

    @Test func pinGroupCapsDisplayedPinsAtEight() {
        let pins = (1...10).map { PreviewPin(id: "pin_\($0)", label: "Item \($0)") }
        let group = PinGroupModel(pins: pins)
        #expect(group.visible.count == PreviewPin.maxPerMessage)
        #expect(group.hiddenCount == 2)
        #expect(group.visible.last?.id == "pin_8")
        #expect(PinGroupModel(pins: []).isEmpty)

        let afterRemoval = PinGroupModel(pins: Array(pins.dropFirst()))
        #expect(afterRemoval.items.first?.id == "pin_2")

        let duplicates = [
            PreviewPin(id: "a", label: "First"),
            PreviewPin(id: "a", label: "Second"),
            PreviewPin(id: "a#1", label: "Third"),
        ]
        let dupGroup = PinGroupModel(pins: duplicates)
        #expect(dupGroup.items.map(\.id) == ["a", "a#1", "a#1#1"])
    }

    // MARK: - Copy hygiene

    @Test func proofCopyUsesNoGitWordsOrEmDashes() {
        let strings = [
            Copy.Proof.title,
            Copy.Proof.before,
            Copy.Proof.after,
            Copy.Proof.capture,
            Copy.Proof.saveBefore,
            Copy.Proof.stale,
            Copy.Proof.captureAgain,
            Copy.Proof.signInWarn,
            Copy.Proof.macOnly,
            Copy.Proof.sliderLabel,
            Copy.Proof.empty,
            Copy.Proof.emptyNote,
            Copy.Proof.loading,
            Copy.Proof.loadFailed,
            Copy.Proof.recording,
            Copy.Proof.sliderValue(before: 50, after: 50),
        ]
        let forbidden = ["git", "branch", "commit", "repo", "repository", "worktree", "head", "merge", "stash", "hunk"]
        for text in strings {
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
            let words = Set(text.lowercased().split(whereSeparator: { !$0.isLetter }).map(String.init))
            for word in forbidden {
                #expect(!words.contains(word))
            }
        }
    }

    private func makeTestPNG() throws -> Data {
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        guard let context = CGContext(
            data: nil,
            width: 2,
            height: 2,
            bitsPerComponent: 8,
            bytesPerRow: 0,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else {
            throw ProofMedia.MediaError.writeFailed
        }
        context.setFillColor(red: 0.4, green: 0.5, blue: 0.9, alpha: 1.0)
        context.fill(CGRect(x: 0, y: 0, width: 2, height: 2))
        guard let image = context.makeImage() else {
            throw ProofMedia.MediaError.writeFailed
        }
        let data = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(data, UTType.png.identifier as CFString, 1, nil) else {
            throw ProofMedia.MediaError.writeFailed
        }
        CGImageDestinationAddImage(dest, image, nil)
        guard CGImageDestinationFinalize(dest) else {
            throw ProofMedia.MediaError.writeFailed
        }
        return data as Data
    }
}
