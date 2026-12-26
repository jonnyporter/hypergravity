// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "updater",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "UpdateKit", targets: ["UpdateKit"]),
        .executable(name: "update-check", targets: ["update-check"]),
    ],
    targets: [
        .target(name: "UpdateKit"),
        .executableTarget(name: "update-check", dependencies: ["UpdateKit"]),
        .testTarget(name: "UpdateKitTests", dependencies: ["UpdateKit"]),
    ]
)
