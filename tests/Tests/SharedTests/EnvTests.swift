#if os(macOS)
import AppKit
import CoreText
#endif
import Foundation
import SwiftUI
import Testing
@testable import Shared

@MainActor @Suite struct EnvTests {
    private let place = FilePlace.session("s1")

    private func open(_ helper: MadeUpEnv) async -> EnvWork {
        let env = EnvWork(place, helper)
        env.load()
        await env.settled()
        return env
    }

    private func row(_ env: EnvWork, _ name: String) throws -> EnvFile.Row {
        try #require(env.env?.files.flatMap(\.rows).first { $0.name.name == name })
    }

    @Test func onlyWhatIsHarmlessIsThere() async throws {
        let helper = MadeUpEnv([".env": "KEY=made-up\nPORT=3000\nDEBUG=true\nEMPTY=\n"])
        let env = await open(helper)
        #expect(try env.visible(row(env, "KEY")) == nil)
        #expect(try env.visible(row(env, "PORT")) == "3000")
        #expect(try env.visible(row(env, "EMPTY")) == "")
        #expect(await helper.asked.isEmpty)
        try env.look(row(env, "KEY"))
        await env.settled()
        #expect(try env.visible(row(env, "KEY")) == "made-up")
        #expect(await helper.asked == ["KEY"])
        env.hide()
        #expect(try env.visible(row(env, "KEY")) == nil)
        // Without a face there is no value, and no word about it.
        env.mayShow = { false }
        try env.look(row(env, "KEY"))
        await env.settled()
        #expect(try env.visible(row(env, "KEY")) == nil)
        #expect(env.note == nil)
    }

    @Test func theLastValueTypedIsTheOneInTheFile() async throws {
        let helper = MadeUpEnv([".env": "KEY=old\n"])
        let env = await open(helper)
        await helper.set(delay: .milliseconds(20))
        for value in ["a", "ab", "abc"] { try env.save(row(env, "KEY"), value) }
        #expect(try env.visible(row(env, "KEY")) == "abc")
        #expect(env.saving == .underWay)
        await env.settled()
        #expect(await helper.texts[".env"] == "KEY=abc\n")
        #expect(env.saving == .saved)
        #expect(try env.visible(row(env, "KEY")) == nil)
    }

    @Test func whatCouldNotBeSavedStays() async throws {
        let helper = MadeUpEnv([".env": "KEY=old\n"])
        let env = await open(helper)
        env.keepsOld = false
        await helper.set(failures: [.serverError(statusCode: 507, message: "The disk is full.")])
        try env.save(row(env, "KEY"), "new")
        await env.settled()
        guard case .stopped = env.saving else { Issue.record("It says that it is saved."); return }
        #expect(try env.visible(row(env, "KEY")) == "new")
        #expect(await helper.texts[".env"] == "KEY=old\n")
        env.retry()
        await env.settled()
        #expect(await helper.texts[".env"] == "KEY=new\n")
        #expect(env.saving == .saved)
    }

    @Test func aValueTypedOverComesBack() async throws {
        let helper = MadeUpEnv([".env": "# mine\nKEY=\"old key\"\nPORT=1\n"])
        let env = await open(helper)
        try env.save(row(env, "KEY"), "x")
        await env.settled()
        #expect(env.before?.name == "KEY")
        env.undo()
        await env.settled()
        #expect(await helper.texts[".env"] == "# mine\nKEY=\"old key\"\nPORT=1\n")
        #expect(env.before == nil)
        try env.remove(row(env, "PORT"))
        await env.settled()
        #expect(await helper.texts[".env"] == "# mine\nKEY=\"old key\"\n")
        env.undo()
        await env.settled()
        #expect(await helper.texts[".env"] == "# mine\nKEY=\"old key\"\nPORT=1\n")
        // Where a face would be needed, nothing is read in secret.
        env.keepsOld = false
        let asked = await helper.asked.count
        try env.save(row(env, "KEY"), "y")
        await env.settled()
        #expect(env.before == nil)
        #expect(await helper.asked.count == asked)
    }

    @Test func pastedLinesNeverChangeAValueUnasked() async throws {
        let helper = MadeUpEnv([".env": "KEY=old\nSAME=1\nEMPTY=\n"])
        let env = await open(helper)
        env.paste("KEY=new\nSAME=1\nEMPTY=filled\nexport MORE='two words'\n", into: ".env")
        await env.settled()
        #expect(await helper.texts[".env"] == "KEY=old\nSAME=1\nEMPTY=filled\nMORE=\"two words\"\n")
        #expect(env.replacement?.names == ["KEY"])
        #expect(env.replacement?.risky == [])
        env.replace(false)
        await env.settled()
        #expect(await helper.texts[".env"]?.hasPrefix("KEY=old\n") == true)
        env.paste("KEY=new", into: ".env")
        await env.settled()
        env.replace(true)
        await env.settled()
        #expect(await helper.texts[".env"]?.hasPrefix("KEY=new\n") == true)
        #expect(env.replacement == nil)
        // A name typed by hand that is there already is asked about too.
        env.add("KEY", "typed", to: ".env")
        await env.settled()
        #expect(env.replacement?.names == ["KEY"])
        env.replace(true)
        await env.settled()
        #expect(await helper.texts[".env"]?.hasPrefix("KEY=typed\n") == true)
        env.paste("nothing in here", into: ".env")
        await env.settled()
        #expect(env.note == Copy.Env.nothingToPaste)
    }

    @Test func whatIsMissingGoesWhereItBelongs() async throws {
        let helper = MadeUpEnv([:], example: "KEY=\nPORT=3000\n")
        let env = await open(helper)
        #expect(env.env?.canMake == true)
        #expect(env.env?.missing.isEmpty == true)
        env.make()
        await env.settled()
        #expect(env.env?.canMake == false)
        #expect(env.env?.missing.map(\.name) == ["KEY"])
        env.fill(try #require(env.env?.missing.first), "made-up")
        await env.settled()
        #expect(env.env?.missing.isEmpty == true)
        #expect(await helper.texts[".env"] == "KEY=made-up\nPORT=3000\n")
    }

    @Test func whatAnAgentChangedComesBack() async throws {
        let env = await open(.example)
        #expect(env.kept.map(\.names) == [["PORT", "REDIS_URL"]])
        env.putBack(try #require(env.kept.first))
        await env.settled()
        #expect(try env.visible(row(env, "PORT")) == "8080")
        #expect(env.kept.isEmpty)
    }

    /// Somebody else wrote into the file while a value was in sight.
    @Test func aValueInSightIsTheOneThatIsThereNow() async throws {
        let helper = MadeUpEnv([".env": "KEY=old\nOTHER=x1\n"])
        let env = await open(helper)
        try env.look(row(env, "KEY"))
        await env.settled()
        await helper.write(".env", "FIRST=new line\nKEY=changed\n")
        env.load()
        await env.settled()
        #expect(try env.visible(row(env, "KEY")) == "changed")
        #expect(env.seen.count == 1)
    }

    @Test func readsWhatTheHelperSays() throws {
        let json = """
        {"files": [{"path": ".env", "version": "v1", "is_ignored": true, "is_in_git": false, "can_write": false, "problem": "No.", "odd_lines": [7], "names": [
          {"name": "KEY", "value": null, "is_empty": false, "line": 1, "note": "Payments", "is_risky": false, "is_public": true, "has_unseen": true, "is_twice": true, "differs_in": ["s2"]},
          {"name": "KEY", "value": "3000", "is_empty": false, "line": 2, "note": null, "is_risky": true, "is_twice": true, "differs_in": []}]}],
         "missing": [{"name": "MAIL", "into": ".env", "why": "code", "path": "a.ts", "line": 4, "note": null, "from": null},
                     {"name": "B", "into": ".env", "why": "copy", "from": "project"}, {"name": "C", "into": ".env", "why": "something new"}],
         "example": null, "can_make": false, "is_searching": true, "is_in_copy": true}
        """
        let place = try JSONDecoder().decode(EnvPlace.self, from: Data(json.utf8))
        let file = place.files[0]
        #expect(file.names[0].value == nil && file.names[0].isTwice && file.names[0].isPublic && file.names[0].hasUnseen && file.names[1].isRisky)
        #expect(file.oddLines == [7] && !file.canWrite && file.problem == "No.")
        #expect(Set(file.rows.map(\.id)).count == 2)
        #expect(place.missing.map(\.why) == [.code, .copy, .code] && place.missing[1].from == "project" && place.isSearching)
        let answer = try JSONDecoder().decode(EnvAnswer.self, from: Data(#"{"saved": ["A"], "would_change": ["B"], "also_in": ["s2"], "env": null}"#.utf8))
        #expect(answer == EnvAnswer(saved: ["A"], wouldChange: ["B"], alsoIn: ["s2"]))
    }

    /// What the code reads is found later, and nobody waits for that.
    @Test(.timeLimit(.minutes(1))) func aSearchHoldsNothingUp() async throws {
        let helper = MadeUpEnv([".env": "KEY=old\n"], missing: [MissingName(name: "LATE", into: ".env", why: .code)])
        await helper.search(3, each: .zero)
        await helper.hold(true)
        let env = await open(helper)
        #expect(env.env?.missing.isEmpty == true)
        try env.save(row(env, "KEY"), "new")
        // This would never end if the search came first.
        await env.settled()
        #expect(await helper.texts[".env"] == "KEY=new\n")
        await helper.hold(false)
        for _ in 0..<1_000 where env.env?.missing.isEmpty == true { try await Task.sleep(for: .milliseconds(20)) }
        #expect(env.env?.missing.map(\.name) == ["LATE"])
        #expect(await helper.mostAtOnce == 1)
    }

    @Test func theEndOfARunSaysWhatChanged() async throws {
        let helper = MadeUpEnv([".env": "PORT=1\n"])
        let env = await open(helper)
        env.lookForNews()
        await env.settled()
        #expect(env.news.isEmpty)
        await helper.keep(KeptEnv(id: "k", who: "Codex", names: ["PORT"]), ["PORT": "2"])
        env.lookForNews()
        await env.settled()
        #expect(env.news.map(\.id) == ["k"])
        env.putBack(env.news[0])
        await env.settled()
        #expect(env.news.isEmpty)
        #expect(await helper.texts[".env"] == "PORT=2\n")
    }

    // MARK: A key in a message

    private static let key = "sk_" + "live_4eC39HqLyjWDarjtT1zdp7dc"

    @Test func aKeyLeavesTheMessageOnlyWhenItIsInTheFile() async throws {
        let helper = MadeUpEnv([".env": "PORT=1\n"])
        let env = await open(helper), keys = KeyWatch()
        var draft = "Use \(Self.key) for the tests"
        let text = Binding(get: { draft }, set: { draft = $0 })
        #expect(!keys.maySend(draft))
        #expect(keys.hasStopped)
        await helper.set(failures: [.serverError(statusCode: 507, message: "The disk is full.")])
        await keys.move(text, into: env)
        #expect(draft.contains(Self.key))
        #expect(keys.problem != nil)
        await keys.move(text, into: env)
        #expect(draft == "Use STRIPE_SECRET_KEY for the tests")
        #expect(await helper.texts[".env"] == "PORT=1\nSTRIPE_SECRET_KEY=\(Self.key)\n")
        #expect(keys.maySend(draft))
        // Another one: the old value stays until somebody says so.
        draft = "Now \(Self.key)9"
        keys.read(draft)
        await keys.move(text, into: env)
        #expect(keys.isTaken)
        #expect(draft == "Now \(Self.key)9")
        await keys.move(text, into: env, as: env.freeName("STRIPE_SECRET_KEY"))
        #expect(draft == "Now STRIPE_SECRET_KEY_2")
        #expect(await helper.texts[".env"] == "PORT=1\nSTRIPE_SECRET_KEY=\(Self.key)\nSTRIPE_SECRET_KEY_2=\(Self.key)9\n")
    }

    @Test func aPersonCanSendAKey() {
        let keys = KeyWatch(), text = "Use \(Self.key)"
        #expect(!keys.maySend(text))
        keys.leave(text)
        #expect(keys.maySend(text))
        // Only this once.
        #expect(!keys.maySend(text))
    }

    @Test func theKeyNoticeSaysWhatStoppedAndWhereMovePutsIt() async throws {
        let helper = MadeUpEnv([".env": "PORT=1\n"])
        let env = await open(helper), keys = KeyWatch()
        var draft = "Use \(Self.key) for the tests", sent = 0
        let notice = KeyNotice(text: Binding(get: { draft }, set: { draft = $0 }), keys: keys, env: env) { sent += 1 }

        keys.read(draft)
        let unnamed = try #require(keys.found)
        let typingLine = KeyNotice.line(for: unnamed, isStopped: keys.hasStopped, isTaken: keys.isTaken)
        #expect(!typingLine.hasPrefix("Not sent yet."))
        #expect(typingLine.contains("sk_l…"))
        #expect(!typingLine.contains(Self.key))
        #expect(notice.moveTitle(for: unnamed) == "Move to .env as STRIPE_SECRET_KEY")
        #expect(notice.leaveTitle == Copy.Env.leaveIt)

        #expect(!keys.maySend(draft))
        let stoppedLine = KeyNotice.line(for: unnamed, isStopped: keys.hasStopped, isTaken: keys.isTaken)
        #expect(stoppedLine.hasPrefix("Not sent yet."))
        #expect(stoppedLine.contains("sk_l…"))
        #expect(!stoppedLine.contains(Self.key))
        #expect(notice.leaveTitle == Copy.Env.sendAnyway)

        // Moving puts the value into the file and never sends the message.
        await notice.move()
        #expect(sent == 0)
        #expect(draft == "Use STRIPE_SECRET_KEY for the tests")
        #expect(await helper.texts[".env"] == "PORT=1\nSTRIPE_SECRET_KEY=\(Self.key)\n")

        // Leaving before Send was pressed does not send the message.
        let leaveKeys = KeyWatch()
        var leaveDraft = "Use \(Self.key) for the tests"
        let leaveNotice = KeyNotice(text: Binding(get: { leaveDraft }, set: { leaveDraft = $0 }), keys: leaveKeys, env: env) { sent += 1 }
        leaveKeys.read(leaveDraft)
        leaveNotice.leave()
        #expect(sent == 0)
        #expect(leaveKeys.found == nil)

        // A named key still identifies the value by prefix, and a taken name still says it was not sent yet.
        let localHelper = MadeUpEnv([".env.local": "STRIPE_KEY=old\n"])
        let localEnv = await open(localHelper), localKeys = KeyWatch()
        var namedDraft = "STRIPE_KEY=\(Self.key)\nand run it"
        let localNotice = KeyNotice(text: Binding(get: { namedDraft }, set: { namedDraft = $0 }), keys: localKeys, env: localEnv) { sent += 1 }
        #expect(!localKeys.maySend(namedDraft))
        let named = try #require(localKeys.found)
        #expect(localNotice.moveTitle(for: named) == "Move to .env.local as STRIPE_KEY")
        let namedLine = KeyNotice.line(for: named, isStopped: localKeys.hasStopped, isTaken: localKeys.isTaken)
        #expect(namedLine.hasPrefix("Not sent yet."))
        #expect(namedLine.contains("sk_l…"))
        #expect(!namedLine.contains(Self.key))
        #expect(!namedLine.contains("STRIPE_KEY"))
        await localNotice.move()
        #expect(localKeys.isTaken)
        #expect(sent == 0)
        let takenLine = KeyNotice.line(for: named, isStopped: localKeys.hasStopped, isTaken: localKeys.isTaken)
        #expect(takenLine.hasPrefix("Not sent yet."))
        #expect(takenLine.contains("STRIPE_KEY"))
        #expect(!KeyNotice.line(for: named, isStopped: false, isTaken: true).hasPrefix("Not sent yet."))
        #expect(KeyNotice.line(for: named, isStopped: false, isTaken: true).contains("STRIPE_KEY"))
        // Replacing a taken name still does not send the message.
        await localNotice.move(replaces: true)
        #expect(sent == 0)
        #expect(namedDraft == "STRIPE_KEY\nand run it")
        #expect(await localHelper.texts[".env.local"] == "STRIPE_KEY=\(Self.key)\n")
        var sendDraft = "STRIPE_KEY=\(Self.key)\nand run it"
        let sendKeys = KeyWatch()
        let sendNotice = KeyNotice(text: Binding(get: { sendDraft }, set: { sendDraft = $0 }), keys: sendKeys, env: localEnv) { sent += 1 }
        #expect(!sendKeys.maySend(sendDraft))
        sendNotice.leave()
        #expect(sent == 1)
    }

    #if os(macOS)
    private static let registerGeist: Void = {
        NSApplication.shared.setActivationPolicy(.prohibited)
        let font = URL(fileURLWithPath: #filePath).resolvingSymlinksInPath().appending(path: "../../../../shared/Fonts/Geist-Regular.ttf").standardized
        CTFontManagerRegisterFontsForURL(font as CFURL, .process, nil)
    }()

    @Test func theKeyNoticeFitsOneLineAt560AndWrapsAt340() async throws {
        Self.registerGeist
        try #require(NSFont(name: "Geist-Regular", size: 14) != nil)

        func measure(_ notice: KeyNotice, width: CGFloat) -> CGSize {
            NSHostingView(rootView: notice.frame(width: width)).fittingSize
        }

        let env = await open(MadeUpEnv([".env": "PORT=1\n"]))
        for text in [
            "Use \(Self.key) for the tests",
            "STRIPE_KEY=\(Self.key)\nand run it",
            "STRIPE_SECRET_KEY=\(Self.key)\nand run it",
        ] {
            for stop in [false, true] {
                let keys = KeyWatch()
                if stop { _ = keys.maySend(text) } else { keys.read(text) }
                var draft = text
                let notice = KeyNotice(text: Binding(get: { draft }, set: { draft = $0 }), keys: keys, env: env) {}
                let wide = measure(notice, width: 560)
                let narrow = measure(notice, width: 340)
                #expect(wide.height >= Sized.rowHeight - 1 && wide.height <= Sized.rowHeight + 1, "\(text) stop=\(stop) wide=\(wide)")
                #expect(narrow.height >= Sized.rowHeight * 2 - 1, "\(text) stop=\(stop) narrow=\(narrow)")
            }
        }

        let localEnv = await open(MadeUpEnv([".env.local": "STRIPE_KEY=old\n"]))
        for stop in [false, true] {
            let keys = KeyWatch()
            var draft = "STRIPE_KEY=\(Self.key)\nand run it"
            if stop { _ = keys.maySend(draft) } else { keys.read(draft) }
            let notice = KeyNotice(text: Binding(get: { draft }, set: { draft = $0 }), keys: keys, env: localEnv) {}
            let wide = measure(notice, width: 560)
            let narrow = measure(notice, width: 340)
            #expect(wide.height >= Sized.rowHeight - 1 && wide.height <= Sized.rowHeight + 1, "local stop=\(stop) wide=\(wide)")
            #expect(narrow.height >= Sized.rowHeight * 2 - 1, "local stop=\(stop) narrow=\(narrow)")
            await notice.move()
            #expect(keys.isTaken)
            let takenWide = measure(notice, width: 560)
            let takenNarrow = measure(notice, width: 340)
            #expect(takenWide.height >= Sized.rowHeight - 1 && takenWide.height <= Sized.rowHeight + 1, "taken stop=\(stop) wide=\(takenWide)")
            #expect(takenNarrow.height >= Sized.rowHeight * 2 - 1, "taken stop=\(stop) narrow=\(takenNarrow)")
        }

        // The two buttons exceed 340 pt together, so they must split onto a third row rather than stay in an HStack.
        let splitEnv = await open(MadeUpEnv([".env.local": "PORT=1\n"]))
        let splitKeys = KeyWatch()
        var splitDraft = "Use \(Self.key) for the tests"
        #expect(!splitKeys.maySend(splitDraft))
        let splitNotice = KeyNotice(text: Binding(get: { splitDraft }, set: { splitDraft = $0 }), keys: splitKeys, env: splitEnv) {}
        let splitNarrow = measure(splitNotice, width: 340)
        #expect(splitNarrow.height >= Sized.rowHeight * 3 - 1, "split narrow=\(splitNarrow)")
    }

    @Test func keyNoticeAndSecretCardReloadStaleEnv() async throws {
        Self.registerGeist
        func wait(for env: EnvWork, until ready: () -> Bool) async {
            for _ in 0..<60 where !ready() {
                RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.004))
                try? await Task.sleep(for: .milliseconds(8))
                await env.settled()
            }
        }

        // SecretCard reloads when env was loaded earlier and again when a new request arrives for the same place.
        let secretHelper = MadeUpEnv([".env": "KEY=old\n"])
        let secretEnv = await open(secretHelper)
        let first = SecretRequest(id: "s1", name: "KEY", path: ".env")
        #expect(SecretCard(secret: first, env: secretEnv) {}.prompt == "Enter value")
        await secretHelper.write(".env", "KEY=\n")
        let cardWindow = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 560, height: 300), styleMask: [.titled], backing: .buffered, defer: false)
        cardWindow.isReleasedWhenClosed = false
        let cardHost = NSHostingView(rootView: SecretCard(secret: first, env: secretEnv) {})
        cardWindow.contentView = cardHost
        cardHost.layoutSubtreeIfNeeded()
        await wait(for: secretEnv) { SecretCard(secret: first, env: secretEnv) {}.prompt == "Value" }
        #expect(SecretCard(secret: first, env: secretEnv) {}.prompt == "Value")

        await secretHelper.write(".env", "KEY=added\n")
        let second = SecretRequest(id: "s2", name: "KEY", path: ".env")
        cardHost.rootView = SecretCard(secret: second, env: secretEnv) {}
        cardHost.layoutSubtreeIfNeeded()
        await wait(for: secretEnv) { SecretCard(secret: second, env: secretEnv) {}.prompt == "Enter value" }
        #expect(SecretCard(secret: second, env: secretEnv) {}.prompt == "Enter value")
        cardWindow.contentView = nil

        // KeyNotice reloads so it targets .env.local created after env was first loaded.
        let noticeHelper = MadeUpEnv([".env": "PORT=1\n"])
        let noticeEnv = await open(noticeHelper), keys = KeyWatch()
        var draft = "STRIPE_KEY=\(Self.key)\nand run it"
        #expect(!keys.maySend(draft))
        let found = try #require(keys.found)
        let notice = KeyNotice(text: Binding(get: { draft }, set: { draft = $0 }), keys: keys, env: noticeEnv) {}
        #expect(notice.moveTitle(for: found) == "Move to .env as STRIPE_KEY")
        await noticeHelper.write(".env.local", "STRIPE_KEY=old\n")
        let noticeWindow = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 560, height: 200), styleMask: [.titled], backing: .buffered, defer: false)
        noticeWindow.isReleasedWhenClosed = false
        let noticeHost = NSHostingView(rootView: notice.frame(width: 560))
        noticeWindow.contentView = noticeHost
        noticeHost.layoutSubtreeIfNeeded()
        await wait(for: noticeEnv) { notice.moveTitle(for: found) == "Move to .env.local as STRIPE_KEY" }
        #expect(notice.moveTitle(for: found) == "Move to .env.local as STRIPE_KEY")
        await notice.move()
        #expect(keys.isTaken)
        #expect(await noticeHelper.texts[".env"] == "PORT=1\n")
        noticeWindow.contentView = nil
    }
    #endif

    @Test func anAgentAsksForOne() async throws {
        let json = #"{"type": "secret_required", "secret": {"id": "x", "name": "KEY", "why": "For the tests.", "who": "Codex", "path": ".env", "seen_in": {"path": "a.ts", "line": 4}}}"#
        guard case let .secretRequired(secret) = try JSONDecoder().decode(ServerEvent.self, from: Data(json.utf8)) else { Issue.record("Not a card."); return }
        #expect(secret.seenIn == .init(path: "a.ts", line: 4))
        let helper = MadeUpEnv([:]), env = await open(helper)
        #expect(SecretCard(secret: secret, env: env) {}.prompt == "Value")
        #expect(await env.answer(secret, "made-up") == nil)
        #expect(await helper.texts[".env"] == "KEY=made-up\n")
        await env.settled()
        #expect(SecretCard(secret: secret, env: env) {}.prompt == "Enter value")
        let emptyEnv = await open(MadeUpEnv([".env": "KEY=\n"]))
        #expect(SecretCard(secret: secret, env: emptyEnv) {}.prompt == "Value")
        let clearedEnv = await open(MadeUpEnv([".env": "KEY=old\nKEY=\n"]))
        #expect(SecretCard(secret: secret, env: clearedEnv) {}.prompt == "Value")
        let otherFileEnv = await open(MadeUpEnv([".env.local": "KEY=old\n"]))
        #expect(SecretCard(secret: secret, env: otherFileEnv) {}.prompt == "Value")
    }

    /// Keys are put together here, so that nobody who looks for keys in this project finds one.
    private nonisolated static let messages: [[String]] = [
        ["use sk_live_#4eC39HqLyjWDarjtT1zdp7dc please", "STRIPE_SECRET_KEY", "use STRIPE_SECRET_KEY please"],
        ["STRIPE_KEY=sk_live_#4eC39HqLyjWDarjtT1zdp7dc\nand run it", "STRIPE_KEY", "STRIPE_KEY\nand run it"],
        ["my token is ghp_#abcdefghijABCDEFGHIJ0123456789abcdef.", "GITHUB_TOKEN", "my token is GITHUB_TOKEN."],
        ["aws: AKIA#IOSFODNN7EXAMPLE", "AWS_ACCESS_KEY_ID", "aws: AWS_ACCESS_KEY_ID"],
        ["Here is it: sk_live_#4eC39HqLyjWDarjtT1zdp7dc", "STRIPE_SECRET_KEY", "Here is it: STRIPE_SECRET_KEY"],
        ["pay=sk_live_#4eC39HqLyjWDarjtT1zdp7dc", "PAY", "PAY"],
        ["it is AKIA#IOSFODNN7EXAMPLE", "AWS_ACCESS_KEY_ID", "it is AWS_ACCESS_KEY_ID"],
        ["the api key is 8f3kQ92jfLs0Zx7PqMn4vB1t, thanks", "API_KEY", "the api key is API_KEY, thanks"],
        ["connect to postgres://sam:hunter22@db.example.com/orders now", "DATABASE_URL", "connect to DATABASE_URL now"],
        ["mail_token: 'x7Kp09QmZtR4uV8w'", "MAIL_TOKEN", "MAIL_TOKEN"],
        ["a\n-----BEGIN RSA #PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----\nb", "PRIVATE_KEY", "a\nPRIVATE_KEY\nb"],
    ]

    @Test(arguments: messages) func findsAKey(_ message: [String]) throws {
        let text = message[0].replacingOccurrences(of: "#", with: ""), keys = KeyFinder.keys(in: text)
        #expect(keys.map(\.name) == [message[1]])
        #expect(KeyFinder.hiding(try #require(keys.first), in: text) == message[2])
    }

    /// What people write every day, and where a warning would only be in the way.
    private nonisolated static let harmless: [String] = [
        "Fix the key handling in src/keyboard/KeyMap.swift and run the tests again",
        "the commit is 2d81563f7a9b0c1d2e3f4a5b6c7d8e9f0a1b2c3d, look at it",
        "key: claude-3-opus-latest", "token = process.env.GITHUB_TOKEN", "API_KEY=your-key-here", "password: ${PASSWORD}",
        "Why is primaryKey: userIdentifierColumn wrong?", "secret: SecretManager.shared.currentValue", "keyboardShortcut(.return, modifiers: .command)",
        "redis://user:pass@localhost:6379 stays", "Use the token budget of 128000 for 2026-12-25", "see https://example.com/docs/keys/2026/12/25/how-to",
        "sk-learn-extension-for-python-3 is slow", "let key = \"settings.window.width.v2\"", "",
    ]

    @Test(arguments: harmless) func leavesOtherTextAlone(_ text: String) { #expect(KeyFinder.keys(in: text).isEmpty) }

    @Test func aLongMessageIsReadAtOnce() {
        let text = String(repeating: "The token count of this line is 42 and its key is short, see src/a/b.swift:12. ", count: 2_000)
        let start = ContinuousClock.now
        #expect(KeyFinder.keys(in: text).isEmpty)
        #expect(ContinuousClock.now - start < .milliseconds(800))
    }

    #if os(macOS)
    /// On a clipboard of its own, never on the one of this Mac.
    @Test func aCopiedKeyIsMarkedAndTakenBack() {
        let board = NSPasteboard(name: .init("hypergravity.tests.\(UUID())"))
        defer { board.releaseGlobally() }
        Clipboard.copySecret("made-up", to: board)
        #expect(board.string(forType: .string) == "made-up")
        #expect(board.types?.contains(.init("org.nspasteboard.ConcealedType")) == true)
        Clipboard.takeBack()
        #expect(board.string(forType: .string) == nil)
        // Something else was copied since: that stays.
        Clipboard.copySecret("made-up", to: board)
        board.clearContents()
        board.setString("mine", forType: .string)
        Clipboard.takeBack()
        #expect(board.string(forType: .string) == "mine")
    }
    #endif

    @Test func theFilesOfProjectsFurtherDownStandApart() throws {
        let json = #"""
        {"files": [{"path": "shop/.env", "project": "shop", "is_ignored": true}, {"path": "game/.env", "project": "game", "is_ignored": false}],
         "missing": [{"name": "KEY", "into": "game/.env", "why": "code", "project": "game"}]}
        """#
        let place = try JSONDecoder().decode(EnvPlace.self, from: Data(json.utf8))
        // The folder has none itself. So there is an empty one to write into, and nothing of the others is open.
        #expect(place.own().map(\.path) == [".env"])
        #expect(place.own().allSatisfy { $0.isIgnored && !$0.isInGit })
        #expect(place.ofProjects.map(\.path) == ["shop/.env", "game/.env"])
        // Opened by its name, it is shown whoever it belongs to.
        #expect(place.own(only: "game/.env").map(\.isIgnored) == [false])
    }

    @Test func aProjectShowsAllItsFiles() throws {
        let json = #"{"files": [{"path": ".env"}, {"path": "web/.env"}], "missing": [{"name": "KEY", "into": "api/.env", "why": "example"}]}"#
        let place = try JSONDecoder().decode(EnvPlace.self, from: Data(json.utf8))
        #expect(place.own().map(\.path) == [".env", "web/.env", "api/.env"])
        #expect(place.ofProjects.isEmpty)
    }
}

#if os(macOS)
/// The fields in a window that nobody sees, written into as a person does it. One after the other,
/// since only one window has the cursor.
@MainActor @Suite(.serialized) struct EnvFieldTests {
    @MainActor private struct Page {
        let helper = MadeUpEnv([".env": "KEY=made-up\nPORT=3000\n"])
        let env: EnvWork
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 520, height: 600), styleMask: [.titled], backing: .buffered, defer: false)

        init() async {
            env = EnvWork(.session("s1"), helper)
            env.load()
            await env.settled()
            window.isReleasedWhenClosed = false
            window.contentView = NSHostingView(rootView: EnvSections(env: env, width: 520) { _, _ in }.frame(width: 520, height: 600, alignment: .top))
            await settle()
        }

        /// Lets the window and the helper do what they have to do.
        func settle() async {
            for _ in 0..<12 {
                turn()
                try? await Task.sleep(for: .milliseconds(8))
            }
            await env.settled()
            turn()
        }

        private func turn() { RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.004)) }

        /// Advances a single run-loop pass so tests can observe immediate focus changes.
        func step() { _ = RunLoop.main.run(mode: .default, before: Date(timeIntervalSinceNow: 0.004)) }

        /// The fields from top to bottom, left to right within a row.
        func fields() -> [NSTextField] {
            func all(_ view: NSView) -> [NSTextField] { (view as? NSTextField).map { $0.isEditable ? [$0] : [] } ?? view.subviews.flatMap(all) }
            return all(window.contentView!).sorted {
                let a = $0.convert(NSPoint.zero, to: nil), b = $1.convert(NSPoint.zero, to: nil)
                return abs(a.y - b.y) > 1 ? a.y > b.y : a.x < b.x
            }
        }

        func focusedIndex() -> Int? {
            guard let field = (window.firstResponder as? NSTextView)?.delegate as? NSTextField else { return nil }
            return fields().firstIndex { $0 === field }
        }

        func type(_ text: String) async throws {
            let letters = try #require(window.firstResponder as? NSTextView)
            for letter in text { letters.insertText(String(letter), replacementRange: NSRange(location: NSNotFound, length: 0)) }
            await settle()
        }

        func type(_ text: String, into field: Int) async throws {
            let field = try #require(fields().dropFirst(field).first)
            window.makeFirstResponder(field)
            await settle()
            try await type(text)
        }

        func pressReturn() async {
            window.firstResponder?.doCommand(by: #selector(NSResponder.insertNewline(_:)))
            await settle()
        }

        func file() async -> String? { await helper.texts[".env"] }
    }

    @Test func aHiddenValueIsDotsAgainAfterItWasTyped() async throws {
        let page = await Page()
        try await page.type("new-one", into: 0)
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
        #expect(page.env.isEdited)
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=new-one\nPORT=3000\n")
        #expect(!page.env.isEdited)
        #expect(page.fields().first?.stringValue == "")
        page.env.undo()
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
    }

    /// Whoever goes to the terminal to start the program finds the new value there.
    @Test func goingToAnotherWindowSaves() async throws {
        let page = await Page()
        // Who comes with the keyboard has the whole value selected.
        try await page.type("1", into: 1)
        NotificationCenter.default.post(name: NSWindow.didResignKeyNotification, object: page.window)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=1\n")
        #expect(!page.env.isEdited)
        // One comes back, goes on, and leaves the field.
        (page.window.firstResponder as? NSTextView)?.insertText("2", replacementRange: NSRange(location: NSNotFound, length: 0))
        await page.settle()
        #expect(page.env.isEdited)
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=12\n")
        #expect(page.fields().dropFirst().first?.stringValue == "12")
    }

    @Test func escapeTakesBackWhatWasTyped() async throws {
        let page = await Page()
        try await page.type("1", into: 1)
        page.window.firstResponder?.tryToPerform(#selector(NSResponder.cancelOperation(_:)), with: nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
        #expect(!page.env.isEdited)
    }

    @Test func aNewNameAndValueGoAtTheEnd() async throws {
        let page = await Page()
        try await page.type("HOST", into: 2)
        await page.pressReturn()
        try await page.type("localhost")
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
        #expect(page.env.isEdited)
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\nHOST=localhost\n")
        #expect(!page.env.isEdited)
        #expect(page.fields().count == 4)
        #expect(page.fields().last?.stringValue == "")
    }

    @Test func typingAnEqualsSignMovesToTheValue() async throws {
        let page = await Page()
        // Insert A=1 and type 0 as soon as focus lands on the value, without an extra settle wait.
        let nameField = try #require(page.fields().dropFirst(2).first)
        page.window.makeFirstResponder(nameField)
        await page.settle()
        let letters = try #require(page.window.firstResponder as? NSTextView)
        for letter in "A=1" { letters.insertText(String(letter), replacementRange: NSRange(location: NSNotFound, length: 0)) }
        for _ in 0..<80 where page.focusedIndex() != 3 { page.step() }
        #expect(page.focusedIndex() == 3)
        let valueEditor = try #require(page.window.firstResponder as? NSTextView)
        #expect(valueEditor.selectedRange() == NSRange(location: 1, length: 0))
        valueEditor.insertText("0", replacementRange: NSRange(location: NSNotFound, length: 0))
        await page.settle()
        let afterA = page.fields()
        #expect(afterA.count == 4)
        #expect(afterA.dropFirst(2).first?.stringValue == "A")
        #expect(afterA.dropFirst(3).first?.stringValue == "10")
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\nA=10\n")

        // Typing slowly, one keystroke at a time, moves the cursor on the equals sign too.
        try await page.type("B", into: 3)
        try await page.type("=")
        let afterB = page.fields()
        #expect(afterB.dropFirst(3).first?.stringValue == "B")
        #expect(page.focusedIndex() == 4)
        try await page.type("2")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\nA=10\nB=2\n")
    }

    @Test func handTypedValueAfterEqualsKeepsSpacesAndQuotes() async throws {
        let page = await Page()
        try await page.type("MSG=hi ", into: 2)
        #expect(page.fields().dropFirst(3).first?.stringValue == "hi ")
        try await page.type("there")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\nMSG=\"hi there\"\n")

        try await page.type("QUOTED=\"x\"", into: 3)
        #expect(page.fields().dropFirst(4).first?.stringValue == "\"x\"")
        try await page.type(" y")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\nMSG=\"hi there\"\nQUOTED=\"\"x\" y\"\n")

        try await page.type("LEAD= 1", into: 4)
        #expect(page.fields().dropFirst(5).first?.stringValue == " 1")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\nMSG=\"hi there\"\nQUOTED=\"\"x\" y\"\nLEAD=\" 1\"\n")
    }

    @Test func replacingTheNameWithAnEqualsSignDoesNotGlueOldValue() async throws {
        let page = await Page()
        try await page.type("HOST", into: 2)
        await page.pressReturn()
        try await page.type("localhost")
        try await page.type("PORT=4000", into: 2)
        let fields = page.fields()
        #expect(fields.count == 4)
        #expect(fields.dropFirst(2).first?.stringValue == "PORT")
        #expect(fields.dropFirst(3).first?.stringValue == "4000")
        #expect(page.focusedIndex() == 3)
        try await page.type("1")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
        #expect(page.env.replacement?.names == ["PORT"])
        page.env.replace(true)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=40001\n")
    }

    @Test func clearingCarriedValueDisarmsCaretPlacement() async throws {
        let page = await Page()
        let nameField = try #require(page.fields().dropFirst(2).first)
        page.window.makeFirstResponder(nameField)
        await page.settle()
        let letters = try #require(page.window.firstResponder as? NSTextView)
        for letter in "A=1" { letters.insertText(String(letter), replacementRange: NSRange(location: NSNotFound, length: 0)) }
        for _ in 0..<80 where page.focusedIndex() != 3 { page.step() }
        let editor = try #require(page.window.firstResponder as? NSTextView)
        editor.deleteBackward(nil)
        await page.settle()
        try await page.type("abc")
        let valueEditor = try #require(page.window.firstResponder as? NSTextView)
        valueEditor.setSelectedRange(NSRange(location: 1, length: 0))
        await page.settle()
        #expect(valueEditor.selectedRange() == NSRange(location: 1, length: 0))
        try await page.type("X")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\nA=aXbc\n")
    }

    @Test func fivePastedLinesGoIntoTheFileAndClearTheField() async throws {
        let page = await Page()
        let nameField = try #require(page.fields().dropFirst(2).first)
        page.window.makeFirstResponder(nameField)
        await page.settle()
        let letters = try #require(page.window.firstResponder as? NSTextView)
        letters.insertText("A=1\nB=2\nC=3\nD=4\nE=5", replacementRange: NSRange(location: NSNotFound, length: 0))
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\nA=1\nB=2\nC=3\nD=4\nE=5\n")
        #expect(page.fields().count == 8)
        #expect(page.fields().last?.stringValue == "")
        #expect(page.fields().last?.currentEditor()?.string ?? "" == "")
        #expect(!page.env.isEdited)
    }

    @Test func pastingLinesWhileAValueIsTypedDoesNotHideOrReuseIt() async throws {
        let page = await Page()
        try await page.type("HOST", into: 2)
        await page.pressReturn()
        try await page.type("localhost")
        let nameField = try #require(page.fields().dropFirst(2).first)
        page.window.makeFirstResponder(nameField)
        await page.settle()
        let letters = try #require(page.window.firstResponder as? NSTextView)
        letters.insertText("A=1\nB=2\nC=3\nD=4\nE=5", replacementRange: NSRange(location: NSNotFound, length: 0))
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\nHOST=localhost\nA=1\nB=2\nC=3\nD=4\nE=5\n")
        #expect(!page.env.isEdited)
        #expect(page.fields().count == 9)
        #expect(page.fields().last?.stringValue == "")

        // Backspacing the name to empty keeps a typed value visible instead of hiding it.
        try await page.type("DEBUG", into: 8)
        #expect(page.fields().count == 10)
        #expect(page.fields().last?.stringValue == "")
        await page.pressReturn()
        try await page.type("true")
        let debugField = try #require(page.fields().dropFirst(8).first)
        page.window.makeFirstResponder(debugField)
        await page.settle()
        (page.window.firstResponder as? NSTextView)?.deleteBackward(nil)
        await page.settle()
        #expect(page.fields().count == 10)
        #expect(page.fields().dropFirst(8).first?.stringValue == "")
        #expect(page.fields().dropFirst(9).first?.stringValue == "true")
    }

    @Test func anExistingNameAsksBeforeWriting() async throws {
        let page = await Page()
        try await page.type("PORT", into: 2)
        await page.pressReturn()
        try await page.type("4000")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
        #expect(page.env.replacement?.names == ["PORT"])
        page.env.replace(false)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
        #expect(page.env.replacement == nil)

        try await page.type("PORT", into: 2)
        await page.pressReturn()
        try await page.type("4000")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
        #expect(page.env.replacement?.names == ["PORT"])
        page.env.replace(true)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=4000\n")
        #expect(page.fields().dropFirst().first?.stringValue == "4000")
    }

    @Test func leavingTheWindowWithOnlyANameKeepsIt() async throws {
        let page = await Page()
        try await page.type("HALF", into: 2)
        NotificationCenter.default.post(name: NSWindow.didResignKeyNotification, object: page.window)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
        #expect(page.fields().dropFirst(2).first?.stringValue == "HALF")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
        #expect(page.fields().dropFirst(2).first?.stringValue == "HALF")
    }

    @Test func escapeInTheNewValueTakesItBack() async throws {
        let page = await Page()
        try await page.type("HOST", into: 2)
        await page.pressReturn()
        try await page.type("localhost")
        #expect(page.env.isEdited)
        page.window.firstResponder?.tryToPerform(#selector(NSResponder.cancelOperation(_:)), with: nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")
        #expect(!page.env.isEdited)
        #expect(page.focusedIndex() == nil)
        let after = page.fields()
        #expect(after.count == 4)
        #expect(after.dropFirst(2).first?.stringValue == "HOST")
        #expect(after.dropFirst(3).first?.stringValue == "")
        page.window.makeFirstResponder(nil)
        await page.settle()
        #expect(await page.file() == "KEY=made-up\nPORT=3000\n")

        // Pressing Escape in the name field does not wipe a value typed in the value field.
        try await page.type("localhost", into: 3)
        let nameField = try #require(page.fields().dropFirst(2).first)
        page.window.makeFirstResponder(nameField)
        await page.settle()
        page.window.firstResponder?.tryToPerform(#selector(NSResponder.cancelOperation(_:)), with: nil)
        await page.settle()
        let afterNameEscape = page.fields()
        #expect(afterNameEscape.count == 4)
        #expect(afterNameEscape.dropFirst(2).first?.stringValue == "HOST")
        #expect(afterNameEscape.dropFirst(3).first?.stringValue == "localhost")
        #expect(page.env.isEdited)
    }
}
#endif
