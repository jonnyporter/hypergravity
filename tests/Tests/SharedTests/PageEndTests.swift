import CoreGraphics
import Testing
@testable import Shared

@Suite struct PageEndTests {
    @Test func scrollingUpByHandStopsFollowing() {
        var following = Following()
        following.moved(to: 1000, start: 0, end: 1000, byHand: false)
        #expect(following.isOn)
        following.moved(to: 990, start: 0, end: 1000, byHand: true)
        #expect(!following.isOn)
        #expect(following.correction(offset: 990, start: 0, end: 1400, byHand: false) == nil)
    }

    @Test func growingTextIsFollowedOnlyAtTheEnd() {
        var following = Following()
        following.moved(to: 1000, start: 0, end: 1000, byHand: false)
        #expect(following.correction(offset: 1000, start: 0, end: 1200, byHand: false) == 1200)
        #expect(following.correction(offset: 1000, start: 0, end: 1200, byHand: true) == nil)
    }

    @Test func itNeverStaysPastTheEnd() {
        var following = Following()
        following.moved(to: 5000, start: 0, end: 9000, byHand: true)
        following.moved(to: 4000, start: 0, end: 9000, byHand: true)
        #expect(!following.isOn)
        #expect(following.correction(offset: 4000, start: 0, end: 700, byHand: false) == 700)
    }

    @Test func comingBackDownFollowsAgain() {
        var following = Following()
        following.moved(to: 900, start: 0, end: 1000, byHand: true)
        following.moved(to: 500, start: 0, end: 1000, byHand: true)
        #expect(!following.isOn)
        following.moved(to: 800, start: 0, end: 1000, byHand: true)
        #expect(!following.isOn)
        following.moved(to: 960, start: 0, end: 1000, byHand: true)
        #expect(following.isOn)
    }

    @Test func aShortPageIsAlwaysAtItsEnd() {
        var following = Following()
        following.moved(to: 0, start: 0, end: 0, byHand: false)
        following.moved(to: -80, start: 0, end: 0, byHand: true)
        #expect(following.isOn)
    }

    @Test func aLongConversationStartsWithItsNewestPart() {
        var window = TranscriptWindow()
        #expect(window.hidden(of: 40) == 0)
        #expect(window.hidden(of: 200) == 140)
        window.changed(count: 200, isAtEnd: true)
        window.changed(count: 210, isAtEnd: false)
        // What is being read does not lose lines above it.
        #expect(window.hidden(of: 210) == 140)
        window.showEarlier(of: 210)
        #expect(window.hidden(of: 210) == 80)
        window.showEarlier(of: 210)
        window.showEarlier(of: 210)
        #expect(window.hidden(of: 210) == 0)
        window.changed(count: 210, isAtEnd: false)
        #expect(window.hidden(of: 210) == 0)
        window.changed(count: 211, isAtEnd: true)
        #expect(window.hidden(of: 211) == 151)
    }

    @Test func somethingIsAlwaysOnThePage() {
        var window = TranscriptWindow()
        window.changed(count: 200, isAtEnd: true)
        #expect(window.hidden(of: 3) == 2)
        window.changed(count: 0, isAtEnd: true)
        #expect(window.hidden(of: 3) == 0)
    }
}
