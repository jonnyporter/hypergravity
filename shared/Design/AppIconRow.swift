import ImageIO
import SwiftUI

enum DeviceIcon: String, CaseIterable {
    case original = "AppIcon", lens = "AppIconLens", waves = "AppIconWaves"

    init(stored: String?) {
        self = stored.flatMap(Self.init(rawValue:)) ?? .original
    }

    var name: String {
        switch self {
        case .original: Copy.List.iconOriginal
        case .lens: Copy.List.iconLens
        case .waves: Copy.List.iconWaves
        }
    }

    func picture(dark: Bool) -> String {
        rawValue + (dark ? "-Dark" : "-Default")
    }

    func image(dark: Bool) -> CGImage? {
        let resources = Bundle(for: IconResources.self)
        guard let url = resources.url(forResource: picture(dark: dark), withExtension: "png"),
              let source = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
        return CGImageSourceCreateImageAtIndex(source, 0, nil)
    }

    #if os(macOS)
    static let key = "AppIconChoice"
    static var current: Self { Self(stored: UserDefaults.standard.string(forKey: key)) }

    @MainActor static func apply() {
        let icon = current
        let dark = NSApp.effectiveAppearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
        let url = Bundle.main.url(forResource: icon.picture(dark: dark), withExtension: "png")
        NSApp.applicationIconImage = icon == .original ? nil : url.flatMap(NSImage.init(contentsOf:))
    }
    #else
    @MainActor static var current: Self { Self(stored: UIApplication.shared.alternateIconName) }
    #endif
}

private final class IconResources: NSObject {}

struct AppIconRow: View {
    @Environment(\.colorScheme) private var scheme
    @Environment(\.scenePhase) private var phase
    @State private var selected = DeviceIcon.original
    @State private var changing = false
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(Copy.List.iconSetting).type(.row).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
            HStack(alignment: .top, spacing: 8) {
                ForEach(DeviceIcon.allCases, id: \.self) { icon in
                    Button { choose(icon) } label: {
                        VStack(spacing: 4) {
                            Group {
                                if let image = icon.image(dark: scheme == .dark) {
                                    Image(decorative: image, scale: 1).resizable()
                                }
                            }
                                .frame(width: 72, height: 72)
                                .padding(3)
                                .overlay {
                                    if selected == icon {
                                        RoundedRectangle(cornerRadius: 20).strokeBorder(HG.accentText, lineWidth: 2)
                                        Image(systemName: "checkmark.circle.fill")
                                            .foregroundStyle(.white, HG.accentText)
                                            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomTrailing)
                                    }
                                }
                            Text(icon.name).type(.label).foregroundStyle(HG.ink)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .frame(maxWidth: .infinity)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(icon.name)
                    .accessibilityAddTraits(selected == icon ? .isSelected : [])
                }
            }
            .frame(maxWidth: 380)
            .disabled(changing)
            if failed {
                Text(Copy.List.iconFailed).type(.label).foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .onAppear { selected = .current }
        .onChange(of: phase) { if phase == .active { selected = .current } }
    }

    private func choose(_ icon: DeviceIcon) {
        failed = false
        guard icon != selected else { return }
        #if os(macOS)
        UserDefaults.standard.set(icon.rawValue, forKey: DeviceIcon.key)
        DeviceIcon.apply()
        selected = .current
        DistributedNotificationCenter.default().postNotificationName(
            .init("net.oovra.hypergravity.icon"), object: nil, userInfo: nil, deliverImmediately: true)
        #else
        changing = true
        Task { @MainActor in
            do { try await UIApplication.shared.setAlternateIconName(icon == .original ? nil : icon.rawValue) }
            catch { failed = true }
            selected = .current
            changing = false
        }
        #endif
    }
}
