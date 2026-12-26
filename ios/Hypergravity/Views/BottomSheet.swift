import SwiftUI

/// A question or a short choice that slides up from the bottom, as high as what it says.
struct BottomSheet<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content

    @State private var height: CGFloat = 340

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                Text(title)
                    .type(.sheetTitle)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                content
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, Space.side)
            .padding(.top, 30)
            .padding(.bottom, 12)
            .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { height = $0 }
        }
        .scrollBounceBehavior(.basedOnSize)
        .background(HG.raised.ignoresSafeArea())
        .presentationDetents([.height(height)])
        .presentationCornerRadius(28)
        .presentationBackground(HG.raised)
        .preferredColorScheme(.dark)
    }
}

/// The plain sentences in a bottom sheet.
struct SheetText: View {
    let text: String

    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .type(.body)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.top, 12)
    }
}

/// Before it may work without asking.
struct AutoSheet: View {
    let sandbox: SandboxPolicy
    let folder: String?
    let onTurnOn: () -> Void
    /// Where the sheet has something to go back to. Otherwise it closes.
    var onCancel: (() -> Void)?

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        BottomSheet(title: Copy.Screen.labelTurnOnAuto) {
            SheetText(sandbox.autoNotice)
            Text(folder.map(PathWords.short) ?? Copy.Screen.labelTheFolderYouChoose)
                .type(.mono)
                .foregroundStyle(HG.ink)
                .padding(.top, 14)
                .padding(.bottom, 26)
            VStack(spacing: 12) {
                Button(Copy.Screen.labelTurnOnAuto2) {
                    onTurnOn()
                    dismiss()
                }
                .buttonStyle(.pill())
                Button(Copy.Screen.labelCancel) { if let onCancel { onCancel() } else { dismiss() } }
                    .buttonStyle(.pill(.outlined))
            }
        }
    }
}
