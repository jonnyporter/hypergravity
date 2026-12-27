// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "Release",
    platforms: [.macOS(.v14)],
    dependencies: [.package(path: "../../updater")],
    targets: [
        .executableTarget(name: "release-key", dependencies: [.product(name: "UpdateKit", package: "updater")]),
    ]
)
