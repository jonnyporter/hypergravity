import Foundation

struct PreparedPrompt: Equatable, Sendable {
    let text: String
    let source: String
    let folder: String?
    let warning: String?

    init(project: String?, prompt: String, from: String?, paths: [String]) {
        text = prompt
        source = from.map(GlanceCopy.linkSource) ?? GlanceCopy.linkSourceUnknown
        if let project {
            let matches = Set(paths.filter { $0 == project || ($0 as NSString).lastPathComponent == project })
            folder = matches.count == 1 ? matches.first : nil
            warning = folder == nil ? GlanceCopy.linkUnknownProject(project) : nil
        } else {
            folder = nil
            warning = nil
        }
    }
}

extension GlanceDeepLink.GuestLink {
    /// Only the built-in relay receives the fragment in its browser page.
    var browserURL: URL? {
        var parts = URLComponents(string: "https://oovra-relay.pages.dev/guest")
        parts?.fragment = [roomID, guestProof, macPublicKey, guestID, noisePSK].joined(separator: ".")
        return parts?.url
    }
}
