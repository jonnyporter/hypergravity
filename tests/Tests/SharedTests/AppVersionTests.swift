import Testing
@testable import Shared

@Suite("AppVersion")
struct AppVersionTests {
    @Test("combines marketing version and build number")
    func shortAndBuild() {
        #expect(AppVersion.format(short: "0.1.0", build: "3") == "0.1.0 (3)")
        #expect(AppVersion.format(short: "0.9.2", build: "20261228.1540") == "0.9.2 (20261228.1540)")
    }

    @Test("handles missing or blank components")
    func missingComponents() {
        #expect(AppVersion.format(short: "0.1.0", build: nil) == "0.1.0")
        #expect(AppVersion.format(short: "0.1.0", build: "  ") == "0.1.0")
        #expect(AppVersion.format(short: nil, build: "3") == "3")
        #expect(AppVersion.format(short: " ", build: "") == "")
    }

    @Test("trims surrounding whitespace")
    func trimsWhitespace() {
        #expect(AppVersion.format(short: " 0.1.0\n", build: " 7 ") == "0.1.0 (7)")
    }
}
