import Foundation
import Observation
import os

/// How loud the voice is at the moment, from 0 to 1, for the fine ring around the microphone.
/// It hears something about a dozen times a second while a microphone listens, and nothing otherwise.
@Observable final class VoiceLevel: @unchecked Sendable {
    static let shared = VoiceLevel()

    @MainActor private(set) var value = 0.0

    @ObservationIgnored private let gate = OSAllocatedUnfairLock(initialState: Gate())

    /// Keeps the loudest moment of each 80 milliseconds, so that a short word isn't lost in between.
    struct Gate: Sendable {
        static let pause = 0.08
        private var last = -1.0
        private var loudest = 0.0

        mutating func pass(_ strength: Double, at time: TimeInterval) -> Double? {
            loudest = max(loudest, strength)
            guard time - last >= Self.pause else { return nil }
            defer { (last, loudest) = (time, 0) }
            return loudest
        }
    }

    /// A quiet room is 0, somebody speaking at a desk about a half.
    static func strength(decibels: Double) -> Double {
        guard decibels.isFinite else { return 0 }
        return min(1, max(0, (decibels + 52) / 40))
    }

    static func strength(rms: Float) -> Double {
        rms > 0 ? strength(decibels: 20 * log10(Double(rms))) : 0
    }

    /// Up at once, down slowly, as a voice sounds.
    static func next(_ value: Double, hearing strength: Double) -> Double {
        strength >= value ? strength : value + (strength - value) * 0.35
    }

    /// From the thread of the microphone.
    func hear(rms: Float) { hear(Self.strength(rms: rms)) }
    func hear(decibels: Float) { hear(Self.strength(decibels: Double(decibels))) }

    private func hear(_ strength: Double) {
        let now = ProcessInfo.processInfo.systemUptime
        guard let loudest = gate.withLock({ $0.pass(strength, at: now) }) else { return }
        Task { @MainActor in value = Self.next(value, hearing: loudest) }
    }

    @MainActor func rest() { if value != 0 { value = 0 } }
}
