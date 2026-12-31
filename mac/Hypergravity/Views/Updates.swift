import SwiftUI
import UpdateKit

struct UpdateSettings: View {
    let updates: MacUpdates

    var body: some View {
        if let browser = updates.browser {
            MacLabel(Copy.Updates.updates).padding(.top, 24).padding(.bottom, 6)
            SwitchRow(title: "Check for updates automatically", note: "Checks GitHub daily. Downloads only when you choose.",
                      hasRule: false, isOn: Binding(get: { browser.automatic }, set: { browser.automatic = $0 }))
            HStack(spacing: 12) {
                MacRowText(title: Copy.Screen.labelVersion(AboutView.version), note: browser.message, noteLines: nil)
                Button("Check now", action: browser.check).buttonStyle(.macPill(isFilled: false, height: 28))
                    .disabled(browser.checking)
            }.padding(.vertical, 10).overlay(alignment: .top) { Rule() }
            if let offer = browser.offer {
                HStack {
                    Link("Release notes", destination: offer.notes)
                    Spacer()
                    if browser.visible != nil {
                        Button("Remind me later", action: browser.later).buttonStyle(.macPill(isFilled: false, height: 28))
                    }
                    Link("Download update", destination: offer.download).buttonStyle(.macPill(height: 28))
                }
            }
        } else {
            UpdatePanel(phase: updates.phase, line: updates.line, automatic: updates.saved.automatic,
                        available: updates.ready != nil, working: updates.working, previous: updates.backLine,
                        toggle: updates.automatic, check: { updates.check(manual: true) },
                        review: { updates.review() }, stop: updates.cancel, install: updates.install,
                        goBack: { updates.review(back: true) })
        }
    }
}

extension MacUpdates {
    var backLine: String? {
        guard let old = previous else { return nil }
        let until = old.until.formatted(date: .abbreviated, time: .omitted)
        return Copy.Updates.kept(old.version.version, Copy.Updates.size(old.bytes), until)
    }

    var notice: String? {
        switch saved.notice {
        case "failed": return Copy.Updates.failed
        case "restoreFailed": return Copy.Updates.restoreFailed
        case "notInstalled": return Copy.Updates.space
        case "timeout": return Copy.Updates.timeout
        case "bundleBusy": return Copy.Updates.busy
        case "installed":
            if let running { return Copy.Updates.installed(running.version) }
        default: break
        }
        return nil
    }

    var line: String {
        if phase == .move, let moveWarning { return moveWarning }
        let stamp = saved.lastCheck?.formatted(date: .abbreviated, time: .shortened)
        if case .problem(let message) = phase {
            return message + "\n" + (stamp.map(Copy.Updates.last) ?? Copy.Updates.none)
        }
        if let reason = phase.line { return reason }
        if let ready { return Copy.Updates.ready(ready.version) }
        if let notice { return notice }
        return stamp.map(Copy.Updates.latest) ?? Copy.Updates.none
    }
}

struct UpdatePanel: View {
    let phase: UpdatePhase
    let line: String
    let automatic, available, working: Bool
    let previous: String?
    let toggle: (Bool) -> Void
    let check, review, stop, install, goBack: () -> Void

    var body: some View {
        MacLabel(Copy.Updates.updates).padding(.top, 24).padding(.bottom, 6)
        switch phase {
        case .manual, .disabled, .readOnly:
            MacRowText(title: Copy.Screen.labelVersion(AboutView.version), note: line, noteLines: nil).padding(.vertical, 10)
        case .move:
            HStack {
                MacRowText(title: Copy.Screen.labelVersion(AboutView.version), note: line, noteLines: nil)
                Button(Copy.Updates.move, action: install)
                    .buttonStyle(.macPill(isFilled: false, height: 28))
                    .disabled(working)
            }.padding(.vertical, 10)
        default:
            SwitchRow(title: Copy.Updates.automatic, note: Copy.Updates.privacy, hasRule: false,
                      isOn: Binding(get: { automatic }, set: toggle)).disabled(working)
            HStack(spacing: 12) {
                MacRowText(title: Copy.Screen.labelVersion(AboutView.version), note: line, noteLines: nil)
                if phase.stoppable {
                    Button(Copy.Updates.stop, .stop, action: stop).buttonStyle(.macPill(isFilled: false, height: 28))
                } else {
                    Button(Copy.Updates.check, action: check).buttonStyle(.macPill(isFilled: false, height: 28))
                        .disabled(working)
                    if available {
                        Button(Copy.Updates.look, action: review).buttonStyle(.macPill(height: 28)).disabled(working)
                    }
                }
            }
            .frame(minHeight: 48)
            .overlay(alignment: .top) { Rule() }
            if let previous {
                HStack {
                    MacRowText(title: Copy.Updates.previous, note: previous)
                    Button(Copy.Updates.back, action: goBack)
                        .buttonStyle(.macPill(isFilled: false, height: 28)).disabled(working)
                }
                .padding(.vertical, 8)
                .overlay(alignment: .top) { Rule() }
            }
        }
    }
}

struct UpdateLine: View {
    let updates: MacUpdates

    var body: some View {
        if let offer = updates.browser?.visible {
            UpdateBar(text: "Hypergravity " + offer.version + " is available", icon: .download) {
                Desk.shared.openSettings(.general)
            }
        } else if let progress = updates.phase.sidebar {
            if updates.phase.stoppable {
                UpdateBar(text: progress, icon: .stop, action: updates.cancel)
            } else {
                UpdateBar(text: progress, icon: .info) { Desk.shared.openSettings(.general) }
            }
        } else if updates.phase.canReview, let ready = updates.ready {
            UpdateBar(text: Copy.Updates.ready(ready.version), icon: .download, action: { updates.review() })
                .disabled(updates.working)
        } else if updates.phase.canReview, let notice = updates.notice {
            UpdateBar(text: notice, icon: .info) {
                if updates.saved.notice == "installed" { updates.news() }
                else { Desk.shared.openSettings(.general) }
            }
        }
    }
}

struct UpdateBar: View {
    let text: String
    let icon: Icon
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                IconView(icon, size: Sized.iconSmall)
                Text(verbatim: text).type(.macNote).multilineTextAlignment(.leading)
                Spacer(minLength: 0)
            }
            .foregroundStyle(HG.muted)
            .padding(.vertical, 8).padding(.horizontal, 20)
            .contentShape(Rectangle())
        }.buttonStyle(.plain)
    }
}
