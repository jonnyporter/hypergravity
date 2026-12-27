import Foundation

/// Work that belongs to no project. The Mac makes a folder for it in `~/Hypergravity`, named after the day and
/// the first words, and takes it away again when nothing was made in it.
enum WithoutProject {
    /// Stands for that folder until the session has begun.
    static let folder = "hypergravity://work"

    /// Also for a question, which has an empty folder where nothing can be written.
    static func covers(_ path: String?) -> Bool {
        guard let path else { return false }
        return path == folder || ConversationDisplay.isQuestionFolder(path)
    }

    /// An older Mac only answers questions there. While none has answered yet, nothing is held against it.
    static func onlyAsks(_ path: String?, on status: ServerStatus?) -> Bool {
        covers(path) && status?.workWithoutProject == false
    }

    static func start(_ path: String, mode: AgentMode, on status: ServerStatus?) -> (path: String, mode: AgentMode) {
        path == folder && status?.workWithoutProject != true ? (ConversationDisplay.questionFolder, .ask) : (path, mode)
    }

    /// `~/Hypergravity/2026-12-27 Letter to my landlord`, also after it was made a project.
    static func wasMadeForOne(_ path: String) -> Bool {
        let parts = path.split(separator: "/").suffix(2)
        guard parts.count == 2, let above = parts.first, let name = parts.last, ["Hypergravity", "Hypergravity Files"].contains(above) else { return false }
        return name.prefixMatch(of: #/\d{4}-\d{2}-\d{2}( |$)/#) != nil
    }

    static func note(on status: ServerStatus?) -> String {
        onlyAsks(folder, on: status) ? Copy.Screen.emptyFolder : Copy.Screen.ownFolder
    }
}

extension SessionSummary {
    var hasNoProject: Bool { withoutProject || WithoutProject.covers(workspacePath) }

    /// For lines that say it only where there is one.
    var projectName: String? { hasNoProject ? nil : workspaceName }
}
