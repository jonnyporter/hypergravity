import SwiftUI
import UIKit

/// A picture of a window: fetched when it is looked at, held in memory only, never written.
/// What would be pressed is marked in it, and a tap opens it large.
struct ComputerPictureView: View {
    let name: String
    var frame: CGRect?
    var maxHeight: CGFloat = 320
    let load: (String) async -> Data?

    @State private var image: UIImage?
    @State private var isMissing = false
    @State private var isLarge = false

    var body: some View {
        Group {
            if let image {
                Button { isLarge = true } label: {
                    Image(uiImage: image).resizable().scaledToFit()
                        .frame(maxWidth: .infinity, maxHeight: maxHeight, alignment: .leading)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(frame == nil ? Copy.Computer.pictureOfWindow : Copy.Computer.pictureMarked)
                .accessibilityHint(Copy.Computer.larger)
            } else if isMissing {
                Text(Copy.Computer.noPicture).type(.label).foregroundStyle(HG.muted)
            } else {
                StatusMark(kind: .working, size: 14)
            }
        }
        .task(id: name) {
            image = nil
            isMissing = false
            let data = await load(name)
            guard !Task.isCancelled else { return }
            image = data.flatMap(UIImage.init(data:)).map { Self.marked($0, frame) }
            isMissing = image == nil
        }
        .fullScreenCover(isPresented: $isLarge) {
            if let image { LargePicture(image: image) }
        }
    }

    private static func marked(_ image: UIImage, _ frame: CGRect?) -> UIImage {
        guard let frame else { return image }
        let size = image.size
        let place = CGRect(x: frame.minX * size.width, y: frame.minY * size.height,
                           width: frame.width * size.width, height: frame.height * size.height)
        let format = UIGraphicsImageRendererFormat()
        format.scale = image.scale
        return UIGraphicsImageRenderer(size: size, format: format).image { context in
            image.draw(at: .zero)
            context.cgContext.setStrokeColor(UIColor(HG.accent).cgColor)
            context.cgContext.setLineWidth(max(3, size.width / 200))
            context.cgContext.stroke(place.insetBy(dx: -4, dy: -4))
        }
    }
}

private struct LargePicture: View {
    let image: UIImage
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .trailing, spacing: 0) {
            Button(Copy.Computer.close) { dismiss() }
                .buttonStyle(.quiet(HG.accentText, .body))
                .padding(.horizontal, Space.side)
            Pinched(image: image)
                .accessibilityLabel(Copy.Computer.pictureOfWindow)
        }
        .background(HG.background)
        .hiddenInPictures(true)
    }
}

/// Larger with two fingers.
private struct Pinched: UIViewRepresentable {
    let image: UIImage

    func makeUIView(context: Context) -> UIScrollView {
        let scroll = UIScrollView()
        let picture = UIImageView(image: image)
        picture.contentMode = .scaleAspectFit
        picture.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        scroll.addSubview(picture)
        scroll.delegate = context.coordinator
        scroll.maximumZoomScale = 6
        return scroll
    }

    func updateUIView(_ scroll: UIScrollView, context: Context) {
        if scroll.zoomScale == 1 { scroll.subviews.first { $0 is UIImageView }?.frame = scroll.bounds }
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    final class Coordinator: NSObject, UIScrollViewDelegate {
        func viewForZooming(in scroll: UIScrollView) -> UIView? { scroll.subviews.first { $0 is UIImageView } }
    }
}

/// A question about work in another app: all that would happen, then what can be said to it.
struct ComputerCard: View {
    let question: ComputerQuestion
    let load: (String) async -> Data?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(verbatim: question.title).type(.headline).foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
            if !question.text.isEmpty { words(question.text) }
            if !question.window.isEmpty { words(question.window) }
            if let picture = question.picture {
                ComputerPictureView(name: picture, frame: question.frame, load: load).id(picture)
            }
            ForEach(Array(question.lines.enumerated()), id: \.offset) { _, line in
                VStack(alignment: .leading, spacing: 2) {
                    if !line.name.isEmpty { Text(verbatim: line.name).type(.label).foregroundStyle(HG.muted) }
                    Text(verbatim: line.value).type(.monoSmall).foregroundStyle(HG.ink)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if let read = question.read {
                VStack(alignment: .leading, spacing: 8) {
                    Text(Copy.Computer.readLabel).type(.label).foregroundStyle(HG.muted)
                    words(read)
                    ForEach(Array(question.readTexts.enumerated()), id: \.offset) { _, quote in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(verbatim: quote.source).type(.label).foregroundStyle(HG.muted)
                            Text(verbatim: quote.text).type(.small).foregroundStyle(HG.ink)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(.leading, 10)
                        .overlay(alignment: .leading) { HG.rule.frame(width: 1) }
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, Space.side)
    }

    private func words(_ text: String) -> some View {
        Text(verbatim: text).type(.small).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
    }
}

/// The buttons of one question. They wake a moment after they appear, so nothing is under a finger.
struct ComputerChoices: View {
    let question: ComputerQuestion
    let isSending: Bool
    let onDecide: (ApprovalDecision) -> Void
    @State private var isArmed = false

    var body: some View {
        VStack(spacing: 10) {
            ForEach(question.choices) { choice in
                Button(choice.words) { onDecide(choice.decision) }
                    .buttonStyle(.pill(choice.isFilled ? .filled : .outlined))
                    .disabled(!isArmed || isSending)
            }
        }
        .task {
            try? await Task.sleep(for: ApprovalGuard.delay)
            if !Task.isCancelled { isArmed = true }
        }
    }
}

/// The steps in apps that belong to some work of the conversation, each with its small picture.
struct ComputerStepsList: View {
    let steps: [ComputerStep]
    /// Names of pictures that have arrived since, so one that was not there is asked for again.
    let arrived: Set<String>
    let load: (String) async -> Data?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(steps) { step in
                VStack(alignment: .leading, spacing: 4) {
                    Text(verbatim: step.line).type(.small).foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                    if let name = step.pictures.best {
                        ComputerPictureView(name: name, maxHeight: 90, load: load)
                            .id("\(name) \(arrived.contains(name))")
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
