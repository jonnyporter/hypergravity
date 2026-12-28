import SwiftUI

struct ProjectMoveMenu: View {
    let project: ProjectRow
    let move: (ProjectMove) async -> Void

    var body: some View {
        if project.canOrganize {
            if !project.missing {
                Button(project.pinned ? Copy.List.unpin : Copy.List.pin, sign: .pin) {
                    Task { await move(.pin(!project.pinned)) }
                }
            }
            let archive = project.missing ? Copy.Project.archiveMissing : Copy.List.archive
            Button(project.archived ? Copy.List.unarchive : archive, sign: .archive) {
                Task { await move(.archive(!project.archived)) }
            }
        }
    }
}

/// Opening a folder does not transfer the old folder's permissions to it.
struct MissingProjectMenu: View {
    let project: ProjectRow
    let find: () -> Void
    let check: () async -> Void
    let move: (ProjectMove) async -> Void

    var body: some View {
        Menu {
            Text(verbatim: PathWords.short(project.path))
            Button(Copy.Project.findFolder, action: find)
            Button(Copy.Screen.labelCheckAgain) { Task { await check() } }
            ProjectMoveMenu(project: project, move: move)
        } label: {
            Text(Copy.Project.missingFolder).type(Sized.note).foregroundStyle(HG.bad)
        }
        .accessibilityLabel([project.name, Copy.Project.missingFolder].joined(separator: ", "))
    }
}

struct MoveReceipt: View {
    let message: String
    @State private var visible = true

    var body: some View {
        if visible {
            Text(verbatim: message)
                .foregroundStyle(HG.ink)
                .padding(12)
                .background(HG.raised, in: RoundedRectangle(cornerRadius: 10))
                .accessibilityAddTraits(.isStaticText)
                .task {
                    AccessibilityNotification.Announcement(message).post()
                    try? await Task.sleep(for: .seconds(3))
                    visible = false
                }
        }
    }
}
