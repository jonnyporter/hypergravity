import Foundation

/// User-facing strings for widgets, StandBy, Lock Screen, Shortcuts, and links.
///
/// Standalone with `Foundation` only so the notification and widget extensions compile this file
/// without pulling in `Copy.swift`.
enum GlanceCopy {
    // Titles
    static var statusTitle: String { tr("GlanceCopy.statusTitle", "Hypergravity") } // words: draft
    static var limitsTitle: String { tr("GlanceCopy.limitsTitle", "Limits") } // words: draft
    static var customTitle: String { tr("GlanceCopy.customTitle", "Agent widgets") } // words: draft

    // Freshness and limits
    static func updated(_ time: String) -> String {
        tr("GlanceCopy.updated", "Updated {1}", "\(time)") // words: draft
    }

    static func asOf(_ time: String) -> String {
        tr("GlanceCopy.asOf", "As of {1}", "\(time)") // words: draft
    }

    static func refreshFailed(_ time: String) -> String {
        tr("GlanceCopy.refreshFailed", "Couldn’t refresh, as of {1}", "\(time)") // words: draft
    }

    static var refreshFailedNoTime: String { tr("GlanceCopy.refreshFailedNoTime", "Couldn’t refresh") } // words: draft

    static func outOfDate(_ time: String) -> String {
        tr("GlanceCopy.outOfDate", "Out of date, updated {1}", "\(time)") // words: draft
    }

    static func readAt(_ time: String) -> String {
        tr("GlanceCopy.readAt", "Read {1}", "\(time)") // words: draft
    }

    static func resets(_ when: String) -> String {
        tr("GlanceCopy.resets", "Resets {1}", "\(when)") // words: draft
    }

    static var paceSaving: String { tr("GlanceCopy.paceSaving", "Saving") } // words: draft
    static var pacePlenty: String { tr("GlanceCopy.pacePlenty", "Plenty") } // words: draft
    static var paceTight: String { tr("GlanceCopy.paceTight", "Tight") } // words: draft
    static var paceUsedUp: String { tr("GlanceCopy.paceUsedUp", "Used up") } // words: draft

    // Counts
    static func needsYou(_ count: Int) -> String {
        trPlural("GlanceCopy.needsYou", count, "{1} needs you", "{1} need you", "\(number(count))") // words: draft
    }

    static func working(_ count: Int) -> String {
        tr("GlanceCopy.working", "{1} working", "\(number(count))") // words: draft
    }

    static func ready(_ count: Int) -> String {
        tr("GlanceCopy.ready", "{1} ready", "\(number(count))") // words: draft
    }

    static func countsSummary(needsYou: Int, working: Int, ready: Int) -> String {
        var parts: [String] = []
        if needsYou > 0 { parts.append(self.needsYou(needsYou)) }
        if working > 0 { parts.append(self.working(working)) }
        if ready > 0 { parts.append(self.ready(ready)) }
        return parts.isEmpty ? noSessions : parts.joined(separator: ", ")
    }

    // Empty, loading, and locked states
    static var noSessions: String { tr("GlanceCopy.noSessions", "No current sessions") } // words: draft
    static var noLimits: String { tr("GlanceCopy.noLimits", "No limits reported yet") } // words: draft
    static var noCustom: String { tr("GlanceCopy.noCustom", "No agent widget set up") } // words: draft
    static var lockedCustomNoTime: String { tr("GlanceCopy.lockedCustomNoTime", "Agent widget") } // words: draft

    static func lockedCustom(_ time: String) -> String {
        tr("GlanceCopy.lockedCustom", "Agent widget, {1}", "\(time)") // words: draft
    }

    #if os(macOS)
    static var pairFirst: String { starting }
    #else
    static var pairFirst: String { tr("GlanceCopy.pairFirst", "Pair your computer in Hypergravity") } // words: draft
    #endif
    static var starting: String { tr("GlanceCopy.starting", "Starting Hypergravity") } // words: draft

    // Widget buttons
    static var laterButton: String { tr("GlanceCopy.laterButton", "Later") } // words: draft
    static var bringBackButton: String { tr("GlanceCopy.bringBackButton", "Bring back") } // words: draft
    static var pinButton: String { tr("GlanceCopy.pinButton", "Pin") } // words: draft
    static var unpinButton: String { tr("GlanceCopy.unpinButton", "Unpin") } // words: draft
    static var refreshButton: String { tr("GlanceCopy.refreshButton", "Refresh") } // words: draft
    static var saving: String { tr("GlanceCopy.saving", "Saving") } // words: draft
    static var openApp: String { tr("GlanceCopy.openApp", "Open Hypergravity") } // words: draft

    // Agent widget status labels
    static var widgetStatusWaiting: String { tr("GlanceCopy.widgetStatusWaiting", "Waiting") } // words: draft
    static var widgetStatusReady: String { tr("GlanceCopy.widgetStatusReady", "Ready") } // words: draft
    static var widgetStatusWorking: String { tr("GlanceCopy.widgetStatusWorking", "Working") } // words: draft
    static var widgetStatusDone: String { tr("GlanceCopy.widgetStatusDone", "Done") } // words: draft
    static var widgetStatusFailed: String { tr("GlanceCopy.widgetStatusFailed", "Failed") } // words: draft

    // Settings
    static var privacyHeading: String { tr("GlanceCopy.privacyHeading", "Widgets and Lock Screen") } // words: draft
    static var privacyToggle: String { tr("GlanceCopy.privacyToggle", "Show titles and file names on Lock Screen") } // words: draft
    static var privacyNote: String { tr("GlanceCopy.privacyNote", "When off, a locked phone shows no titles, file names, or previews.") } // words: draft
    static var noCustomSaved: String { tr("GlanceCopy.noCustomSaved", "No agent widgets saved") } // words: draft
    static var removeButton: String { tr("GlanceCopy.removeButton", "Remove") } // words: draft
    static var removeFailed: String { tr("GlanceCopy.removeFailed", "Couldn’t remove the widget.") } // words: draft

    static func updatedBy(_ by: String, _ time: String) -> String {
        tr("GlanceCopy.updatedBy", "Updated by {1}, {2}", "\(by)", "\(time)") // words: draft
    }

    static func customCount(_ count: Int) -> String {
        tr("GlanceCopy.customCount", "{1} of 6 used", "\(number(count))") // words: draft
    }

    static func removeWidgetAsk(_ slot: String) -> String {
        tr("GlanceCopy.removeWidgetAsk", "Remove {1}?", "\(slot)") // words: draft
    }

    // Links and prepared prompts
    static func linkSource(_ from: String) -> String {
        tr("GlanceCopy.linkSource", "Draft filled from a link. Source not verified: {1}. Review before sending.", "\(from)") // words: draft
    }

    static var linkSourceUnknown: String { tr("GlanceCopy.linkSourceUnknown", "Draft filled from an external link. Source not verified. Review before sending.") } // words: draft

    static func linkUnknownProject(_ name: String) -> String {
        tr("GlanceCopy.linkUnknownProject", "Couldn’t find project “{1}”. Using your current folder instead.", "\(name)") // words: draft
    }

    static var linkReplaceDraftTitle: String { tr("GlanceCopy.linkReplaceDraftTitle", "Replace your current draft?") } // words: draft
    static var linkReplaceDraft: String { tr("GlanceCopy.linkReplaceDraft", "Replace") } // words: draft
    static var linkKeepDraft: String { tr("GlanceCopy.linkKeepDraft", "Keep draft") } // words: draft
    static var linkSessionGone: String { tr("GlanceCopy.linkSessionGone", "That session is no longer available.") } // words: draft
    static var linkInvalid: String { tr("GlanceCopy.linkInvalid", "Couldn’t open that link.") } // words: draft
    static var linkClear: String { tr("GlanceCopy.linkClear", "Clear") } // words: draft
    static var linkMacUnreachable: String { tr("GlanceCopy.linkMacUnreachable", "Can’t reach your computer right now. Open this link again once connected.") } // words: draft

    // Shortcuts and Siri
    static var intentAlreadyAnswered: String { tr("GlanceCopy.intentAlreadyAnswered", "Already answered. Nothing changed.") } // words: draft
    static var intentNoAgent: String { tr("GlanceCopy.intentNoAgent", "No ready agent on your computer.") } // words: draft
    static var intentNotPaired: String { tr("GlanceCopy.intentNotPaired", "Not paired with a computer yet. Pair your computer in Hypergravity.") } // words: draft
    static var intentNeedsScreen: String { tr("GlanceCopy.intentNeedsScreen", "Review this action in Hypergravity before allowing it.") } // words: draft
    static var intentRequestFailed: String { tr("GlanceCopy.intentRequestFailed", "Couldn’t reach your computer.") } // words: draft

    static func intentCreateOnly(_ id: String) -> String {
        tr("GlanceCopy.intentCreateOnly", "Created the session, but couldn’t send your message.") // words: draft
    }

    static func intentStartedAlone(_ title: String) -> String {
        tr("GlanceCopy.intentStartedAlone", "Started “{1}”", "\(title)") // words: draft
    }

    static func intentStarted(_ title: String, _ project: String) -> String {
        tr("GlanceCopy.intentStarted", "Started “{1}” in {2}", "\(title)", "\(project)") // words: draft
    }

    static func intentAllowed(_ cmd: String, _ title: String) -> String {
        tr("GlanceCopy.intentAllowed", "Allowed `{1}` in “{2}”", "\(cmd)", "\(title)") // words: draft
    }

    private static func number(_ count: Int) -> String {
        max(0, count).formatted(.number.locale(AppLanguage.locale))
    }
}

extension GlanceCopy {
    static var labelAmber: String { tr("GlanceCopy.labelAmber", "Amber") }
    static var labelBlack: String { tr("GlanceCopy.labelBlack", "Black") }
    static var labelBlue: String { tr("GlanceCopy.labelBlue", "Blue") }
    static var labelCustom2: String { tr("GlanceCopy.labelCustom2", "Custom") }
    static var labelEasierForRedGreenColorBlindness: String { tr("GlanceCopy.labelEasierForRedGreenColorBlindness", "Easier for red-green color blindness") }
    static var labelGreen: String { tr("GlanceCopy.labelGreen", "Green") }
    static var labelIndigo: String { tr("GlanceCopy.labelIndigo", "Indigo") }
    static var labelNight: String { tr("GlanceCopy.labelNight", "Night") }
    static var labelRose: String { tr("GlanceCopy.labelRose", "Rose") }
    static var labelSlate: String { tr("GlanceCopy.labelSlate", "Slate") }
    static var labelTeal: String { tr("GlanceCopy.labelTeal", "Teal") }
    static var labelWarm: String { tr("GlanceCopy.labelWarm", "Warm") }
    static var labelWhite: String { tr("GlanceCopy.labelWhite", "White") }
}

extension GlanceCopy {
    static var missingGlanceFields: String { tr("GlanceCopy.missingGlanceFields", "Missing glance fields.") }
    static var chooseAProject: String { tr("GlanceCopy.chooseAProject", "Choose a project") }
    static var whichProjectFolder: String { tr("GlanceCopy.whichProjectFolder", "Which project folder?") }
    static var whatToWorkOn: String { tr("GlanceCopy.whatToWorkOn", "What do you want to work on?") } // words: draft
    static var chooseAProjectFirst: String { tr("GlanceCopy.chooseAProjectFirst", "Choose a project first.") }
    static var enterAPromptFirst: String { tr("GlanceCopy.enterAPromptFirst", "Enter a prompt first.") }
    static func startAlone(_ mode: String, _ prompt: String) -> String { tr("GlanceCopy.startAlone", "Start without a folder ({1})? {2}", mode, prompt) } // words: draft
    static var noFolder: String { tr("GlanceCopy.noFolder", "No folder") } // words: draft
    static func startIn(_ value: String, _ second: String, _ third: String) -> String { tr("GlanceCopy.startIn", "Start in {1} ({2})? {3}", value, second, third) }
    static func label(_ value: String, _ second: String) -> String { tr("GlanceCopy.label", "{1}: {2}", value, second) }
    static var allow: String { tr("GlanceCopy.allow", "Allow") }
    static var deny: String { tr("GlanceCopy.deny", "Deny") }
    static func labelIn(_ value: String, _ second: String, _ third: String) -> String { tr("GlanceCopy.labelIn", "{1} {2} in {3}?", value, second, third) }
    static func deniedIn(_ value: String) -> String { tr("GlanceCopy.deniedIn", "Denied in {1}", value) }
    static func answered(_ value: String) -> String { tr("GlanceCopy.answered", "Answered {1}", value) }
    static func labelInOther(_ value: String, _ second: String, _ third: String) -> String { tr("GlanceCopy.labelInOther", "{1} `{2}` in {3}?", value, second, third) }
    static func deniedInOther(_ value: String, _ second: String) -> String { tr("GlanceCopy.deniedInOther", "Denied `{1}` in {2}", value, second) }
    static var invalidLoopbackAddress: String { tr("GlanceCopy.invalidLoopbackAddress", "Invalid loopback address.") }
    static var invalidResponse: String { tr("GlanceCopy.invalidResponse", "Invalid response.") }
    static var unexpectedRedirect: String { tr("GlanceCopy.unexpectedRedirect", "Unexpected redirect.") }
    static var routeIsNotConfigured: String { tr("GlanceCopy.routeIsNotConfigured", "Route isn’t configured.") }
    static var timedOut: String { tr("GlanceCopy.timedOut", "Timed out.") }
    static var endedEarly: String { tr("GlanceCopy.endedEarly", "Ended early.") }
    static var invalidFrame: String { tr("GlanceCopy.invalidFrame", "Invalid frame.") }
    static var unexpectedControlFrame: String { tr("GlanceCopy.unexpectedControlFrame", "Unexpected control frame.") }
    static var invalidResponseHeader: String { tr("GlanceCopy.invalidResponseHeader", "Invalid response header.") }
    static var missingResponseHeader: String { tr("GlanceCopy.missingResponseHeader", "Missing response header.") }
    static var unexpectedFrameKind: String { tr("GlanceCopy.unexpectedFrameKind", "Unexpected frame kind.") }
    static var connectionClosed: String { tr("GlanceCopy.connectionClosed", "Connection closed.") }
    static var tooManyDevicesAreConnectedTo: String { tr("GlanceCopy.tooManyDevicesAreConnectedTo", "Too many devices are connected to the relay.") }
    static var yourMacIsntConnectedToThe: String { tr("GlanceCopy.yourMacIsntConnectedToThe", "Your computer isn’t connected to the relay.") }
    static var fixRouterClash: String { tr("GlanceCopy.fixRouterClash", "Fix router clash") }
    static var waitingToRunNpmTest: String { tr("GlanceCopy.waitingToRunNpmTest", "Waiting to run `npm test`") }
    static var routeMigration: String { tr("GlanceCopy.routeMigration", "Route migration") }
    static var sampleProgress: String { tr("GlanceCopy.sampleProgress", "12 of 18") }
    static var remainingInApi: String { tr("GlanceCopy.remainingInApi", "6 remaining in api/") }
}

/// The plan table and the extensions share these rules without linking the app into widgets.
enum PlanReading {
    enum Amount: Equatable, Sendable {
        case used(Int)
        case usedUp
        /// Its time to start over has passed and there is no newer number.
        case startedOver
        case noNumbers
    }

    static func amount(_ used: Double, resetsAt: Double?, now: Double) -> Amount {
        if let resetsAt, resetsAt <= now { return .startedOver }
        guard used.isFinite else { return .noNumbers }
        if used >= 1 { return .usedUp }
        // What is left is rounded down, as the agents do it: of 12.9 percent there are 12.
        let left = Int(((1 - max(0, used)) * 100 + 1e-6).rounded(.down))
        return .used(min(99, 100 - left))
    }

    static func words(_ amount: Amount) -> String {
        switch amount {
        case .used(let percent): used(percent)
        case .usedUp: usedUp
        case .startedOver: startedOver
        case .noNumbers: noNumbers
        }
    }

    static func today(_ time: String) -> String { tr("Limits.today", "Today, {1}", "\(time)") } // words: draft
    static func todayAt(_ time: String) -> String { tr("Limits.todayAt", "today at {1}", "\(time)") } // words: draft
    static func todaySince(_ time: String) -> String { tr("Limits.todaySince", "today, {1}", "\(time)") } // words: draft
    static func tomorrow(_ time: String) -> String { tr("Limits.tomorrow", "Tomorrow, {1}", "\(time)") } // words: draft
    static func tomorrowAt(_ time: String) -> String { tr("Limits.tomorrowAt", "tomorrow at {1}", "\(time)") } // words: draft
    static func used(_ percent: Int) -> String { tr("Limits.used", "{1}% used", "\(percent.formatted(.number.locale(AppLanguage.locale)))") } // words: draft
    static var usedUp: String { tr("Limits.usedUp", "Used up") } // words: draft
    static var startedOver: String { tr("Limits.startedOver", "Limit reset") } // words: draft
    static var noNumbers: String { tr("Limits.noNumbers", "No data") } // words: draft

    enum MomentForm {
        /// Alone in its column: "Today, 4:00 PM".
        case column
        /// After "resets" or "until": "today at 4:00 PM".
        case sentence
        /// After "Numbers from": "today, 4:00 PM".
        case since
    }

    /// "Today, 4:00 PM", "Tomorrow, 4:00 AM", or "Tue, Dec 29, 4:00 AM", with the clock the person chose.
    static func moment(_ timestamp: Double, now: Date = .now, calendar: Calendar = .current, locale: Locale? = nil, form: MomentForm = .column) -> String {
        let date = Date(timeIntervalSince1970: timestamp)
        var parts = Locale.Components(locale: locale ?? AppLanguage.locale)
        if locale == nil { parts.hourCycle = Locale.current.hourCycle }
        let style = Date.FormatStyle(locale: Locale(components: parts), calendar: calendar, timeZone: calendar.timeZone)
        let clock = date.formatted(style.hour().minute())
        if calendar.isDate(date, inSameDayAs: now) {
            switch form {
            case .column: return today(clock)
            case .sentence: return todayAt(clock)
            case .since: return todaySince(clock)
            }
        }
        if let next = calendar.date(byAdding: .day, value: 1, to: now), calendar.isDate(date, inSameDayAs: next) {
            return form == .column ? tomorrow(clock) : tomorrowAt(clock)
        }
        return date.formatted(style.weekday(.abbreviated).month(.abbreviated).day()) + ", " + clock
    }
}
