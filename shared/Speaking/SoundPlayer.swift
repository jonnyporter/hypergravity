import AVFAudio
import Foundation

@MainActor
protocol SoundPlaying: AnyObject {
    /// Comes back when the sound was played to its end or stopped.
    func play(_ sound: Data, speed: Double) async throws
    func stop()
}

/// Plays one sound file after the other.
@MainActor
final class SoundPlayer: NSObject, SoundPlaying, AVAudioPlayerDelegate {
    struct Unplayable: Error {}

    private var player: AVAudioPlayer?
    private var end: CheckedContinuation<Void, Never>?

    func play(_ sound: Data, speed: Double = 1) async throws {
        stop()
        let player = try AVAudioPlayer(data: sound)
        // Nothing but signs that nobody says, such as "...".
        guard player.duration > 0 else { return }
        player.delegate = self
        if speed != 1 {
            player.enableRate = true
            player.rate = Float(speed)
        }
        guard player.play() else { throw Unplayable() }
        self.player = player
        await withCheckedContinuation { end = $0 }
    }

    func stop() {
        player?.stop()
        player = nil
        end?.resume()
        end = nil
    }

    private func ended(_ which: ObjectIdentifier) {
        // The word of one that was stopped comes late.
        if let player, ObjectIdentifier(player) == which { stop() }
    }

    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        let which = ObjectIdentifier(player)
        Task { @MainActor in self.ended(which) }
    }

    nonisolated func audioPlayerDecodeErrorDidOccur(_ player: AVAudioPlayer, error: (any Error)?) {
        let which = ObjectIdentifier(player)
        Task { @MainActor in self.ended(which) }
    }
}
