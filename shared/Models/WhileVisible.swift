/// Keep a subscription for the lifetime of a SwiftUI task without waking on a timer.
func waitForCancellation() async {
    let (stream, end) = AsyncStream<Void>.makeStream()
    defer { end.finish() }
    for await _ in stream {}
}

/// The load continues on the Mac. Progress readers can wait until the phone returns.
@MainActor
final class ProgressReaders {
    private var waiting: [AsyncStream<Void>.Continuation] = []
    var paused = false {
        didSet {
            guard !paused else { return }
            for reader in waiting { reader.finish() }
            waiting.removeAll()
        }
    }

    func wait() async {
        while paused && !Task.isCancelled {
            let (stream, end) = AsyncStream<Void>.makeStream()
            waiting.append(end)
            for await _ in stream {}
        }
    }
}
