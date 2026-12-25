// swift-tools-version: 5.10
import PackageDescription

// The four files of the channel alone, so that they can be tested without an app and a simulator.
let package = Package(
    name: "Channel",
    platforms: [.macOS(.v14), .iOS(.v17)],
    targets: [
        .target(name: "Channel", swiftSettings: [.enableExperimentalFeature("StrictConcurrency")]),
        .testTarget(name: "ChannelTests", dependencies: ["Channel"], resources: [.copy("vector.json")]),
    ]
)
