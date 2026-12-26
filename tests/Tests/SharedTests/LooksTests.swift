import Testing
@testable import Shared

@Suite struct LooksTests {
    @Test func aTableIsTakenApartIntoCells() throws {
        let table = try #require(MarkdownTable("| Form | Example |\n| :-- | --: |\n| ISO | `a|b` |\n| Short \\| old |"))
        #expect(table.header == ["Form", "Example"])
        #expect(table.rows == [["ISO", "`a|b`"], ["Short | old", ""]])
    }

    @Test func aTableWithoutItsLineOfDashesStaysText() {
        #expect(MarkdownTable("| Form | Example |") == nil)
        #expect(MarkdownTable("| Form | Example |\n| ISO | x |") == nil)
    }
}
