import Foundation
import Testing
@testable import Shared

struct MemoryWordsTests {
    @Test func oneDecimalUnderAHundredAndNoneFromThereOn() {
        #expect(MemoryWords.number(0.5) == "0.5")
        #expect(MemoryWords.number(17.42) == "17.4")
        #expect(MemoryWords.number(31.6) == "31.6")
        #expect(MemoryWords.number(99.97) == "100")
        #expect(MemoryWords.number(128.4) == "128")
        #expect(MemoryWords.number(1_234) == "1,234")
        #expect(MemoryWords.gigabytes(17.42) == "17.4 GB")
    }

    @Test func aWholeNumberHasNoZeroBehindIt() {
        #expect(MemoryWords.number(1) == "1")
        #expect(MemoryWords.number(16) == "16")
        #expect(MemoryWords.number(35.98) == "36")
        #expect(MemoryWords.gigabytes(16) == "16 GB")
    }

    @Test func zeroAndNegativeValuesClampToZero() {
        #expect(MemoryWords.number(0) == "0")
        #expect(MemoryWords.number(-4) == "0")
        #expect(MemoryWords.gigabytes(-4) == "0 GB")
    }
}

struct CountTests {
    @Test func aThousandHasAComma() {
        #expect(CountWords.files(1) == "1 file")
        #expect(CountWords.files(999) == "999 files")
        #expect(CountWords.files(1_200) == "1,200 files")
        #expect(CountWords.lines(12_345) == "12,345 lines")
        #expect(CountWords.changes(added: 1_200, removed: 3_400) == "1,200 lines added and 3,400 removed")
        #expect(CountWords.commits(1) == "1 commit")
        #expect(CountWords.more(1_500) == "and 1,500 more")
        #expect(Copy.Checks.numbers(passed: 1_234, failed: 1) == "1 failed, 1,234 passed")
    }

    @Test func oneLineIsNotSeveral() {
        #expect(Copy.Main.isIn(1, "main") == Copy.Main.isIn(0, "main"))
        #expect(Copy.Main.isIn(1_200, "main").contains("1,200"))
        for (one, many) in [
            (Copy.Main.lostNote(1), Copy.Main.lostNote(2)), (Copy.Main.lostNoteWithLines(1), Copy.Main.lostNoteWithLines(2)),
            (Copy.Main.isBack(1), Copy.Main.isBack(2)), (Copy.Main.unclearNote(1), Copy.Main.unclearNote(2)),
        ] {
            #expect(!one.contains("lines") && !one.contains("they") && !one.contains("Commits"))
            #expect(many.contains("lines"))
        }
    }

    @Test func everySentenceEndsWithAPeriod() {
        #expect(SentenceWords.joined(["Committed", nil, "", "On main"]) == "Committed. On main.")
        #expect(SentenceWords.joined(["Pushed", "2 commits are only on your Mac."]) == "Pushed. 2 commits are only on your Mac.")
    }
}

struct QuestionTests {
    @Test func unloadingSaysHowManyStop() {
        #expect(Copy.Unload.question(sessions: 3).contains("3 sessions"))
        #expect(!Copy.Unload.question(sessions: 1).contains("1"))
        // The last one ended while the question was open.
        #expect(Copy.Unload.question(sessions: 0) == Copy.Unload.question(sessions: 1))
        #expect(Copy.Unload.action(models: 1) != Copy.Unload.action(models: 2))
    }

    @Test func onlySessionsWithAModelOfThisMacAreAskedFor() {
        func session(_ agent: String, isActive: Bool) -> SessionSummary {
            SessionSummary(
                id: agent, title: "x", workspacePath: "/tmp/x", agentID: agent, modelID: "m", createdAt: "", updatedAt: "", isActive: isActive
            )
        }
        #expect(session(Worker.local, isActive: true).usesLoadedModel)
        #expect(!session(Worker.local, isActive: false).usesLoadedModel)
        #expect(!session("claude", isActive: true).usesLoadedModel)
    }

    @Test func deletingSaysWhatGoesWithIt() {
        let plain = Copy.Delete.note(isWorking: false, isInCopy: false)
        #expect(!plain.contains("stops") && !plain.contains("copy"))
        #expect(Copy.Delete.note(isWorking: true, isInCopy: false).contains("stops"))
        #expect(Copy.Delete.note(isWorking: false, isInCopy: true).contains("copy"))
        #expect(!Copy.Delete.note(isWorking: false, isInCopy: true).contains("stay as they are"))
    }

    @Test func pairingBlamesOnlyWhatIsMissing() {
        func words(_ isOnline: Bool, _ isNear: Bool, _ hasRelay: Bool) -> String {
            Copy.Pairing.noAnswer(isOnline: isOnline, isNear: isNear, hasRelay: hasRelay)
        }
        #expect(words(false, false, false).contains("Wi-Fi"))
        #expect(!words(false, false, true).contains("Wi-Fi"))
        #expect(words(true, false, false).contains("this QR code or link has no relay"))
        #expect(!words(true, false, true).contains("no relay"))
        #expect(!words(true, true, true).contains("same Wi-Fi"))
        #expect(words(true, true, false).contains("same Wi-Fi"))
    }

    @Test func onlyWaysThatExistAreSwitched() {
        #expect(!Copy.Relay.ways(1).contains("switches"))
        #expect(Copy.Relay.ways(2).contains("both"))
        #expect(!Copy.Relay.ways(3).contains("both"))
    }
}

struct ModelInfoWordsTests {
    @Test func sizeGBConvertsBinaryGigabytes() {
        let oneGiB = ModelInfo(id: "m1", displayName: "One", sizeBytes: 1_073_741_824)
        let sixteenGiB = ModelInfo(id: "m2", displayName: "Sixteen", sizeBytes: 16 * 1_073_741_824)
        let halfGiB = ModelInfo(id: "m3", displayName: "Half", sizeBytes: 536_870_912)
        let empty = ModelInfo(id: "m4", displayName: "Empty", sizeBytes: 0)

        #expect(oneGiB.sizeGB == 1.0)
        #expect(oneGiB.sizeText == "1 GB")
        #expect(sixteenGiB.sizeGB == 16.0)
        #expect(sixteenGiB.sizeText == "16 GB")
        #expect(halfGiB.sizeGB == 0.5)
        #expect(empty.sizeGB == 0.0)
        #expect(empty.sizeText.isEmpty)
    }

    @Test func fitTextDescribesMemoryFitAndVisionSupport() {
        let fits = ModelInfo(id: "m1", displayName: "A", sizeBytes: 5_000_000_000, isVision: false, fitsInMemory: true)
        let fitsVision = ModelInfo(id: "m2", displayName: "B", sizeBytes: 5_000_000_000, isVision: true, fitsInMemory: true)
        let tooLarge = ModelInfo(id: "m3", displayName: "C", sizeBytes: 90_000_000_000, isVision: false, fitsInMemory: false)
        let tooLargeVision = ModelInfo(id: "m4", displayName: "D", sizeBytes: 90_000_000_000, isVision: true, fitsInMemory: false)
        let unknown = ModelInfo(id: "m5", displayName: "E", isVision: false, fitsInMemory: true)
        let unknownVision = ModelInfo(id: "m6", displayName: "F", isVision: true, fitsInMemory: false)

        #expect(fits.fitText == "Fits")
        #expect(fitsVision.fitText == "Fits, supports images")
        #expect(tooLarge.fitText == "Too large for your computer")
        #expect(tooLargeVision.fitText == "Too large for your computer")
        #expect(unknown.fitText == "Size unknown")
        #expect(unknownVision.fitText == "Size unknown, supports images")
    }
}

struct PathWordsTests {
    @Test func shortReplacesTheHomeFolderWithTilde() {
        #expect(PathWords.short("/Users/account/Projects/App") == "~/Projects/App")
        #expect(PathWords.short("/Users/account") == "~")
        #expect(PathWords.short("/Users/account/") == "~")
    }

    @Test func shortLeavesPathsOutsideUsersUnchanged() {
        #expect(PathWords.short("/tmp/work") == "/tmp/work")
        #expect(PathWords.short("/Users/") == "/Users/")
        #expect(PathWords.short("relative/path") == "relative/path")
    }

    @Test func nameReturnsTheLastPathComponent() {
        #expect(PathWords.name("/Users/account/Projects/Diff.swift") == "Diff.swift")
        #expect(PathWords.name("src/folder/") == "folder")
        #expect(PathWords.name("/") == "/")
        #expect(PathWords.name("") == "")
    }
}

struct CountWordsTests {
    @Test func filesUsesSingularForOneAndPluralOtherwise() {
        #expect(CountWords.files(0) == "0 files")
        #expect(CountWords.files(1) == "1 file")
        #expect(CountWords.files(3) == "3 files")
    }

    @Test func linesUsesSingularForOneAndPluralOtherwise() {
        #expect(CountWords.lines(0) == "0 lines")
        #expect(CountWords.lines(1) == "1 line")
        #expect(CountWords.lines(5) == "5 lines")
    }

    @Test func changesLeavesOutZeroCountsAndHandlesBothZero() {
        #expect(CountWords.changes(added: 0, removed: 0) == "No lines changed")
        #expect(CountWords.changes(added: 1, removed: 0) == "1 line added")
        #expect(CountWords.changes(added: 4, removed: 0) == "4 lines added")
        #expect(CountWords.changes(added: 0, removed: 1) == "1 line removed")
        #expect(CountWords.changes(added: 0, removed: 3) == "3 lines removed")
        #expect(CountWords.changes(added: 1, removed: 1) == "1 line added and 1 removed")
        #expect(CountWords.changes(added: 9, removed: 3) == "9 lines added and 3 removed")
    }
}

struct DurationFormatterTests {
    @Test func shortFormatsSecondsAndMinutes() {
        #expect(DurationFormatter.short(seconds: 1) == "1 s")
        #expect(DurationFormatter.short(seconds: 4) == "4 s")
        #expect(DurationFormatter.short(seconds: 60) == "1 min")
        #expect(DurationFormatter.short(seconds: 130) == "2 min 10 s")
    }

    @Test func shortHandlesZeroAndNegativeDurations() {
        #expect(DurationFormatter.short(seconds: 0) == "1 s")
        #expect(DurationFormatter.short(seconds: -5) == "1 s")
    }

    @Test func shortFormatsDurationsOverAnHour() {
        #expect(DurationFormatter.short(seconds: 3600) == "60 min")
        #expect(DurationFormatter.short(seconds: 3730) == "62 min 10 s")
    }

    @Test func clockFormatsZeroMinutesAndHours() {
        #expect(DurationFormatter.clock(seconds: 0) == "0:00")
        #expect(DurationFormatter.clock(seconds: -10) == "0:00")
        #expect(DurationFormatter.clock(seconds: 1) == "0:01")
        #expect(DurationFormatter.clock(seconds: 48) == "0:48")
        #expect(DurationFormatter.clock(seconds: 60) == "1:00")
        #expect(DurationFormatter.clock(seconds: 3730) == "1:02:10")
    }

    @Test func clockSinceMeasuresElapsedSecondsBetweenTwoDates() {
        let start = Date(timeIntervalSince1970: 1_700_000_000)

        #expect(DurationFormatter.clock(since: start, now: start.addingTimeInterval(3730)) == "1:02:10")
        #expect(DurationFormatter.clock(since: start, now: start.addingTimeInterval(-5)) == "0:00")
    }

    @Test func spokenFormatsUnitsWithoutClockColonsForZeroSingularPluralAndHours() {
        let zero = DurationFormatter.spoken(seconds: 0)
        let negative = DurationFormatter.spoken(seconds: -5)
        let oneSecond = DurationFormatter.spoken(seconds: 1)
        let twoSeconds = DurationFormatter.spoken(seconds: 2)
        let oneMinute = DurationFormatter.spoken(seconds: 60)
        let twoMinutes = DurationFormatter.spoken(seconds: 120)
        let overAnHour = DurationFormatter.spoken(seconds: 3730)

        for value in [zero, oneSecond, twoSeconds, oneMinute, twoMinutes, overAnHour] {
            #expect(!value.isEmpty)
            #expect(!value.contains(":"))
        }
        #expect(negative == zero)
        #expect(oneSecond != twoSeconds)
        #expect(oneMinute != twoMinutes)
        #expect(overAnHour != DurationFormatter.spoken(seconds: 130))
    }
}

struct TimestampFormatterTests {
    private func utcDate(
        year: Int,
        month: Int,
        day: Int,
        hour: Int,
        minute: Int,
        second: Int
    ) throws -> Date {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = try #require(TimeZone(secondsFromGMT: 0))
        let components = DateComponents(
            year: year,
            month: month,
            day: day,
            hour: hour,
            minute: minute,
            second: second
        )
        return try #require(calendar.date(from: components))
    }

    @Test func parseReadsISO8601WithoutFractionalSeconds() throws {
        let expected = try utcDate(year: 2026, month: 5, day: 10, hour: 14, minute: 30, second: 0)
        let parsed = try #require(TimestampFormatter.parse("2026-05-10T14:30:00Z"))

        #expect(parsed == expected)
    }

    @Test func parseReadsISO8601WithFractionalSeconds() throws {
        let expected = try utcDate(year: 2026, month: 5, day: 10, hour: 14, minute: 30, second: 0)
            .addingTimeInterval(0.25)
        let parsed = try #require(TimestampFormatter.parse("2026-05-10T14:30:00.250Z"))

        #expect(abs(parsed.timeIntervalSince(expected)) < 0.001)
    }

    @Test func parseReadsTimezoneOffsetsWithAndWithoutFractions() throws {
        let whole = try utcDate(year: 2026, month: 5, day: 10, hour: 14, minute: 30, second: 0)
        let parsedWhole = try #require(TimestampFormatter.parse("2026-05-10T16:30:00+02:00"))
        let parsedFractional = try #require(TimestampFormatter.parse("2026-05-10T16:30:00.500+02:00"))

        #expect(parsedWhole == whole)
        #expect(abs(parsedFractional.timeIntervalSince(whole.addingTimeInterval(0.5))) < 0.001)
    }

    @Test func parseReturnsNilForInvalidText() {
        #expect(TimestampFormatter.parse("") == nil)
        #expect(TimestampFormatter.parse("not a timestamp") == nil)
    }
}

struct ReasoningEffortWordsTests {
    @Test func namesAllKnownLevelsInPlainWords() {
        #expect(ReasoningEffort.none.word == "Off")
        #expect(ReasoningEffort.on.word == "On")
        #expect(ReasoningEffort.minimal.word == "Minimal")
        #expect(ReasoningEffort.low.word == "Low")
        #expect(ReasoningEffort.medium.word == "Medium")
        #expect(ReasoningEffort.high.word == "High")
        #expect(ReasoningEffort.xhigh.word == "Extra high")
        #expect(ReasoningEffort.xhigh.word != "Highest")
        #expect(ReasoningEffort.max.word == "Max")
        #expect(ReasoningEffort.ultra.word == "Ultra")
        #expect(ReasoningEffort.persistent.word == "Persistent")
    }

    @Test func capitalizesUnknownWordsAsTheyAre() {
        #expect(ReasoningEffort("deep").word == "Deep")
        #expect(ReasoningEffort("turbo").word == "Turbo")
        #expect(ReasoningEffort("Already").word == "Already")
        #expect(ReasoningEffort("xtreme").label == "Xtreme")
        #expect(ReasoningEffort("xtreme").fullLabel == "Xtreme")
        #expect(ReasoningEffort("").word == "")
    }
}
