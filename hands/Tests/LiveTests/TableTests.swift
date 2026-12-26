import Foundation
import Testing
@testable import HandsKit

@Suite(.onAFreeMac) struct TableTests {
    @Test func worksInALongTable() async throws {
        try await Trial.run(tab: "Table") { trial in
            let table = try await trial.look()
            #expect(table.thing("table")?.value?.hasPrefix("Done | Number | Customer | Amount, rows 1 to 1") == true)
            #expect(table.thing("table")?.value?.hasSuffix(" of 500") == true)
            let row = try #require(table.thing("row", "R-1002 | Ashdown | 74.50"))
            let box = try #require(table.things.first { $0.role == "checkbox" && $0.row == row.n })
            #expect(box.states == ["off"])
            try await trial.step("press", ["thing": .number(Double(box.n))])
            #expect(await trial.happened("ticked") == ["did": "ticked", "row": 2, "on": 1])
            try await trial.step("press", ["thing": .number(Double(row.n))])
            #expect(await trial.happened("selected") == ["did": "selected", "row": 2])
            try await trial.step("press", ["thing": .number(Double(row.n)), "times": 2])
            #expect(await trial.happened("opened") == ["did": "opened", "row": 2])
        }
    }

    @Test func scrolls() async throws {
        try await Trial.run(tab: "Table") { trial in
            for (place, rows, isChange) in [
                ("down", "rows 12 to", true), ("bottom", "to 500 of 500", true), ("down", "to 500 of 500", false), ("top", "rows 1 to", true),
            ] as [(Value, String, Bool)] {
                let step = try await trial.step("scroll", ["to": place])
                #expect(step.changed == isChange)
                #expect(step.state?.thing("table")?.value?.contains(rows) == true)
            }
        }
    }

    @Test func findsARowThatIsOutOfSight() async throws {
        try await Trial.run(tab: "Table") { trial in
            let found = try await trial.ask("look", ["window": 1, "search": "r-1300 fenwick"], as: FoundAnswer.self)
            #expect(found.things.map(\.name) == ["R-1300 | Fenwick | 300.50"])
            try await trial.step("press", ["thing": .number(Double(found.things.first?.n ?? 0))])
            #expect(await trial.happened("selected") == ["did": "selected", "row": 300])
            // Where another row would be, something else is. So nothing is dropped there before it is in sight.
            let far = try await trial.ask("look", ["window": 1, "search": "r-1002"], as: FoundAnswer.self).things.first
            let (from, to) = (Value.number(Double(found.things.first?.n ?? 0)), Value.number(Double(far?.n ?? 0)))
            await refuses(.gone) { try await trial.step("drag", ["thing": from, "to": to]) }
            // What is pressed is gone to first.
            try await trial.step("press", ["thing": to, "times": 2])
            #expect(await trial.happened("opened") == ["did": "opened", "row": 2])
            let nothing = try await trial.ask("look", ["window": 1, "search": "no such row"], as: FoundAnswer.self)
            #expect(nothing.things.isEmpty)
            #expect(nothing.isComplete)
        }
    }

    @Test func usesTheMenuOfARow() async throws {
        try await Trial.run(tab: "Table") { trial in
            let table = try await trial.look(), row = table.n("row", "R-1003")
            #expect(try await trial.step("choose", ["thing": row]).choices?.map(\.title) == ["Mark as paid", "Copy number", "Delete invoice"])
            try await trial.step("choose", ["thing": row, "option": "Mark as paid"])
            #expect(await trial.happened("picked")?["what"] == "Mark as paid")
            await refuses(.unclear) { try await trial.step("choose", ["thing": row, "option": "Nonsense"]) }
        }
    }
}
