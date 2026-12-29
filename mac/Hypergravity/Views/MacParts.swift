import SwiftUI

/// A switch with what it does, as one line of a page.
struct SwitchRow: View {
    let title: String
    var note: String?
    var hasRule = true
    @Binding var isOn: Bool

    var body: some View {
        Toggle(isOn: $isOn) { MacRowText(title: title, note: note, noteLines: nil) }
            .toggleStyle(MacSwitchStyle())
            .padding(.vertical, 8)
            .frame(minHeight: 46)
            .overlay(alignment: .top) { if hasRule { Rule() } }
    }
}

/// A cross that closes a panel.
struct CloseButton: View {
    let label: String
    let action: () -> Void

    var body: some View { IconButton(.close, label, action: action) }
}

struct SidebarButton: View {
    let isOpen: Bool
    let action: () -> Void

    var body: some View {
        IconButton(.sidebar, isOpen ? Copy.Screen.labelHideSidebar : Copy.Screen.labelShowSidebar, keys: AppCommand.sidebar.keys, action: action)
    }
}

/// What one of the choices in the message box is about.
enum BoxChoice: String { case mode, worker, folder }

/// Quiet words with a small arrow that open a few choices.
struct ChoiceButton<Content: View>: View {
    let choice: BoxChoice
    let title: String
    /// Said instead where there is no room for the whole title.
    var short: String?
    /// A name that may lose its middle, and what is said after it, which stays whole. Taken instead of the title.
    var words: ChosenWords?
    let label: String
    var color = HG.muted
    var width: CGFloat = 320
    /// The page brings its own size and margins.
    var isBare = false
    /// Opens it from elsewhere, whenever this changes.
    var request = 0
    @ViewBuilder let content: (_ close: @escaping () -> Void) -> Content

    // The popover follows the center of its button. Keep the opening caption
    // until dismissal so a live choice can't shift the arrow or reflow the footer.
    private struct Caption: Identifiable {
        let id: BoxChoice
        let title: String
        let short: String?
        let words: ChosenWords?
    }

    @State private var presented: Caption?

    var body: some View {
        let current = Caption(id: choice, title: title, short: short, words: words)
        let shown = presented ?? current
        Button { presented = presented == nil ? current : nil } label: {
            HStack(spacing: 6) {
                if let words = shown.words {
                    HStack(spacing: 0) {
                        Text(words.short).truncationMode(.middle)
                        if let rest = words.rest { Text(verbatim: ", " + rest).fixedSize() }
                    }
                    .lineLimit(1)
                } else {
                    ViewThatFits(in: .horizontal) {
                        Text(shown.title).lineLimit(1)
                        Text(shown.short ?? shown.title).lineLimit(1).truncationMode(.tail)
                    }
                }
                Chevron(direction: .down, width: 7, lineWidth: 1.4)
            }
        }
        .buttonStyle(.macQuiet(color))
        .accessibilityLabel(label)
        .accessibilityValue(words?.text ?? title)
        .popover(item: $presented, arrowEdge: .bottom) { _ in page }
        .onChange(of: request) { _, _ in
            if presented == nil { presented = current }
        }
        #if HG_TESTING
        .onReceive(NotificationCenter.default.publisher(for: Driver.openChoice)) { note in
            if note.object as? String == choice.rawValue { Driver.shared.present(page) }
        }
        #endif
    }

    private var page: some View {
        content { presented = nil }
            .padding(isBare ? 0 : 20)
            .frame(width: isBare ? nil : width)
            .macLook()
    }
}

/// One of several in a list at the size of the Mac.
struct MacChoiceRow: View {
    let title: String
    var note: String?
    let isOn: Bool
    var trailing: String?
    var isTrailingMono = true
    var hasRule = true
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 12) {
                ChoiceMark(isOn: isOn, size: 14)
                MacRowText(title: title, note: note, isStrong: isOn)
                if let trailing {
                    Text(trailing)
                        .type(isTrailingMono ? .macMono : .macNote)
                        .foregroundStyle(HG.dim)
                        .fixedSize()
                }
            }
            .padding(.vertical, 7)
            .frame(minHeight: note == nil ? 38 : 48)
            .overlay(alignment: .top) { if hasRule { Rule() } }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isOn ? [.isButton, .isSelected] : .isButton)
    }
}

struct MacRowText: View {
    let title: String
    var note: String?
    var isStrong = false
    var noteLines: Int? = 2

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(title).type(isStrong ? .macRowStrong : .macRow).foregroundStyle(HG.ink)
            if let note, !note.isEmpty {
                Text(note).type(.macNote).foregroundStyle(HG.muted).lineLimit(noteLines)
            }
        }
        .multilineTextAlignment(.leading)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// The quiet line above a group.
struct MacLabel: View {
    let text: String
    var trailing: String?

    init(_ text: String, trailing: String? = nil) {
        self.text = text
        self.trailing = trailing
    }

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(text).accessibilityAddTraits(.isHeader)
            Spacer(minLength: 8)
            if let trailing { Text(trailing) }
        }
        .type(.macNote)
        .foregroundStyle(HG.dim)
    }
}

/// Something that went wrong, in one or two sentences, until it is put away.
struct ProblemLine: View {
    let text: String
    var isProblem = true
    let onClose: () -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(text)
                .type(.macRow)
                .foregroundStyle(isProblem ? HG.bad : HG.muted)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            CloseButton(label: Copy.Screen.labelDismiss, action: onClose)
                // A cross has no line to stand on, its middle belongs to the first line of the text.
                .alignmentGuide(.firstTextBaseline) { $0[VerticalAlignment.center] + 5 }
        }
        .accessibilityElement(children: .contain)
    }
}

/// A quiet back link in the top bar of a sub-page.
struct BackBarButton: View {
    let title: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 1) {
                IconView(.back, size: Sized.iconSmall).padding(.leading, -4)
                Text(title)
            }
        }
        .buttonStyle(.macQuiet(HG.muted, .macRow))
    }
}
