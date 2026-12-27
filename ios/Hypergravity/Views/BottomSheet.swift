import SwiftUI

/// A question or a short choice that slides up from the bottom, as high as what it says. While a finger holds a
/// slider in it, it keeps its height, so the slider stays under the finger.
struct BottomSheet<Content: View>: View {
    let title: String
    @ViewBuilder let content: Content

    @State private var height: CGFloat = 340
    @State private var needed: CGFloat = 340
    @StateObject private var hold = SlideHold()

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
            .onGeometryChange(for: CGFloat.self) { $0.size.height } action: {
                needed = $0
                if !hold.isHeld { height = $0 }
            }
            .environment(\.slideHold, hold)
        }
        .onChange(of: hold.isHeld) { _, isHeld in
            if !isHeld { height = needed }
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
