import SwiftUI

/// What could be written next, on the iPhone on its own line above the field, so that a tap
/// into the field never takes it.
struct SuggestionLine: View {
    let text: String
    let onTake: () -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        Button(action: onTake) {
            HStack(spacing: 8) {
                Text(text).type(.body).lineLimit(typeSize.isAccessibilitySize ? 3 : 2)
                    .multilineTextAlignment(.leading)
                Spacer(minLength: 0)
                IconView(.intoField, size: Sized.iconSmall)
            }
            .foregroundStyle(HG.muted)
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(Copy.Screen.suggestedMessage(text))
    }
}
