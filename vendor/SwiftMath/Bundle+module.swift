import Foundation

// The apps compile these sources into themselves, so there is no module bundle of a package.
#if !SWIFT_PACKAGE
private final class SwiftMathIsHere {}
extension Bundle {
    static let module = Bundle(for: SwiftMathIsHere.self)
}
#endif
