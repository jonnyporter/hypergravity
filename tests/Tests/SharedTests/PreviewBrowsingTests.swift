import CoreGraphics
import Foundation
import Testing
@testable import Shared

@Suite struct PreviewBrowsingTests {
    let ports = [5173]

    @Test func onlyTheProxyCanCarryAPageRequest() {
        let prefix = "/api/sessions/a/"
        #expect(PreviewAddress.isProxyTarget(prefix + "preview/proxy/5173/?n=1"))
        #expect(PreviewAddress.isProxyTarget(prefix + "preview/proxy/5173/some/page"))
        for path in ["land", "git/push", "preview/proxy/5173/../../../land",
                     "preview/proxy/5173/%2e%2e/land", "preview/proxy/99999/"] {
            #expect(!PreviewAddress.isProxyTarget(prefix + path))
        }
    }

    @Test func onlyProjectPortsReachTheHelper() {
        let page = URL(string: "hg-preview://port-5173/src/main.js?v=1")!
        #expect(PreviewAddress.helperTarget(sessionID: "s1", url: page, allowedPorts: ports)
            == "/api/sessions/s1/preview/proxy/5173/src/main.js?v=1")
        for bad in ["hg-preview://port-8765/api/sessions", "https://port-5173/", "hg-preview://evil.example/",
                    "hg-preview://port-5173/%2e%2e/%2e%2e/sessions", "hg-preview://port-5173/a%2f..%2fb",
                    "hg-preview://user@port-5173/", "hg-preview://port-05173/"] {
            #expect(PreviewAddress.helperTarget(sessionID: "s1", url: URL(string: bad)!, allowedPorts: ports) == nil, "\(bad)")
        }
    }

    @Test func redirectsStayInsideTheProxy() {
        let next = PreviewAddress.address(
            forHelperLocation: "/api/sessions/s1/preview/proxy/5173/login?a=1", sessionID: "s1", allowedPorts: ports)
        #expect(next?.absoluteString == "hg-preview://port-5173/login?a=1")
        for bad in ["https://example.com/", "/api/sessions/s2/preview/proxy/5173/", "/api/sessions/s1/preview/proxy/22/"] {
            #expect(PreviewAddress.address(forHelperLocation: bad, sessionID: "s1", allowedPorts: ports) == nil)
        }
    }

    @Test func thePageCannotAddAKeyOrLeave() {
        let sent = PreviewAddress.requestHeaders([
            "Authorization": "Bearer x", "Cookie": "a=1", "Host": "h", "Accept": "text/html",
        ])
        #expect(sent == ["Accept": "text/html"])
        #expect(PreviewAddress.responseHeaders(["Set-Cookie": "a=1", "Content-Type": "text/css"]) == ["content-type": "text/css"])
        #expect(PreviewAddress.mayOpen(URL(string: "about:blank")!, allowedPorts: ports))
        for bad in ["https://example.com/", "file:///etc/hosts", "hg-preview://port-1/", "tel:1"] {
            #expect(!PreviewAddress.mayOpen(URL(string: bad)!, allowedPorts: ports))
        }
    }

    @Test func socketAsksAreChecked() {
        func open(_ url: String) -> PreviewSocket.Ask? {
            PreviewSocket.ask(["op": "open", "id": 1, "url": url, "protocols": ["vite-hmr", "a b"]], pagePort: 5173, allowedPorts: ports)
        }
        #expect(open("ws://localhost:5173/hmr?t=1")
            == .open(id: 1, port: 5173, pathAndQuery: "/hmr?t=1", protocols: ["vite-hmr"]))
        #expect(open("ws://port-5173/") != nil)
        #expect(open("ws://localhost:8765/ws") == nil)
        #expect(open("wss://example.com/") == nil)
        #expect(open("ws://localhost/%2e%2e/") == nil)
        #expect(PreviewSocket.ask(["op": "send", "id": 1, "base64": "aGk="], pagePort: 5173, allowedPorts: ports)
            == .binary(id: 1, Data("hi".utf8)))
        let long = String(repeating: "a", count: PreviewSocket.maxMessageBytes + 1)
        #expect(PreviewSocket.ask(["op": "send", "id": 1, "text": long], pagePort: 5173, allowedPorts: ports) == nil)
        #expect(PreviewSocket.ask("open", pagePort: 5173, allowedPorts: ports) == nil)
        let answer = PreviewSocket.answer(id: 2, kind: "text", value: "\"); alert(1); (\"")
        #expect(answer.contains("\\\"); alert(1); (\\\""))
    }

    @Test func aPointedElementIsReadCarefully() {
        let pin = PreviewPointing.pin([
            "role": "button", "text": "Save\n  now", "file": "src/Checkout.tsx", "line": 41, "rect": [1, 2, 80, 30],
        ], id: "p1")
        #expect(pin?.label == "button “Save now”, Checkout.tsx:41")
        #expect(pin?.sourceLine == 41)
        #expect(PreviewPointing.pin(["rect": [1, 2]], id: "p2") == nil)
        #expect(PreviewPointing.pin("x", id: "p3") == nil)
    }

    @Test func tapsOutsideThePictureCountForNothing() {
        let picture = CGSize(width: 100, height: 200), frame = CGSize(width: 200, height: 200)
        #expect(PreviewPointing.fraction(of: CGPoint(x: 100, y: 100), picture: picture, in: frame) == CGPoint(x: 0.5, y: 0.5))
        #expect(PreviewPointing.fraction(of: CGPoint(x: 10, y: 100), picture: picture, in: frame) == nil)
    }

    @Test func theScreenSaysWhyNothingShows() {
        func state(_ info: PreviewInfo?, supported: Bool = true) -> PreviewPhoneState {
            .after(.success(PreviewSupportResult(value: info, isSupported: supported)))
        }
        #expect(state(nil, supported: false) == .updateMac)
        #expect(state(PreviewInfo()) == .nothing)
        #expect(state(PreviewInfo(port: 3000, projectPorts: [5173, 3000])) == .running([3000, 5173]))
        #expect(PreviewPhoneState.after(.failure(URLError(.timedOut))) == .unreachable)
        #expect(PreviewPhoneState.nothing.line == Copy.Preview.empty)
    }
}
