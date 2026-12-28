import CoreGraphics
import Foundation
import Testing
@testable import HandsKit

@Suite struct MacCheckTests {
    @Test func onlyTheCurrentDesktopIsOpen() {
        var facts: [String: Any] = [kCGSessionOnConsoleKey as String: true, kCGSessionLoginDoneKey as String: true,
                                    kCGSessionUserIDKey as String: getuid()]
        #expect(MacCheck.lockState(nil, front: "editor") == nil)
        #expect(MacCheck.lockState([:], front: "editor") == nil)
        #expect(MacCheck.lockState(facts, front: nil) == nil)
        #expect(MacCheck.lockState(facts, front: "editor") == false)
        #expect(MacCheck.lockState(facts, front: "com.apple.loginwindow") == true)
        #expect(MacCheck.lockState(facts, front: "") == nil)
        facts["CGSSessionScreenIsLocked"] = "unknown"
        #expect(MacCheck.lockState(facts, front: "editor") == nil)
        facts["CGSSessionScreenIsLocked"] = true
        #expect(MacCheck.lockState(facts, front: "editor") == true)
        facts["CGSSessionScreenIsLocked"] = nil
        facts[kCGSessionOnConsoleKey as String] = false
        #expect(MacCheck.lockState(facts, front: "editor") == true)
        facts[kCGSessionOnConsoleKey as String] = true
        facts[kCGSessionUserIDKey as String] = getuid() &+ 1
        #expect(MacCheck.lockState(facts, front: "editor") == true)
    }
}
