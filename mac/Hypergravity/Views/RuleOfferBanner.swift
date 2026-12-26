import SwiftUI

struct RuleOfferBanner: View {
    let list: RulesListModel
    @State private var review: RuleSuggestion?

    var body: some View {
        if let item = list.response.suggestions.first(where: { $0.source == .correction }) {
            Rule()
            Text(Copy.Rules.addToFile(item.projectName + " " + item.displayTargetFile)).type(.macRowStrong)
            Text(item.sentence)
            if let sources = item.sourcesLine() { Text(sources).type(.macNote) }
            if let problem = list.problem { Text(problem).foregroundStyle(HG.bad) }
            HStack {
                Button(Copy.Rules.addRule) { review = item }
                Button(Copy.Rules.notNow) { Task { await list.snoozeSuggestion(id: item.id) } }
                Button(Copy.Rules.neverForThis) { Task { await list.neverSuggestion(id: item.id) } }
            }
            .disabled(list.busySuggestionIDs.contains(item.id))
            .sheet(item: $review) { RuleSuggestionReview(item: $0, list: list) }
        }
    }
}
