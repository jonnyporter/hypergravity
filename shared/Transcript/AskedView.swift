import SwiftUI

/// One quiet line under a finished piece of work, and the list it opens: what was asked for, in the
/// person's own words, and what became of it.
struct AskedSection: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    let shown: AskedShown
    @Binding var isOpen: Bool
    var onCheck: () -> Void = {}
    var onStop: () -> Void = {}
    var onFinish: () -> Void = {}
    var onSetAside: (AskedPoint, Bool) -> Void = { _, _ in }
    var onOpen: (AskedPoint) -> Void = { _ in }

    private var hasList: Bool { !shown.points.isEmpty || !shown.extra.isEmpty }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            head
            if shown.isStale { note(Copy.Finished.stale) }
            if !shown.reader.isEmpty { note(shown.reader) }
            if isOpen, hasList {
                // As high as the list is, and scrolling only where it is longer than that.
                ViewThatFits(in: .vertical) {
                    list
                    ScrollView { list }
                }
                .frame(maxHeight: 360)
                if shown.canFinish {
                    Button(Copy.Finished.finish, action: onFinish)
                        .buttonStyle(.pill(.filled, height: 44, fillsWidth: false))
                        .padding(.vertical, 6)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .contain)
    }

    private var head: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
            : AnyLayout(HStackLayout(alignment: .center, spacing: 12))
        return layout {
            if hasList {
                Button { isOpen.toggle() } label: {
                    HStack(spacing: 6) {
                        line
                        Image(systemName: isOpen ? "chevron.up" : "chevron.down")
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(HG.dim)
                            .accessibilityHidden(true)
                    }
                    .frame(minHeight: Sized.factHeight)
                    .contentShape(Rectangle().inset(by: Sized.factReach))
                }
                .buttonStyle(.row)
                .accessibilityValue(isOpen ? Copy.Finished.shown : Copy.Finished.hidden)
            } else {
                line.frame(minHeight: Sized.factHeight)
            }
            if shown.isRunning {
                Button(Copy.Review.stop, action: onStop).plainButton(HG.muted)
            } else if shown.canCheck {
                Button(shown.checkTitle, action: onCheck).plainButton(HG.ink)
            }
        }
    }

    private var line: some View {
        Text(shown.line)
            .type(Sized.note)
            .foregroundStyle(shown.needsALook ? HG.ink : HG.muted)
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func note(_ text: String) -> some View {
        Text(text).type(Sized.note).foregroundStyle(HG.dim).fixedSize(horizontal: false, vertical: true)
    }

    private var list: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(shown.points) { point in
                Rule()
                row(point).padding(.vertical, 8)
            }
            if !shown.extra.isEmpty {
                Rule()
                VStack(alignment: .leading, spacing: 4) {
                    note(Copy.Finished.extra)
                    ForEach(shown.extra, id: \.path) { item in
                        VStack(alignment: .leading, spacing: 1) {
                            Text(verbatim: item.path).type(Sized.mono).foregroundStyle(HG.muted)
                                .lineLimit(1).truncationMode(.head)
                            if !item.text.isEmpty { note(item.text) }
                        }
                    }
                }
                .padding(.vertical, 8)
                .accessibilityElement(children: .combine)
            }
        }
    }

    private func row(_ point: AskedPoint) -> some View {
        let mark = point.mark
        return VStack(alignment: .leading, spacing: 2) {
            VStack(alignment: .leading, spacing: 2) {
                Text(mark.word)
                    .type(Sized.note)
                    .foregroundStyle(mark == .missing || mark == .partly ? HG.bad : HG.muted)
                Text(verbatim: "“\(point.quote)”")
                    .type(Sized.text)
                    .foregroundStyle(mark == .setAside ? HG.muted : HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                if !point.note.isEmpty { note(point.note) }
            }
            .accessibilityElement(children: .combine)
            Flow(spacing: 16, lineSpacing: 2) {
                if !point.path.isEmpty {
                    Button(point.placeLabel) { onOpen(point) }.plainButton(HG.muted)
                } else if !point.placeLabel.isEmpty {
                    note(point.placeLabel).frame(minHeight: 32)
                }
                if mark == .setAside {
                    Button(Copy.Finished.bringBack) { onSetAside(point, false) }.plainButton(HG.muted)
                } else if mark != .done, !shown.isStale {
                    Button(Copy.Finished.fine) { onSetAside(point, true) }.plainButton(HG.muted)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

extension AskedMark {
    var word: String {
        switch self {
        case .done: return Copy.Finished.done
        case .partly: return Copy.Finished.partly
        case .missing: return Copy.Finished.isMissing
        case .unsure: return Copy.Finished.unsure
        case .setAside: return Copy.Finished.setAside
        }
    }
}

/// The line of one session. Nothing is shown while the work goes on, or with an older helper.
struct AskedView: View {
    @ObservedObject var socket: SessionSocket
    let isWorking: Bool
    let onFinish: (String) -> Void
    let onOpen: (AskedPoint) -> Void
    @State private var isOpen = false

    var body: some View {
        Group {
            if !isWorking, let shown = AskedShown(socket.asked) {
                AskedSection(
                    shown: shown, isOpen: $isOpen,
                    onCheck: { Task { await socket.checkAsked() } },
                    onStop: { Task { await socket.stopAsked() } },
                    onFinish: {
                        guard let check = socket.asked?.asked else { return }
                        isOpen = false
                        onFinish(AskedShown.finishMessage(check))
                    },
                    onSetAside: { point, fine in Task { await socket.setAsked(point.id, fine: fine) } },
                    onOpen: onOpen
                )
            } else {
                // Something that is there, so the look for an answer runs.
                Color.clear.frame(height: 0)
            }
        }
        .task(id: "\(socket.sessionID) \(isWorking) \(socket.connectionState.isConnected)") {
            if !isWorking { await socket.loadAsked() }
        }
    }
}
