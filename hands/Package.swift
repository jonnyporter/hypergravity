// swift-tools-version: 6.0
import PackageDescription

/// Gives a program without a bundle its name for macOS.
func info(_ path: String) -> [LinkerSetting] {
    [.unsafeFlags(["-Xlinker", "-sectcreate", "-Xlinker", "__TEXT", "-Xlinker", "__info_plist", "-Xlinker", path])]
}

// The program that works in the windows of other apps, and an app of our own to try it on.
let package = Package(
    name: "hypergravity-hands",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "hypergravity-hands", targets: ["hypergravity-hands"]),
        .executable(name: "HandsTestApp", targets: ["HandsTestApp"]),
    ],
    targets: [
        .target(name: "HandsKit"),
        .executableTarget(
            name: "hypergravity-hands", dependencies: ["HandsKit"], exclude: ["Info.plist"],
            linkerSettings: info("Sources/hypergravity-hands/Info.plist")
        ),
        .executableTarget(
            name: "HandsTestApp", dependencies: ["Presence"], path: "TestApp", exclude: ["Info.plist", "bundle.sh"],
            linkerSettings: info("TestApp/Info.plist")
        ),
        // Whether somebody is at this Mac. The test app and its tests run only while nobody is.
        .target(name: "Presence", path: "Tests/Presence"),
        .testTarget(name: "HandsKitTests", dependencies: ["HandsKit"]),
        .testTarget(name: "LiveTests", dependencies: ["HandsKit", "hypergravity-hands", "HandsTestApp", "Presence"]),
    ]
)
