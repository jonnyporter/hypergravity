#if os(macOS)
import AppKit
#endif
import Foundation
import Observation
import SwiftUI
import Testing
@testable import Shared

@Suite struct ContextChooserTests {
    @Test func contextReadingsUseWindowInsteadOfLifetimeTotals() throws {
        let sample = #"{"used":94228,"limit":262144,"estimated":false,"can_compact":true,"compacted":false,"busy":false,"revision":"a","compact_estimate":18000}"#
        let reading = try JSONDecoder().decode(SessionContext.self, from: Data(sample.utf8))
        #expect(reading.percent == "36%")
        #expect(reading.remaining == 167916)
        #expect(reading.compactEstimate == 18000)
        #expect(!reading.estimated && reading.canCompact && !reading.busy)
        for (count, expected) in [(0, "0%"), (1, "<1%"), (9999, "99%"), (10_001, "100%")] {
            let value = SessionContext(used: count, limit: 10_000, estimated: true, compacted: false,
                                       canCompact: false, busy: false, revision: "b", compactEstimate: nil)
            #expect(value.percent == expected)
            #expect(value.remaining >= 0)
        }
    }

    /// Made for 1M tokens, on a Mac that fits 745K, with 128K automatic.
    private let capped = ContextScale(
        most: 1_048_576,
        possible: 762_880,
        automatic: 131_072,
        memory: [
            ContextMemory(tokens: 8192, bytes: 18 * 1_073_741_824),
            ContextMemory(tokens: 131_072, bytes: 20 * 1_073_741_824),
            ContextMemory(tokens: 524_288, bytes: 26 * 1_073_741_824),
            ContextMemory(tokens: 1_048_576, bytes: 32 * 1_073_741_824),
        ]
    )
    /// Fits all the way to the model's own limit of 256K.
    private let fullFit = ContextScale(
        most: 262_144,
        possible: 262_144,
        automatic: 131_072,
        memory: [
            ContextMemory(tokens: 8192, bytes: 10 * 1_073_741_824),
            ContextMemory(tokens: 262_144, bytes: 14 * 1_073_741_824),
        ]
    )
    /// Reports memory and room, but no limit of its own.
    private let noLimit = ContextScale(
        most: nil,
        possible: 524_288,
        automatic: 131_072,
        memory: [
            ContextMemory(tokens: 8192, bytes: 12 * 1_073_741_824),
            ContextMemory(tokens: 131_072, bytes: 16 * 1_073_741_824),
        ]
    )
    private let silent = ContextScale()

    @Test func theQuietLineShowsMemoryWhenFullOrWhyMoreDoesNotFit() {
        let model = ContextChooserModel(context: 0, scale: capped)
        #expect(model.note(context: 0, scale: capped, device: .mac) == Copy.Length.memoryWhenFull("20 GB"))
        #expect(model.note(context: 524_288, scale: capped, device: .mac) == Copy.Length.memoryWhenFull("26 GB"))

        // Asking for more than what fits replaces the memory line with what fits on this Mac.
        let chosen = model.chooseButton(1_048_576, scale: capped)
        #expect(chosen == 762_880)
        #expect(model.note(context: chosen, scale: capped, device: .mac) == Copy.Length.mostPossible("745K", on: .mac))
        #expect(model.note(context: chosen, scale: capped, device: .phone) == Copy.Length.mostPossible("745K", on: .phone))

        // An open session that already holds more than possible also explains the cap and clamps the handle.
        let existing = ContextChooserModel(context: 1_048_576, scale: capped)
        #expect(existing.note(context: 1_048_576, scale: capped, device: .mac) == Copy.Length.mostPossible("745K", on: .mac))
        #expect(existing.handlePlace(context: 1_048_576, scale: capped) == ContextChooserModel.capPlace(for: capped))
    }

    @Test func aModelWithNoLimitSaysSoAndNothingKnownShowsNoLine() {
        let model = ContextChooserModel(context: 0, scale: noLimit)
        let line = model.note(context: 0, scale: noLimit)
        #expect(line == "\(Copy.Length.memoryWhenFull("16 GB")) \(Copy.Length.noLimit)")

        let noMemoryNoLimit = ContextScale(most: nil, possible: 524_288)
        #expect(model.note(context: 65_536, scale: noMemoryNoLimit) == Copy.Length.noLimit)

        // Nothing known: no line at all.
        #expect(model.note(context: 0, scale: silent) == nil)
        #expect(model.note(context: 65_536, scale: silent) == nil)
        // MacView scale with only `most` from all models: no memory known, so no line.
        #expect(model.note(context: 65_536, scale: ContextScale(most: 1_048_576)) == nil)
    }

    @Test func tappingButtonsSelectsSetsCapAndClearsOnAutomatic() {
        let model = ContextChooserModel(context: 0, scale: capped)
        #expect(model.selectedChoice(context: 0, scale: capped) == nil)
        #expect(ContextChooserModel.automaticNote(for: capped) == Copy.Length.automaticNote("128K"))
        #expect(ContextChooserModel.automaticNote(for: silent) == nil)

        // Button that fits.
        let quarter = model.chooseButton(262_144, scale: capped)
        #expect(quarter == 262_144)
        #expect(model.selectedChoice(context: quarter, scale: capped) == 262_144)
        #expect(model.visibleFieldText(context: quarter, scale: capped) == "256K")
        #expect(!model.askedTooLong)

        // Button beyond what is possible settles to `possible` and explains why.
        let tooMuch = model.chooseButton(1_048_576, scale: capped)
        #expect(tooMuch == 762_880)
        #expect(model.selectedChoice(context: tooMuch, scale: capped) == nil)
        #expect(model.visibleFieldText(context: tooMuch, scale: capped) == "745K")
        #expect(model.askedTooLong)

        // Another fitting button clears the cap note.
        let eighth = model.chooseButton(131_072, scale: capped)
        #expect(eighth == 131_072)
        #expect(!model.askedTooLong)
        #expect(model.note(context: eighth, scale: capped) == Copy.Length.memoryWhenFull("20 GB"))

        // Automatic sets 0 and lights no button.
        let auto = model.chooseAutomatic()
        #expect(auto == 0)
        #expect(model.selectedChoice(context: auto, scale: capped) == nil)
        #expect(model.visibleFieldText(context: auto, scale: capped) == "128K")
        #expect(model.visibleFieldText(context: auto, scale: silent) == Copy.Length.automaticShort)
    }

    @Test func typingParsesSettlesAndRestoresBadInput() {
        let model = ContextChooserModel(context: 131_072, scale: capped)

        // Valid custom length not among quick buttons.
        model.beginEditing(context: 131_072)
        model.fieldText = "300K"
        let typed = model.commitField(current: 131_072, scale: capped)
        #expect(typed == 307_200)
        #expect(model.fieldText == "300K")
        #expect(model.selectedChoice(context: typed, scale: capped) == nil)
        #expect(!model.askedTooLong)

        // Unreadable input puts the old length back.
        model.beginEditing(context: typed)
        model.fieldText = "not a number"
        #expect(model.commitField(current: typed, scale: capped) == 307_200)
        #expect(model.fieldText == "300K")

        model.beginEditing(context: typed)
        model.fieldText = "0"
        #expect(model.commitField(current: typed, scale: capped) == 307_200)
        #expect(model.fieldText == "300K")

        // Very small number settles to 1K without claiming the Mac is out of memory.
        model.beginEditing(context: typed)
        model.fieldText = "500"
        let small = model.commitField(current: typed, scale: capped)
        #expect(small == 1024)
        #expect(model.fieldText == "1K")
        #expect(!model.askedTooLong)

        // Above what fits on this Mac settles to `possible` and shows the cap note.
        model.beginEditing(context: small)
        model.fieldText = "1M"
        let clamped = model.commitField(current: small, scale: capped)
        #expect(clamped == 762_880)
        #expect(model.fieldText == "745K")
        #expect(model.askedTooLong)

        // Above the model's own limit when the Mac fits the full limit does not blame the Mac.
        let other = ContextChooserModel(context: 131_072, scale: fullFit)
        other.beginEditing(context: 131_072)
        other.fieldText = "1M"
        let atModelLimit = other.commitField(current: 131_072, scale: fullFit)
        #expect(atModelLimit == 262_144)
        #expect(!other.askedTooLong)
        #expect(other.note(context: atModelLimit, scale: fullFit) == Copy.Length.memoryWhenFull("14 GB"))
    }

    @Test func leavingFieldWithoutEditsKeepsAutomaticAndExistingLength() {
        let model = ContextChooserModel(context: 0, scale: capped)
        model.beginEditing(context: 0)
        #expect(model.commitField(current: 0, scale: capped) == 0)
        #expect(model.visibleFieldText(context: 0, scale: capped) == "128K")

        // Cancel restores what was there before typing.
        model.beginEditing(context: 262_144)
        model.fieldText = "999K"
        model.cancelEditing(context: 262_144)
        #expect(model.fieldText == "256K")
        #expect(!model.isEditing)
    }

    @Test func draggingUpdatesPreviewLiveAndCommitsOnlyOnRelease() {
        let model = ContextChooserModel(context: 131_072, scale: capped)
        var committed = 131_072
        var commits: [Int] = []
        let run: (ContextChooserModel.Action) -> Void = { action in
            model.perform(action, current: committed, scale: capped) { next in
                committed = next
                commits.append(next)
            }
        }

        // Dragging to the far right (beyond possible) updates preview and clamps at 745K without committing.
        run(.drag(1.0))
        #expect(model.isDragging)
        #expect(commits.isEmpty)
        #expect(committed == 131_072)
        #expect(model.displayed(context: committed) == 762_880)
        #expect(model.visibleFieldText(context: committed, scale: capped) == "745K")
        #expect(model.handlePlace(context: committed, scale: capped) == capped.place(of: 762_880))

        // Dragging to 512K updates the memory line immediately, still without committing.
        run(.drag(capped.place(of: 524_288)))
        #expect(commits.isEmpty)
        #expect(model.visibleFieldText(context: committed, scale: capped) == "512K")
        #expect(model.note(context: committed, scale: capped) == Copy.Length.memoryWhenFull("26 GB"))

        // Cancelled drag keeps the old value and emits no commit.
        run(.endDrag(committed: false))
        #expect(commits.isEmpty)
        #expect(committed == 131_072)
        #expect(!model.isDragging)
        #expect(model.fieldText == "128K")

        // Released drag commits once with the dragged stop.
        run(.drag(capped.place(of: 524_288)))
        #expect(commits.isEmpty)
        run(.endDrag(committed: true))
        #expect(commits == [524_288])
        #expect(committed == 524_288)
        #expect(!model.isDragging)
        #expect(model.fieldText == "512K")

        // Releasing on the already committed stop does not send a duplicate commit.
        run(.drag(capped.place(of: 524_288)))
        run(.endDrag(committed: true))
        #expect(commits == [524_288])
    }

    @Test func sliderVisibilityDependsOnEndAt16K() {
        #expect(!ContextChooserModel.showsSlider(for: ContextScale(most: 4096)))
        #expect(!ContextChooserModel.showsSlider(for: ContextScale(most: 8192)))
        #expect(!ContextChooserModel.showsSlider(for: ContextScale(most: 16_383)))
        #expect(ContextChooserModel.showsSlider(for: ContextScale(most: 16_384)))
        #expect(ContextChooserModel.showsSlider(for: capped))
        #expect(ContextChooserModel.showsSlider(for: silent))
    }

    @Test func steppingMovesByOneStopAndVoiceOverReadsLengthAndMemory() {
        let model = ContextChooserModel(context: 0, scale: capped)

        // From automatic (128K), stepping moves one stop up or down.
        let up = model.step(by: 1, current: 0, scale: capped)
        #expect(up == 163_840) // 160K
        let down = model.step(by: -1, current: 0, scale: capped)
        #expect(down == 114_688) // 112K

        // From a custom number between stops (300,000), steps go to adjacent stops.
        #expect(model.step(by: 1, current: 300_000, scale: capped) == 327_680)
        #expect(model.step(by: -1, current: 300_000, scale: capped) == 262_144)

        // Never goes past the cap on increment; stepping down from above cap moves below cap.
        #expect(model.step(by: 1, current: 762_880, scale: capped) == 762_880)
        #expect(model.step(by: -1, current: 1_048_576, scale: capped) == capped.stops[capped.stops.count - 2])

        // At or below the lowest stop, decrement does not jump up.
        #expect(model.step(by: -1, current: 8192, scale: capped) == 8192)
        #expect(model.step(by: -1, current: 4096, scale: capped) == 4096)
        #expect(model.step(by: 1, current: 4096, scale: capped) == 8192)

        // VoiceOver speaks length and memory, never a percentage.
        let spokenAuto = model.spokenValue(context: 0, scale: capped)
        #expect(spokenAuto.contains("Automatic") && spokenAuto.contains("128K") && spokenAuto.contains("20 GB") && !spokenAuto.contains("%"))

        let spokenFixed = model.spokenValue(context: 524_288, scale: capped)
        #expect(spokenFixed.contains("512K") && spokenFixed.contains("26 GB") && !spokenFixed.contains("%"))

        let spokenSilent = model.spokenValue(context: 0, scale: silent)
        #expect(spokenSilent == Copy.Length.automatic && !spokenSilent.contains("%"))
    }

    @Test func changingScaleClearsPreviousCapNotice() {
        let model = ContextChooserModel(context: 131_072, scale: capped)
        _ = model.chooseButton(1_048_576, scale: capped)
        #expect(model.askedTooLong)

        model.sync(context: 762_880, scale: fullFit)
        #expect(!model.askedTooLong)
    }

    @Test func rollbackOrExternalUpdateClearsCapNotice() {
        let model = ContextChooserModel(context: 131_072, scale: capped)
        var context = 131_072
        model.perform(.button(1_048_576), current: context, scale: capped) { context = $0 }
        #expect(context == 762_880)
        #expect(model.askedTooLong)

        // Immediate sync with the clamped value keeps the cap explanation visible.
        model.sync(context: 762_880, scale: capped)
        #expect(model.askedTooLong)
        #expect(model.note(context: 762_880, scale: capped, device: .mac) == Copy.Length.mostPossible("745K", on: .mac))

        // A rollback to 128K with the same scale clears the cap notice and restores the memory line.
        model.sync(context: 131_072, scale: capped)
        #expect(!model.askedTooLong)
        #expect(model.fieldText == "128K")
        #expect(model.note(context: 131_072, scale: capped, device: .mac) == Copy.Length.memoryWhenFull("20 GB"))

        // Typing above the cap and receiving an external update to automatic also clears it.
        model.beginEditing(context: 131_072)
        model.fieldText = "1M"
        model.perform(.commitField, current: 131_072, scale: capped) { context = $0 }
        #expect(context == 762_880)
        #expect(model.askedTooLong)

        model.sync(context: 0, scale: capped)
        #expect(!model.askedTooLong)
        #expect(model.fieldText == "")
        #expect(model.note(context: 0, scale: capped, device: .mac) == Copy.Length.memoryWhenFull("20 GB"))
    }

    @Test func explicitReloadPreUnloadsShorterAndAutomaticLengthsOnly() {
        // Loaded at 256K: shorter lengths and automatic must unload first so the helper reloads them.
        #expect(ContextChooserModel.shouldUnloadBeforeReload(chosen: 65_536, loaded: 262_144, most: 1_048_576))
        #expect(ContextChooserModel.shouldUnloadBeforeReload(chosen: 0, loaded: 262_144, most: 1_048_576))
        #expect(ContextChooserModel.shouldUnloadBeforeReload(chosen: 0, loaded: 16_384, most: 1_048_576))
        #expect(ContextChooserModel.shouldUnloadBeforeReload(chosen: 1_048_576, loaded: 262_144, most: 262_144))

        // Longer lengths keep the current model loaded while the helper checks if the new length fits.
        #expect(!ContextChooserModel.shouldUnloadBeforeReload(chosen: 524_288, loaded: 262_144, most: 1_048_576))
        #expect(!ContextChooserModel.shouldUnloadBeforeReload(chosen: 65_536, loaded: nil, most: 1_048_576))
        #expect(!ContextChooserModel.shouldUnloadBeforeReload(chosen: 0, loaded: 0, most: 1_048_576))
    }

    @Test func fieldTargetMeetsTouchMinimumOnPhone() {
        #expect(ContextChooserModel.fieldMinHeight(for: .phone) >= 44)
        #expect(ContextChooserModel.fieldMinHeight(for: .mac) == 26)
        #expect(ContextChooserModel.buttonMinWidth(for: .phone) >= 44)
        #expect(ContextChooserModel.buttonMinWidth(for: .mac) == 0)
    }

    @Test func quickButtonsStayTouchWideAndFitSixLengthsOnSmallPhone() throws {
        // 375 pt iPhone minus Space.side on both sides, 3 pt padding on both sides, and five 4 pt gaps.
        let room: CGFloat = 375 - 2 * Space.side - 6 - 5 * 4

        // Default text size for 32K..1M: equal widths, all at least 44 pt.
        let normal = try #require(
            ContextChooserModel.buttonWidths([33.2, 33.2, 41.6, 41.6, 41.6, 24.8], in: room, minWidth: 44)
        )
        #expect(normal.count == 6)
        #expect(normal.allSatisfy { $0 >= 44 && abs($0 - room / 6) < 0.01 })

        // Larger text (xxxLarge) still fits six lengths in one row with no button below 44 pt or its text width.
        let largerNeeds: [CGFloat] = [44.9, 44.9, 57.2, 57.2, 57.2, 32.6]
        let larger = try #require(ContextChooserModel.buttonWidths(largerNeeds, in: room, minWidth: 44))
        #expect(abs(larger.reduce(0, +) - room) < 0.01)
        for (width, need) in zip(larger, largerNeeds) {
            #expect(width >= 44)
            #expect(width >= need)
        }

        // Bold larger text uses gentle scaling while staying above 44 pt and well above truncation.
        let boldNeeds: [CGFloat] = [50.4, 50.4, 64.6, 64.6, 64.6, 36.3]
        let bold = try #require(ContextChooserModel.buttonWidths(boldNeeds, in: room, minWidth: 44))
        #expect(abs(bold.reduce(0, +) - room) < 0.01)
        for (width, need) in zip(bold, boldNeeds) {
            #expect(width >= 44)
            #expect(width >= need * 0.82 - 0.01)
        }

        // When six labels cannot fit without cutting or dropping below 44 pt, the layout stacks vertically.
        #expect(ContextChooserModel.buttonWidths([65, 65, 80, 80, 80, 50], in: room, minWidth: 44) == nil)
        #expect(ContextChooserModel.buttonWidths([40, 40, 40, 40, 40, 40], in: 250, minWidth: 44) == nil)
    }

    @Test func lengthTextFormatsAutomaticAndNumbers() {
        let us = Locale(identifier: "en_US")
        #expect(ContextChooserModel.lengthText(for: 0, locale: us) == Copy.Length.automatic.lowercased())
        #expect(ContextChooserModel.lengthText(for: 32_768, locale: us) == "32K")
        #expect(ContextChooserModel.lengthText(for: 262_144, locale: us) == "256K")
        #expect(ContextChooserModel.lengthText(for: 1_048_576, locale: us) == "1M")
        #expect(ContextChooserModel.lengthText(for: 300_000, locale: us) == "300,000")
    }

    @Test func cancelledSliderDragEmitsNoReleaseFeedback() {
        let model = ContextChooserModel(context: 131_072, scale: capped)
        var committed = 131_072

        model.perform(.drag(capped.place(of: 524_288)), current: committed, scale: capped) { committed = $0 }
        model.perform(.endDrag(committed: false), current: committed, scale: capped) { committed = $0 }
        #expect(committed == 131_072)
        #expect(model.dragEndFeedbackCount == 0)

        model.perform(.drag(capped.place(of: 524_288)), current: committed, scale: capped) { committed = $0 }
        model.perform(.endDrag(committed: true), current: committed, scale: capped) { committed = $0 }
        #expect(committed == 524_288)
        #expect(model.dragEndFeedbackCount == 1)
    }

    @Test func loadedContextDecodesFromModelInfoAndServerStatus() throws {
        let modelJSON = #"{"id": "m", "display_name": "M", "loaded": true, "context_length": 262144}"#
        let model = try JSONDecoder().decode(ModelInfo.self, from: Data(modelJSON.utf8))
        #expect(model.contextLength == 262_144)

        let olderModel = try JSONDecoder().decode(ModelInfo.self, from: Data(#"{"id": "m", "display_name": "M"}"#.utf8))
        #expect(olderModel.contextLength == nil)

        let statusJSON = #"{"hostname": "Mac", "model": {"model_id": "m", "display_name": "M", "state": "loaded", "context_length": 262144}}"#
        let status = try JSONDecoder().decode(ServerStatus.self, from: Data(statusJSON.utf8))
        #expect(status.model?.modelID == "m")
        #expect(status.model?.contextLength == 262_144)

        let olderStatus = try JSONDecoder().decode(ServerStatus.self, from: Data(#"{"hostname": "Mac"}"#.utf8))
        #expect(olderStatus.model == nil)
    }

    @Test func sliderOnlyBeginsOnSidewaysDrag() {
        #expect(!ContextChooserModel.isHorizontalSlide(translation: .zero, velocity: .zero))
        #expect(!ContextChooserModel.isHorizontalSlide(translation: CGPoint(x: 0, y: 14), velocity: CGPoint(x: 0, y: 120)))
        #expect(!ContextChooserModel.isHorizontalSlide(translation: CGPoint(x: 6, y: 10), velocity: CGPoint(x: 30, y: 80)))
        #expect(!ContextChooserModel.isHorizontalSlide(translation: CGPoint(x: 10, y: 10), velocity: CGPoint(x: 40, y: 40)))
        #expect(!ContextChooserModel.isHorizontalSlide(translation: CGPoint(x: 2, y: 12), velocity: CGPoint(x: 40, y: 10)))

        #expect(ContextChooserModel.isHorizontalSlide(translation: CGPoint(x: 12, y: 0), velocity: CGPoint(x: 120, y: 0)))
        #expect(ContextChooserModel.isHorizontalSlide(translation: CGPoint(x: -12, y: 0), velocity: CGPoint(x: -120, y: 0)))
        #expect(ContextChooserModel.isHorizontalSlide(translation: CGPoint(x: 12, y: 5), velocity: CGPoint(x: 80, y: 25)))
        #expect(ContextChooserModel.isHorizontalSlide(translation: CGPoint(x: 12, y: 2), velocity: .zero))

        // Falls back to velocity only when translation is zero.
        #expect(ContextChooserModel.isHorizontalSlide(translation: .zero, velocity: CGPoint(x: 20, y: 5)))
        #expect(!ContextChooserModel.isHorizontalSlide(translation: .zero, velocity: CGPoint(x: 5, y: 20)))
    }

    @Test func externalSessionModelLoadClearsStaleLoadedContext() throws {
        let plainStatus = try JSONDecoder().decode(
            ServerStatus.self,
            from: Data(#"{"hostname": "Mac", "loaded_models": ["m"]}"#.utf8)
        )
        let plainModels = [ModelInfo(id: "m", displayName: "M", loaded: true)]
        var tracker = LoadedContextTracker()

        tracker.noteLoad(modelID: "m", actual: 262_144, wished: 262_144)
        tracker.applySnapshot(epoch: tracker.epoch, status: plainStatus, models: plainModels, modelsRefreshed: true)
        #expect(tracker.loadedContext(of: "m", status: plainStatus, models: plainModels) == 262_144)
        #expect(tracker.requestedContext(of: "m") == 262_144)

        // When a chat session reloads the same model at another length, MacScreen falls back instead of keeping 256K.
        tracker.noteExternalModelLoad()
        tracker.applySnapshot(epoch: tracker.epoch, status: plainStatus, models: plainModels, modelsRefreshed: true)
        #expect(tracker.loadedContext(of: "m", status: plainStatus, models: plainModels) == nil)
        #expect(tracker.requestedContext(of: "m") == nil)
        #expect(ContextChooserModel.needsReload(
            chosen: 262_144,
            loaded: tracker.loadedContext(of: "m", status: plainStatus, models: plainModels),
            automatic: nil,
            most: nil,
            lastRequested: tracker.requestedContext(of: "m"),
            changedHere: true
        ))
    }

    @Test func fresherStatusAndUnrefreshedLoadsOverrideStaleModels() throws {
        let status256 = try JSONDecoder().decode(
            ServerStatus.self,
            from: Data(#"{"hostname": "Mac", "loaded_models": ["m"], "model": {"model_id": "m", "display_name": "M", "state": "loaded", "context_length": 262144}}"#.utf8)
        )
        let status64 = try JSONDecoder().decode(
            ServerStatus.self,
            from: Data(#"{"hostname": "Mac", "loaded_models": ["m"], "model": {"model_id": "m", "display_name": "M", "state": "loaded", "context_length": 65536}}"#.utf8)
        )
        let plainStatus = try JSONDecoder().decode(
            ServerStatus.self,
            from: Data(#"{"hostname": "Mac", "loaded_models": ["m"]}"#.utf8)
        )
        let models128 = [ModelInfo(id: "m", displayName: "M", loaded: true, contextLength: 131_072)]
        let models256 = [ModelInfo(id: "m", displayName: "M", loaded: true, contextLength: 262_144)]
        let models64 = [ModelInfo(id: "m", displayName: "M", loaded: true, contextLength: 65_536)]

        // Status updated to 256K while fetchModels fails transiently: prefer status.model and keep retrying models.
        var tracker = LoadedContextTracker()
        tracker.markModelsDirty()
        tracker.applySnapshot(epoch: tracker.epoch, status: status256, models: models128, modelsRefreshed: false)
        #expect(tracker.needsModelsSync)
        #expect(tracker.loadedContext(of: "m", status: status256, models: models128) == 262_144)
        #expect(tracker.loadedContext(of: "m", status: plainStatus, models: models128) == nil)

        tracker.applySnapshot(epoch: tracker.epoch, status: status256, models: models256, modelsRefreshed: true)
        #expect(!tracker.needsModelsSync)
        #expect(tracker.loadedContext(of: "m", status: status256, models: models256) == 262_144)

        // Reload to 256K succeeded, then follow-up refresh failed: do not report stale 64K from cached status/models.
        tracker.noteLoad(modelID: "m", actual: 262_144, wished: 262_144)
        #expect(tracker.loadedContext(of: "m", status: status64, models: models64) == 262_144)
        #expect(!ContextChooserModel.needsReload(
            chosen: 262_144,
            loaded: tracker.loadedContext(of: "m", status: status64, models: models64),
            automatic: 131_072,
            most: 1_048_576,
            lastRequested: tracker.requestedContext(of: "m"),
            changedHere: false
        ))

        // Older helper that returns no context_length on load also hides stale pre-load lengths until refreshed.
        tracker.noteLoad(modelID: "m", actual: nil, wished: 262_144)
        #expect(tracker.loadedContext(of: "m", status: status64, models: models64) == nil)
        #expect(tracker.requestedContext(of: "m") == 262_144)

        // Unload with failed follow-up refresh hides stale pre-unload length as well.
        tracker.noteUnload()
        #expect(tracker.loadedContext(of: "m", status: status64, models: models64) == nil)
    }

    @Test func stalePollSnapshotsDoNotOverwriteNewerLoadsOrUnloads() throws {
        let emptyStatus = try JSONDecoder().decode(ServerStatus.self, from: Data(#"{"hostname": "Mac"}"#.utf8))
        let loadedStatus = try JSONDecoder().decode(
            ServerStatus.self,
            from: Data(#"{"hostname": "Mac", "loaded_models": ["m"], "model": {"model_id": "m", "display_name": "M", "state": "loaded", "context_length": 262144}}"#.utf8)
        )
        let unloadedModels = [ModelInfo(id: "m", displayName: "M", loaded: false)]
        let loadedModels = [ModelInfo(id: "m", displayName: "M", loaded: true, contextLength: 262_144)]

        var tracker = LoadedContextTracker()
        let beforeLoad = tracker.epoch
        tracker.noteLoad(modelID: "m", actual: 262_144, wished: 262_144)
        #expect(!tracker.canApply(epoch: beforeLoad))

        // Pre-load poll finishes after loadModel: must not clear lastLoaded or needsModelsSync.
        tracker.applySnapshot(epoch: beforeLoad, status: emptyStatus, models: unloadedModels, modelsRefreshed: true)
        #expect(tracker.needsModelsSync)
        #expect(tracker.loadedContext(of: "m", status: emptyStatus, models: unloadedModels) == 262_144)
        #expect(tracker.requestedContext(of: "m") == 262_144)

        // Pre-unload poll finishes after unloadModels: must not clear needsModelsSync or restore old loaded length.
        let beforeUnload = tracker.epoch
        tracker.noteUnload()
        #expect(!tracker.canApply(epoch: beforeUnload))
        tracker.applySnapshot(epoch: beforeUnload, status: loadedStatus, models: loadedModels, modelsRefreshed: true)
        #expect(tracker.needsModelsSync)
        #expect(tracker.loadedContext(of: "m", status: loadedStatus, models: loadedModels) == nil)

        // Fresh poll captured after the unload applies cleanly.
        let afterUnload = tracker.epoch
        #expect(tracker.canApply(epoch: afterUnload))
        tracker.applySnapshot(epoch: afterUnload, status: emptyStatus, models: unloadedModels, modelsRefreshed: true)
        #expect(!tracker.needsModelsSync)
        #expect(tracker.loadedContext(of: "m", status: emptyStatus, models: unloadedModels) == nil)
    }

    @Test func buttonHapticsFireOnlyOnDirectChoicesNotDragOrExternalSync() {
        let model = ContextChooserModel(context: 0, scale: capped)
        var context = 0
        let run: (ContextChooserModel.Action) -> Void = { action in
            model.perform(action, current: context, scale: capped) { context = $0 }
        }

        // Dragging across a quick-button value (224K -> 256K -> 320K) does not trigger button haptics.
        run(.drag(capped.place(of: 229_376)))
        run(.drag(capped.place(of: 262_144)))
        run(.drag(capped.place(of: 327_680)))
        run(.endDrag(committed: true))
        #expect(context == 327_680)
        #expect(model.tapFeedbackCount == 0)

        // External sync to and from a quick-button value does not trigger haptics either.
        model.sync(context: 262_144, scale: capped)
        model.sync(context: 0, scale: capped)
        #expect(model.tapFeedbackCount == 0)
        context = 0

        // Direct button, step, and automatic changes each trigger once, and repeating the same choice does not.
        run(.button(262_144))
        #expect(model.tapFeedbackCount == 1)
        run(.button(262_144))
        #expect(model.tapFeedbackCount == 1)
        run(.step(1))
        #expect(model.tapFeedbackCount == 2)
        run(.automatic)
        #expect(model.tapFeedbackCount == 3)
        run(.automatic)
        #expect(model.tapFeedbackCount == 3)
    }

    @Test func reloadAppearsOnlyWhenLoadedLengthDiffersFromChosen() {
        // Loaded at 128K (same as automatic): no reload for automatic or 128K, reload for 256K.
        #expect(!ContextChooserModel.needsReload(chosen: 0, loaded: 131_072, automatic: 131_072, most: 1_048_576))
        #expect(!ContextChooserModel.needsReload(chosen: 131_072, loaded: 131_072, automatic: 131_072, most: 1_048_576))
        #expect(ContextChooserModel.needsReload(chosen: 262_144, loaded: 131_072, automatic: 131_072, most: 1_048_576))

        // Loaded at 256K while automatic is 128K: automatic offers reload.
        #expect(ContextChooserModel.needsReload(chosen: 0, loaded: 262_144, automatic: 131_072, most: 1_048_576))

        // Already at the model's own limit (256K): choosing 1M would load the same 256K.
        #expect(!ContextChooserModel.needsReload(chosen: 1_048_576, loaded: 262_144, automatic: 131_072, most: 262_144))

        // Older helper with no reported loaded length falls back to whether it changed here or last request.
        #expect(!ContextChooserModel.needsReload(chosen: 0, loaded: nil, automatic: nil, most: nil, changedHere: false))
        #expect(ContextChooserModel.needsReload(chosen: 65_536, loaded: nil, automatic: nil, most: nil, changedHere: true))
        #expect(!ContextChooserModel.needsReload(chosen: 65_536, loaded: nil, automatic: nil, most: nil, lastRequested: 65_536, changedHere: true))
        #expect(ContextChooserModel.needsReload(chosen: 0, loaded: nil, automatic: nil, most: nil, lastRequested: 65_536, changedHere: false))

        #expect(Copy.Length.reload(nil) == "Reload with automatic")
        #expect(Copy.Length.reload("256K") == "Reload with 256K")
    }

    @Test func lengthCopyFollowsVoiceRules() {
        let samples = [
            Copy.Length.title,
            Copy.Length.automatic,
            Copy.Length.automaticShort,
            Copy.Length.automaticNote("128K"),
            Copy.Length.memoryWhenFull("23.4 GB"),
            Copy.Length.mostPossible("745K", on: .mac),
            Copy.Length.mostPossible("745K", on: .phone),
            Copy.Length.noLimit,
            Copy.Length.reload(nil),
            Copy.Length.reload("256K"),
            Copy.Length.spoken("256K", memory: "23.4 GB"),
            Copy.Length.exceedsHint("745K"),
            ContextChooserModel.lengthText(for: 0),
        ]
        for text in samples {
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("--"))
            #expect(!text.contains("!"))
            #expect(!text.contains("'"))
            #expect(!text.localizedCaseInsensitiveContains("token"))
            #expect(!text.localizedCaseInsensitiveContains("context"))
        }
    }
}

#if os(macOS)
/// Tests the macOS mono field in a hidden window: committing before sibling buttons read `context`,
/// cancelling when clicking ignored siblings such as a list of models, and handling Return, Escape,
/// Tab, and window resign.
@MainActor @Suite(.serialized) struct ContextChooserFieldTests {
    @MainActor @Observable fileprivate final class HostState {
        var context: Int
        var scale: ContextScale
        let area = LengthFieldArea()

        init(context: Int, scale: ContextScale) {
            self.context = context
            self.scale = scale
        }
    }

    fileprivate struct HostView: View {
        @Bindable var state: HostState

        var body: some View {
            VStack(alignment: .leading, spacing: 16) {
                Text("Models")
                    .frame(width: 360, height: 40)
                    .ignoresLengthFieldCommit()
                ContextChooser(context: $state.context, scale: state.scale)
                Spacer(minLength: 20)
                Text("Load")
                    .frame(width: 360, height: 40)
            }
            .padding(20)
            .frame(width: 420, height: 520, alignment: .top)
            .lengthFieldScope(state.area)
        }
    }

    @MainActor fileprivate struct Page {
        let state: HostState
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 420, height: 520),
            styleMask: [.titled],
            backing: .buffered,
            defer: false
        )

        init(context: Int = 0, scale: ContextScale = ContextScale(most: 1_048_576, possible: 762_880, automatic: 131_072)) async {
            state = HostState(context: context, scale: scale)
            window.isReleasedWhenClosed = false
            window.contentView = NSHostingView(rootView: HostView(state: state))
            await settle()
        }

        func close() {
            window.makeFirstResponder(nil)
            window.contentView = nil
        }

        func settle() async {
            for _ in 0..<10 {
                window.layoutIfNeeded()
                RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.004))
                try? await Task.sleep(for: .milliseconds(6))
            }
            window.layoutIfNeeded()
        }

        func field() throws -> LengthTextField {
            func find(_ view: NSView) -> LengthTextField? {
                if let field = view as? LengthTextField { return field }
                for subview in view.subviews {
                    if let found = find(subview) { return found }
                }
                return nil
            }
            return try #require(window.contentView.flatMap(find))
        }

        func type(_ text: String) async throws -> LengthTextField {
            let field = try field()
            window.makeFirstResponder(field)
            await settle()
            let editor = try #require(window.firstResponder as? NSTextView)
            for letter in text {
                editor.insertText(String(letter), replacementRange: NSRange(location: NSNotFound, length: 0))
            }
            await settle()
            return field
        }
    }

    @Test func outsideClickCommitsSynchronouslyBeforeActionReadsContext() async throws {
        let page = await Page(context: 0)
        defer { page.close() }

        let field = try await page.type("256K")
        #expect(page.state.context == 0)

        // Clicking inside the field keeps editing without committing.
        let inside = field.convert(NSPoint(x: field.bounds.midX, y: field.bounds.midY), to: nil)
        field.handleWindowMouseDown(at: inside, in: page.window)
        #expect(page.state.context == 0)
        #expect(field.currentEditor() != nil)

        // Clicking outside (such as on Load or empty background) commits synchronously before the action runs.
        let outside = NSPoint(x: 100, y: 30)
        #expect(!page.state.area.contains(windowPoint: outside, in: page.window))
        field.handleWindowMouseDown(at: outside, in: page.window)
        #expect(page.state.context == 262_144)
        #expect(field.currentEditor() == nil)
        #expect(field.stringValue == "256K")
    }

    @Test func clickingIgnoredSiblingDiscardsUnsubmittedEdit() async throws {
        let page = await Page(context: 131_072)
        defer { page.close() }

        let field = try await page.type("300K")
        #expect(page.state.context == 131_072)

        // Clicking an ignored sibling (such as a list of models) cancels instead of committing stale text.
        let ignored = NSPoint(x: 100, y: 480)
        #expect(page.state.area.contains(windowPoint: ignored, in: page.window))
        field.handleWindowMouseDown(at: ignored, in: page.window)
        #expect(page.state.context == 131_072)
        #expect(field.currentEditor() == nil)
        #expect(field.stringValue == "128K")
    }

    @Test func windowResignAndReturnCommitAndEscapeCancels() async throws {
        let page = await Page(context: 0)
        defer { page.close() }

        // Switching to another window commits synchronously.
        let field = try await page.type("256K")
        NotificationCenter.default.post(name: NSWindow.didResignKeyNotification, object: page.window)
        #expect(page.state.context == 262_144)
        #expect(field.stringValue == "256K")

        // Pressing Return commits synchronously.
        _ = try await page.type("512K")
        let editor = try #require(page.window.firstResponder as? NSTextView)
        editor.doCommand(by: #selector(NSResponder.insertNewline(_:)))
        #expect(page.state.context == 524_288)
        #expect(field.stringValue == "512K")

        // Pressing Escape discards the edit and restores the previous value.
        _ = try await page.type("999K")
        let editor2 = try #require(page.window.firstResponder as? NSTextView)
        editor2.doCommand(by: #selector(NSResponder.cancelOperation(_:)))
        #expect(page.state.context == 524_288)
        #expect(field.stringValue == "512K")
    }

    @Test func leavingFirstResponderCommitsValidAndRestoresInvalidText() async throws {
        let page = await Page(context: 131_072)
        defer { page.close() }

        let field = try await page.type("256K")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(page.state.context == 262_144)
        #expect(field.stringValue == "256K")

        _ = try await page.type("not a number")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(page.state.context == 262_144)
        #expect(field.stringValue == "256K")
    }
}
#endif
