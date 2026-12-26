import SwiftUI

/// Explains why Screen Recording and Accessibility are requested before macOS prompts appear.
struct WindowCaptureSheet: View {
    let onAllow: () -> Void
    let onCancel: () -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Docs.capturePermissionTitle)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            Text(Copy.Docs.capturePermissionNote)
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 8)
            buttons.padding(.top, 22)
        }
        .padding(26)
        .frame(width: 420, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }

    @ViewBuilder
    private var buttons: some View {
        if typeSize.isAccessibilitySize {
            VStack(alignment: .trailing, spacing: 10) {
                allowButton
                cancelButton
            }
            .frame(maxWidth: .infinity, alignment: .trailing)
        } else {
            HStack(spacing: 10) {
                Spacer()
                cancelButton
                allowButton
            }
        }
    }

    private var cancelButton: some View {
        Button(Copy.Docs.cancel) {
            onCancel()
            dismiss()
        }
        .buttonStyle(.macPill(isFilled: false))
        .keyboardShortcut(.cancelAction)
    }

    private var allowButton: some View {
        Button(Copy.Docs.allow) {
            onAllow()
            dismiss()
        }
        .buttonStyle(.macPill())
        .keyboardShortcut(.defaultAction)
    }
}

/// Collapsible chip inside `MessageBox` showing a captured window's app name, text size, and preview.
struct WindowCaptureChip: View {
    let attachment: MessageAttachment
    let index: Int
    let onRemove: () -> Void

    @State private var isExpanded = false

    var body: some View {
        let title = WindowCapturePolicy.chipTitle(for: attachment)
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Button { isExpanded.toggle() } label: {
                    HStack(spacing: 8) {
                        Chevron(direction: isExpanded ? .up : .down, width: 7, lineWidth: 1.4)
                            .foregroundStyle(HG.muted)
                        Text(title)
                            .type(.macNote)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                }
                .buttonStyle(.row)
                .accessibilityLabel(title)
                .accessibilityHint(isExpanded ? Copy.Screen.labelHidesCapturedText : Copy.Screen.labelShowsCapturedText)

                Spacer(minLength: 8)

                Button(action: onRemove) {
                    Path { path in
                        path.move(to: .zero)
                        path.addLine(to: CGPoint(x: 7, y: 7))
                        path.move(to: CGPoint(x: 7, y: 0))
                        path.addLine(to: CGPoint(x: 0, y: 7))
                    }
                    .stroke(HG.muted, lineWidth: 1.4)
                    .frame(width: 7, height: 7)
                    .frame(width: 20, height: 20)
                }
                .buttonStyle(.row)
                .accessibilityLabel(Copy.Screen.labelRemoveWindowCapture("\(index + 1)"))
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)

            if isExpanded {
                Rule()
                ScrollView {
                    Text(verbatim: attachment.text.isEmpty ? Copy.Docs.captureTextUnavailable : attachment.text)
                        .type(.monoSmall)
                        .foregroundStyle(attachment.text.isEmpty ? HG.dim : HG.muted)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(10)
                }
                .frame(maxHeight: 140)
            }
        }
        .overlay {
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(HG.rule, lineWidth: 1)
        }
    }
}
