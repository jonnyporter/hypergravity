import MediaPlayer

@MainActor
final class HeadphoneRemote {
    private var targets: [(MPRemoteCommand, Any)] = []
    private weak var model: DecisionsModel?

    func attach(_ model: DecisionsModel) {
        detach()
        self.model = model
        let center = MPRemoteCommandCenter.shared()
        let commands: [(MPRemoteCommand, HeadphoneCommand)] = [
            (center.togglePlayPauseCommand, .togglePlayPause),
            (center.playCommand, .play), (center.pauseCommand, .pause), (center.stopCommand, .stop),
            (center.nextTrackCommand, .nextTrack), (center.previousTrackCommand, .previousTrack)
        ]
        for (command, action) in commands {
            let target = command.addTarget { [weak self, weak model] _ in
                Task { @MainActor in
                    guard let model, self?.model === model else { return }
                    switch HeadphoneAction.resolve(action, isQueueOpen: true, isSpeaking: model.reading) {
                    case .startReadAloud, .toggleReadAloud: model.read()
                    case .stopReadAloud: model.silence()
                    case .putAside: model.move()
                    case .goBack: model.move(back: true)
                    case .ignore: break
                    }
                }
                return .success
            }
            targets.append((command, target))
        }
    }

    func detach() {
        model = nil
        for (command, target) in targets { command.removeTarget(target) }
        targets = []
    }
}
