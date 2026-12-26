import SwiftUI

struct LanguageScreen: View {
    @Environment(AppLanguage.self) private var language

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Language.title)
            ScreenPage {
                VStack(spacing: 0) {
                    ChoiceRow(title: language.automaticName, isOn: language.choice == nil, hasRule: false) {
                        language.select(nil)
                    }
                    ForEach(language.available, id: \.self) { tag in
                        ChoiceRow(title: AppLanguage.name(tag), isOn: language.choice == tag) {
                            language.select(tag)
                        }
                    }
                }
                .padding(.horizontal, Space.side)
            }
        }
        .screen()
    }
}
