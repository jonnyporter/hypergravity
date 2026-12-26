import Foundation
import Testing
@testable import HandsKit

@Suite struct LineTests {
    private func question(_ line: String) throws -> Question { try JSONDecoder().decode(Question.self, from: Data(line.utf8)) }

    @Test func readsWhereTo() throws {
        #expect(try question(#"{"id":1,"do":"drag","to":7}"#).to == .thing(7))
        #expect(try question(#"{"id":1,"do":"drag","to":[10,20.5]}"#).to == .place(10, 20.5))
        #expect(try question(#"{"id":1,"do":"scroll","to":"bottom"}"#).to == .word("bottom"))
    }

    @Test func answersInOneLine() throws {
        let heard = Heard<Data>(), voice = Voice { heard.add($0) }
        voice.answer(3, .success(TextAnswer(text: "a\nb \"c\" /d", length: 9)))
        voice.answer(4, .failure(Trouble(.gone, "It is gone.")))
        voice.say(Watch.Event.person(session: "s", app: "x", window: 2))
        #expect(heard.all.map { String(decoding: $0, as: UTF8.self) } == [
            #"{"id":3,"ok":{"length":9,"text":"a\nb \"c\" /d"}}"# + "\n",
            #"{"error":{"text":"It is gone.","why":"gone"},"id":4}"# + "\n",
            #"{"app":"x","event":"person","session":"s","window":2}"# + "\n",
        ])
    }

    @Test func findsAnEntryByItsName() {
        let titles = ["New", "Save…", "Save As...", "Export", "Find", "Find Next"]
        #expect(Menus.best("Save", in: titles) == 1)
        #expect(Menus.best("save as", in: titles) == 2)
        #expect(Menus.best("Exp", in: titles) == 3)
        #expect(Menus.best("Find", in: titles) == 4)
        #expect(Menus.best("Fin", in: titles) == nil)
        #expect(Menus.best("Print", in: titles) == nil)
        #expect(Menus.best("", in: titles) == nil)
        // Where nobody is asked again, only the whole name counts.
        #expect(Menus.best("Exp", in: titles, isBeginningEnough: false) == nil)
        #expect(Menus.best("save as", in: titles, isBeginningEnough: false) == 2)
    }

    @Test func searchesForAllWordsInAnyOrder() {
        #expect(Search.fits("R-1002 | Ashdown | 74.50", Search.words("ashdown 1002")))
        #expect(!Search.fits("R-1002 | Ashdown | 74.50", Search.words("ashdown 1003")))
    }
}
