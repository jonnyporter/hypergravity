import SwiftUI

struct SavedView: Codable, Equatable, Hashable, Sendable {
    let scope: String
    let query: String

    var request: RequestView? { RequestView(rawValue: scope) }
    var label: String {
        [request?.title, query.isEmpty ? nil : query].compactMap { $0 }.joined(separator: " · ")
    }

    static func matches(_ row: PullRequestSummary, _ query: String) -> Bool {
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty || [row.title, row.author ?? "", String(row.number)].contains {
            $0.localizedCaseInsensitiveContains(text)
        }
    }

    func change(removing: Bool) -> ProjectMergeRulesChange {
        var edit = ProjectMergeRulesChange()
        if removing { edit.forgetView = self } else { edit.saveView = self }
        return edit
    }
}

struct SavedViews: View {
    let saved: [SavedView]
    let scope: RequestView?
    @Binding var query: String
    var select: (RequestView) -> Void = { _ in }
    let edit: (ProjectMergeRulesChange) -> Void

    var body: some View {
        let current = SavedView(scope: scope?.rawValue ?? "issues", query: query.trimmingCharacters(in: .whitespacesAndNewlines))
        let choices = saved.filter { scope == nil ? $0.scope == "issues" : $0.request != nil }
        HStack {
            if scope != nil {
                TextField(Copy.List.requestFilter, text: $query)
                    .textFieldStyle(.plain)
            }
            Menu {
                ForEach(choices, id: \.self) { item in
                    Button(item.label) {
                        query = item.query
                        if let request = item.request { select(request) }
                    }
                }
                Divider()
                if saved.contains(current) {
                    Button(Copy.List.removeView) { edit(current.change(removing: true)) }
                } else {
                    Button(Copy.List.saveView) { edit(current.change(removing: false)) }
                        .disabled((scope == nil && current.query.isEmpty) || current.query.count > 200)
                }
            } label: {
                Label(Copy.List.savedViews, systemImage: "bookmark")
            }
            .fixedSize()
        }
        .padding(.vertical, 6)
    }
}
