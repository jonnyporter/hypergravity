import Foundation
import Testing
@testable import Shared

@MainActor
struct OutboxTests {
    let address = DeliveryAddress(serverID: "my-mac", stamp: "history")
    let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)

    @Test func chosenWorkerTravelsOnlyWithItsMessage() async throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let worker = TurnWorker(agentID: "codex", modelID: "luna", name: "Codex", modelName: "Luna")
        let query = try #require(ReferenceQuery("check @lun"))
        let item = try #require(ComposerReference.agents([worker], query: query).first)
        #expect(query.inserting(item, into: "check @lun") == "check ")
        #expect(item.worker == worker)
        let directed = try #require(SessionSocket.outgoingSteerEvent(content: "review", mode: .queue, worker: worker))
        let sent = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(directed)) as? [String: Any])
        #expect((sent["worker"] as? [String: String])?["model_id"] == "luna")
        let ordinary = try #require(SessionSocket.outgoingSendMessageEvent(content: "@Codex hello", images: []))
        let typed = try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(ordinary)) as? [String: Any])
        #expect(typed["worker"] == nil)
        let box = Outbox(folder: folder)
        #expect(box.enqueue("review", in: "s", title: "Work", address: address, lastID: nil, worker: worker))
        #expect(box.edit(box.messages[0], text: "edited"))
        let saved = try #require(Outbox(folder: folder).messages.first)
        #expect(saved.worker == worker)
        let request = saved.request(checkOnly: false)
        #expect(request.workerMessage?.content == "edited")
        #expect(request.content == nil && request.pictureMessage == nil)
        #expect(saved.request(checkOnly: true).workerMessage == nil)
        // An older helper sees two probes and cannot deliver to the wrong agent.
        await box.deliver(on: address.serverID) { _, request in
            #expect(request.content == nil && request.pictureMessage == nil)
            return .init(state: .ready)
        }
        let held = try #require(box.messages.first)
        #expect(held.state == .blocked && held.worker?.blocked != nil)
        #expect(box.approve(held, address: address, lastID: nil))
        #expect(box.messages.first?.worker == worker)
        await box.deliver(on: address.serverID) { _, request in
            request.workerMessage == nil ? .init(state: .ready) : .init(state: .blocked, blocked: "Sign in.")
        }
        #expect(box.messages.first?.worker?.blocked == "Sign in.")
    }

    /// The document goes first. Its message names it, and an older helper is never given the words without it.
    @Test func aDocumentGoesWithItsMessage() async throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let file = GivenFile(name: "Contract.pdf", size: 12), box = Outbox(folder: folder)
        let named = MessageAttachment(given: "ab", name: file.name, size: file.size)
        #expect(box.enqueue(PastedDraft.add([file], to: "Read this"), in: "s", title: "Work", address: address, lastID: nil))
        #expect(box.enqueue("Only words", in: "other", title: "Other", address: address, lastID: nil))
        #expect(PastedDraft(try #require(Outbox(folder: folder).messages.first).text).given == [file])

        struct Away: Error {}
        var went: [String] = []
        // Without a connection it waits, and the words of another conversation don't wait for it.
        await box.deliver(on: address.serverID, bring: { _ in throw Away() }) { sid, _ in
            went.append(sid)
            return .init(state: .sent)
        }
        #expect(went == ["other", "other"] || went == ["other"])
        #expect(box.messages.map(\.state) == [.waiting])

        await box.deliver(on: address.serverID, bring: { files in
            #expect(files == [file])
            return [named]
        }) { _, request in
            #expect(request.content == nil && request.pictureMessage == nil && request.workerMessage == nil)
            // An older helper sees two probes.
            return .init(state: .ready)
        }
        let held = try #require(box.messages.first)
        #expect(held.state == .blocked)
        #expect(box.approve(held, address: address, lastID: nil))

        var last: WaitingMessage.FileMessage?
        await box.deliver(on: address.serverID, bring: { _ in [named] }) { _, request in
            last = request.fileMessage
            return .init(state: request.fileMessage == nil ? .ready : .sent)
        }
        #expect(last?.content == "Read this" && last?.files.map(\.id) == ["ab"] && last?.files.map(\.title) == ["Contract.pdf"])
        #expect(box.messages.isEmpty)
    }

    @Test func aDocumentThatNeverArrivesHoldsItsMessage() async throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let box = Outbox(folder: folder)
        #expect(box.enqueue(PastedDraft.add([GivenFile(name: "a.pdf", size: 1)], to: ""), in: "s", title: "", address: address, lastID: nil))
        await box.deliver(on: address.serverID, bring: { _ in throw GivenFiles.Problem(words: "No room") }) { _, _ in
            Issue.record("Sent without its document")
            return .init(state: .sent)
        }
        #expect(box.messages.map(\.state) == [.blocked])
    }

    @Test func restartEditWithdrawAndStayOnOneMac() async throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let box = Outbox(folder: folder)
        for text in ["first", "second", "third"] {
            #expect(box.enqueue(text, in: "s", title: "Work", address: address, lastID: "there"))
        }
        let ids = box.messages.map(\.id)
        #expect(box.edit(box.messages[0], text: "edited"))
        #expect(box.withdraw(box.messages[1]))
        let restored = Outbox(folder: folder)
        #expect(restored.messages.map(\.text) == ["edited", "third"])
        #expect(restored.messages.last?.afterID == ids[0])
        await restored.deliver(on: "another") { _, _ in Issue.record("Crossed Macs")
            return .init(state: .blocked)
        }
        var sent: [String] = []
        await restored.deliver(on: address.serverID) { sid, request in
            #expect(sid == "s" && request.lastID == "there")
            if let words = request.content {
                sent.append(words)
                if sent.count == 1 { throw URLError(.networkConnectionLost) }
                return .init(state: .sent)
            }
            return .init(state: .ready)
        }
        let retry = Outbox(folder: folder)
        #expect(retry.messages.first?.state == .checking)
        #expect(!retry.withdraw(retry.messages[0]))
        await retry.deliver(on: address.serverID) { _, request in
            if let words = request.content {
                sent.append(words)
                return .init(state: .sent)
            }
            return .init(state: request.id == ids[0] ? .sent : .ready)
        }
        #expect(sent == ["edited", "third"])
        #expect(Outbox(folder: folder).messages.isEmpty)
    }

    @Test func reviewAgeAndChangesAndKeepDeletedSessionText() async throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let box = Outbox(folder: folder)
        let past = Date().addingTimeInterval(-3602)
        #expect(box.enqueue("remember", in: "s", title: "Work", address: address, lastID: nil, now: past))
        await box.deliver(on: address.serverID) { _, request in
            #expect(request.content == nil)
            return .init(state: .ready)
        }
        let old = try #require(box.messages.first)
        #expect(old.state == .old)
        #expect(box.approve(old, address: address, lastID: "reviewed"))
        await box.deliver(on: address.serverID) { _, request in
            #expect(request.lastID == "reviewed" && request.content == nil)
            return .init(state: .changed)
        }
        let changed = try #require(box.messages.first)
        #expect(changed.state == .changed)
        #expect(box.approve(changed, address: address, lastID: "new"))
        await box.deliver(on: address.serverID) { _, _ in .init(state: .gone) }
        let kept = try #require(Outbox(folder: folder).messages.first)
        #expect(kept.state == .gone && kept.text == "remember")
        #expect(box.withdraw(kept))
    }

    @Test func changeOrCancelDuringProbeAndNeverOvertake() async throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let box = Outbox(folder: folder)
        #expect(box.enqueue("first", in: "s", title: "Work", address: address, lastID: nil))
        #expect(box.enqueue("second", in: "s", title: "Work", address: address, lastID: nil))
        await box.deliver(on: address.serverID) { _, request in
            #expect(request.content == nil)
            #expect(box.edit(box.messages[0], text: "new"))
            return .init(state: .ready)
        }
        await box.deliver(on: address.serverID) { _, request in
            #expect(request.content == nil && request.id == box.messages.first?.id)
            return .init(state: .busy)
        }
        await box.deliver(on: address.serverID) { _, request in
            #expect(request.content == nil)
            #expect(box.withdraw(box.messages[0]))
            return .init(state: .ready)
        }
        #expect(box.messages.map(\.text) == ["second"] && box.messages.first?.afterID == nil)
    }

    @Test func aBusyReplyLeavesAnUnsentMessageEditable() async throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let box = Outbox(folder: folder)
        #expect(box.enqueue("first", in: "s", title: "Work", address: address, lastID: nil))
        await box.deliver(on: address.serverID) { _, request in
            .init(state: request.content == nil ? .ready : .busy)
        }
        let waiting = try #require(box.messages.first)
        #expect(waiting.state == .waiting)
        box.pause(waiting)
        await box.deliver(on: address.serverID) { _, _ in
            Issue.record("Still editing")
            return .init(state: .blocked)
        }
        #expect(box.edit(waiting, text: "new words"))
        box.resume(waiting)
        var sent: [String] = []
        await box.deliver(on: address.serverID) { _, request in
            if let text = request.content { sent.append(text) }
            return .init(state: request.content == nil ? .ready : .sent)
        }
        #expect(sent == ["new words"] && box.messages.isEmpty)
    }

    @Test func offlinePicturesStayWithTheEditedCaption() async throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let box = Outbox(folder: folder)
        let images = ["data:image/png;base64,iVBORw0KGgo="]
        #expect(box.enqueue("", images: images, in: "s", title: "Work", address: address, lastID: nil))
        let first = try #require(box.messages.first)
        #expect(box.edit(first, text: "Edited"))
        #expect(!box.withdraw(first))
        let saved = Outbox(folder: folder)
        let row = try #require(saved.messages.first)
        #expect(row.id == first.id && row.text == "Edited" && row.images == images)
        #expect(!row.needsConfirmation(at: row.writtenAt.addingTimeInterval(3600)))
        #expect(row.needsConfirmation(at: row.writtenAt.addingTimeInterval(3601)))
        #expect(row.request(checkOnly: true).pictureMessage == nil)
        await saved.deliver(on: address.serverID) { _, request in
            #expect(request.content == nil)
            if let picture = request.pictureMessage {
                #expect(picture.caption == "Edited" && picture.images == images)
            }
            return .init(state: .ready)
        }
        let held = try #require(saved.messages.first)
        #expect(held.state == .blocked)
        #expect(saved.approve(held, address: address, lastID: nil))
        await saved.deliver(on: address.serverID) { _, request in
            .init(state: request.pictureMessage == nil ? .ready : .sent)
        }
        #expect(Outbox(folder: folder).messages.isEmpty)
    }

    @Test func unpairingStopsDeliveryEvenAfterRestart() async throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        let box = Outbox(folder: folder)
        let drafts = MessageDrafts(folder: folder.appendingPathComponent("drafts"))
        #expect(box.enqueue("first", in: "s", title: "Work", address: address, lastID: nil))
        await box.deliver(on: address.serverID) { _, request in
            if request.content == nil {
                drafts.erase()
                box.forget(serverID: address.serverID)
                return .init(state: .ready)
            }
            Issue.record("Delivered after unpairing")
            return .init(state: .busy)
        }
        await drafts.finish()
        #expect(Outbox(folder: folder).messages.isEmpty)
    }

    @Test func forgettingOnlyAffectsThePreviousPairing() {
        defer { try? FileManager.default.removeItem(at: folder) }
        let box = Outbox(folder: folder)
        let other = DeliveryAddress(serverID: "other", stamp: "elsewhere")
        #expect(box.enqueue("first", in: "s", title: "Work", address: address, lastID: nil))
        #expect(box.enqueue("second", in: "s", title: "Work", address: other, lastID: nil))
        box.forget(serverID: address.serverID)
        #expect(Outbox(folder: folder).messages.map(\.text) == ["second"])
    }

    @Test func diskFailureNeverClaimsToHaveSavedTheDraft() throws {
        defer { try? FileManager.default.removeItem(at: folder) }
        try Data().write(to: folder)
        let box = Outbox(folder: folder)
        #expect(!box.enqueue("keep this draft", in: "s", title: "Work", address: address, lastID: nil))
        #expect(box.messages.isEmpty && box.saveFailed)
    }
}
