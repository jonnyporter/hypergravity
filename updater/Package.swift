// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "updater",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "UpdateKit", targets: ["UpdateKit"]),
        .library(name: "UpdateDelivery", targets: ["UpdateDelivery"]),
        .executable(name: "hypergravity-update", targets: ["hypergravity-update"]),
        .executable(name: "update-check", targets: ["update-check"]),
    ],
    targets: [
        .systemLibrary(name: "Removal"),
        .target(name: "UpdateKit", dependencies: ["Removal"]),
        .executableTarget(name: "update-check", dependencies: ["UpdateKit"]),
        .target(name: "UpdateDelivery", dependencies: ["UpdateKit"]),
        .executableTarget(name: "hypergravity-update", dependencies: ["UpdateKit"]),
        .testTarget(name: "UpdateKitTests", dependencies: ["UpdateKit", "UpdateDelivery"]),
    ]
)
