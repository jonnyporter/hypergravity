import ActivityKit
import SwiftUI
import WidgetKit

struct HypergravityLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: HypergravityActivityAttributes.self) { context in
            let now = Date()
            let palette = LiveActivityPalette.current()
            let isStale = context.isStale || context.state.isStale(now: now)
            LiveActivityLockScreenView(
                state: context.state,
                isStale: isStale,
                now: now,
                palette: palette
            )
            .widgetURL(context.state.deepLinkURL)
            .activityBackgroundTint(palette.background.color)
            .activitySystemActionForegroundColor(palette.ink.color)
            .environment(\.colorScheme, .dark)
        } dynamicIsland: { context in
            let now = Date()
            let palette = LiveActivityPalette.current()
            let isStale = context.isStale || context.state.isStale(now: now)
            let state = context.state
            let startedDate = LiveActivityText.validStartedDate(state, isStale: isStale, now: now)
            let compactLabel = LiveActivityText.compactLabel(state, isStale: isStale)
            let headline = LiveActivityText.headline(state, isStale: isStale)

            return DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    HStack(spacing: 7) {
                        LiveMark(phase: state.phase, isStale: isStale, size: 15, palette: palette)
                        Text(verbatim: NotificationCopy.appName)
                            .type(LiveActivityStyle.expandedBrand)
                            .foregroundStyle(palette.ink.color)
                            .lineLimit(1)
                            .minimumScaleFactor(0.8)
                    }
                    .padding(.leading, 4)
                    .environment(\.colorScheme, .dark)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    if let startedDate {
                        LiveActivityTimer(
                            startedDate: startedDate,
                            color: palette.dim.color,
                            maxWidth: 68
                        )
                        .padding(.trailing, 4)
                        .environment(\.colorScheme, .dark)
                    }
                }
                DynamicIslandExpandedRegion(.bottom) {
                    LiveActivityExpandedBottomView(
                        state: state,
                        headline: headline,
                        isStale: isStale,
                        palette: palette
                    )
                    .padding(.horizontal, 4)
                    .padding(.bottom, 2)
                    .environment(\.colorScheme, .dark)
                }
            } compactLeading: {
                HStack(spacing: 5) {
                    LiveMark(phase: state.phase, isStale: isStale, size: 14, palette: palette)
                    if !isStale, let count = LiveActivityText.compactCount(state) {
                        Text(verbatim: String(count))
                            .type(.monoSmall, palette.ink.color)
                            .monospacedDigit()
                            .lineLimit(1)
                    }
                }
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(compactLabel)
                .environment(\.colorScheme, .dark)
            } compactTrailing: {
                if let startedDate {
                    LiveActivityTimer(
                        startedDate: startedDate,
                        color: palette.dim.color,
                        maxWidth: 54
                    )
                    .environment(\.colorScheme, .dark)
                }
            } minimal: {
                LiveMark(phase: state.phase, isStale: isStale, size: 14, palette: palette)
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(compactLabel)
                    .environment(\.colorScheme, .dark)
            }
            .widgetURL(state.deepLinkURL)
            .keylineTint(LiveActivityPalette.keylineTint(for: state, isStale: isStale, palette: palette))
        }
    }
}

private struct LiveActivityLockScreenView: View {
    let state: LiveState
    let isStale: Bool
    let now: Date
    let palette: Palette

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        let headline = LiveActivityText.headline(state, isStale: isStale)
        let title = LiveActivityText.trimmed(state.title)
        let detail = LiveActivityText.trimmed(state.body)
        let startedDate = LiveActivityText.validStartedDate(state, isStale: isStale, now: now)

        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(verbatim: NotificationCopy.appName)
                    .type(.brand)
                    .foregroundStyle(palette.ink.color)
                    .lineLimit(1)
                    .minimumScaleFactor(0.75)
                Spacer(minLength: 8)
                if let startedDate {
                    LiveActivityTimer(
                        startedDate: startedDate,
                        color: palette.dim.color,
                        maxWidth: dynamicTypeSize.isAccessibilitySize ? 112 : 76
                    )
                }
            }

            if !headline.isEmpty {
                HStack(spacing: 8) {
                    LiveMark(phase: state.phase, isStale: isStale, size: 14, palette: palette)
                    Text(verbatim: headline)
                        .type(.label)
                        .foregroundStyle(isStale ? palette.muted.color : palette.ink.color)
                        .lineLimit(dynamicTypeSize.isAccessibilitySize ? 2 : 1)
                        .minimumScaleFactor(0.85)
                }
            }

            if let title {
                Text(verbatim: title)
                    .type(.rowStrong)
                    .foregroundStyle(isStale ? palette.muted.color : palette.ink.color)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }

            // Hide secondary work line at accessibility sizes or while stale so counts stay readable.
            if !isStale, !dynamicTypeSize.isAccessibilitySize, let detail {
                Text.marked(detail, code: .monoSmall, palette.muted.color)
                    .type(.label)
                    .foregroundStyle(palette.muted.color)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 18)
        .padding(.vertical, 14)
    }
}

private struct LiveActivityExpandedBottomView: View {
    let state: LiveState
    let headline: String
    let isStale: Bool
    let palette: Palette

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        let title = LiveActivityText.trimmed(state.title)
        let detail = LiveActivityText.trimmed(state.body)

        VStack(alignment: .leading, spacing: 4) {
            if !headline.isEmpty {
                Text(verbatim: headline)
                    .type(.label)
                    .foregroundStyle(isStale ? palette.muted.color : palette.ink.color)
                    .lineLimit(dynamicTypeSize.isAccessibilitySize ? 2 : 1)
                    .minimumScaleFactor(0.85)
            }

            if let title {
                Text(verbatim: title)
                    .type(.rowStrong)
                    .foregroundStyle(isStale ? palette.muted.color : palette.ink.color)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }

            if !isStale, !dynamicTypeSize.isAccessibilitySize, let detail {
                Text.marked(detail, code: .monoSmall, palette.muted.color)
                    .type(.label)
                    .foregroundStyle(palette.muted.color)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct LiveActivityTimer: View {
    let startedDate: Date
    let color: Color
    let maxWidth: CGFloat

    var body: some View {
        Text(startedDate, style: .timer)
            .type(.monoSmall, color)
            .monospacedDigit()
            .multilineTextAlignment(.trailing)
            .lineLimit(1)
            .minimumScaleFactor(0.75)
            .frame(maxWidth: maxWidth, alignment: .trailing)
    }
}

private enum LiveActivityStyle {
    // Scaled Newsreader header that fits beside the Dynamic Island cutout.
    static let expandedBrand = TypeStyle(face: .serif, size: 19, lineHeight: 1.1, tracking: -0.28)
}

private enum LiveActivityPalette {
    /// Reads the latest App Group settings without mutating `ColorStore.shared`.
    static func current(from defaults: UserDefaults? = ColorStore.defaultSharedDefaults) -> Palette {
        guard let data = defaults?.data(forKey: ColorStore.key),
              let settings = try? JSONDecoder().decode(ColorSettings.self, from: data) else {
            return Palette(.original)
        }
        return Palette(settings)
    }

    static func keylineTint(for state: LiveState, isStale: Bool, palette: Palette) -> Color {
        if isStale { return palette.bad.color }
        return state.phase == .needsYou ? palette.accent.color : palette.dim.color
    }
}

/// Mirrors `NotificationPolicy` headline formatting because `ios/project.yml` excludes
/// `NotificationPolicy.swift` from the widget extension target.
private enum LiveActivityText {
    static func headline(_ state: LiveState, isStale: Bool) -> String {
        if isStale { return NotificationCopy.liveStale }
        var parts: [String] = []
        if state.needsYou > 0 { parts.append(NotificationCopy.liveNeedsYou(state.needsYou)) }
        if state.working > 0 { parts.append(NotificationCopy.liveWorking(state.working)) }
        if parts.isEmpty, state.ready > 0 {
            parts.append(NotificationCopy.liveReady(state.ready))
        }
        return parts.joined(separator: ", ")
    }

    static func compactLabel(_ state: LiveState, isStale: Bool) -> String {
        if isStale { return NotificationCopy.liveStale }
        if state.needsYou > 0 { return NotificationCopy.liveNeedsYou(state.needsYou) }
        if state.working > 0 { return NotificationCopy.liveWorking(state.working) }
        if state.ready > 0 { return NotificationCopy.liveReady(state.ready) }
        return NotificationCopy.appName
    }

    static func compactCount(_ state: LiveState) -> Int? {
        if state.needsYou > 0 { return state.needsYou }
        if state.working > 0 { return state.working }
        if state.ready > 0 { return state.ready }
        return nil
    }

    static func validStartedDate(_ state: LiveState, isStale: Bool, now: Date) -> Date? {
        guard !isStale, state.isActive, let startedAt = state.startedAt, startedAt > 0 else {
            return nil
        }
        // Clamp against minor clock skew so the timer counts up instead of down.
        return min(Date(timeIntervalSince1970: startedAt), now)
    }

    static func trimmed(_ raw: String?) -> String? {
        guard let value = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty else {
            return nil
        }
        return value
    }
}
