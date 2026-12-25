// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "DeckelCore",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .library(name: "DeckelModel", targets: ["DeckelModel"]),
        .library(name: "CommandRunner", targets: ["CommandRunner"]),
        .library(name: "LocalStore", targets: ["LocalStore"]),
        .library(name: "GitWorkspace", targets: ["GitWorkspace"]),
        .library(name: "CheckpointKit", targets: ["CheckpointKit"]),
        .library(name: "LandedWork", targets: ["LandedWork"]),
        .library(name: "GateRunner", targets: ["GateRunner"]),
        .library(name: "ProcessDeck", targets: ["ProcessDeck"]),
        .library(name: "DeckelCore", targets: ["DeckelCore"]),
        .library(name: "DeckelAgentKit", targets: ["DeckelAgentKit"]),
    ],
    targets: [
        .target(
            name: "DeckelModel",
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .target(
            name: "CommandRunner",
            dependencies: ["DeckelModel"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .target(
            name: "LocalStore",
            dependencies: ["DeckelModel"],
            swiftSettings: [.swiftLanguageMode(.v6)],
            linkerSettings: [.linkedLibrary("sqlite3")]
        ),
        .target(
            name: "CheckpointKit",
            dependencies: ["DeckelModel", "CommandRunner", "LocalStore"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .target(
            name: "GitWorkspace",
            dependencies: ["DeckelModel", "CommandRunner", "CheckpointKit", "LocalStore"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .target(
            name: "LandedWork",
            dependencies: ["DeckelModel", "CommandRunner", "CheckpointKit", "GitWorkspace", "LocalStore"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .target(
            name: "GateRunner",
            dependencies: ["DeckelModel", "CommandRunner", "CheckpointKit", "LocalStore"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .target(
            name: "ProcessDeck",
            dependencies: ["DeckelModel", "CommandRunner"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .target(
            name: "DeckelCore",
            dependencies: [
                "DeckelModel",
                "CommandRunner",
                "LocalStore",
                "GitWorkspace",
                "LandedWork",
                "CheckpointKit",
                "GateRunner",
                "ProcessDeck",
            ],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .target(
            name: "DeckelAgentKit",
            dependencies: ["DeckelCore"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
        .testTarget(
            name: "DeckelCoreTests",
            dependencies: ["DeckelCore", "DeckelAgentKit"],
            swiftSettings: [.swiftLanguageMode(.v6)]
        ),
    ]
)
