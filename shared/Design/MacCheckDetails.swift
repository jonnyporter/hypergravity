import SwiftUI

/// The phone and the offscreen layout checks use the same content and actions.
struct MacCheckDetails: View {
    let facts: MacFacts?
    let problem: String?
    let notice: String?
    let open: (MacFacts.Waiting) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            if let notice, notice != ScreenWords.locked || facts == nil,
               notice != ScreenWords.permissions || facts?.hint == nil {
                Text(notice).type(.body).foregroundStyle(HG.ink)
            }
            if let facts {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(alignment: .top, spacing: 10) {
                        IconView(facts.locked == true ? .lock : .mac, color: HG.ink)
                        Text(facts.lockLine).type(.rowStrong).foregroundStyle(HG.ink)
                    }
                    if facts.locked == true {
                        Text(ScreenWords.available).type(.small).foregroundStyle(HG.muted)
                    }
                }
                ForEach(facts.lines.dropFirst(), id: \.self) { line in
                    Text(verbatim: line).type(.body).foregroundStyle(HG.ink)
                }
                if let hint = facts.hint {
                    Text(hint).type(.small).foregroundStyle(HG.ink)
                } else if facts.canSee {
                    Text(facts.canControl ? ScreenWords.controlReady : ScreenWords.viewOnly)
                        .type(.small).foregroundStyle(HG.muted)
                }
                if let waiting = facts.waiting, !waiting.isEmpty {
                    VStack(spacing: 0) {
                        SectionLabel(ScreenWords.waiting).padding(.bottom, 6)
                        ForEach(Array(waiting.enumerated()), id: \.offset) { _, item in
                            Button { open(item) } label: {
                                LinkRowLabel(title: item.agent, note: item.why)
                            }.buttonStyle(.row)
                        }
                    }
                }
                if facts.allClear && notice == nil {
                    Text(ScreenWords.good).type(.small).foregroundStyle(HG.muted)
                }
            } else {
                Text(problem ?? ScreenWords.checking).type(.body).foregroundStyle(HG.muted)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(Space.side)
    }
}

struct MacCheckActions: View {
    let facts: MacFacts?
    let retry: Bool
    let preparing: Bool
    let open: (MacFacts.Waiting) -> Void
    let start: (String) -> Void
    let prepare: () -> Void
    let refresh: () -> Void

    var body: some View {
        VStack(spacing: 8) {
            if let facts {
                let first = facts.waiting?.first
                if let first, !facts.canControl {
                    Button(ScreenWords.work) { open(first) }.buttonStyle(.pill())
                }
                if facts.canSee {
                    if facts.canControl {
                        Button(ScreenWords.takeControl) { start("control") }.buttonStyle(.pill())
                            .accessibilityIdentifier("remote.control")
                    }
                    Button(ScreenWords.view) { start("see") }.buttonStyle(.pill(first == nil && !facts.canControl ? .filled : .outlined))
                } else if facts.canPrepare {
                    Button(preparing ? ScreenWords.preparing : ScreenWords.prepare, action: prepare)
                        .buttonStyle(.pill(first == nil ? .filled : .outlined)).disabled(preparing)
                } else if facts.offersRetry {
                    Button(ScreenWords.retry, action: refresh).buttonStyle(.pill(first == nil ? .filled : .outlined))
                }
            } else if retry {
                Button(ScreenWords.retry, action: refresh).buttonStyle(.pill())
            }
        }
    }
}

struct ScreenConnecting: View {
    let verified: Bool

    var body: some View {
        VStack(spacing: 12) {
            IconView(verified ? .mac : .lock, color: HG.muted)
            Text(verified ? ScreenWords.connecting : ScreenWords.verifying)
                .type(.body).foregroundStyle(HG.ink).multilineTextAlignment(.center)
        }
        .padding(Space.side)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

struct ScreenControls<Typing: View>: View {
    let ready: Bool
    let control: Bool
    let notice: String?
    @Binding var keyboard: Bool
    @Binding var tapKeys: Set<String>
    var trackpad = false
    let stop: () -> Void
    @ViewBuilder let typing: Typing

    var body: some View {
        VStack(spacing: 8) {
            if ready {
                if let notice {
                    Text(notice).type(.smallStrong).foregroundStyle(HG.ink).padding(.horizontal, Space.side)
                } else if !keyboard {
                    Text(control ? (trackpad ? ScreenWords.padHelp : ScreenWords.gestures) : ScreenWords.viewing)
                        .type(.label).foregroundStyle(HG.muted).padding(.horizontal, Space.side)
                }
                if control && keyboard { typing }
            }
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) {
                    tools
                    stopButton
                }
                VStack(spacing: 6) {
                    HStack(spacing: 8) { tools }
                    stopButton
                }
            }
            .padding(.horizontal, Space.side)
        }
        .padding(.bottom, 8)
    }

    private var stopButton: some View {
        Button(ScreenWords.stop, action: stop).buttonStyle(.pill(height: 44))
    }

    @ViewBuilder private var tools: some View {
        if ready && control {
            if !keyboard {
                ForEach(["cmd", "shift"], id: \.self) { key in
                    Button(key == "cmd" ? ScreenWords.command : ScreenWords.shift) {
                        if !tapKeys.insert(key).inserted { tapKeys.remove(key) }
                    }
                    .buttonStyle(.pill(tapKeys.contains(key) ? .filled : .outlined, height: 44, fillsWidth: false))
                    .accessibilityAddTraits(tapKeys.contains(key) ? .isSelected : [])
                    .accessibilityHint(ScreenWords.nextTap)
                }
            }
            Button(keyboard ? ScreenWords.hideKeyboard : ScreenWords.keyboard) {
                tapKeys = []
                keyboard.toggle()
            }
            .buttonStyle(.quiet(HG.ink, .smallStrong))
        }
    }
}

struct ScreenKeys: View {
    @Binding var modifiers: Set<String>
    let key: (String) -> Void
    // words: draft
    static let choices = ["cmd", "shift", "opt", "ctrl"]
    private let keys = ["esc", "tab", "left", "right", "up", "down", "return", "delete",
                        "home", "end", "pageup", "pagedown"] + (1...12).map { "f\($0)" }

    var body: some View {
        HStack(spacing: 14) {
            ForEach(Self.choices, id: \.self) { name in
                Button(name.capitalized) {
                    if !modifiers.insert(name).inserted { modifiers.remove(name) }
                }
                .buttonStyle(.quiet(modifiers.contains(name) ? HG.accent : HG.muted, .body))
                .accessibilityAddTraits(modifiers.contains(name) ? .isSelected : [])
            }
            ForEach(keys, id: \.self) { name in
                Button(name.capitalized) { key(name) }.buttonStyle(.quiet(HG.ink, .body))
            }
        }
        .padding(.horizontal, Space.side)
    }
}
