import AppKit

@main
enum Main {
    @MainActor private static let delegate = AppDelegate()

    @MainActor
    static func main() {
        SurePrompt.install()
        let application = NSApplication.shared
        application.delegate = delegate
        #if HG_SWIFTMATH
        MathRendererRegistry.useSwiftMath()
        #endif
        #if HG_TESTING
        application.setActivationPolicy(.accessory)
        #else
        application.setActivationPolicy(.regular)
        #endif
        application.run()
    }
}
