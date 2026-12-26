// swift-tools-version: 5.9
import PackageDescription

// Tests for the code the phone and the Mac app share. They run on the Mac without a simulator:
//   cd tests && swift test
let package = Package(
    name: "HypergravityShared",
    platforms: [.macOS(.v14), .iOS(.v17)],
    targets: [
        .target(name: "Shared", path: "Sources/Shared", exclude: ["Fonts", "Shaders"]),
        .testTarget(
            name: "SharedTests",
            dependencies: ["Shared"],
            resources: [.copy("works.json"), .copy("push_vector.json")]
        ),
    ]
)
