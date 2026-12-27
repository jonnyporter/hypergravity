import SwiftUI

struct ProjectMoveMenu: View {
    let project: ProjectRow
    let move: (ProjectMove) async -> Void

    var body: some View {
        if project.canOrganize {
            Button(project.pinned ? Copy.List.unpin : Copy.List.pin, sign: .pin) {
                Task { await move(.pin(!project.pinned)) }
            }
            Button(project.archived ? Copy.List.unarchive : Copy.List.archive, sign: .archive) {
                Task { await move(.archive(!project.archived)) }
            }
        }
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
