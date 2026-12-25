import Testing
@testable import Shared

struct ClashTests {
    private let mainOther = Work.Clash.Other(sessionID: "s2", title: "Date formats", isMain: true)

    private func place(
        id: Int = 1,
        path: String = "src/dates.py",
        before: [String] = [],
        base: [String] = ["old()"],
        ours: [String] = ["ours()"],
        theirs: [String] = ["theirs()"],
        after: [String] = [],
        ourStart: Int? = 10,
        theirStart: Int? = 10
    ) -> ClashDetail.Place {
        ClashDetail.Place(
            id: id,
            path: path,
            before: before,
            base: base,
            ours: ours,
            theirs: theirs,
            after: after,
            ourStart: ourStart,
            theirStart: theirStart
        )
    }

    @Test func singlePlaceTitle() {
        let detail = ClashDetail(places: [place()])
        let words = ClashWords(detail, with: mainOther, branch: "main")
        #expect(words.title == Copy.Clash.places(1, in: "dates.py"))
    }

    @Test func multiplePlacesInOneFileTitle() {
        let detail = ClashDetail(places: [
            place(id: 1, ourStart: 5),
            place(id: 2, ourStart: 20),
            place(id: 3, ourStart: 40),
        ])
        let words = ClashWords(detail, with: mainOther, branch: "main")
        #expect(words.title == Copy.Clash.places(3, in: "dates.py"))
    }

    @Test func multipleFilesTitle() {
        let detail = ClashDetail(places: [
            place(id: 1, path: "a.py", ourStart: 1),
            place(id: 2, path: "b.py", ourStart: 1),
            place(id: 3, path: "a.py", ourStart: 20),
            place(id: 4, path: "c.py", ourStart: 1),
        ])
        let words = ClashWords(detail, with: mainOther, branch: "main")
        #expect(words.title == Copy.Clash.places(4, files: 3))
    }

    @Test func singleWholeFileTitle() {
        let detail = ClashDetail(wholeFiles: ["src/dates.py"])
        let words = ClashWords(detail, with: mainOther, branch: "main")
        #expect(words.title == Copy.Clash.whole("dates.py"))
        #expect(words.files.count == 1)
        #expect(words.files[0].places.isEmpty)
    }

    @Test func multipleWholeFilesTitle() {
        let detail = ClashDetail(wholeFiles: ["a.py", "b.py"])
        let words = ClashWords(detail, with: mainOther, branch: "main")
        #expect(words.title == Copy.Clash.whole(2))
    }

    @Test func mixedPlacesAndWholeFilesTitle() {
        let detail = ClashDetail(
            places: [place(id: 1, path: "src/a.py", ourStart: 1), place(id: 2, path: "src/a.py", ourStart: 20)],
            wholeFiles: ["src/b.py"]
        )
        let words = ClashWords(detail, with: mainOther, branch: "main")
        #expect(words.title == Copy.Clash.both(Copy.Clash.places(2, in: "a.py"), Copy.Clash.whole("b.py")))
    }

    @Test func emptyDetail() {
        let words = ClashWords(ClashDetail(), with: mainOther, branch: "main")
        #expect(words.title == Copy.Clash.gone)
        #expect(words.files.isEmpty)
        #expect(words.note == nil)
    }

    @Test func fileOrderAndPlaceLineOrder() {
        let detail = ClashDetail(
            places: [
                place(id: 1, path: "second.py", ourStart: 40),
                place(id: 2, path: "first.py", ourStart: 12),
                place(id: 3, path: "second.py", ourStart: 5),
                place(id: 4, path: "second.py", ourStart: nil, theirStart: nil),
            ],
            wholeFiles: ["removed.py"]
        )
        let words = ClashWords(detail, with: mainOther, branch: "main")
        #expect(words.files.map(\.path) == ["second.py", "first.py", "removed.py"])
        #expect(words.files[0].places.map(\.id) == [2, 0, 3])
        #expect(words.files[2].places.isEmpty)
    }

    @Test func unchangedLinesAtStartAndEndAreContext() {
        let detail = ClashDetail(places: [
            place(
                base: ["def parse(s):", "    return iso(s)", ""],
                ours: ["def parse(s):", "    return iso(s, utc=True)", ""],
                theirs: ["def parse(s):", "    return any_date(s)", ""]
            ),
        ])
        let clashPlace = ClashWords(detail, with: mainOther, branch: "main").files[0].places[0]
        #expect(clashPlace.base.map(\.kind) == [.context, .removed, .context])
        #expect(clashPlace.ours.lines.map(\.kind) == [.context, .added, .context])
        #expect(clashPlace.theirs.lines.map(\.kind) == [.context, .added, .context])
    }

    @Test func asymmetricUnchangedEdges() {
        let detail = ClashDetail(places: [
            place(
                base: ["a", "b", "c"],
                ours: ["a", "X", "c"],
                theirs: ["a", "b", "Y"]
            ),
        ])
        let clashPlace = ClashWords(detail, with: mainOther, branch: "main").files[0].places[0]
        #expect(clashPlace.base.map(\.kind) == [.context, .removed, .removed])
        #expect(clashPlace.ours.lines.map(\.kind) == [.context, .added, .context])
        #expect(clashPlace.theirs.lines.map(\.kind) == [.context, .context, .added])
    }

    @Test func bothAddedWhenBaseIsEmpty() {
        let detail = ClashDetail(places: [
            place(base: [], ours: ["x = 1", "y = 2"], theirs: ["z = 3"]),
        ])
        let clashPlace = ClashWords(detail, with: mainOther, branch: "main").files[0].places[0]
        #expect(clashPlace.base.isEmpty)
        #expect(clashPlace.ours.words == nil)
        #expect(clashPlace.theirs.words == nil)
        #expect(clashPlace.ours.lines.map(\.kind) == [.added, .added])
        #expect(clashPlace.theirs.lines.map(\.kind) == [.added])
    }

    @Test func oneSideRemovedLines() {
        let detail = ClashDetail(places: [
            place(base: ["a", "b"], ours: [], theirs: ["a", "c"]),
        ])
        let clashPlace = ClashWords(detail, with: mainOther, branch: "main").files[0].places[0]
        #expect(clashPlace.ours.words == Copy.Clash.removed)
        #expect(clashPlace.ours.lines.isEmpty)
        #expect(clashPlace.theirs.words == nil)
        #expect(clashPlace.theirs.lines.map(\.kind) == [.context, .added])
        #expect(clashPlace.base.map(\.kind) == [.removed, .removed])
    }

    @Test func wholeFilesComeLastAndOnlyOnce() {
        let detail = ClashDetail(
            places: [place(id: 1, path: "a.py")],
            wholeFiles: ["z.py", "a.py", "m.py"]
        )
        let words = ClashWords(detail, with: mainOther, branch: "main")
        #expect(words.files.map(\.path) == ["a.py", "z.py", "m.py"])
        #expect(words.files.map(\.places.isEmpty) == [false, true, true])
    }

    @Test func contextAndSideLineNumbers() {
        let detail = ClashDetail(places: [
            place(
                before: ["b1", "b2"],
                base: ["old"],
                ours: ["o1", "o2"],
                theirs: ["t1"],
                after: ["a1"],
                ourStart: 10,
                theirStart: 30
            ),
        ])
        let clashPlace = ClashWords(detail, with: mainOther, branch: "main").files[0].places[0]
        #expect(clashPlace.above.map(\.number) == [10, 11])
        #expect(clashPlace.base.map(\.number) == [nil])
        #expect(clashPlace.ours.lines.map(\.number) == [12, 13])
        #expect(clashPlace.theirs.lines.map(\.number) == [32])
        #expect(clashPlace.below.map(\.number) == [14])
    }

    @Test func otherSideLabels() {
        func label(_ title: String, isMain: Bool = true, _ branch: String = "main") -> String {
            Work.Clash.Other(sessionID: "s3", title: title, isMain: isMain).label(branch)
        }
        #expect(label("Date formats") == Copy.Clash.label("Date formats", in: "main"))
        #expect(label("") == "main")
        #expect(label("trunk", "trunk") == "trunk")
        #expect(label("Date formats", "release") == Copy.Clash.label("Date formats", in: "release"))
        #expect(label("CSV parser", isMain: false) == "CSV parser")
        #expect(label("", isMain: false) == Copy.Clash.someone)
    }

    @Test func whoeverLeftTheLinesAloneIsSaidSo() {
        let detail = ClashDetail(places: [place(base: [], ours: [], theirs: ["new()"])])
        let clashPlace = ClashWords(detail, with: mainOther, branch: "main").files[0].places[0]
        #expect(clashPlace.ours.words == Copy.Clash.unchanged)
    }

    @Test func differentLinesOfOneFileAreNoClash() {
        let other = Work.Clash.Other(sessionID: "s3", title: "CSV parser", files: ["src/dates.py"], kind: .sameFile)
        let words = ClashWords(ClashDetail(wholeFiles: other.files), with: other, branch: "main")
        #expect(words.title == Copy.Clash.sameFile("dates.py"))
        #expect(words.note == Copy.Clash.sameFileNote)
    }

    @MainActor
    @Test func mainComesFirstAmongTheOthers() throws {
        let work = try Made.work("ready", "checked", "", ["clash": ["state": "lines", "with": [
            ["id": "s2", "title": "Same file", "kind": "same_file"], ["id": "s3", "title": "Lines", "kind": "lines"],
            ["title": "main", "kind": "lines", "is_main": true],
        ]]])
        #expect(ClashWork.others(work).map(\.key) == ["main", "s3", "s2"])
        #expect(ClashWork.others(nil).isEmpty)
    }

    @Test func duplicatePlaceIDsStayUnique() {
        let detail = ClashDetail(places: [
            place(id: 7, ourStart: 5),
            place(id: 7, ourStart: 20),
        ])
        let ids = ClashWords(detail, with: mainOther, branch: "main").files[0].places.map(\.id)
        #expect(Set(ids).count == 2)
    }

    @Test func closingNoteForMainAndAnotherSession() {
        let detail = ClashDetail(places: [place()])
        let withMain = ClashWords(detail, with: mainOther, branch: "main")
        let withSession = ClashWords(detail, with: Work.Clash.Other(title: "CSV parser", isMain: false), branch: "release")

        #expect(withMain.note?.contains("main") == true)
        #expect(withMain.note?.contains("—") == false)
        #expect(withSession.note?.contains("release") == true)
        #expect(withSession.note != withMain.note)
    }

    @Test func veryLongLinesStayIntact() {
        let prefix = String(repeating: "a", count: 800)
        let longOurs = prefix + "_ours"
        let longTheirs = prefix + "_theirs"
        let longContext = String(repeating: "c", count: 1200)
        let detail = ClashDetail(places: [
            place(before: [longContext], base: [prefix], ours: [longOurs], theirs: [longTheirs]),
        ])
        let clashPlace = ClashWords(detail, with: mainOther, branch: "main").files[0].places[0]
        #expect(clashPlace.above[0].text.count == 1200)
        #expect(clashPlace.ours.lines[0].text == longOurs)
        #expect(clashPlace.theirs.lines[0].text == longTheirs)
        #expect(clashPlace.ours.lines[0].kind == .added)
        #expect(clashPlace.theirs.lines[0].kind == .added)
    }

    @Test func fileNamesWithSpaces() {
        let detail = ClashDetail(places: [place(path: "tax docs/fiscal dates 2026.py")])
        let words = ClashWords(detail, with: mainOther, branch: "main")
        #expect(words.title == Copy.Clash.places(1, in: "fiscal dates 2026.py"))
        #expect(words.files[0].path == "tax docs/fiscal dates 2026.py")
    }

    @Test func sameFileNameInTwoFoldersUsesFolderInTitle() {
        let other = Work.Clash.Other(
            title: "Date formats",
            files: ["app/api/dates.py", "app/web/dates.py"],
            isMain: true
        )
        let singleInDetail = ClashWords(
            ClashDetail(places: [place(path: "app/api/dates.py")]),
            with: other,
            branch: "main"
        )
        #expect(singleInDetail.title == Copy.Clash.places(1, in: "dates.py"))

        let bothInDetail = ClashWords(
            ClashDetail(places: [place(id: 1, path: "app/api/dates.py"), place(id: 2, path: "app/web/dates.py")]),
            with: mainOther,
            branch: "main"
        )
        #expect(bothInDetail.title == Copy.Clash.places(2, files: 2))
        #expect(bothInDetail.files.map(\.name) == ["api/dates.py", "web/dates.py"])
    }
}
