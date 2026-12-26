// swift-tools-version: 5.9
import PackageDescription
import Foundation

let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
let vendor = ProcessInfo.processInfo.environment["HYPERGRAVITY_VENDOR"] ?? root.appendingPathComponent("vendor").path
let vt = vendor + "/ghostty-vt.xcframework/macos-arm64_x86_64"
let present = FileManager.default.fileExists(atPath: vt + "/libghostty-vt.a")
let headers: [SwiftSetting] = present ? [.unsafeFlags(["-I", vt + "/Headers"], .when(platforms: [.macOS]))] : []
let link: [LinkerSetting] = present ? [.unsafeFlags(["-L", vt, "-lghostty-vt"], .when(platforms: [.macOS]))] : []

// Tests for the code the phone and the Mac app share. They run on the Mac without a simulator:
//   cd tests && swift test
let package = Package(
    name: "HypergravityShared",
    platforms: [.macOS(.v14), .iOS(.v17)],
    targets: [
        // The apps compile the same sources into themselves.
        .target(name: "SwiftMath", path: "Sources/SwiftMath", exclude: ["LICENSE", "README.md"], resources: [.copy("mathFonts.bundle")]),
        .target(name: "Shared", dependencies: ["SwiftMath"], path: "Sources/Shared", exclude: ["Fonts", "Shaders", "Resources"], swiftSettings: headers, linkerSettings: link),
        .testTarget(
            name: "SharedTests",
            dependencies: ["Shared"],
            resources: [.copy("works.json"), .copy("push_vector.json")], swiftSettings: headers
        ),
    ]
)
