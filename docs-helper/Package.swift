// swift-tools-version: 6.0
import PackageDescription

// Reads PDFs and runs on-device OCR for the helper using OS frameworks only.
let package = Package(
    name: "hypergravity-docs",
    platforms: [.macOS(.v14)],
    products: [.executable(name: "hypergravity-docs", targets: ["hypergravity-docs"])],
    targets: [
        .target(name: "DocsKit"),
        .executableTarget(name: "hypergravity-docs", dependencies: ["DocsKit"]),
        .testTarget(name: "DocsKitTests", dependencies: ["DocsKit"]),
    ]
)
