import SwiftUI
import UIKit

/// Hands a file of the Mac to any other app on the phone. It comes over first, and another tap stops that.
struct ShareFileButton: View {
    let file: FileKey
    var size: Int64?
    let service: any FilesService
    /// Said where there is room for it.
    @Binding var problem: String?

    /// The file as it lies on the phone while it is being shared, under its own name.
    private struct Copied: Identifiable {
        let url: URL
        var id: URL { url }
    }

    @State private var getting: Task<Void, Never>?
    @State private var share: Double?
    @State private var copied: Copied?

    var body: some View {
        Button(action: tapped) {
            Group {
                if getting == nil {
                    IconView(.share, size: Sized.icon)
                } else if let share {
                    Text(verbatim: percent(share)).type(.label).monospacedDigit()
                } else {
                    StatusMark(kind: .working, size: 18)
                }
            }
            .frame(minWidth: 44, minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .foregroundStyle(HG.muted)
        .accessibilityLabel(getting == nil ? Copy.Made.share(file.name) : Copy.Made.getting(percent(share ?? 0)))
        .sheet(item: $copied, onDismiss: { copied = nil }) { copied in
            SystemShare(url: copied.url)
                .presentationDetents([.medium, .large])
                .onDisappear { try? FileManager.default.removeItem(at: copied.url.deletingLastPathComponent()) }
        }
        .onDisappear { getting?.cancel() }
    }

    private func percent(_ share: Double) -> String { share.formatted(.percent.precision(.fractionLength(0))) }

    private func tapped() {
        if let getting {
            getting.cancel()
            self.getting = nil
            return
        }
        (share, problem) = (nil, nil)
        getting = Task {
            do {
                let raw = try await service.downloadRaw(file, expectedSize: size) { done, total in
                    // A small one is here before anybody could read a number.
                    guard let total, total > 2_000_000 else { return }
                    Task { @MainActor in share = Double(done) / Double(total) }
                }
                guard !Task.isCancelled else { return PreviewTempFile.remove(raw) }
                let folder = FileManager.default.temporaryDirectory.appending(path: "share-\(UUID().uuidString)")
                try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
                let url = folder.appending(path: file.name)
                try FileManager.default.moveItem(at: raw, to: url)
                copied = Copied(url: url)
            } catch {
                if !error.isCancellation { problem = PreviewError.message(for: error) }
            }
            getting = nil
        }
    }
}

private struct SystemShare: UIViewControllerRepresentable {
    let url: URL

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: [url], applicationActivities: nil)
    }

    func updateUIViewController(_ page: UIActivityViewController, context: Context) {}
}
