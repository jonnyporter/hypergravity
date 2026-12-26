// swift-tools-version: 5.9
import PackageDescription

// How the iPhone app pairs and what it keeps, on this Mac, against the real helper and without a simulator:
//   cd tests/Phone && swift test
let package = Package(
    name: "Phone",
    platforms: [.macOS(.v14)],
    targets: [
        .target(name: "Phone", exclude: ["shared/Fonts", "shared/Shaders"]),
        .testTarget(name: "PhoneTests", dependencies: ["Phone"]),
    ]
)
