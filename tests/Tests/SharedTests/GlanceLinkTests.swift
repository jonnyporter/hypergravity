import Foundation
import Testing
@testable import Shared

struct GlanceLinkTests {
    @Test func linksCannotPickBetweenProjectsOrEscalateDraftRights() throws {
        let url = "hypergravity://new?project=notes&prompt=read%20this&from=Mail%0D%0A&auto=true&sandbox=off&mode=auto"
        guard case let .newPrompt(project, text, source) = GlanceDeepLink.parse(url) else {
            Issue.record("Expected a prepared prompt")
            return
        }
        let paths = ["/left/notes", "/right/notes"]
        let draft = PreparedPrompt(project: project, prompt: text, from: source, paths: paths)
        #expect(draft.folder == nil)
        #expect(draft.warning == GlanceCopy.linkUnknownProject("notes"))
        #expect(draft.text == "read this")
        #expect(draft.source == GlanceCopy.linkSource("Mail"))
        let exact = PreparedPrompt(project: paths[1], prompt: "", from: nil, paths: paths)
        #expect(exact.folder == paths[1])
        #expect(exact.source == GlanceCopy.linkSourceUnknown)
        let duplicate = PreparedPrompt(project: "notes", prompt: "", from: nil, paths: [paths[0], paths[0]])
        #expect(duplicate.folder == paths[0])
    }

    @Test func guestCredentialsStayInTheFragment() throws {
        let link = GlanceDeepLink.GuestLink(roomID: "room", guestProof: "proof", macPublicKey: "pub",
                                           guestID: "guest", noisePSK: "secret")
        let url = try #require(link.browserURL)
        #expect(url.scheme == "https")
        #expect(url.host == "oovra-relay.pages.dev")
        #expect(url.path == "/guest")
        #expect(url.query == nil)
        #expect(url.fragment == "room.proof.pub.guest.secret")
    }
}
