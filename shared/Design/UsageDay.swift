import SwiftUI

struct UsageDay: View {
    let day: WorkerCost.Day
    let local: Bool

    var body: some View {
        if day.models.isEmpty {
            summary
        } else {
            DisclosureGroup {
                ForEach(day.models) { model in
                    VStack(alignment: .leading, spacing: 3) {
                        Text(verbatim: model.id.isEmpty ? Copy.Workers.unknownModel : model.id)
                        Text(verbatim: model.line(isLocal: local)).foregroundStyle(HG.muted)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 5)
                    .accessibilityElement(children: .combine)
                }
            } label: {
                summary
            }
        }
    }

    private var summary: some View {
        let cost = WorkerCost(tokensIn: day.tokensIn, tokensCached: day.tokensCached, tokensOut: day.tokensOut, estimatedUSD: day.estimatedUSD)
        return Text(verbatim: day.day + " · " + cost.line(isLocal: local))
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
    }
}
