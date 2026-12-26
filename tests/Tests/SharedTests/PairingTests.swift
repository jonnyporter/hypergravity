import Foundation
import Testing
@testable import Shared

/// What a phone reads from a code, and what it keeps.
struct PairingTests {
    private let one = Base64URL.encodeNoPad(Data(repeating: 7, count: 32))
    private let two = Base64URL.encodeNoPad(Data(repeating: 9, count: 32))
    private let three = Base64URL.encodeNoPad(Data(repeating: 11, count: 32))

    /// As `new_pairing_code` in the helper writes it.
    private var link: String {
        "hypergravity://pair?lan=http%3A//192.168.1.24%3A8765&tailscale=&name=Work%20%26%20Play&server_id=mac-1"
            + "&mac=\(one)&invite=\(two)&token=0&relay=https%3A//relay.example&place=room-0123456789abcdef&proof=\(three)"
    }

    @Test func theCode() throws {
        let config = try #require(ConnectionConfig.parsePairingURI(link))
        #expect(config.macName == "Work & Play")
        #expect(config.lanURL == "http://192.168.1.24:8765")
        #expect(config.tailscaleURL == nil)
        #expect(config.serverID == "mac-1")
        #expect(config.wormholeURL == "https://relay.example")
        #expect(config.wormholeKey == three)
        #expect(config.keys?.mac == Data(repeating: 7, count: 32))
        #expect(config.keys?.secret == Data(repeating: 9, count: 32))
        #expect(config.isConfigured)
        #expect(!config.isThisMac)
        #expect(ActiveRoute.allCases.filter(config.isSetUp) == [.lan, .wormhole])
        #expect(!ConnectionConfig.isFromOldMac(link))
    }

    @Test func codesThatAreNotWhole() {
        for part in ["&mac=\(one)", "&invite=\(two)", "&proof=\(three)"] {
            #expect(ConnectionConfig.parsePairingURI(link.replacingOccurrences(of: part, with: "")) == nil, "\(part)")
        }
        #expect(ConnectionConfig.parsePairingURI(link + "&mac=\(three)") == nil)
        #expect(ConnectionConfig.parsePairingURI(link.replacingOccurrences(of: one, with: String(one.dropLast()))) == nil)
    }

    @Test func aCodeFromAnOldMac() {
        let old = "hypergravity://pair?lan=http://192.168.1.24:8765&tailscale=&token=abc&name=Mac&server_id=mac-1"
        #expect(ConnectionConfig.parsePairingURI(old) == nil)
        #expect(ConnectionConfig.isFromOldMac(old))
        #expect(!ConnectionConfig.isFromOldMac("https://example.com/?token=abc"))
    }

    @Test func theKeyOfAnOlderVersionOpensNothing() {
        let before = ConnectionConfig(macName: "Mac", lanURL: "http://192.168.1.24:8765", token: "abc")
        #expect(!before.isConfigured)
        #expect(before.keys == nil)
    }

    @Test func plainHTTPStaysOnThisMac() {
        #expect(ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:8765", token: "abc").isThisMac)
        for address in ["http://192.168.1.24:8765", "http://127.0.0.1.example.com:8765", "http://localhost.example:1", ""] {
            #expect(!ConnectionConfig(macName: "Mac", lanURL: address, token: "abc").isThisMac, "\(address)")
        }
    }
}

/// What the relay knows comes up to the screen, and the words for developers don't.
struct RelayProblemTests {
    private let words: [(RelayProblem, String)] = [
        (.macNotThere, "Your Mac isn’t connected to the relay."),
        (.tooManyDevices, "Too many devices are connected to the relay."),
        (.keyRefused, "The relay rejected this pairing key. Scan the QR code on your Mac to pair again."),
        (.replyTooLarge, "The response from your Mac is too large for the relay."),
    ]

    @Test func itsWordsComeUp() {
        for (problem, words) in words {
            let error = APIError.from(MacChannelError.relay(problem))
            #expect(error.localizedDescription == words)
            guard let issue = ConnectionIssue(error: error, network: nil, config: nil) else {
                // The Mac is there then, so the screen stays and shows the words beside what failed.
                #expect(problem == .replyTooLarge)
                continue
            }
            #expect(issue.message.hasPrefix(words))
            #expect(issue.isFixedByPairing == (problem == .keyRefused))
        }
    }

    @Test func theWordsForDevelopersStayAway() {
        for error in [MacChannelError.ended, .timedOut, .closed(code: 1011, reason: "Traceback")] {
            #expect(APIError.from(error).localizedDescription == "Couldn’t reach your Mac.")
        }
        #expect(APIError.untrustedServer("Port 80").localizedDescription == "Something else responded instead of your Mac.")
    }

    /// Several ways were tried, and a person hears about one of them.
    @Test func whatIsToldFirst() {
        func told(_ errors: APIError...) -> String { APIClient.worst(errors).localizedDescription }
        let quiet = APIError.networkError(""), other = APIError.untrustedServer(""), relay = APIError.relay(.macNotThere)
        #expect(told(quiet, relay) == words[0].1)
        #expect(told(relay, other, quiet) == words[0].1)
        #expect(told(quiet, relay, .unauthorized) == APIError.unauthorized.localizedDescription)
        #expect(told(other, quiet) == quiet.localizedDescription)
        #expect(told(other) == other.localizedDescription)
    }
}
