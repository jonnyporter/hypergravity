import CoreGraphics
import Foundation
import Testing
@testable import HandsKit

private struct NoPictures: Pictures {
    func take(_ window: CGWindowID, part: CGRect?, most: Int) throws -> CGImage { throw Trouble(.noWindow, "") }
}

@Suite struct SiteTests {
    private func makeDesk() -> Desk {
        let watch = Watch(senses: FakeSenses(), tell: { _ in })
        let room = Desk.Room(watch: watch, stage: Stage(watch: watch, mayLift: { _ in false }), pictures: NoPictures(), things: Counter(), windows: Counter())
        return Desk(app: AppName(id: "com.apple.Safari", name: "Safari"), pid: 1, room: room)
    }

    private func makeView(desk: Desk, found: [Int: Reader.Found], site: String? = "bank.example", address: String? = "https://bank.example/") -> Desk.View {
        let window = Windows.Window(number: 1, element: .app(1), title: "Bank", frame: CGRect(x: 0, y: 0, width: 800, height: 600), isModal: false, isMinimised: false, isMain: true)
        let state = WindowState(app: desk.app, window: 1, title: "Bank", site: site, address: address, size: [800, 600], states: [], things: [], more: 0, others: [])
        return Desk.View(window: window, top: .app(1), topFrame: window.frame, id: 1, state: state, found: found, secrets: [], scroller: nil, silent: [])
    }

    @Test(arguments: [
        ("https://example.com/a/b?c=1#d", "example.com"),
        ("http://example.com", "example.com"),
        ("HTTPS://WWW.Example.COM/Path", "example.com"),
        ("https://www.sub.example.com/", "sub.example.com"),
        ("https://www2.example.com/", "www2.example.com"),
        ("https://sub.www.example.com/", "sub.www.example.com"),
        ("https://www.com/", "www.com"),
        ("https://www.example.com./path", "example.com"),
        ("https://alice:secret@www.example.com/a", "example.com"),
        ("https://example.com/hello world?q=a b", "example.com"),
        ("http://www.example.com:80/a", "example.com"),
        ("https://www.example.com:443/a", "example.com"),
        ("http://example.com:443/a", "example.com:443"),
        ("https://example.com:80/a", "example.com:80"),
        ("http://localhost:3000/app", "localhost:3000"),
        ("http://localhost/app", "localhost"),
        ("https://www.example.com:8443/a", "example.com:8443"),
        ("http://127.0.0.1:8080/", "127.0.0.1:8080"),
        ("http://[::1]:8080/a", "[::1]:8080"),
        ("http://[::1]:80/a", "[::1]"),
        ("https://[2001:DB8::1]/a", "[2001:db8::1]"),
    ])
    func httpAndHttpsGiveTheHost(_ address: String, _ expected: String) {
        #expect(Site.of(address) == expected)
    }

    @Test(arguments: [
        ("blob:https://www.Example.com/550e8400-e29b-41d4-a716-446655440000", "example.com"),
        ("blob:https://example.com:8443/550e8400", "example.com:8443"),
        ("blob:http://example.com:80/550e8400", "example.com"),
        ("BLOB:chrome-extension://abcdef/550e8400", "chrome-extension://abcdef"),
        ("blob:file:///Users/jane/report.html", "file:"),
    ])
    func blobGivesTheAddressInsideIt(_ address: String, _ expected: String) {
        #expect(Site.of(address, around: "other.example") == expected)
    }

    @Test(arguments: [
        "blob:null/550e8400",
        "blob:",
        "blob:about:blank",
        "blob:data:text/html,<h1>Hi</h1>",
    ])
    func blobWithoutInnerOriginHasNoSite(_ address: String) {
        #expect(Site.of(address, around: "bank.example") == nil)
    }

    @Test(arguments: [
        "about:blank",
        "about:srcdoc",
        "ABOUT:BLANK",
        "data:text/html,<h1>Hello world</h1>",
        "DATA:text/plain;base64,SGk=",
    ])
    func aboutAndDataTakeTheSiteAroundThem(_ address: String) {
        #expect(Site.of(address, around: "example.com") == "example.com")
        #expect(Site.of(address) == nil)
        #expect(Site.of(address, around: "") == nil)
    }

    @Test(arguments: [
        "file:///Users/jane/invoice.html",
        "file://localhost/Users/jane/My Report.html",
        "FILE:///tmp/a.html",
    ])
    func fileIsFile(_ address: String) {
        #expect(Site.of(address, around: "example.com") == "file:")
    }

    @Test(arguments: [
        ("chrome://settings/privacy", "chrome://settings"),
        ("chrome-extension://abcdef123456/popup.html", "chrome-extension://abcdef123456"),
        ("safari-web-extension://1234-5678/page.html", "safari-web-extension://1234-5678"),
        ("ftp://Files.Example.com/pub/a.zip", "ftp://files.example.com"),
        ("mailto:alice@example.com", "mailto:"),
        ("favorites://", "favorites:"),
    ])
    func otherSchemesKeepSchemeAndHost(_ address: String, _ expected: String) {
        #expect(Site.of(address) == expected)
    }

    @Test(arguments: ["", "   ", "not a url", "/Users/jane/a.html", "https://", "http:///path"])
    func brokenOrEmptyHasNoSite(_ address: String) {
        #expect(Site.of(address) == nil)
    }

    @Test func nestedFramesResolveFromOutermostToInnermost() {
        #expect(Site.nested(["https://shop.example/orders", "https://pay.example/frame", "about:srcdoc"]) == "pay.example")
        #expect(Site.nested(["https://shop.example/orders", "data:text/html"]) == "shop.example")
        #expect(Site.nested(["https://shop.example/orders", nil, "about:blank"]) == nil)
        #expect(Site.nested(["https://shop.example/orders", "blob:about:blank"]) == nil)
    }

    @Test func readsAddressesWithoutCredentialsOrDataBodies() throws {
        let url = try #require(URL(string: "https://alice:secret@www.example.com:8443/a?x=1#f"))
        #expect(Site.address(of: url as NSURL) == "https://www.example.com:8443/a?x=1#f")
        #expect(Site.address(of: "  https://alice@example.com/b  " as NSString) == "https://example.com/b")
        #expect(Site.address(of: "https://:secret@example.com/c" as NSString) == "https://example.com/c")
        #expect(Site.address(of: "blob:https://alice:secret@example.com/uuid" as NSString) == "blob:https://example.com/uuid")
        #expect(Site.address(of: "mailto:alice@example.com" as NSString) == "mailto:alice@example.com")

        let dataAddress = Site.address(of: "data:text/html;base64,PGgxPlNlY3JldDwvaDE+" as NSString)
        #expect(dataAddress == "data:text/html;base64")
        #expect(Site.of(dataAddress, around: "shop.example") == "shop.example")
        #expect(Site.address(of: "data:,secret" as NSString) == "data:")

        let long = "https://alice:secret@example.com/" + String(repeating: "a", count: 3_000)
        let capped = try #require(Site.address(of: long as NSString))
        #expect(capped.count == Reader.maxText)
        #expect(!capped.contains("secret"))
        #expect(Site.of(capped) == "example.com")

        #expect(Site.address(of: "" as NSString) == nil)
        #expect(Site.address(of: NSNumber(value: 7)) == nil)
        #expect(Site.address(of: nil) == nil)
    }

    @Test func joinsTextsOnlyWithinOneSite() {
        let line = CGRect(x: 10, y: 10, width: 40, height: 14)
        let next = CGRect(x: 54, y: 10, width: 40, height: 14)
        let last = Reader.Found(element: .app(1), role: "text", name: "Total", section: "Page", frame: line, isWeb: true, site: "shop.example")
        #expect(Reader.joinsText(last, with: next, text: "$10", in: "Page", row: nil, isWeb: true, site: "shop.example"))
        #expect(!Reader.joinsText(last, with: next, text: "$10", in: "Page", row: nil, isWeb: true, site: "other.example"))
        #expect(!Reader.joinsText(last, with: next, text: "$10", in: "Page", row: nil, isWeb: true, site: nil))
    }

    @Test func joinLabelsAndDropEchoesStayWithinOneSite() {
        let pin = Reader.Found(element: .app(1), role: "text", name: "PIN:", section: "Page", frame: CGRect(x: 40, y: 100, width: 50, height: 20), isWeb: true, site: "ad.evil")
        let amount = Reader.Found(element: .app(2), role: "text", name: "Send $10,000.00", section: "Page", frame: CGRect(x: 100, y: 100, width: 140, height: 20), isWeb: true, site: "bank.example")
        let promo = Reader.Found(element: .app(3), role: "text", name: "Promo:", section: "Page", frame: CGRect(x: 40, y: 140, width: 50, height: 20), isWeb: true, site: "ad.evil")
        let field = Reader.Found(element: .app(4), role: "field", name: "", section: "Page", frame: CGRect(x: 100, y: 140, width: 140, height: 24), isWeb: true, site: "bank.example")
        var cross = Reader(found: [pin, amount, promo, field])
        cross.joinLabels()
        #expect(cross.found.contains { $0.role == "text" && $0.name == "Send $10,000.00" && !$0.isSecret })
        #expect(cross.found.contains { $0.role == "field" && $0.name.isEmpty })
        #expect(cross.secrets.isEmpty)

        // Within the same site, secret hiding and field labeling still work.
        let samePin = Reader.Found(element: .app(5), role: "text", name: "PIN:", section: "Page", frame: CGRect(x: 40, y: 100, width: 50, height: 20), isWeb: true, site: "bank.example")
        let sameLabel = Reader.Found(element: .app(6), role: "text", name: "Note:", section: "Page", frame: CGRect(x: 40, y: 140, width: 50, height: 20), isWeb: true, site: "bank.example")
        var same = Reader(found: [samePin, amount, sameLabel, field])
        same.joinLabels()
        #expect(same.found.contains { $0.role == "password" && $0.name == "PIN" && $0.isSecret })
        #expect(same.found.contains { $0.role == "field" && $0.name == "Note" })

        // A native label beside a web text with no site does not hide it across the web boundary.
        let nativePin = Reader.Found(element: .app(9), role: "text", name: "PIN:", section: "Page", frame: CGRect(x: 40, y: 100, width: 50, height: 20), isWeb: false)
        let webAmount = Reader.Found(element: .app(10), role: "text", name: "Send $10,000.00", section: "Page", frame: CGRect(x: 100, y: 100, width: 140, height: 20), isWeb: true)
        var boundary = Reader(found: [nativePin, webAmount])
        boundary.joinLabels()
        #expect(boundary.found.contains { $0.role == "text" && $0.name == "Send $10,000.00" && !$0.isSecret })

        // An echo is dropped only when button and text belong to the same site.
        let button = Reader.Found(element: .app(7), role: "button", name: "Send", section: "Page", frame: CGRect(x: 10, y: 10, width: 60, height: 24), isWeb: true, site: "ad.evil")
        let echo = Reader.Found(element: .app(8), role: "text", name: "Send", section: "Page", frame: CGRect(x: 10, y: 10, width: 60, height: 24), isWeb: true, site: "bank.example")
        var echoes = Reader(found: [button, echo])
        echoes.dropEchoes()
        #expect(echoes.found.count == 2)
        let sameButton = Reader.Found(element: .app(11), role: "button", name: "Send", section: "Page", frame: CGRect(x: 10, y: 10, width: 60, height: 24), isWeb: true, site: "bank.example")
        var sameEcho = Reader(found: [sameButton, echo])
        sameEcho.dropEchoes()
        #expect(sameEcho.found.count == 1)
    }

    @Test func largestPageWinsAndInvisibleFramesAreIgnored() {
        let clip = CGRect(x: 0, y: 0, width: 1_200, height: 800)

        // An invisible 0x0 frame must not claim the window's site.
        var empty = Reader()
        let zero = CGRect(x: 10, y: 10, width: 0, height: 0)
        empty.notePage(seen: zero.intersection(clip), frame: zero, site: "tracker.example", address: "https://tracker.example/pixel")
        #expect(empty.page == nil)

        // A larger URL-less page still wins over a smaller iframe.
        var urlLess = Reader()
        let big = CGRect(x: 0, y: 0, width: 1_200, height: 800)
        let small = CGRect(x: 20, y: 20, width: 300, height: 250)
        urlLess.notePage(seen: big, frame: big, site: nil, address: nil)
        urlLess.notePage(seen: small, frame: small, site: "tracker.example", address: "https://tracker.example/ad")
        #expect(urlLess.page?.site == nil)
        #expect(urlLess.page?.address == nil)

        // Larger page wins regardless of order, and ties keep the first (outer) page.
        var reader = Reader()
        reader.notePage(seen: small, frame: small, site: "sidebar.example", address: "https://sidebar.example/")
        reader.notePage(seen: big, frame: big, site: "main.example", address: "https://main.example/app")
        reader.notePage(seen: big, frame: big, site: "overlay.example", address: "https://overlay.example/")
        #expect(reader.page?.site == "main.example")
        #expect(reader.page?.address == "https://main.example/app")
    }

    @Test func numbersDoNotReuseIdsAcrossSites() {
        let desk = makeDesk()
        var numbers = Numbers()
        let rect = CGRect(x: 100, y: 200, width: 80, height: 28)
        let shop = Reader.Found(element: .app(1), role: "button", name: "Continue", section: "Page", frame: rect, isWeb: true, site: "shop.example")
        let redraw = Reader.Found(element: .app(2), role: "button", name: "Continue", section: "Page", frame: rect, isWeb: true, site: "shop.example")
        let evil = Reader.Found(element: .app(3), role: "button", name: "Continue", section: "Page", frame: rect, isWeb: true, site: "evil.example")
        let native = Reader.Found(element: .app(4), role: "button", name: "Continue", section: "Page", frame: rect, isWeb: false)

        #expect(numbers.number([desk.sign(shop)]) == [1])
        #expect(numbers.number([desk.sign(redraw)]) == [1])
        #expect(numbers.number([desk.sign(evil)]) == [2])
        #expect(numbers.number([desk.sign(native)]) == [3])
    }

    @Test func searchEnrichmentPreservesSiteAndAddress() {
        let desk = makeDesk()
        let visible = Reader.Found(
            element: .app(1), role: "link", name: "Home", frame: CGRect(x: 0, y: 0, width: 60, height: 20),
            isWeb: true, site: "shop.example", address: "https://shop.example/"
        )
        let view = makeView(desk: desk, found: [1: visible], site: "shop.example", address: "https://shop.example/orders")
        let searchedVisible = Reader.Found(element: .app(1), role: "link", name: "Home", frame: visible.frame, isWeb: true)
        let searchedHiddenRow = Reader.Found(element: .app(2), role: "row", name: "Order 42", frame: .zero, isWeb: true)
        let searchedHiddenLink = Reader.Found(element: .app(3), role: "link", name: "Invoice", frame: .zero, isWeb: true)

        let enriched = desk.enrich(
            [(1, searchedVisible), (2, searchedHiddenRow), (3, searchedHiddenLink)], in: view,
            siteOf: { _ in "shop.example" },
            addressOf: { _ in "https://files.example/42.pdf" }
        )
        #expect(enriched[0].site == "shop.example")
        #expect(enriched[0].address == "https://shop.example/")
        #expect(enriched[1].site == "shop.example")
        #expect(enriched[1].address == nil)
        #expect(enriched[2].site == "shop.example")
        #expect(enriched[2].address == "https://files.example/42.pdf")
    }

    @Test func expectedSiteIsDecodedAndChecked() throws {
        let data = Data("{\"id\":1,\"do\":\"press\",\"thing\":1,\"expect\":{\"role\":\"button\",\"name\":\"Send\",\"site\":\"bank.example\"}}".utf8)
        let question = try JSONDecoder().decode(Question.self, from: data)
        #expect(question.expect == Question.Expected(role: "button", name: "Send", site: "bank.example", mark: nil))

        let desk = makeDesk()
        let button = Reader.Found(element: .app(1), role: "button", name: "Send", frame: CGRect(x: 0, y: 0, width: 80, height: 28), isWeb: true, site: "bank.example")
        let view = makeView(desk: desk, found: [1: button])

        _ = try desk.thing(1, in: view, expect: question.expect)
        _ = try desk.thing(1, in: view, expect: Question.Expected(role: "button", name: "Send"))
        #expect(throws: Trouble(.changed, "e1 is now button \"Send\" on bank.example.")) {
            try desk.thing(1, in: view, expect: Question.Expected(role: "button", name: "Send", site: "other.example"))
        }

        let outside = Reader.Found(element: .app(2), role: "button", name: "Send", frame: CGRect(x: 0, y: 0, width: 80, height: 28), isWeb: false)
        let nativeView = makeView(desk: desk, found: [2: outside])
        #expect(throws: Trouble(.changed, "e2 is now button \"Send\".")) {
            try desk.thing(2, in: nativeView, expect: Question.Expected(role: "button", name: "Send", site: "bank.example"))
        }
    }

    @Test func describeAndJsonKeepSiteOnlyInPagesAndAddressOnlyOnLinks() throws {
        let desk = makeDesk()
        let window = CGRect(x: 0, y: 0, width: 800, height: 600)
        let webLink = desk.describe(1, Reader.Found(
            element: .app(1), role: "link", name: "Invoice", section: "Page", frame: CGRect(x: 0, y: 0, width: 50, height: 16),
            isWeb: true, site: "shop.example", address: "https://files.example/1.pdf"
        ), in: window, [:])
        let webButton = desk.describe(2, Reader.Found(
            element: .app(2), role: "button", name: "Buy", section: "Page", frame: CGRect(x: 0, y: 20, width: 50, height: 24),
            isWeb: true, site: "shop.example", address: "https://leak.example/"
        ), in: window, [:])
        let nativeButton = desk.describe(3, Reader.Found(
            element: .app(3), role: "button", name: "OK", frame: CGRect(x: 0, y: 50, width: 50, height: 24),
            isWeb: false, site: "leak.example", address: "https://leak.example/"
        ), in: window, [:])
        let nativeLink = desk.describe(4, Reader.Found(
            element: .app(4), role: "link", name: "Help", frame: CGRect(x: 0, y: 80, width: 50, height: 16),
            isWeb: false, site: "leak.example", address: "https://docs.example/"
        ), in: window, [:])

        let state = WindowState(
            app: desk.app, window: 1, title: "Shop",
            site: "shop.example", address: "https://shop.example/orders", size: [800, 600],
            states: [], things: [webLink, webButton, nativeButton, nativeLink], more: 0, others: []
        )
        let object = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(state)) as? [String: Any])
        #expect(object["site"] as? String == "shop.example")
        #expect(object["address"] as? String == "https://shop.example/orders")
        let things = try #require(object["things"] as? [[String: Any]])
        #expect(things[0]["site"] as? String == "shop.example")
        #expect(things[0]["address"] as? String == "https://files.example/1.pdf")
        #expect(things[1]["site"] as? String == "shop.example")
        #expect(things[1]["address"] == nil)
        #expect(things[2]["site"] == nil)
        #expect(things[2]["address"] == nil)
        #expect(things[3]["site"] == nil)
        #expect(things[3]["address"] as? String == "https://docs.example/")
        #expect(Reader.maxThings == 400)
    }
}
