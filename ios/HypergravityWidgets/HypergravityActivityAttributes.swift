import ActivityKit

/// Empty attributes type matched by the relay's `attributes-type` for remote starts.
///
/// Kept in both app and widget targets because `ios/project.yml` builds them as separate modules
/// and does not share this declaration from `shared/`.
struct HypergravityActivityAttributes: ActivityAttributes, Hashable, Sendable {
    typealias ContentState = LiveState
}
