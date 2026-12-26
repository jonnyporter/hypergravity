import SwiftUI

struct RuleOfferView: View {
    let suggestion: RuleSuggestion
    let onOpenSource: (String) -> Void
    let onSnooze: () -> Void
    let onNever: () -> Void

    @Environment(\.dismiss) private var dismiss

    private var targetLine: String {
        let target = suggestion.projectName.isEmpty
            ? suggestion.displayTargetFile
            : "\(suggestion.projectName) \(suggestion.displayTargetFile)"
        return Copy.Rules.addToFile(target)
    }

    private var previewText: String? {
        let candidate = suggestion.diffPreview ?? suggestion.draftContent
        let trimmed = candidate.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    var body: some View {
        BottomSheet(title: suggestion.displayTitle) {
            VStack(alignment: .leading, spacing: 12) {
                Text(targetLine)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                if !suggestion.sentence.isEmpty {
                    Text(suggestion.sentence)
                        .type(.small)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let previewText {
                    ScrollView([.horizontal, .vertical]) {
                        Text(verbatim: previewText)
                            .type(.monoSmall)
                            .foregroundStyle(HG.ink)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .frame(maxHeight: 200)
                    .padding(10)
                    .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.code) }
                }
                ForEach(Array(suggestion.evidence.prefix(3).enumerated()), id: \.offset) { _, source in
                    if let line = RuleFormatting.sourcesLine([source]) {
                        if let id = source.sessionID, !id.isEmpty {
                            Button(line) { onOpenSource(id) }
                                .buttonStyle(.quiet(HG.ink, .small, alignment: .leading))
                        } else {
                            Text(line).type(.label).foregroundStyle(HG.dim)
                        }
                    }
                }
                NoteBox(text: Copy.Rules.finishOnMac)
                ButtonPair(spacing: 12) {
                    Button(Copy.Rules.notNow, action: onSnooze)
                        .buttonStyle(.pill(.outlined, height: 44, fillsWidth: true))
                    Button(Copy.Rules.neverForThis, action: onNever)
                        .buttonStyle(.quiet(HG.bad, .small, alignment: .center))
                }
                Button(Copy.Rules.cancel) { dismiss() }
                    .buttonStyle(.pill(.outlined, height: 44, fillsWidth: true))
            }
            .padding(.top, 12)
        }
    }
}
