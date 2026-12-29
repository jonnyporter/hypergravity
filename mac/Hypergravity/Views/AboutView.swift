import SwiftUI

/// Name, version, and the licenses of what is inside.
struct AboutView: View {
    @State private var showsLicenses = false

    var body: some View {
        VStack(spacing: 0) {
            if showsLicenses {
                licenses
            } else {
                BlackHoleView(state: .idle, size: 230, framing: .open, touch: .turnAndRipple)
                    .frame(height: 190)
                Text(Copy.Screen.labelHypergravity).type(.serifTitle).foregroundStyle(HG.ink)
                Text(Copy.Screen.labelVersion("\(Self.version)"))
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .textSelection(.enabled)
                    .padding(.top, 6)
                Text(Copy.Screen.labelRunsAgentsAndModelsOnYourMac)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .multilineTextAlignment(.center)
                    .padding(.top, 14)
                Spacer(minLength: 0)
                HStack(spacing: 22) {
                    Button(Copy.Screen.labelLicenses) { showsLicenses = true }
                    Button(Copy.Screen.labelOovraNet) { Outside.open(URL(string: "https://oovra.net")!) }
                }
                .buttonStyle(.macQuiet(HG.accentText))
                Text(Copy.Screen.labelOovraCorp).type(.macNote).foregroundStyle(HG.dim).padding(.top, 8)
            }
        }
        .padding(28)
        .padding(.top, 20)
        .frame(width: 440, height: 480)
        .ignoresSafeArea()
        .windowLife()
        .macLook()
    }

    private var licenses: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                IconButton(.back, Copy.Screen.labelBack) { showsLicenses = false }.atEdge(.leading)
                Text(Copy.Screen.labelLicenses).type(.macTitle).foregroundStyle(HG.ink)
                Spacer()
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    ForEach(Array(Self.licenseParts.enumerated()), id: \.offset) { _, part in
                        Text(verbatim: part)
                            .type(.macMono)
                            .foregroundStyle(HG.muted)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
        }
    }

    static var version: String { AppVersion.display }

    /// The finished app has one file with everything; a build from Xcode only knows the fonts.
    private static let licenseParts: [String] = {
        let names = ["LICENSES", "ghostty", "swiftmath"]
        let text = names
            .compactMap { Bundle.main.url(forResource: $0, withExtension: "txt") }
            .compactMap { try? String(contentsOf: $0, encoding: .utf8) }
            .joined(separator: "\n\n")
        if let file = Bundle.main.url(forResource: "Acknowledgements", withExtension: "txt"),
           let contents = try? String(contentsOf: file, encoding: .utf8) {
            return contents.components(separatedBy: "\n\n")
        }
        return text.components(separatedBy: "\n\n")
    }()
}
