// swift-tools-version: 6.0
import PackageDescription

// The program that the helper asks about folders. What it knows is in DeckelCore, which Deckel uses as well.
let package = Package(
    name: "hypergravity-engine",
    platforms: [.macOS(.v14)],
    products: [.executable(name: "hypergravity-engine", targets: ["hypergravity-engine"])],
    dependencies: [.package(path: "DeckelCore")],
    targets: [
        .target(name: "EngineKit", dependencies: [.product(name: "DeckelCore", package: "DeckelCore")]),
        .executableTarget(name: "hypergravity-engine", dependencies: ["EngineKit", .product(name: "DeckelCore", package: "DeckelCore")]),
        .testTarget(name: "EngineKitTests", dependencies: ["EngineKit"]),
    ]
)
