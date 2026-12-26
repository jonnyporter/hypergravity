import SwiftUI

struct LanguageSettingsView: View {
    @Environment(AppLanguage.self) private var language

    var body: some View {
        PageScroll {
            MacLabel(Copy.Language.title)
            MacChoiceRow(title: language.automaticName, isOn: language.choice == nil, hasRule: false) {
                language.select(nil)
            }
            ForEach(language.available, id: \.self) { tag in
                MacChoiceRow(title: AppLanguage.name(tag), isOn: language.choice == tag) {
                    language.select(tag)
                }
            }
            Text(Copy.Language.note).type(.macNote).foregroundStyle(HG.muted).padding(.top, 12)
        }
    }
}
