import Testing
@testable import Shared

@Suite struct PartSpotTests {
    @Test(arguments: [
        ("@@ -10,7 +12,9 @@ def parse(text):", 12, "def parse(text):"), ("@@ -1,3 +1,3 @@", 1, ""), ("@@ -4 +5 @@", 5, ""),
        ("@@ -1,8 +0,0 @@", 1, ""), ("@@ -0,0 +1,4 @@", 1, ""), ("@@@ -3,2 -5,2 +7,4 @@@ class Notes", 7, "class Notes"),
        ("@@ -2,1 +2,1 @@ a @@ b", 2, "a @@ b"),
    ] as [(String, Int?, String)])
    func saysWhereAPartIs(header: String, line: Int?, inside: String) {
        let spot = PartSpot(header)
        #expect(spot.line == line && spot.inside == inside)
    }

    @Test func aHeadThatIsNoneStaysAsItIs() {
        #expect(PartSpot("new file").inside == "new file" && PartSpot("new file").line == nil)
        #expect(PartSpot("").line == nil && PartSpot("@@ broken").line == nil)
    }
}
