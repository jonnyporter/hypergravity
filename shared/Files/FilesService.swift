import Foundation

/// Lines beside which something has happened since the last commit. Lines count from 1.
struct LineMark: Codable, Equatable, Sendable {
    enum Kind: String, Codable, Sendable { case new, changed, gone }

    var line: Int
    var count: Int
    var kind: Kind
    /// How many are gone above `line`.
    var lines: Int?
}
