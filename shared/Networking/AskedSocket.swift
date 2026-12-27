import Foundation

/// Asking the helper about finished work. An older helper has no answer, and then nothing is shown.
extension SessionSocket {
    func loadAsked() async {
        if let answer = try? await apiClient.asked(sessionID: sessionID) { take(answer) }
    }

    func checkAsked() async {
        await changeAsked { try await $0.checkAsked(sessionID: $1) }
    }

    func stopAsked() async {
        await changeAsked { try await $0.stopAsked(sessionID: $1) }
    }

    func setAsked(_ pointID: String, fine: Bool) async {
        await changeAsked { try await $0.setAskedPoint(sessionID: $1, pointID: pointID, fine: fine) }
    }

    private func changeAsked(_ change: (APIClient, String) async throws -> AskedAnswer) async {
        do {
            take(try await change(apiClient, sessionID))
        } catch {
            take(AskedAnswer(
                asked: AskedCheck(state: "failed", problem: error.localizedDescription), with: asked?.with
            ))
        }
    }
}
