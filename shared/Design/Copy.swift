import Darwin
import Foundation

/// Every new or changed text on the screens about work, in one place for whoever writes them.
/// What stands here now are drafts.
///
/// Each text says where it stands, what is true when it is shown, and how many characters it may
/// have at most. The layouts hold that many on the smallest phone at the usual text size. Code,
/// file names and commands go between backticks where a comment says so.
///
/// The sentences and buttons that come from the Mac (`work.line`, `next.title` and so on) have
/// their own file in the helper.
enum Copy {
    /// Where: computer pairing and sessions on another computer. Longest: 160.
    enum Hosted {
        static var connect: String { tr("Hosted.connect", "Connect a computer") }
        static var choose: String { tr("Hosted.choose", "Use a model here") }
        static func there(_ name: String) -> String { tr("Hosted.there", "Work on {1}", name) }
        static var instructions: String { tr("Hosted.instructions", "On the host, open Pair a device, choose Pair a computer, then select Everything and copy the private link. Only pair computers you trust.") }
        static var hereNote: String { tr("Hosted.hereNote", "The other computer runs the model and reads the prompts and tool results. Your files and session stay here.") }
        static var thereNote: String { tr("Hosted.thereNote", "Start or reopen a session on the other computer. The files, tools and session stay there. Both computers must be on the same network.") }
        static var hostPermission: String { tr("Hosted.hostPermission", "To share models, grant this computer Everything on the host. This also gives it access to sessions and files.") }
        static var needsLAN: String { tr("Hosted.needsLAN", "Join the same network to work directly on this computer.") }
        static var start: String { tr("Hosted.start", "New session") }
        static var create: String { tr("Hosted.create", "Start session") }
        static var recent: String { tr("Hosted.recent", "Recent sessions") }
        static var model: String { tr("Hosted.model", "Model") }
        static var project: String { tr("Hosted.project", "Project") }
        static var prompt: String { tr("Hosted.prompt", "Message the model") }
        static var send: String { tr("Hosted.send", "Send") }
        static var stop: String { tr("Hosted.stop", "Stop") }
        static var only: String { tr("Hosted.only", "No folder · Ask only") }
        static func prior(_ n: Int) -> String { tr("Hosted.prior", "{1} earlier messages on the host", n.formatted()) }
        static var folderInfo: String { tr("Hosted.folderInfo", "Choose a project already on the host for file work. Approvals and questions appear on that computer.") }
        static var working: String { tr("Hosted.working", "Working on the host") }
        static var needs: String { tr("Hosted.needs", "Open Hypergravity on the host to answer a question or review an approval.") }
        static var empty: String { tr("Hosted.empty", "Send a message to begin.") }
        static var check: String { tr("Hosted.check", "Couldn’t confirm the change. Check the session on the host before sending again.") }
        static var offline: String { tr("Hosted.offline", "Couldn’t reach this session. Check the network and pairing permissions.") }
        static var again: String { tr("Hosted.again", "Check again") }
        static var safeDraft: String { tr("Hosted.safeDraft", "Finish or clear the current draft before switching its model.") }
        static var tip: String { tr("Hosted.tip", "Use a model from another computer, or work directly on it over your local network.") }
    }

    /// Where: session context meter, memory and controls on Mac and iPhone. Longest: 108.
    enum ContextUse {
        static var title: String { tr("ContextUse.title", "Context window") }
        static func used(_ used: Int, _ total: Int) -> String { tr("ContextUse.used", "{1} of {2} tokens", used.formatted(), total.formatted()) }
        static func left(_ n: Int) -> String { tr("ContextUse.left", "{1} tokens left", n.formatted()) }
        static var estimated: String { tr("ContextUse.estimated", "Estimate") }
        static var reported: String { tr("ContextUse.reported", "Last model reading") }
        static var automatic: String { tr("ContextUse.automatic", "Hypergravity leaves out older messages when it needs room for a reply.") }
        static var compact: String { tr("ContextUse.compact", "Compact now") }
        static var restore: String { tr("ContextUse.restore", "Undo compaction") }
        static var done: String { tr("ContextUse.done", "Using a short recap") }
        static func preview(_ n: Int) -> String { tr("ContextUse.preview", "About {1} tokens after compaction", n.formatted()) }
        static var purpose: String { tr("ContextUse.purpose", "Keep recent messages and short excerpts from earlier turns. Your full session stays here.") }
        static var busy: String { tr("ContextUse.busy", "You can change context once the session is idle.") }
        static var short: String { tr("ContextUse.short", "There’s no older text to shorten yet.") }
        static var failed: String { tr("ContextUse.failed", "Couldn’t change context. Check the session and try again.") }
        static func hint(_ value: String) -> String { tr("ContextUse.hint", "Context window, {1} used", value) }
        static var inUse: String { tr("ContextUse.inUse", "The model is in use. Wait for the session to finish.") }
    }

    // words: draft
    /// Where: Mac message box, beside the selected helper. Changing a choice only edits the draft.
    enum HelperComposer {
        static var one: String { tr("HelperComposer.one", "One helper") }
        static var two: String { tr("HelperComposer.two", "Swarm of 2") }
        static var three: String { tr("HelperComposer.three", "Swarm of 3") }
        static var effort: String { tr("HelperComposer.effort", "Effort") }
        static var auto: String { tr("HelperComposer.auto", "Automatic") }
        static var remove: String { tr("HelperComposer.remove", "Remove swarm and keep the task") }
        static var copiesNeedProject: String { tr("HelperComposer.copiesNeedProject", "To edit, open a clean Git project in Agent or Auto.") }
        static var usage: String { tr("HelperComposer.usage", "Each helper uses your account and reviews the others’ work.") }
        static func swarm(_ model: String) -> String { tr("HelperComposer.swarm", "Swarm with {1}", model) }
    }

    // MARK: - The row above the message box

    enum Row {
        /// Where: the filled button. When: an approval is open and not all of its command or
        /// change is on screen, so it has to be opened first. Longest: 14.
        static var look: String { tr("Row.look", "Review") }

        /// Where: a button. When: an older helper on the Mac, which sends no words of its own,
        /// waits for a yes to a command or a change. Longest: 14.
        static var allow: String { tr("Row.allow", "Allow") }

        /// Where: plain words next to `allow`. When: the same. Says no to this one thing, and the
        /// agent goes on without it. Longest: 10.
        static var refuse: String { tr("Row.refuse", "Deny") }

        /// Where: on the Mac the tip of the button "Always here" beside `allow`, on the page with
        /// the whole command one quiet line below it, and VoiceOver on both. When: the agent asks
        /// to run a command. From then on exactly this command runs in this project without
        /// asking, and nothing else does. Longest: 70.
        static var alwaysNote: String { tr("Row.alwaysNote", "“Always here” allows only this exact command in this project.") }

        /// Where: a button. When: the agent asked a question and waits. On the iPhone it opens
        /// the page with the question, on the Mac it sends what was chosen or typed. Longest: 14.
        static var answer: String { tr("Row.answer", "Answer") }

        /// Where: plain red words in the row. When: something is under way: the agent, the checks
        /// or a merge, or the agent has asked a question and nobody wants to answer it. Ends it at
        /// once. Longest: 10.
        static var stop: String { tr("Row.stop", "Stop") }

        /// Where: a button. When: the last run ended before the work was over. Asks the agent to
        /// finish what is still open. Longest: 14.
        static var goOn: String { tr("Row.goOn", "Continue") }

        /// Where: the sentence. When: the agent waits for a person, but what it asks has not
        /// arrived on this device yet. Usually for less than a second. Longest: 40.
        static var waits: String { tr("Row.waits", "Waiting for you") }

        /// Where: the sentence. When: the last question was answered, no files were changed, and
        /// the person is looking at the answer right now. Longest: 40.
        static var answered: String { tr("Row.answered", "Answered") }

        /// Where: the sentence. When: the connection to the Mac was lost while the agent was
        /// working. It probably goes on, but nobody knows. Longest: 60.
        static var lostTouch: String { tr("Row.lostTouch", "Lost connection to computer while working") }

        /// Where: the end of the sentence. When: the agent has a plan and works on one of its
        /// steps. `line` is what it does, such as "Writes `importer.py`". Longest addition: 18.
        static func step(_ line: String, _ number: Int, of count: Int) -> String { tr("Row.step", "{1}, step {2} of {3}", "\(line)", "\(number)", "\(count)") }

        /// Where: small, below the sentence. When something ended, and how long it took. `time`
        /// is "1:41 PM" or "3 Dec", `duration` is "2 min 10 s". Longest: 34.
        static func ended(_ time: String, after duration: String) -> String { tr("Row.ended", "{1}, took {2}", "\(time)", "\(duration)") }

        /// Where: VoiceOver only, for the button `stop`. Longest: 30.
        static var stopSpoken: String { tr("Row.stopSpoken", "Stop current action") }

        /// Where: VoiceOver only, as a hint on the sentence. When: a tap opens the whole command,
        /// change, question or list of steps. Longest: 60.
        static var opensAll: String { tr("Row.opensAll", "Shows full details") }

        /// Where: an error line above the message box. When: a button was pressed, but the
        /// session had moved on in the meantime, so nothing was done. The row already shows the
        /// new state. Longest: 120.
        static var changedMeanwhile: String { tr("Row.changedMeanwhile", "Session state changed, so nothing was done. Review the updated state.") }
    }

    // MARK: - The marks before a session

    /// Where: VoiceOver only, for the small mark before a title or a sentence. Longest each: 20.
    enum Mark {
        static var working: String { tr("Mark.working", "Working") }
        /// A person has to do something.
        static var needsYou: String { tr("Mark.needsYou", "Needs you") }
        /// Finished, and there is something to do with it.
        static var ready: String { tr("Mark.ready", "Ready") }
        static var done: String { tr("Mark.done", "Done") }
        /// It ended before the work was over.
        static var stopped: String { tr("Mark.stopped", "Stopped") }
        static var failed: String { tr("Mark.failed", "Failed") }
    }

    // MARK: - The list of sessions

    enum List {
        static var archivedProjects: String { tr("List.archivedProjects", "Archived projects") }  // words: draft
        static var movedVerb: String { tr("List.movedVerb", "Moved") }  // words: draft
        /// Where: the heading of the first group. When: these sessions cannot go on without a
        /// person: an approval, a question, failed checks, a clash, a used up limit. Longest: 24.
        static var needsYou: String { tr("List.needsYou", "Needs you") }

        /// Where: a heading. When: these are finished and wait to be read, checked or merged.
        /// Longest: 24.
        static var ready: String { tr("List.ready", "Ready") }

        /// Where: a heading. When: something is under way in these. Longest: 24.
        static var working: String { tr("List.working", "Working") }

        /// Where: a heading. When: nothing is left to do in these. Longest: 24.
        static var done: String { tr("List.done", "Done") }

        /// Where: plain words below the newest few of `done`. Shows the rest. Longest: 24.
        static func all(_ count: Int) -> String { tr("List.all", "Show all {1}", "\(CountWords.number(count))") }

        /// Where: the same place, once all are shown. Longest: 24.
        static var fewer: String { tr("List.fewer", "Show fewer") }

        /// Where: the title beside the black hole at the top of the Mac app's list. Below it stand
        /// the model and the free memory. Longest: 16.
        static var thisMac: String { tr("List.thisMac", "This computer") }

        /// Where: the same on the iPhone. `kind` is "MacBook", "Mac mini" or "Mac". Longest
        /// without the kind: 10.
        static func yourMac(_ kind: String) -> String { tr("List.yourMac", "Your {1}", "\(kind)") }

        /// Where: beside the black hole on the iPhone, the third line below the name of the Mac and
        /// "LM Studio is not open". Longest: 40.
        static var opensLMStudio: String { tr("List.opensLMStudio", "Open it on your computer to run models.") }

        /// Where: the same line, below "2 models ready". When: the Mac does not tell how much
        /// memory is free. Longest: 40.
        static var loadsOne: String { tr("List.loadsOne", "Loads a model when you start a session.") }

        /// Where: below a title. When: a question is open and its words are not known on this
        /// device yet. Longest: 40.
        static var asks: String { tr("List.asks", "Waiting for your answer") }

        // words: draft
        /// Where: list order toggle. Longest: 14 each.
        static var byState: String { tr("List.byState", "By state") }
        // words: draft
        static var byProject: String { tr("List.byProject", "By project") }
        // words: draft
        /// Where: group headings and disclosure footers. Longest: 14 each.
        static var pinned: String { tr("List.pinned", "Pinned") }
        // words: draft
        static var later: String { tr("List.later", "Later") }
        // words: draft
        static var archived: String { tr("List.archived", "Archived") }
        // words: draft
        /// Where: disclosure footers showing hidden counts. Longest: 20 each.
        static func laterCount(_ count: Int) -> String { tr("List.laterCount", "Later, {1}", "\(CountWords.number(count))") }
        // words: draft
        static func archivedCount(_ count: Int) -> String { tr("List.archivedCount", "Archived, {1}", "\(CountWords.number(count))") }
        // words: draft
        /// Where: inline batch approval button. Longest: 14.
        static func allowAll(_ count: Int) -> String { tr("List.allowAll", "Allow all {1}", "\(CountWords.number(count))") }
        // words: draft
        /// Where: note above inline batch approval button. Longest: 56 each.
        static func sameCommandOne(_ title: String) -> String { tr("List.sameCommandOne", "Same command in {1}", "\(title)") }
        // words: draft
        static func sameCommandMany(_ count: Int) -> String {
            trPlural("List.sameCommandMany", count, "Same command in {1} other session", "Same command in {1} other sessions", "\(CountWords.number(count))")
        }
        // words: draft
        /// Where: inline question controls in a session row. Longest: 20 each.
        static var otherOption: String { tr("List.otherOption", "Other…") }
        // words: draft
        static var typeAnswer: String { tr("List.typeAnswer", "Type an answer") }
        // words: draft
        static var sendAnswer: String { tr("List.sendAnswer", "Send") }
        // words: draft
        /// Where: busy labels for inline row buttons. Longest: 12 each.
        static var allowing: String { tr("List.allowing", "Allowing") }
        // words: draft
        static var sending: String { tr("List.sending", "Sending") }
        // words: draft
        static var stopping: String { tr("List.stopping", "Stopping") }
        // words: draft
        /// Where: session row menu and swipe actions. Longest: 12 each.
        static var reportTitle: String { tr("List.reportTitle", "Preview diagnostic report") } // words: draft
        static var reportNote: String { tr("List.reportNote", "Only the data below will be saved. Nothing is sent.") } // words: draft
        static var reportProblem: String { tr("List.reportProblem", "Couldn’t prepare or save the report.") } // words: draft
        static var reportFilename: String { tr("List.reportFilename", "Diagnostics") } // words: draft
        static var requestFilter: String { tr("List.requestFilter", "Filter loaded requests") } // words: draft
        static var savedViews: String { tr("List.savedViews", "Saved views") } // words: draft
        static var saveView: String { tr("List.saveView", "Save this view") } // words: draft
        static var removeView: String { tr("List.removeView", "Remove this view") } // words: draft
        static var importTheme: String { tr("List.importTheme", "Use VS Code theme colors") } // words: draft
        static var invalidTheme: String { tr("List.invalidTheme", "Choose a VS Code color theme file up to 2 MB.") } // words: draft
        static var editorTheme: String { tr("List.editorTheme", "VS Code") } // words: draft
        static var diskUse: String { tr("List.diskUse", "Disk space on this computer") } // words: draft
        static var measure: String { tr("List.measure", "Check again") } // words: draft
        static var storedChats: String { tr("List.storedChats", "Conversations and history") } // words: draft
        static var storedCopies: String { tr("List.storedCopies", "Copies of projects") } // words: draft
        static var storedGit: String { tr("List.storedGit", "Saved checkpoints") } // words: draft
        static var storedStates: String { tr("List.storedStates", "Model memory kept for speed") } // words: draft
        static var clearStates: String { tr("List.clearStates", "Clear") } // words: draft
        static var packGit: String { tr("List.packGit", "Make smaller") } // words: draft
        static var packChats: String { tr("List.packChats", "Make smaller") } // words: draft
        static var clearBuilds: String { tr("List.clearBuilds", "Clear build files") } // words: draft
        static var doctor: String { tr("List.doctor", "Health check") } // words: draft
        static var runChecks: String { tr("List.runChecks", "Check this computer") } // words: draft
        static var fix: String { tr("List.fix", "Try safe repairs") } // words: draft
        static var endLeft: String { tr("List.endLeft", "Stop leftover commands") } // words: draft
        static var iconSetting: String { tr("List.iconSetting", "App icon") } // words: draft
        static var iconOriginal: String { tr("List.iconOriginal", "Original") } // words: draft
        static var iconLens: String { tr("List.iconLens", "Lens") } // words: draft
        static var iconWaves: String { tr("List.iconWaves", "Waves") } // words: draft
        static var iconFailed: String { tr("List.iconFailed", "Couldn’t change the app icon.") } // words: draft
        static var pin: String { tr("List.pin", "Pin") }
        // words: draft
        static var unpin: String { tr("List.unpin", "Unpin") }
        // words: draft
        static var archive: String { tr("List.archive", "Archive") }
        // words: draft
        static var unarchive: String { tr("List.unarchive", "Unarchive") }
        // words: draft
        /// Where: Later preset menu. Longest: 28 each.
        static var laterOneHour: String { tr("List.laterOneHour", "In 1 hour") }
        // words: draft
        static var laterToday: String { tr("List.laterToday", "Later today, 6:00 PM") }
        // words: draft
        static var laterTomorrow: String { tr("List.laterTomorrow", "Tomorrow, 9:00 AM") }
        // words: draft
        static var laterMonday: String { tr("List.laterMonday", "Next Monday, 9:00 AM") }
        // words: draft
        static var laterUntilNeedsYou: String { tr("List.laterUntilNeedsYou", "Until it needs you") }
        // words: draft
        /// Where: expanded Later rows. Longest: 24 each.
        static func untilTime(_ time: String) -> String { tr("List.untilTime", "Until {1}", "\(time)") }
        // words: draft
        static var untilNeedsYou: String { tr("List.untilNeedsYou", "Until it needs you") }
        // words: draft
        static var bringBack: String { tr("List.bringBack", "Bring back") }
        // words: draft
        /// Where: 6-second undo strip at the bottom of the list. Longest: 48.
        static func undidMove(_ verb: String, _ title: String) -> String { tr("List.undidMove", "{1} “{2}”", "\(verb)", "\(title)") }
        // words: draft
        static var archivedVerb: String { tr("List.archivedVerb", "Archived") }
        // words: draft
        static var unarchivedVerb: String { tr("List.unarchivedVerb", "Unarchived") }
        // words: draft
        static var laterVerb: String { tr("List.laterVerb", "Put aside") }
        // words: draft
        static var broughtBackVerb: String { tr("List.broughtBackVerb", "Brought back") }
        // words: draft
        static var pinnedVerb: String { tr("List.pinnedVerb", "Pinned") }
        // words: draft
        static var unpinnedVerb: String { tr("List.unpinnedVerb", "Unpinned") }
        // words: draft
        static var deletedVerb: String { tr("List.deletedVerb", "Deleted") }
        // words: draft
        static var undo: String { tr("List.undo", "Undo") }
        // words: draft
        static var undoing: String { tr("List.undoing", "Undoing") }
        // words: draft
        /// Where: fixed header line shown while list order is frozen. Longest: 24 each.
        static func updatesPending(_ count: Int) -> String { trPlural("CountWords.update", count, "{1} update", "{1} updates", CountWords.number(count)) }
        // words: draft
        static var reorder: String { tr("List.reorder", "Reorder") }
        // words: draft
        /// Where: search field and empty states. Longest: 48 each.
        static var searchPlaceholder: String { tr("List.searchPlaceholder", "Search sessions, branches, messages") }
        // words: draft
        static var searchEmpty: String { tr("List.searchEmpty", "No sessions yet.") }
        // words: draft
        static var searchNoMatch: String { tr("List.searchNoMatch", "No matching sessions") }
        // words: draft
        /// Where: search status notices. Longest: 110 each.
        static var searchIndexing: String { tr("List.searchIndexing", "Indexing older messages. More results appear shortly.") }
        // words: draft
        static var searchLocalOnly: String { tr("List.searchLocalOnly", "Searching titles and folders only. Update Hypergravity on your computer for full search.") }
        // words: draft
        /// Where: menu bar tooltip when sessions wait. Longest: 36.
        static func menuBarNeedYou(_ count: Int) -> String {
            trPlural("List.menuBarNeedYou", count, "Hypergravity, {1} session needs you", "Hypergravity, {1} sessions need you", "\(CountWords.number(count))")
        }
        // words: draft
        /// Where: error line when undoing fails. Longest: 40.
        static var couldNotUndo: String { tr("List.couldNotUndo", "Couldn’t undo that action.") }
    }

    // MARK: - The facts under the title

    /// Where: short facts side by side under the title of a session, for example
    /// "+55 -3   34 passed   no clash   not in main". They are in small letters because they are
    /// read as one line. Each one can be tapped and opens the page behind it. Longest each: 24,
    /// names of branches and sessions not counted.
    enum Fact {
        /// No checks are chosen for this project.
        static var noChecks: String { tr("Fact.noChecks", "no checks") }
        /// The project is being searched for commands that check it.
        static var looksForChecks: String { tr("Fact.looksForChecks", "looking for checks") }
        /// Checks of another project run first.
        static var checksWait: String { tr("Fact.checksWait", "checks waiting") }
        static var checksRun: String { tr("Fact.checksRun", "running checks") }
        /// There is no result, or files changed after the last one.
        static var notChecked: String { tr("Fact.notChecked", "not checked") }
        static var checksStopped: String { tr("Fact.checksStopped", "checks stopped") }
        static func passed(_ count: Int) -> String { tr("Fact.passed", "{1} passed", "\(CountWords.number(count))") }
        /// The output did not say how many.
        static var checksPassed: String { tr("Fact.checksPassed", "checks passed") }
        static func failed(_ count: Int) -> String { tr("Fact.failed", "{1} failed", "\(CountWords.number(count))") }
        static var checksFailed: String { tr("Fact.checksFailed", "checks failed") }
        // words: draft
        static func guardBlocked(_ count: Int) -> String { tr("Fact.guardBlocked", "{1} blocked", "\(CountWords.number(count))") }
        /// Nobody else changed the same lines, neither in the main branch nor in other work.
        static var noClash: String { tr("Fact.noClash", "no clash") }
        static var looksForClashes: String { tr("Fact.looksForClashes", "checking clashes") }
        /// The same lines were changed there too. `name` is a branch, or a session's title that is
        /// cut after about 24 letters.
        static func clash(_ name: String) -> String { tr("Fact.clash", "clash with {1}", "\(name)") }
        static var someClash: String { tr("Fact.someClash", "clash") }
        /// The same file was changed there too, but other lines. Git can join that by itself.
        static func sameFile(_ name: String) -> String { tr("Fact.sameFile", "same file as {1}", "\(name)") }
        static var someFile: String { tr("Fact.someFile", "same file") }
        /// The work is not in the branch it belongs into.
        static func notIn(_ branch: String) -> String { tr("Fact.notIn", "not in {1}", "\(branch)") }
        /// Every line of it was found there.
        static func isIn(_ branch: String) -> String { tr("Fact.isIn", "in {1}", "\(branch)") }
        /// It was merged, but these lines are not there any more.
        static func lost(_ count: Int) -> String { tr("Fact.lost", "{1} missing", "\(CountWords.lines(count))") }
        /// It was merged, but it is not certain that these lines arrived.
        static func notFound(_ count: Int) -> String { tr("Fact.notFound", "{1} not found", "\(CountWords.lines(count))") }
        static func looksIn(_ branch: String) -> String { tr("Fact.looksIn", "verifying in {1}", "\(branch)") }
        /// Several of these are being found out at once, right after something has changed. It
        /// stands for a second or less.
        static var looksAtTheRest: String { tr("Fact.looksAtTheRest", "checking the rest") }

        /// Where: VoiceOver only. The name of the whole line, then what a tap on each fact does.
        /// Longest each: 60.
        static var all: String { tr("Fact.all", "Session summary") }
        static var opensChanges: String { tr("Fact.opensChanges", "Shows changed files") }
        static var opensChecks: String { tr("Fact.opensChecks", "Shows checks") }
        static var opensClash: String { tr("Fact.opensClash", "Shows both versions") }
        static var opensMain: String { tr("Fact.opensMain", "Shows merge status") }
    }

    // MARK: - The page Checks

    enum Checks {
        static var secretChanges: String { tr("Checks.secretChanges", "Changes to secret files don’t mark this result as out of date.") } // words: draft
        /// Where: the name of the page, on the iPhone at its top, on the Mac as a tab. Longest: 12.
        static var name: String { tr("Checks.name", "Checks") }
        /// Where: the page of the Mac app's settings that lists all keys. Longest: 40.
        static var key: String { tr("Checks.key", "Show or hide checks") }

        /// Where: the large title of the page, one of the following. Longest each: 48.
        /// When: the project is being searched for commands that check it.
        static var looking: String { tr("Checks.looking", "Looking for checks") }
        /// When: nothing was found.
        static var nothing: String { tr("Checks.nothing", "No checks found") }
        /// When: some were found, but nobody has said yet which of them may run.
        static var choose: String { tr("Checks.choose", "No checks chosen") }
        /// When: the person changes a choice made earlier.
        static var chooseAgain: String { tr("Checks.chooseAgain", "Choose checks to run") }
        /// When: some are chosen, and there is no result for this work.
        static var notRun: String { tr("Checks.notRun", "Not checked yet") }
        /// When: there is a result, but files were changed after it.
        static var old: String { tr("Checks.old", "Not checked since last change") }
        /// When: checks of other work run first.
        static var waiting: String { tr("Checks.waiting", "Waiting for other checks") }
        /// When: they run. `name` is a command such as "pytest". Longest without the name: 12.
        static func running(_ name: String) -> String { tr("Checks.running", "Running {1}", "\(name)") }
        static var runningSome: String { tr("Checks.runningSome", "Running checks") }
        /// When: a person stopped them.
        static var stopped: String { tr("Checks.stopped", "Checks stopped") }
        /// When: they are over, with numbers from the output.
        static func numbers(passed: Int, failed: Int) -> String {
            let (good, bad) = (tr("Checks.numbers", "{1} passed", "\(CountWords.number(passed))"), tr("Checks.numbers.2", "{1} failed", "\(CountWords.number(failed))"))
            if failed == 0 { return good }
            return passed == 0 ? bad : tr("Checks.numbers.3", "{1}, {2}", "\(bad)", "\(good)")
        }
        /// When: they are over, and the output has no numbers.
        static func passed(_ name: String) -> String { tr("Checks.passed", "{1} passed", "\(name)") }
        static func allPassed(_ count: Int) -> String { tr("Checks.allPassed", "All {1} passed", "\(CountWords.number(count))") }
        static func failed(_ name: String) -> String { tr("Checks.failed", "{1} failed", "\(name)") }
        static func someFailed(_ failed: Int, of count: Int) -> String { tr("Checks.someFailed", "{1} of {2} checks failed", "\(failed)", "\(count)") }
        // words: draft
        static func blocked(_ count: Int) -> String { trPlural("Checks.blocked", count, "{1} check blocked", "{1} checks blocked", "\(CountWords.number(count))") }
        // words: draft
        static var guardBlockedLabel: String { tr("Checks.guardBlockedLabel", "Blocked") }
        // words: draft
        static var guardWarningLabel: String { tr("Checks.guardWarningLabel", "Warning") }
        // words: draft
        static var guardWarnings: String { tr("Checks.guardWarnings", "Test warnings") }
        // words: draft
        static var guardBefore: String { tr("Checks.guardBefore", "Before") }
        // words: draft
        static var guardAfter: String { tr("Checks.guardAfter", "After") }
        // words: draft
        static func guardBeforeLine(_ line: Int) -> String { tr("Checks.guardBeforeLine", "Before, line {1}", "\(CountWords.number(line))") }
        // words: draft
        static func guardAfterLine(_ line: Int) -> String { tr("Checks.guardAfterLine", "After, line {1}", "\(CountWords.number(line))") }
        // words: draft
        static func showMoreFindings(_ count: Int) -> String { tr("Checks.showMoreFindings", "Show {1} more", "\(CountWords.number(count))") }

        /// Where: one or two sentences below the title. Longest each: 220.
        /// When: nothing was found. Says what checks are and that the project's files name none.
        static func nothingNote(_ project: String) -> String {
            tr("Checks.nothingNote", "Checks are commands that test or build {1}. None were found in its files. Enter a command below.", "\(project)")
        }
        /// When: choosing for the first time. It has to say that these are commands of the
        /// project that run its code on the Mac, and that one chooses once for the whole project.
        static func chooseNote(_ project: String) -> String {
            tr("Checks.chooseNote", "These commands from {1} run its code on your computer to verify changes. Choose which ones Hypergravity can run. You only choose once for the whole project.", "\(project)")
        }
        /// When: changing the choice.
        static func chooseAgainNote(_ project: String) -> String { tr("Checks.chooseAgainNote", "Applies to all sessions in {1}.", "\(project)") }
        /// When: chosen, never run for this work.
        static func notRunNote(_ names: [String], _ project: String) -> String {
            names.count == 1 ? tr("Checks.notRunNote", "{1} is chosen for {2}.", "\(names[0])", "\(project)") : tr("Checks.notRunNote.2", "{1} checks are chosen for {2}.", "\(names.count)", "\(project)")
        }
        /// When: the result is out of date. `sum` is what came out ("34 passed"), `time` is when.
        static func oldNote(_ sum: String, _ time: String?) -> String { tr("Checks.oldNote", "Last result: {1}{2}.", "\(sum)", "\(time.map { ", \($0)" } ?? "")") }
        /// When: waiting. Why only one runs at a time.
        static var waitingNote: String { tr("Checks.waitingNote", "Checks run one project at a time to keep your computer responsive.") }
        /// When: running in a thrown-away copy that holds exactly the files of this work, so
        /// nothing else can influence the result.
        static var inCopy: String { tr("Checks.inCopy", "Running in a clean copy of these files.") }
        /// When: running in the folder itself, because the project needs more than its files.
        static var inFolder: String { tr("Checks.inFolder", "Running in this folder.") }
        /// When: the same two, after it is over.
        static var wasInCopy: String { tr("Checks.wasInCopy", "Ran in a clean copy of these files.") }
        static var wasInFolder: String { tr("Checks.wasInFolder", "Ran in this folder.") }

        /// Where: a small heading above the first lines of the first failure. Longest: 50.
        static var firstFailure: String { tr("Checks.firstFailure", "First failure") }
        /// When: several checks ran. `name` is the one that failed first.
        static func firstFailure(in name: String) -> String { tr("Checks.firstFailure.2", "First failure in {1}", "\(name)") }

        /// Where: at the right end of the row of one check, before the seconds. Longest each: 14.
        static func rowPassed(_ count: Int) -> String { count > 0 ? tr("Checks.rowPassed", "{1} passed", "\(CountWords.number(count))") : tr("Checks.rowPassed.2", "passed") }
        static func rowFailed(_ count: Int) -> String { count > 0 ? tr("Checks.rowFailed", "{1} failed", "\(CountWords.number(count))") : tr("Checks.rowFailed.2", "failed") }
        static var rowStopped: String { tr("Checks.rowStopped", "stopped") }

        /// Where: below the names of the tests that failed, when there are more than eight.
        /// Longest: 20.
        static func moreFailed(_ count: Int) -> String { trPlural("Checks.moreFailed", count, "and {1} more", "and {1} more", "\(CountWords.number(count))") }

        /// Where: plain words below a check. Opens and closes what it printed. `lines` is "142
        /// lines". Longest: 36.
        static func showOutput(_ lines: String) -> String { tr("Checks.showOutput", "Show output, {1}", "\(lines)") }
        static var hideOutput: String { tr("Checks.hideOutput", "Hide output") }

        /// Where: a switch below the checks, with a line below it. When on, the chosen checks run
        /// by themselves after every run that changed files. Longest: 40, the lines 70.
        static var byItself: String { tr("Checks.byItself", "Run checks after every change") }
        static var byItselfOn: String { tr("Checks.byItselfOn", "Checks run after an agent changes files.") }
        static var byItselfOff: String { tr("Checks.byItselfOff", "Checks run only when you start them.") }

        /// Where: plain words at the end of the page. Leads to the list of all checks. `more` is
        /// how many are not chosen. Longest: 36.
        static func chooseOthers(_ more: Int) -> String { more > 0 ? tr("Checks.chooseOthers", "Choose checks, {1} more available", "\(more)") : tr("Checks.chooseOthers.2", "Choose checks") }

        /// Where: a small heading above a field for a command, below the checks that were found, or
        /// alone where nothing was found. What is typed there runs together with the ticked ones.
        /// Longest: 50.
        static var own: String { tr("Checks.own", "Custom command") }

        /// Where: at the start of a command that does not run at the top of the project but in
        /// one of its folders. Longest without the folder: 6.
        static func command(_ command: String, in folder: String) -> String { tr("Checks.command", "{1}, in {2}", "\(command)", "\(folder)") }

        /// Where: the box with what a running check prints. When: it has printed nothing so far.
        /// Longest: 40.
        static var printsNothing: String { tr("Checks.printsNothing", "No output yet") }
        /// Where: VoiceOver only, the name of that box. Longest: 40.
        static var output: String { tr("Checks.output", "Check output") }
        /// Where: a small button over the box. When: someone has scrolled up while it runs. Leads
        /// back to the newest line. Longest: 20.
        static var toEnd: String { tr("Checks.toEnd", "Jump to latest") }

        /// Where: the button at the bottom of the page. Longest each: 14.
        /// Saves the ticked checks for the whole project and runs them.
        static var useThese: String { tr("Checks.useThese", "Save and run") }
        /// The same, when nothing was found and a command was typed.
        static var useOwn: String { tr("Checks.useOwn", "Save and run") }
        /// The same, when none is ticked any more: from now on none run.
        static var useNone: String { tr("Checks.useNone", "Turn off checks") }
        static var cancel: String { tr("Checks.cancel", "Cancel") }
        static var run: String { tr("Checks.run", "Run checks") }
        static var runAgain: String { tr("Checks.runAgain", "Run again") }
        static var stop: String { tr("Checks.stop", "Stop") }
        /// When nothing was found.
        static var lookAgain: String { tr("Checks.lookAgain", "Search again") }
    }

    // MARK: - The page about the main branch

    /// In all of these `branch` is the real name of the branch the work belongs into, usually
    /// "main". Such a name can be long, so the lengths do not count it.
    enum Main {
        static var returnLines: String { tr("Main.returnLines", "Put back") } // words: draft
        static var omitLines: String { tr("Main.omitLines", "Leave out") } // words: draft
        static var omittedHere: String { tr("Main.omittedHere", "Left out on this device") } // words: draft
        static var reviewOmission: String { tr("Main.reviewOmission", "Remember this choice on this device. The file won’t change.") } // words: draft
        static var reviewReturn: String { tr("Main.reviewReturn", "Review the proposed file change. Saving edits the working file without committing.") } // words: draft
        static var reviewUnavailable: String { tr("Main.reviewUnavailable", "Couldn’t safely place these lines. Check the branch and file, or ask the agent.") } // words: draft
        static var savedLines: String { tr("Main.savedLines", "Saved in the working file") } // words: draft
        /// Where: the name of the page, on the iPhone at its top, on the Mac as a tab.
        static func name(_ branch: String) -> String { branch }

        /// Where: the large title of the page, one of the following. Longest each: 48.
        /// When: it is being merged right now.
        static func landing(_ branch: String) -> String { tr("Main.landing", "Merging into {1}", "\(branch)") }
        /// When: nobody has merged it yet, or merging stopped before anything was changed.
        static func open(_ branch: String) -> String { tr("Main.open", "Not merged into {1}", "\(branch)") }
        /// When: it was merged, and every line that it added was found there.
        static func isIn(_ lines: Int, _ branch: String) -> String {
            // The Mac says the same for one line, or when it does not know how many.
            lines > 1 ? tr("Main.isIn", "All {1} in {2}", "\(CountWords.lines(lines))", "\(branch)") : tr("Main.isIn.2", "Merged into {1}", "\(branch)")
        }
        /// When: it was merged, but these lines are not there. Something went wrong.
        static func lost(_ lines: Int, _ branch: String) -> String { tr("Main.lost", "{1} missing from {2}", "\(CountWords.lines(lines))", "\(branch)") }
        /// When: it was merged, but the files were changed so much afterwards that some lines
        /// cannot be followed. That may be fine.
        static func unclear(_ lines: Int, _ branch: String) -> String { tr("Main.unclear", "{1} not found in {2}", "\(CountWords.lines(lines))", "\(branch)") }
        /// When: it was merged a moment ago, and every line is being looked for.
        static func looking(_ branch: String) -> String { tr("Main.looking", "Verifying lines in {1}", "\(branch)") }

        /// Where: one or two sentences below the title. Longest each: 200.
        /// When: merging stopped, and the reason stands above this in one sentence of the Mac.
        /// Nothing was lost and nothing is half done.
        static func unchangedNote(_ branch: String) -> String { tr("Main.unchangedNote", "{1} is unchanged.", "\(branch)") }
        /// When: not merged yet. `commits` and `files` that are not committed would go there.
        static func openNote(commits: Int, files: Int, _ branch: String) -> String {
            if commits > 0, files > 0 {
                return tr("Main.openNote.both", "{1} and uncommitted changes in {2} will merge into {3}.",
                          CountWords.commits(commits), CountWords.files(files), branch)
            }
            if commits > 0 {
                return tr("Main.openNote.commits", "{1} will merge into {2}.", CountWords.commits(commits), branch)
            }
            guard files > 0 else { return "" }
            return tr("Main.openNote.files", "Uncommitted changes in {1} will merge into {2}.", CountWords.files(files), branch)
        }
        /// When: the same, and the branch has commits that this work does not know yet.
        static func behindNote(_ commits: Int, _ branch: String) -> String {
            trPlural("Main.behindNote", commits, "{1} has {2}. When you merge into {3}, that commit is merged into this copy first.", "{1} has {2}. When you merge into {3}, those commits are merged into this copy first.", "\(branch)", "\(trPlural("CountWords.new_commit", commits, "{1} new commit", "{1} new commits", CountWords.number(commits)))", "\(branch)")
        }
        /// When: lines are missing. `lines` says how many.
        static func lostNote(_ lines: Int) -> String {
            lines == 1 ? tr("Main.lostNote", "This line was part of this session and is no longer there.")
                : tr("Main.lostNote.2", "These lines were part of this session and are no longer there.")
        }
        /// The same, when the lines and the commits that took them out follow below.
        static func lostNoteWithLines(_ lines: Int) -> String {
            lines == 1 ? tr("Main.lostNoteWithLines", "This line was part of this session and is no longer there. The commit that removed it is listed below.")
                : tr("Main.lostNoteWithLines.2", "These lines were part of this session and are no longer there. Commits that removed them are listed below.")
        }
        /// When: some lines were not found.
        static func unclearNote(_ lines: Int) -> String {
            lines == 1 ? tr("Main.unclearNote", "Later commits changed the file too much to tell whether this missing line matters. Review the file to be sure.")
                : tr("Main.unclearNote.2", "Later commits changed these files too much to tell whether these missing lines matter. Review the files to be sure.")
        }

        /// Where: a small heading above the steps. When: not merged yet. The steps say what the
        /// button will do. Longest: 40.
        static var stepsAhead: String { tr("Main.stepsAhead", "Merge steps") }

        /// Where: the steps of merging, one below the other, each with a mark: done, under way,
        /// still to come. They are read both before ("what it will do") and while it runs.
        /// Longest each: 44.
        /// Commits what is not committed yet.
        static var commit: String { tr("Main.commit", "Commit uncommitted changes") }
        /// Looks whether the branch has changed the same lines in the meantime.
        static func compare(_ branch: String) -> String { tr("Main.compare", "Check for clashes with {1}", "\(branch)") }
        /// Joins what is new there with this work, in this work's own copy.
        static var takeIn: String { tr("Main.takeIn", "Merge new changes into this copy") }
        /// Runs the chosen checks on the result, before anything is changed in the branch.
        static var check: String { tr("Main.check", "Run checks") }
        static func merge(_ branch: String) -> String { tr("Main.merge", "Merge into {1}", "\(branch)") }
        /// Looks whether every line that this work added is really there afterwards.
        static func prove(_ branch: String) -> String { tr("Main.prove", "Verify lines in {1}", "\(branch)") }

        /// Where: at the left of short facts, with the value at the right. When: merged.
        /// Longest each: 14, the values 40.
        static var merged: String { tr("Main.merged", "Merged") }
        static var checked: String { tr("Main.checked", "Checked") }
        static var leftOver: String { tr("Main.leftOver", "Remaining") }
        /// When: someone has changed some of its lines in main since then, on purpose. The value is
        /// "3 lines".
        static var changedLater: String { tr("Main.changedLater", "Changed later") }
        /// The value of `checked`.
        static func checkedValue(_ passed: Int) -> String { passed > 0 ? tr("Main.checkedValue", "{1} passed", "\(CountWords.number(passed))") : tr("Main.checkedValue.2", "Passed") }
        /// The value of `leftOver`. The work had a folder of its own, a copy of the project. It is
        /// still on the disk, and nothing in it is missing in the branch.
        static var copyLeft: String { tr("Main.copyLeft", "Session copy on disk, nothing missing") }
        /// The same, after the copy was removed.
        static var nothingLeft: String { tr("Main.nothingLeft", "None") }

        /// Where: a small heading above the commits of this work. Longest: 30.
        static var commits: String { tr("Main.commits", "Commits") }

        /// Where: a small line above lines that did not arrive. `path` is a file.
        static func place(_ path: String, line: Int?) -> String { line.map { tr("Main.place", "{1}, line {2}", "\(path)", "\($0)") } ?? path }
        /// Where: a small line below them. When: it is known which commit dropped them. `title` is
        /// the commit's, `author` a name or nothing, `time` such as "1:41 PM". Longest without
        /// these: 20.
        static func takenOut(_ title: String, author: String?, time: String?) -> String {
            let by = [author.map { tr("Main.takenOut", "by {1}", "\($0)") }, time].compactMap { $0 }.joined(separator: ", ")
            return tr("Main.takenOut.2", "Removed in “{1}”{2}", "\(title)", "\(by.isEmpty ? "" : ", \(by)")")
        }
        /// The other way round: this work had deleted the lines, and they are there again.
        static func broughtBack(_ title: String, author: String?, time: String?) -> String {
            let by = [author.map { tr("Main.broughtBack", "by {1}", "\($0)") }, time].compactMap { $0 }.joined(separator: ", ")
            return tr("Main.broughtBack.2", "Added back in “{1}”{2}", "\(title)", "\(by.isEmpty ? "" : ", \(by)")")
        }
        /// The same, when nobody knows with which commit. Longest: 60.
        static func isBack(_ lines: Int) -> String {
            lines == 1 ? tr("Main.isBack", "This session removed this line, but it’s back.") : tr("Main.isBack.2", "This session removed these lines, but they’re back.")
        }
        /// Where: below the lines. When: there are more at this place than can be shown. Longest: 24.
        static func more(_ count: Int) -> String { trPlural("Main.more", count, "and {1} more line", "and {1} more lines", "\(CountWords.number(count))") }
        /// Where: in place of the lines. When: the Mac could not say which ones. Longest: 80.
        static var linesUnknown: String { tr("Main.linesUnknown", "Couldn’t tell which lines are missing.") }
    }

    // MARK: - The page about a clash

    enum Clash {
        /// Where: the name of the page, on the iPhone at its top, on the Mac as a tab. Two sides
        /// have changed the same lines. Longest: 12.
        static var name: String { tr("Clash.name", "Clash") }

        /// Where: the large title of the page, one of the following. Longest each: 48, names of
        /// files not counted. When: both sides are being fetched.
        static var looking: String { tr("Clash.looking", "Comparing both versions") }
        /// When: by now there is none any more, for example because the other side has changed.
        static var gone: String { tr("Clash.gone", "No clashes remaining") }
        /// When: the same lines were changed in one or more places of one file.
        static func places(_ count: Int, in file: String) -> String { trPlural("Clash.places", count, "{1} place in {2}", "{1} places in {2}", "\(CountWords.number(count))", "\(file)") }
        /// When: in several files.
        static func places(_ count: Int, files: Int) -> String { trPlural("Clash.places.2", count, "{1} place in {2}", "{1} places in {2}", "\(CountWords.number(count))", "\(CountWords.files(files))") }
        /// When: only whole files clash, see `wholeNote`.
        static func whole(_ file: String) -> String { tr("Clash.whole", "{1} clashes as a whole", "\(file)") }
        static func whole(_ count: Int) -> String { tr("Clash.whole.2", "{1} clash as a whole", "\(CountWords.files(count))") }
        /// When: both.
        static func both(_ places: String, _ whole: String) -> String { tr("Clash.both", "{1}, and {2}", "\(places)", "\(whole)") }
        /// When: both changed the same file, but different lines. That is no clash, Git joins it
        /// by itself. `file` is a name, or "3 files".
        static func sameFile(_ file: String) -> String { tr("Clash.sameFile", "Both changed {1}", "\(file)") }
        /// Where: the sentence below that title. Longest: 160.
        static var sameFileNote: String { tr("Clash.sameFileNote", "Different lines were changed, so Git can merge both automatically.") }

        /// Where: small labels above the lines of a place, one below the other: what both started
        /// from, then this session's lines below its name, then the other side's below its name.
        /// Longest: 20.
        static var before: String { tr("Clash.before", "Before") }
        /// Where: in place of the lines of one side. When: it deleted them. Longest: 40.
        static var removed: String { tr("Clash.removed", "Lines removed") }
        /// When: it has the lines as they were before. Longest: 40.
        static var unchanged: String { tr("Clash.unchanged", "Unchanged") }
        /// Where: in place of the lines below `before`. When: there was nothing at this place, and
        /// both sides put something there. Longest: 60.
        static var bothAdded: String { tr("Clash.bothAdded", "Both sides added lines here.") }
        /// Where: below the path of a file. When: it cannot be shown line by line: one side deleted
        /// it and the other changed it, or it is a picture or the like that both changed.
        /// Longest: 90.
        static var wholeNote: String { tr("Clash.wholeNote", "Changes to this file can’t be compared line by line.") }
        /// Where: the label of the other side. When: its work is in the main branch already.
        /// Longest without the names: 6.
        static func label(_ title: String, in branch: String) -> String { tr("Clash.label", "{1}, in {2}", "\(title)", "\(branch)") }
        /// Where: the same. When: its name is not known. Longest: 30.
        static var someone: String { tr("Clash.someone", "Other changes") }

        /// Where: the sentence below the title. When: the clash is with the main branch, and the
        /// button "Resolve clash" stands on the screen. Says what that button does: the agent of this
        /// session gets both versions and what each of them wanted, takes in what is new in the
        /// branch, and changes the lines so that both work. Longest: 180.
        static func fixNote(_ branch: String) -> String {
            tr("Clash.fixNote", "The agent merges new changes from {1}, reviews both versions and their intent, and edits the lines so both work.", "\(branch)")
        }
        /// When: the clash is with work that is not in the main branch either. Nobody has to do
        /// anything now: whoever is merged second has to take the other's lines in. Longest: 180.
        static func laterNote(_ branch: String) -> String {
            tr("Clash.laterNote", "No action needed now. Whichever merges into {1} second brings in the other’s changes.", "\(branch)")
        }

        /// Where: words side by side, one for each other side, when there is more than one. `name`
        /// is a session's title or a branch. A tap shows that side. Longest without the name: 6.
        static func side(_ name: String) -> String { name }

        /// Where: VoiceOver only, the name of these words. Longest: 40.
        static var sides: String { tr("Clash.sides", "Clashes with") }
    }

    // MARK: - The title of a session

    enum Head {
        /// Where: the quiet line under the title of a session, after the project and the agent.
        /// When: it works in a second folder of its own, with its own branch, so nothing it does
        /// touches the person's files before it is merged. `place` is what stands before it, for
        /// example "fieldnotes, Codex". Longest without `place`: 20.
        static func inOwnCopy(_ place: String) -> String { tr("Head.inOwnCopy", "{1}, in its own copy", "\(place)") }
    }

    // MARK: - The message box

    /// The box has three choices, in plain words below the field: how freely it works, who works,
    /// and where. These five stand below the line on which one chooses how freely. Only one of
    /// them shows, for the stop that is chosen. They have to say what the agent does by itself and
    /// what it asks for first, so that nobody has to try it out. Longest each: 80.
    enum Freely {
        /// The stop "Ask".
        static var ask: String { tr("Freely.ask", "Reads and answers. Makes no changes.") }
        /// The stop "Plan".
        static var plan: String { tr("Freely.plan", "Reads and proposes a plan first. Makes no changes.") }
        /// The stop "Confirm".
        static var agent: String { tr("Freely.agent", "Works on your project. Asks before editing files or running commands.") }
        /// The stop "Confirm", with `asksForFiles` turned off.
        static var agentWithFiles: String { tr("Freely.agentWithFiles", "Edits files without asking. Asks before running commands.") }
        /// The stop "Auto".
        static var auto: String { tr("Freely.auto", "Works on its own with automatic review.") } // words: draft
        static func unknown(_ mode: String, bypass: Bool) -> String {
            bypass ? tr("Freely.unknown", "Unknown mode “{1}”. Use Ask, Plan, Confirm, Auto, or Bypass.", mode) // words: draft
                : Screen.labelUnknownModeUseAskPlanAgentOr(mode)
        }
        static var defaultTitle: String { tr("Freely.defaultTitle", "Start new sessions in Bypass?") } // words: draft
        static var defaultScope: String { tr("Freely.defaultScope", "Applies to every agent and folder on this device. New sessions will start in Bypass without asking again.") } // words: draft
        static var startsIn: String { tr("Freely.startsIn", "New sessions start in") } // words: draft
        static var confirmLabel: String { tr("Freely.confirmLabel", "Confirm") } // words: draft
        static var bypassLabel: String { tr("Freely.bypassLabel", "Bypass") } // words: draft
        static var bypass: String { tr("Freely.bypass", "Works without asking and can read anything you can. In other apps it asks which one, and before it sends or deletes.") } // words: draft
        static func review(_ name: String) -> String { tr("Freely.reviewer", "{1} reviews each step. Hypergravity takes over if needed.", name) } // words: draft
        static var pi: String { tr("Freely.pi", "Pi has no permission checks.") } // words: draft

        /// Where: a switch below that line, on for every new session. When: only the stop "Confirm"
        /// uses it. While it is off, files are changed without a question, and commands are still
        /// asked for. Longest: 34.
        static var asksForFiles: String { tr("Freely.asksForFiles", "Ask before editing files") }
        /// Where: under the switch. When: another stop than "Confirm" is chosen, so the switch rests.
        /// Longest: 60.
        static var asksForFilesRests: String { tr("Freely.asksForFilesRests", "Only applies in Confirm mode.") } // words: draft
    }

    enum Box {
        /// Where: VoiceOver only, in the row of pictures in the box on the iPhone. When: a picture is being
        /// made smaller for sending. Longest: 40.
        static var addingPicture: String { tr("Box.addingPicture", "Adding image") }
        /// Where: VoiceOver only, for the choice of who works, in the box. What is chosen is read
        /// after it, a model or an agent. Longest: 20.
        static var worker: String { tr("Box.worker", "Agent or model") }
        /// Where: under the pointer and VoiceOver, for the paper clip in the box on the Mac. It opens
        /// the list of files of the Mac. Images and documents are attached, of folders the name goes into
        /// the text. Longest: 30.
        static var attach: String { tr("Box.attach", "Attach files or images") } // words: draft
    }

    // MARK: - The list of changes

    enum Changes {
        /// Where: under the name of a file in the list of changes. When: several sessions, or a
        /// person, work in the same folder, and this file was not changed by this session. `how`
        /// is "Changed", "New" or "Deleted". Longest without `how`: 30.
        static func byOthers(_ how: String) -> String { tr("Changes.byOthers", "{1}, outside this session", "\(how)") }

        /// Where: VoiceOver only, for one line of a file, where the eye sees green or red. `line` is
        /// the code itself. Longest without `line`: 20.
        static func added(_ line: String) -> String { tr("Changes.added", "Added: {1}", "\(line)") }
        static func removed(_ line: String) -> String { tr("Changes.removed", "Removed: {1}", "\(line)") }

        /// Where: a quiet line under the title of the list. When: there are thousands of new files
        /// or very large ones that Git does not know, for example in `node_modules`. They are only
        /// counted, are not in the list, and no commit takes them. Longest: 120.
        static func leftOut(_ files: Int, _ places: [String]) -> String {
            let count = trPlural("CountWords.new_file", files, "{1} new file", "{1} new files", CountWords.number(files))
            return trPlural("Changes.leftOut", files, "{1}{2} is excluded from this list and from commits.", "{1}{2} are excluded from this list and from commits.", "\(count)", "\(places.first.map { " in \($0)" } ?? "")")
        }

        // words: draft
        static var checking: String { tr("Changes.checking", "Checking changes and tests") }
        // words: draft
        static var hideSpaces: String { tr("Changes.hideSpaces", "Hide spaces") }
        // words: draft
        static var showSpaces: String { tr("Changes.showSpaces", "Show spaces") }
        // words: draft
        static var find: String { tr("Changes.find", "Find") }
        // words: draft
        static var noMatches: String { tr("Changes.noMatches", "No matches") }
        // words: draft
        static var comment: String { tr("Changes.comment", "Comment") }
        // words: draft
        static func commentCount(_ count: Int) -> String { trPlural("CountWords.line_comment", count, "{1} line comment", "{1} line comments", CountWords.number(count)) }
        // words: draft
        static var takeBack: String { tr("Changes.takeBack", "Discard section") }
        // words: draft
        static func takeBackAsk(_ file: String) -> String { tr("Changes.takeBackAsk", "Discard this section of {1}?", "\(file)") }
        // words: draft
        static var takeBackNote: String { tr("Changes.takeBackNote", "Discards these uncommitted changes. A backup is saved first so you can undo.") }
        // words: draft
        static var partChanged: String { tr("Changes.partChanged", "This section changed on disk. Reload changes before discarding it.") }
        // words: draft
        static var undoPart: String { tr("Changes.undoPart", "Undo") }
        // words: draft
        static var include: String { tr("Changes.include", "Include") }
        // words: draft
        static var leaveOut: String { tr("Changes.leaveOut", "Leave out") }
        // words: draft
        static var thisTurn: String { tr("Changes.thisTurn", "This turn") }
        // words: draft
        static var againstMain: String { tr("Changes.againstMain", "Against main") }
        // words: draft
        static var fine: String { tr("Changes.fine", "Mark reviewed") }
        // words: draft
        /// Where: a file or section that was marked.
        static var isFine: String { tr("Changes.isFine", "Reviewed") }
        // words: draft
        static var unmark: String { tr("Changes.unmark", "Mark unreviewed") }
        // words: draft
        static var leftOutPart: String { tr("Changes.leftOutPart", "Left out") }
        // words: draft
        static var commentPlaceholder: String { tr("Changes.commentPlaceholder", "Write a comment for the next message") }
        // words: draft
        static func commentOnLine(_ line: Int) -> String { tr("Changes.commentOnLine", "Comment on line {1}", "\(CountWords.number(line))") }
        // words: draft
        static var commentSave: String { tr("Changes.commentSave", "Save") }
        // words: draft
        static var commentCancel: String { tr("Changes.commentCancel", "Cancel") }
        // words: draft
        static var commentRemove: String { tr("Changes.commentRemove", "Remove") }
        // words: draft
        static var commentSaving: String { tr("Changes.commentSaving", "Saving") }
        // words: draft
        static var commentEditHint: String { tr("Changes.commentEditHint", "Edits or removes comment") }
        // words: draft
        static var commentRemoved: String { tr("Changes.commentRemoved", "Comment removed") }
        // words: draft
        static var takeBackDone: String { tr("Changes.takeBackDone", "Section discarded") }
        // words: draft
        static var takeBackWorking: String { tr("Changes.takeBackWorking", "Discarding section") }
        // words: draft
        static var takeBackFailed: String { tr("Changes.takeBackFailed", "Couldn’t discard section.") }
        // words: draft
        static var takeBackUndone: String { tr("Changes.takeBackUndone", "Section restored") }
        // words: draft
        static var undoingPart: String { tr("Changes.undoingPart", "Undoing") }
        // words: draft
        static var notFineChanged: String { tr("Changes.notFineChanged", "File changed since it was marked reviewed.") }
        // words: draft
        static func asOf(_ time: String) -> String { tr("Changes.asOf", "As of {1}", "\(time)") }
        // words: draft
        static var connection: String { tr("Changes.connection", "Connection") }
        // words: draft
        static var tryAgain: String { tr("Changes.tryAgain", "Try again") }
        // words: draft
        static var close: String { tr("Changes.close", "Close") }
        // words: draft
        static var done: String { tr("Changes.done", "Done") }
        // words: draft
        static var pendingCommentsHint: String { tr("Changes.pendingCommentsHint", "Opens changes at the first commented line") }
        // words: draft
        static var closeFind: String { tr("Changes.closeFind", "Close find") }
        // words: draft
        static var dismiss: String { tr("Changes.dismiss", "Dismiss") }
        // words: draft
        static var takeBackDoneNote: String { tr("Changes.takeBackDoneNote", "Those uncommitted changes were discarded. You can still undo this.") }
        // words: draft
        static var takeBackDoneNoteNoUndo: String { tr("Changes.takeBackDoneNoteNoUndo", "Those uncommitted changes were discarded.") }
        // words: draft
        static var takeBackUndoneNote: String { tr("Changes.takeBackUndoneNote", "That section is back as it was.") }
        // words: draft
        static var sentCommentReadOnly: String { tr("Changes.sentCommentReadOnly", "Sent comments can’t be edited or removed.") }
        // words: draft
        static var findPlaceholder: String { tr("Changes.findPlaceholder", "Find in changes") }
        // words: draft
        static func partUndone(_ file: String) -> String { tr("Changes.partUndone", "Discarded a section of {1}.", "\(file)") }
        // words: draft
        static func guardRemoved(_ count: Int) -> String {
            trPlural("Changes.guardRemoved", count, "{1} check changed", "{1} checks changed", "\(CountWords.number(count))")
        }
        // words: draft
        static func fineNote(_ how: String) -> String { tr("Changes.fineNote", "Reviewed, {1}", "\(how)") }
        // words: draft
        static var bucketBlocked: String { tr("Changes.bucketBlocked", "Blocked") }
        // words: draft
        static var bucketFlagged: String { tr("Changes.bucketFlagged", "Read first") }
        // words: draft
        static var bucketOther: String { tr("Changes.bucketOther", "Other changes") }
        // words: draft
        static var bucketFine: String { tr("Changes.bucketFine", "Reviewed") }
        // words: draft
        static var bucketFolded: String { tr("Changes.bucketFolded", "Folded") }
        // words: draft
        static var reviewNotes: String { tr("Changes.reviewNotes", "Review notes") }
        // words: draft
        static var placesToRead: String { tr("Changes.placesToRead", "Places to read first") }
        // words: draft
        static var guardFindings: String { tr("Changes.guardFindings", "Test issues") }
        // words: draft
        static var onlyWhitespace: String { tr("Changes.onlyWhitespace", "Whitespace changes hidden") }
        // words: draft
        static var onlyWhitespaceNote: String { tr("Changes.onlyWhitespaceNote", "Turn on Show spaces to view whitespace-only edits.") }
    }

    // MARK: - Commit and pull request

    enum Git {
        /// Where: above the button that commits, in the side panel on the Mac and on the page for
        /// it on the iPhone. When: someone wants
        /// to open a pull request while there are changes that are not committed. A pull request
        /// can only hold commits, so they have to be committed first, and the form for the pull
        /// request comes right after. Longest: 120.
        static var commitFirst: String { tr("Git.commitFirst", "Pull requests only include commits. Commit your changes first to continue.") }
        /// Where: above a field for the name of a new branch. When: someone wants to open a pull
        /// request, but the work is on the main branch itself. After this the form goes on.
        /// Longest: 120.
        static func branchFirst(_ branch: String) -> String { tr("Git.branchFirst", "This session is on {1}. A pull request needs its own branch.", "\(branch)") }
        /// Where: instead of the form. When: the project is not on GitHub, or the program that
        /// talks to GitHub is missing or not signed in. Longest: 120.
        static var noGitHub: String { tr("Git.noGitHub", "Pull requests require a project on GitHub with the `gh` command installed and signed in.") }
        /// Where: instead of the form. When: there is no commit yet that main does not have.
        /// Longest: 80.
        static var nothingToAsk: String { tr("Git.nothingToAsk", "No new commits for a pull request yet.") }
        /// Where: plain words that put the form away. Longest: 14.
        static var notNow: String { tr("Git.notNow", "Cancel") }
    }

    // MARK: - What the app asked for the person

    /// A button such as "Fix them" makes Hypergravity write a message to the agent. In the
    /// conversation it is not a bubble like the person's own words but one quiet line, which opens
    /// to the whole message. Longest each: 50, names not counted.
    enum Asked {
        /// When: the button was "Fix them". The agent got the names of the failed checks and what
        /// they printed.
        static var fixChecks: String { tr("Asked.fixChecks", "Asked agent to fix failed checks") }
        // words: draft
        static func fixChecksAuto(round: Int, of total: Int) -> String {
            tr("Asked.fixChecksAuto", "Asked agent to fix failed checks, round {1} of {2}", "\(CountWords.number(round))", "\(CountWords.number(total))")
        }
        // words: draft
        static func fixChecksRound(_ round: Int) -> String {
            tr("Asked.fixChecksRound", "Asked agent to fix failed checks, round {1}", "\(CountWords.number(round))") // words: draft
        }
        /// Over the first message of a session in which one agent works for another. `agent` is "Claude Code".
        static func help(_ agent: String) -> String { tr("Asked.help", "{1} asked for help", agent) } // words: draft
        /// When: the button was "Sort it out". The agent got both versions of the lines. `branch` is
        /// usually "main".
        static func fixClash(_ branch: String) -> String { tr("Asked.fixClash", "Asked agent to resolve the clash with {1}", "\(branch)") }
        /// When: the button was "Continue" or "Try again", after the last run had ended too early.
        static var goOn: String { tr("Asked.goOn", "Asked agent to continue") }
        // words: draft
        static var handOver: String { tr("Asked.handOver", "Handed over to another agent") }
        static var afterLimit: String { tr("Asked.afterLimit", "Limit reached, handed over to another agent") } // words: draft
        // words: draft
        static var handOverClean: String { tr("Asked.handOverClean", "Started clean, kept agreed goal") }
        // words: draft
        static func handOver(to agent: String, step: String?, keptAttempts: Int) -> String {
            let place = step.flatMap { $0.isEmpty ? nil : tr("Asked.handOver.2", " at {1}", "\($0)") } ?? ""
            if keptAttempts > 0 {
                let tries = trPlural("CountWords.failed_attempt", keptAttempts, "{1} failed attempt", "{1} failed attempts", CountWords.number(keptAttempts))
                return tr("Asked.handOver.3", "Handed over to {1}{2}, kept goal and {3}", "\(agent)", "\(place)", "\(tries)") // words: draft
            }
            return tr("Asked.handOver.4", "Handed over to {1}{2}, kept agreed goal", "\(agent)", "\(place)") // words: draft
        }
        // words: draft
        static func handOverClean(to agent: String) -> String {
            tr("Asked.handOverClean.2", "Started clean with {1}, kept agreed goal", "\(agent)") // words: draft
        }
        /// When: another button of a newer helper, which this app does not know.
        static var something: String { tr("Asked.something", "Sent request to agent") }
        /// Where: VoiceOver only, as a hint on that line. Longest each: 60.
        static var opens: String { tr("Asked.opens", "Shows full message") }
        /// When: it is open.
        static var closes: String { tr("Asked.closes", "Hides full message") }
    }

    // MARK: - Who does the work

    /// Where somebody chooses an agent and its model.
    enum Chooser {
        static var hub: String { tr("Chooser.hub", "Search Hugging Face") }
        static var catalog: String { tr("Chooser.catalog", "Find compatible GGUF and MLX models by name or paste a Hugging Face link. Downloads go to this computer.") }
        static var phoneCatalog: String { tr("Chooser.phoneCatalog", "Search Hugging Face for GGUF and MLX models. Downloads go to the paired computer.") }
        /// Where: in the empty search field on top. Longest: 24.
        static var search: String { tr("Chooser.search", "Search models") }  // words: draft
        /// Where: first in the list of agents. Shows what was used last. Longest: 12.
        static var recent: String { tr("Chooser.recent", "Recent") }  // words: draft
        /// Where: above the models of an agent. How much of its plan is left. Longest: 14.
        static func left(_ percent: Int) -> String { tr("Chooser.left", "{1}% left", "\(CountWords.number(percent))") }  // words: draft
        static func borrowFrom(_ name: String) -> String { tr("Chooser.borrowFrom", "Models from {1}. Your session stays on your computer.", name) } // words: draft
        /// When: the agent has not said how much of its plan is used. Longest: 34.
        static var limitUnknown: String { tr("Chooser.limitUnknown", "Plan usage not reported") }  // words: draft
        /// Where: above the models on this Mac. `memory` is "26 GB". Longest without it: 24.
        static func roomForModels(_ memory: String) -> String { tr("Chooser.roomForModels", "{1} of memory for models", "\(memory)") }  // words: draft
        /// Where: beside a model on this Mac that is loaded. Longest: 14.
        static var inMemory: String { tr("Chooser.inMemory", "In memory") }  // words: draft
        /// The same, when other apps have to give memory back first and there is no room to say so. Longest: 10.
        static var tight: String { tr("Chooser.tight", "Tight fit") }  // words: draft
        /// Where: a line that opens to the models that can't run here. Longest: 34.
        static func tooLarge(_ count: Int) -> String { trPlural("Chooser.tooLarge", count, "{1} too large for your computer", "{1} too large for your computer", "\(CountWords.number(count))") }  // words: draft
        /// The same, when some of them have another reason. Longest: 34.
        static func notUsable(_ count: Int) -> String { trPlural("Chooser.notUsable", count, "{1} not ready to use", "{1} not ready to use", "\(CountWords.number(count))") }  // words: draft
        /// Where: beside "Default", the model an agent takes by itself. Longest without it: 12.
        static func rightNow(_ model: String) -> String { tr("Chooser.rightNow", "{1} right now", "\(model)") }  // words: draft
        /// The same place, for an agent that does not say which model it takes. Longest: 26.
        static var itsPick: String { tr("Chooser.itsPick", "The agent picks one") }  // words: draft
        /// Where: beside a model that is in use although its agent no longer names it. Longest: 24.
        static var notListed: String { tr("Chooser.notListed", "No longer listed") }  // words: draft
        /// Where: beside an agent that has a problem. A click shows what helps. Longest: 10.
        static var check: String { tr("Chooser.check", "Fix") }  // words: draft
        /// Where: a line below the agents that opens to those that could be installed. Longest: 16.
        static func more(_ count: Int) -> String { trPlural("Chooser.more", count, "{1} more", "{1} more", "\(CountWords.number(count))") }  // words: draft
        /// Where: before the level, and on the button for a model that only can think or not. Longest: 12.
        static var thinking: String { tr("Chooser.thinking", "Thinking") }  // words: draft
        /// Where: beside the line of levels. When: it stands at its left end and the model can work without thinking. Longest: 14.
        static var noThinking: String { tr("Chooser.noThinking", "No thinking") }  // words: draft
        /// Where: at the two ends of the line of levels. Longest: 9 each.
        static var faster: String { tr("Chooser.faster", "Faster") }  // words: draft
        static var deeper: String { tr("Chooser.deeper", "Deeper") }  // words: draft
        /// Where: a switch for the faster service of a plan, with its price beside it. Longest: 8.
        static var fast: String { tr("Chooser.fast", "Fast") }  // words: draft
        /// Where: beside the level, when several models are chosen for a comparison. Longest: 16.
        static var allOfThem: String { tr("Chooser.allOfThem", "All of them") }  // words: draft
        /// Where: beside "Default" among the models on this Mac, for a rule. Longest: 26.
        static var anyModel: String { tr("Chooser.anyModel", "Picked when it runs") }  // words: draft
        /// Where: beside "Use Claude Code", when a limit is used up. Leads to all others. Longest: 16.
        static var someoneElse: String { tr("Chooser.someoneElse", "Choose another") }  // words: draft
        /// Where: VoiceOver only, for the line of levels as a whole. Longest: 20.
        static var level: String { tr("Chooser.level", "Thinking level") }  // words: draft
    }

    // MARK: - The agents on the Mac

    /// The Mac Agents panel, for a group of up to three agents working together.
    enum AgentBoard {
        /// Where: headers above the roles. Longest each: 20.
        static var copies: String { tr("AgentBoard.copies", "Separate copies") }
        static var review: String { tr("AgentBoard.review", "Read-only review") }
        static var back: String { tr("AgentBoard.back", "Back to agents") }
        static var challenge: String { tr("AgentBoard.challenge", "Disagreement") }
        static var latest: String { tr("AgentBoard.latest", "Show latest") }
        static var editing: String { tr("AgentBoard.editing", "Can edit copy") }
        static func agent(_ number: Int) -> String { tr("AgentBoard.agent", "Agent {1}", String(number)) }
        static func earlier(_ count: Int) -> String { trPlural("AgentBoard.earlier", count, "Show {1} earlier message", "Show {1} earlier messages", CountWords.number(count)) }
        static func route(_ from: String, _ to: String) -> String { tr("AgentBoard.route", "{1} to {2}", from, to) }
        /// Where: the individual agent's reported usage. Counts are never estimates of cost.
        static func usage(_ input: Int, _ output: Int) -> String { tr("AgentBoard.usage", "{1} input tokens, {2} output tokens", input.formatted(), output.formatted()) }
    }

    /// Claude Code, Codex and Antigravity. They stand where one chooses who works, and in the
    /// settings of the Mac app. Someone who is signed in to them on the Mac is ready without a
    /// click. What is wrong and what helps comes from the Mac as a sentence.
    /// The panel beside a conversation with the agents that work for it.
    enum Helpers {
        static var reviewTogether: String { tr("Helpers.reviewTogether", "Review together") } // words: draft
        static var copies: String { tr("Helpers.copies", "Work in separate copies") } // words: draft
        static var planTeam: String { tr("Helpers.planTeam", "Assign tasks") } // words: draft
        static var inOrder: String { tr("Helpers.inOrder", "Test after implementation") } // words: draft
        static var notes: String { tr("Helpers.notes", "Team messages") } // words: draft
        static var changedFiles: String { tr("Helpers.changedFiles", "Changed files") } // words: draft
        static var peerReview: String { tr("Helpers.peerReview", "Peer review") } // words: draft
        static var response: String { tr("Helpers.response", "Response to review") } // words: draft
        static var overlap: String { tr("Helpers.overlap", "Edited by multiple agents") } // words: draft
        static var reviewCopy: String { tr("Helpers.reviewCopy", "Review combined copy") } // words: draft
        static func after(_ numbers: String) -> String { tr("Helpers.after", "After {1}", numbers) } // words: draft
        static func checked(_ count: Int, _ total: Int) -> String { tr("Helpers.reviewedCount", "{1} of {2} reviewed", String(count), String(total)) } // words: draft
        static var swap: String { tr("Helpers.swap", "Swap the first two agents") } // words: draft
        static var pickCopy: String { tr("Helpers.pickCopy", "Review this version") } // words: draft
        static var access: String { tr("Helpers.access", "Account and access") } // words: draft
        static var reader: String { tr("Helpers.reader", "Read only") } // words: draft
        static var writer: String { tr("Helpers.writer", "Editing a separate copy") } // words: draft
        static var selection: String { tr("Helpers.selection", "Requested and selected") } // words: draft
        static var metadata: String { tr("Helpers.metadata", "Reported by provider") } // words: draft
        static func usage(_ input: Int, _ output: Int) -> String { tr("Helpers.teamUsage", "{1} input tokens · {2} output tokens", input.formatted(), output.formatted()) } // words: draft
        static var agent: String { tr("Helpers.agent", "Agent") } // words: draft
        static var agents: String { tr("Helpers.agents", "Agents") } // words: draft
        static var local: String { tr("Helpers.local", "Local") } // words: draft
        static var swarm: String { tr("Helpers.swarm", "Swarm") } // words: draft
        static var interactive: String { tr("Helpers.interactive", "Interactive") } // words: draft
        static var task: String { tr("Helpers.task", "Task") } // words: draft
        static var activity: String { tr("Helpers.activity", "Activity") } // words: draft
        static var result: String { tr("Helpers.result", "Result") } // words: draft
        static var working: String { tr("Helpers.working", "Working…") } // words: draft
        static var you: String { tr("Helpers.you", "You") } // words: draft
        static var send: String { tr("Helpers.send", "Send") } // words: draft
        static var queue: String { tr("Helpers.queue", "Queue") } // words: draft
        static var openInMain: String { tr("Helpers.openInMain", "Open in main view") } // words: draft
        static var openInPanel: String { tr("Helpers.openInPanel", "Open in panel") } // words: draft
        static var chat: String { tr("Helpers.chat", "Message this agent…") } // words: draft
        static func message(_ name: String) -> String { tr("Helpers.message", "Message {1}…", name) } // words: draft
        static func askParent(_ name: String) -> String { tr("Helpers.askParent", "Ask parent session about {1}…", name) } // words: draft
        static func active(_ count: Int) -> String { tr("Helpers.active", "Agents, {1}", CountWords.number(count)) } // words: draft
        static func count(_ count: Int) -> String { trPlural("CountWords.agent", count, "{1} agent", "{1} agents", CountWords.number(count)) } // words: draft
        static func steps(_ count: Int) -> String { trPlural("CountWords.step", count, "{1} step", "{1} steps", CountWords.number(count)) }
        static func workers(_ count: Int) -> String { trPlural("CountWords.worker", count, "{1} agent", "{1} agents", CountWords.number(count)) } // words: draft
        static func followUps(_ count: Int) -> String { trPlural("CountWords.follow_up", count, "{1} follow-up", "{1} follow-ups", CountWords.number(count)) } // words: draft
        static func workingOf(_ working: Int, _ all: Int) -> String { tr("Helpers.workingOf", "{1} of {2} working", CountWords.number(working), CountWords.number(all)) } // words: draft
        static func workingTotal(_ working: Int, _ all: Int) -> String { tr("Helpers.workingTotal", "{1} working, {2} total", CountWords.number(working), CountWords.number(all)) } // words: draft
        static var starting: String { tr("Helpers.starting", "Starting") } // words: draft
        static var started: String { tr("Helpers.started", "Started") } // words: draft
        static var start: String { tr("Helpers.start", "start") } // words: draft
        static var stopping: String { tr("Helpers.stopping", "Stopping") } // words: draft
        static var stopped: String { tr("Helpers.stopped", "Stopped") } // words: draft
        static var stop: String { tr("Helpers.stop", "stop") } // words: draft
        static var switching: String { tr("Helpers.switching", "Switching") } // words: draft
        static var switched: String { tr("Helpers.switched", "Switched") } // words: draft
        static var switchTo: String { tr("Helpers.switch", "switch") } // words: draft
        static var checking: String { tr("Helpers.checking", "Checking") } // words: draft
        static var checked: String { tr("Helpers.checked", "Checked") } // words: draft
        static var check: String { tr("Helpers.check", "check") } // words: draft
        static var swarmStatus: String { tr("Helpers.swarmStatus", "swarm status") } // words: draft
        static func swarmWorker(_ name: String) -> String { tr("Helpers.swarmWorker", "swarm agent {1}", name) } // words: draft
        static func swarmWorkers(_ count: Int, _ name: String) -> String { tr("Helpers.swarmWorkers", "{1} {2} swarm agents", CountWords.number(count), name) } // words: draft
        static func toModel(_ model: String) -> String { tr("Helpers.toModel", " to {1}", model) } // words: draft
        static var needsAttention: String { tr("Helpers.needsAttention", "Needs your input") } // words: draft
        static var copyLastAnswer: String { tr("Helpers.copyLastAnswer", "Copy last answer") } // words: draft
        static func switchMode(_ mode: String) -> String { tr("Helpers.switchMode", "Switch mode to {1}", mode) } // words: draft
        static func switchAgent(_ name: String) -> String { tr("Helpers.switchAgent", "Switch to {1}", name) } // words: draft
    }

    enum Agents {
        static func versions(_ old: String, _ new: String) -> String { tr("Agents.versions", "{1} → {2}", old, new) }  // words: draft
        static var noUpdate: String { tr("Agents.noUpdate", "No update found") }  // words: draft
        static var checkUpdate: String { tr("Agents.checkUpdate", "Check for updates") }  // words: draft
        static var updateAgent: String { tr("Agents.updateAgent", "Update") }  // words: draft
        /// Where: the name of the page in the settings of the Mac app, and its title. Longest: 14.
        static var name: String { tr("Agents.name", "Agents") }
        /// Where: one or two sentences below that title. It has to say that these run on this Mac
        /// with the person's own account and plan, and that Hypergravity never sees a password.
        /// Longest: 200.
        static var note: String { tr("Agents.note", "Agents run on this computer using your own account and plan. Hypergravity never sees your password.") }

        /// Where: small, under the name of an agent. When: it is being looked for, which takes a
        /// second or two. Longest: 40.
        static var checking: String { tr("Agents.checking", "Checking status") }
        /// When: it is signed in and can work. Longest: 20.
        static var ready: String { tr("Agents.ready", "Ready") }
        /// The same, when its plan is known. `plan` is "Plus", "Pro 100" or "Max". Longest without
        /// it: 20.
        static func ready(_ plan: String) -> String { tr("Agents.ready.2", "Ready, {1}", "\(plan)") }
        /// Where: after that. When: the program is the one inside another app of its maker. `app`
        /// is "ChatGPT" or "Gemini". Longest without it: 24.
        static func inside(_ app: String) -> String { tr("Agents.inside", "from the {1} app", "\(app)") }

        /// Where: buttons of one agent, one of the following. Longest each: 18.
        /// When: nobody is signed in, and signing in is possible from this device. Opens the page
        /// of the maker.
        static var signIn: String { tr("Agents.signIn", "Sign in") }
        /// When: it has to be signed in or updated in Terminal. Copies the command that stands
        /// above the button.
        static var copyCommand: String { tr("Agents.copyCommand", "Copy command") }
        /// The same button and the one for the code, for two seconds after a click.
        static var copied: String { tr("Agents.copied", "Copied") }
        /// When: it is not installed. Opens the page of the maker.
        static var speedFast: String { tr("Agents.speedFast", "Fast speed") } // words: draft
        static var get: String { tr("Agents.get", "Open website") }
        /// When: someone is signing in right now. Ends that.
        static var cancel: String { tr("Agents.cancel", "Cancel") }
        /// When: signing in failed, and the reason stands above. Takes the reason away.
        static var dismiss: String { tr("Agents.dismiss", "Dismiss") }
        /// When: someone signs in on the iPhone, and a code stands above. Opens the page on which
        /// it has to be typed.
        static var openPage: String { tr("Agents.openPage", "Open sign-in page") }
        /// When: the same. Copies the code.
        static var copyCode: String { tr("Agents.copyCode", "Copy code") }
        /// Where: VoiceOver only, before the letters of that code. Longest: 20.
        static var code: String { tr("Agents.code", "Sign-in code") }
        /// Where: under the name of the agent, above "Cancel". When: someone is signing in on the
        /// other device, which shows the page or the code. Longest: 90.
        static func elsewhere(from device: AgentInfo.Device) -> String {
            device == .mac
                ? tr("Agents.elsewhere.mac", "Signing in on your iPhone. Finish there, or cancel and start here.")
                : tr("Agents.elsewhere.phone", "Signing in on your computer. Finish there, or cancel and start here.")
        }

        // words: draft
        /// Where: quiet link beside the Agents heading on This Mac. Longest: 18.
        static var manage: String { tr("Agents.manage", "Manage agents") }
        // words: draft
        /// Where: note below the Agents list on iPhone. Longest: 72.
        static var manageOnMac: String { tr("Agents.manageOnMac", "Manage accounts, endpoints, and external agents on your computer.") }

        // words: draft
        /// Where: button and sheet heading for adding a second account. Longest: 24.
        static var addAccount: String { tr("Agents.addAccount", "Add account") }
        static var addAnAgent: String { tr("Agents.addAnAgent", "Add an agent") } // words: draft
        static var shown: String { tr("Agents.shown", "Shown") } // words: draft
        static var hidden: String { tr("Agents.hidden", "Hidden") } // words: draft
        static func signInTo(_ name: String) -> String { tr("Agents.signInTo", "Sign in to {1}", "\(name)") } // words: draft
        // words: draft
        static var addAccountHeading: String { tr("Agents.addAccountHeading", "Add another account") }
        // words: draft
        /// Where: note in the Add account sheet. Longest: 100.
        static var addAccountNote: String { tr("Agents.addAccountNote", "Each account keeps its own sign-in folder. Hypergravity never reads your password or login.") }
        // words: draft
        /// Where: note when an agent cannot use a separate sign-in folder. Longest: 70.
        static var addAgain: String { tr("Agents.addAgain", "You can add it again later.") } // words: draft
        static var accountUnsupported: String { tr("Agents.accountUnsupported", "This agent doesn’t support separate sign-in folders yet.") }
        // words: draft
        /// Where: confirmation question before removing an account.
        static func removeAccountQuestion(_ displayName: String) -> String {
            tr("Agents.removeAccountQuestion", "Remove {1}? Sessions stay, and its sign-in folder stays on disk.", "\(displayName)")
        }
        // words: draft
        static var remove: String { tr("Agents.remove", "Remove") }

        // words: draft
        /// Where: section heading and button in Settings, Agents. Longest: 24.
        static var customACPHeading: String { tr("Agents.customACPHeading", "Run an agent program") }
        // words: draft
        static var addACP: String { tr("Agents.addACP", "Add agent program") }
        // words: draft
        /// Where: note in the Add ACP agent sheet. Longest: 90.
        static var acpProbeNote: String { tr("Agents.acpProbeNote", "Hypergravity runs the program once to verify ACP version 1 before saving it.") }
        // words: draft
        static var acpProbeFailed: String { tr("Agents.acpProbeFailed", "Couldn’t verify ACP version 1. Check the command path and try again.") }

        // words: draft
        /// Where: section heading and button in Settings, Agents. Longest: 24.
        static var customEndpointsHeading: String { tr("Agents.customEndpointsHeading", "Models by web address") }
        // words: draft
        static var addEndpoint: String { tr("Agents.addEndpoint", "Add model address") }
        // words: draft
        /// Where: standing text on an endpoint row. Longest: 24.
        static var endpointKeySaved: String { tr("Agents.endpointKeySaved", "Custom, key saved") }
        // words: draft
        static var endpointKeyMissing: String { tr("Agents.endpointKeyMissing", "Custom, key missing") }
        // words: draft
        /// Where: note in the Add endpoint sheet. Longest: 110.
        static var endpointKeyNote: String { tr("Agents.endpointKeyNote", "API keys stay in your computer’s Keychain. Hypergravity never shows, logs, or passes them to other agents.") }
        // words: draft
        /// Where: validation error for an insecure non-loopback endpoint URL. Longest: 70.
        static var endpointURLError: String { tr("Agents.endpointURLError", "Endpoint address must use https:// unless it’s on this computer.") }
        // words: draft
        static var testConnection: String { tr("Agents.testConnection", "Test connection") }
        // words: draft
        static var checkingConnection: String { tr("Agents.checkingConnection", "Checking connection") }
        // words: draft
        static func endpointTestFailed(_ reason: String) -> String {
            let cleaned = cleanedTestReason(reason)
            guard !cleaned.isEmpty else { return tr("Agents.endpointTestFailed", "Endpoint test failed. Key stays saved.") }
            return tr("Agents.endpointTestFailed.2", "Endpoint test failed: {1}. Key stays saved.", "\(cleaned)")
        }
        // words: draft
        static func endpointTestFailedNoKey(_ reason: String) -> String {
            let cleaned = cleanedTestReason(reason)
            guard !cleaned.isEmpty else { return tr("Agents.endpointTestFailedNoKey", "Endpoint test failed.") }
            return tr("Agents.endpointTestFailedNoKey.2", "Endpoint test failed: {1}.", "\(cleaned)")
        }
        private static func cleanedTestReason(_ reason: String) -> String {
            var cleaned = reason.trimmingCharacters(in: .whitespacesAndNewlines)
            if cleaned.hasSuffix("."), !cleaned.hasSuffix("..") {
                cleaned.removeLast()
                cleaned = cleaned.trimmingCharacters(in: .whitespacesAndNewlines)
            }
            return cleaned
        }
        // words: draft
        /// Where: confirmation question before removing a custom endpoint.
        static func removeEndpointQuestion(_ name: String) -> String {
            tr("Agents.removeEndpointQuestion", "Remove {1}? Its API key is removed from Keychain. Sessions stay.", "\(name)")
        }
        // words: draft
        static var emptyEndpointKey: String { tr("Agents.emptyEndpointKey", "Enter an API key, or leave the field unchanged to keep the saved key.") }

        // words: draft
        /// Where: section heading and notes for external MCP access in Settings, Agents.
        static var externalAgentsHeading: String { tr("Agents.externalAgentsHeading", "External agents") }
        // words: draft
        static var externalAgentsOff: String { tr("Agents.externalAgentsOff", "Let other agents use MCP to check for clashes, run checks, save checkpoints, ask questions, request merges, update widgets, and follow session events.") }
        // words: draft
        static var externalAgentsOn: String { tr("Agents.externalAgentsOn", "Accepting MCP requests on this computer using a separate access key. Merges always wait for your approval.") }
        // words: draft
        static var copySetup: String { tr("Agents.copySetup", "Copy setup") }
        // words: draft
        static var resetAccessKey: String { tr("Agents.resetAccessKey", "Reset access key") }

        // words: draft
        /// Where: note on an agent row when its installed version is older than recommended.
        static func outOfDate(name: String, version: String, command: String) -> String {
            tr("Agents.outOfDate", "{1} {2} is older than recommended. Run `{3}` in Terminal to update.", "\(name)", "\(version)", "\(command)")
        }

        // words: draft
        /// Where: folded sub-agent count under a parent step in the transcript.
        static func subAgentsSummary(agents: Int, steps: Int) -> String {
            trPlural("Agents.subAgentsSummary", agents, "{1} other agent, {2}", "{1} other agents, {2}", "\(CountWords.number(agents))", "\(trPlural("CountWords.step", steps, "{1} step", "{1} steps", CountWords.number(steps)))")
        }
        // words: draft
        static var subAgentStopped: String { tr("Agents.subAgentStopped", "Stopped with parent step") }

        // words: draft
        /// Where: worker picker search field and group headings above four choices.
        static var pickerSearch: String { tr("Agents.pickerSearch", "Search agents or models") }
        // words: draft
        static func pickerLocal(on device: AgentInfo.Device = .this) -> String {
            device == .mac ? tr("Agents.pickerLocal", "Models on this computer") : tr("Agents.pickerLocal.2", "Models on your computer")
        }
        // words: draft
        static var pickerAgents: String { tr("Agents.pickerAgents", "Agents") }
        // words: draft
        static var pickerEndpoints: String { tr("Agents.pickerEndpoints", "Models by web address") }
        // words: draft
        static var pickerNoMatch: String { tr("Agents.pickerNoMatch", "No matching agents or models.") }

        // words: draft
        /// Where: shown when management routes return 404 on an older helper.
        static var olderHelper: String { tr("Agents.olderHelper", "Update Hypergravity on your computer to manage accounts, endpoints, and external agents.") }
        // words: draft
        static var mcpOutsideProject: String { tr("Agents.mcpOutsideProject", "This folder isn’t one of your projects.") }
        // words: draft
        static func mcpMergeApproval(_ branch: String) -> String {
            tr("Agents.mcpMergeApproval", "Waiting to merge {1} for an external agent", "\(branch)")
        }
        // words: draft
        static var removeRunningBlock: String { tr("Agents.removeRunningBlock", "Stop the running session before removing this agent.") }

        // words: draft
        /// Where: compact state labels in MacScreen, AgentDetailSheet, and WorkerPicker. Longest: 20 each.
        static var notSignedIn: String { tr("Agents.notSignedIn", "Not signed in") }
        // words: draft
        static var notInstalled: String { tr("Agents.notInstalled", "Not installed") }
        // words: draft
        static var outOfDateLabel: String { tr("Agents.outOfDateLabel", "Out of date") }
        // words: draft
        static var unavailable: String { tr("Agents.unavailable", "Unavailable") }
        // words: draft
        /// Where: VoiceOver hint on an agent row in MacScreen. Longest: 40.
        static var detailHint: String { tr("Agents.detailHint", "Shows details and sign-in options") }
        // words: draft
        /// Where: shown in AgentDetailSheet if the agent is removed on the Mac while open.
        static var removedFromMac: String { tr("Agents.removedFromMac", "This agent is no longer on your computer.") }
        // words: draft
        /// Where: fact labels and headings in AgentDetailSheet. Longest: 24 each.
        static var accountField: String { tr("Agents.accountField", "Account") }
        // words: draft
        static var typeField: String { tr("Agents.typeField", "Type") }
        // words: draft
        static var customACPType: String { tr("Agents.customACPType", "Custom ACP agent") }
        // words: draft
        static var protocolField: String { tr("Agents.protocolField", "Protocol") }
        // words: draft
        static var hostField: String { tr("Agents.hostField", "Host") }
        // words: draft
        static var keyField: String { tr("Agents.keyField", "Key") }
        // words: draft
        static var keySaved: String { tr("Agents.keySaved", "Saved") }
        // words: draft
        static var keyMissing: String { tr("Agents.keyMissing", "Missing") }
        // words: draft
        /// Where: problem note for an API endpoint with no saved key and no helper detail.
        static var endpointKeyMissingNote: String { tr("Agents.endpointKeyMissingNote", "No API key is saved for this endpoint.") }
        // words: draft
        static var versionField: String { tr("Agents.versionField", "Version") }
        // words: draft
        static var planField: String { tr("Agents.planField", "Plan") }
        // words: draft
        static var foundInField: String { tr("Agents.foundInField", "Found in") }
        // words: draft
        static var usageHeading: String { tr("Agents.usageHeading", "Usage") }
        // words: draft
        static var modelsHeading: String { tr("Agents.modelsHeading", "Models") }

        struct Fact: Equatable, Identifiable, Sendable {
            let id: String
            let title: String
            let value: String
            var isMono = false
        }

        static func statusLabel(for agent: AgentInfo) -> String {
            switch agent.state {
            case .ready: return agent.standing ?? ready
            case .checking: return checking
            case .signedOut: return notSignedIn
            case .missing: return notInstalled
            case .tooOld: return outOfDateLabel
            case .problem: return agent.kind == .api && !agent.hasKey ? endpointKeyMissing : unavailable
            }
        }

        static func problemLine(for agent: AgentInfo) -> String? {
            guard agent.state != .ready else { return nil }
            let trimmedDetail = agent.detail?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if agent.kind == .api, !agent.hasKey, trimmedDetail.isEmpty {
                return endpointKeyMissingNote
            }
            return agent.problem
        }

        static func outOfDateNote(for agent: AgentInfo) -> String? {
            guard agent.state == .tooOld,
                  let version = agent.version?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !version.isEmpty,
                  let command = agent.updateCommand?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !command.isEmpty,
                  !(agent.detail ?? "").contains(command) else {
                return nil
            }
            return outOfDate(name: agent.displayName, version: version, command: command)
        }

        /// API endpoints have no phone sign-in flow or check-again button.
        static func showsSetup(for agent: AgentInfo) -> Bool {
            if agent.signIn != nil { return true }
            if agent.state == .ready || agent.state == .checking { return false }
            return agent.kind != .api
        }

        static func showsFilledSignIn(for agent: AgentInfo, on device: AgentInfo.Device = .this) -> Bool {
            guard showsSetup(for: agent) else { return false }
            if let signIn = agent.signIn {
                if !signIn.hasFailed,
                   signIn.on == device.rawValue,
                   signIn.code != nil,
                   let link = signIn.link,
                   URL(string: link)?.scheme == "https" {
                    return true
                }
                return signIn.hasFailed && agent.canSignIn(on: device)
            }
            return agent.canSignIn(on: device)
        }

        static func rowNote(for agent: AgentInfo, on device: AgentInfo.Device = .this) -> String? {
            if agent.kind == .api {
                let meta = [agent.endpointProtocol?.displayName, agent.baseURLHost]
                    .compactMap { $0 }
                    .joined(separator: ", ")
                if agent.state == .ready {
                    return meta.isEmpty ? nil : meta
                }
                if agent.signIn != nil,
                   let words = agent.signInWords(on: device)?.trimmingCharacters(in: .whitespacesAndNewlines),
                   !words.isEmpty {
                    let joined = SentenceWords.joined([meta.isEmpty ? nil : meta, words])
                    return joined.isEmpty ? nil : joined
                }
                let joined = SentenceWords.joined([meta.isEmpty ? nil : meta, problemLine(for: agent)])
                return joined.isEmpty ? nil : joined
            }
            if agent.state == .ready {
                return nil
            }
            if agent.state == .checking && agent.signIn == nil {
                return nil
            }
            if agent.signIn != nil,
               let words = agent.signInWords(on: device)?.trimmingCharacters(in: .whitespacesAndNewlines),
               !words.isEmpty {
                return words
            }
            return problemLine(for: agent)
        }

        static func detailFacts(for agent: AgentInfo) -> [Fact] {
            var facts: [Fact] = []
            switch agent.kind {
            case .account:
                if let label = agent.label {
                    facts.append(Fact(id: "account", title: accountField, value: label))
                }
            case .acp:
                facts.append(Fact(id: "type", title: typeField, value: customACPType))
            case .api:
                if let proto = agent.endpointProtocol {
                    facts.append(Fact(id: "protocol", title: protocolField, value: proto.displayName))
                }
                if let host = agent.baseURLHost {
                    facts.append(Fact(id: "host", title: hostField, value: host, isMono: true))
                }
                facts.append(Fact(id: "key", title: keyField, value: agent.hasKey ? keySaved : keyMissing))
            case .builtin:
                break
            }
            if let version = agent.version?.trimmingCharacters(in: .whitespacesAndNewlines), !version.isEmpty {
                facts.append(Fact(id: "version", title: versionField, value: version, isMono: true))
            }
            if let plan = agent.plan?.trimmingCharacters(in: .whitespacesAndNewlines), !plan.isEmpty {
                facts.append(Fact(id: "plan", title: planField, value: plan))
            }
            if let foundIn = agent.foundIn?.trimmingCharacters(in: .whitespacesAndNewlines), !foundIn.isEmpty {
                facts.append(Fact(id: "found_in", title: foundInField, value: foundIn))
            }
            return facts
        }

        static func footerNote(for agent: AgentInfo) -> String? {
            switch agent.kind {
            case .api: return endpointKeyNote
            case .acp: return nil
            case .builtin, .account: return agent.state == .ready ? AgentInfo.note(agent.displayName) : nil
            }
        }

        // words: draft
        /// Where: section heading in Settings, Agents. Longest: 20.
        static var installedAgentsHeading: String { tr("Agents.installedAgentsHeading", "Installed agents") }
        // words: draft
        static var accountMakerLabel: String { tr("Agents.accountMakerLabel", "Agent") }
        // words: draft
        static var accountLabelField: String { tr("Agents.accountLabelField", "Account name") }
        // words: draft
        static var accountLabelPlaceholder: String { tr("Agents.accountLabelPlaceholder", "Work") }
        // words: draft
        static var addingAccount: String { tr("Agents.addingAccount", "Adding account") }
        // words: draft
        static var acpNameField: String { tr("Agents.acpNameField", "Name") }
        // words: draft
        static var acpCommandField: String { tr("Agents.acpCommandField", "Command path") }
        // words: draft
        static var acpArgsField: String { tr("Agents.acpArgsField", "Arguments") }
        // words: draft
        static let acpArgsPlaceholder = "acp"
        // words: draft
        static var addingACP: String { tr("Agents.addingACP", "Checking program") }
        // words: draft
        static var endpointNameField: String { tr("Agents.endpointNameField", "Name") }
        // words: draft
        static let endpointNamePlaceholder = "OpenRouter"
        // words: draft
        static var endpointProtocolField: String { tr("Agents.endpointProtocolField", "Protocol") }
        // words: draft
        static var endpointURLField: String { tr("Agents.endpointURLField", "Address") }
        // words: draft
        static let endpointURLPlaceholder = "https://openrouter.ai/api/v1"
        // words: draft
        static var endpointModelField: String { tr("Agents.endpointModelField", "Default model") }
        // words: draft
        static let endpointModelPlaceholder = "anthropic/claude-sonnet-4"
        // words: draft
        static var endpointExtraModelsField: String { tr("Agents.endpointExtraModelsField", "More models") }
        // words: draft
        static var endpointExtraModelsPlaceholder: String { tr("Agents.endpointExtraModelsPlaceholder", "One model per line") }
        // words: draft
        static var endpointKeyField: String { tr("Agents.endpointKeyField", "API key") }
        // words: draft
        static var endpointKeyKeepPlaceholder: String { tr("Agents.endpointKeyKeepPlaceholder", "Leave empty to keep saved key") }
        // words: draft
        static var endpointKeyNewPlaceholder: String { tr("Agents.endpointKeyNewPlaceholder", "Enter API key") }
        // words: draft
        static var endpointClearKey: String { tr("Agents.endpointClearKey", "Remove saved key") }
        // words: draft
        static var endpointTestOK: String { tr("Agents.endpointTestOK", "Connection worked.") }
        // words: draft
        static func endpointTestOKModels(_ count: Int) -> String {
            trPlural("Agents.endpointTestOKModels", count, "Connection worked, {1} model found.", "Connection worked, {1} models found.", "\(CountWords.number(count))")
        }
        // words: draft
        static var editEndpoint: String { tr("Agents.editEndpoint", "Edit") }
        // words: draft
        static var editEndpointHeading: String { tr("Agents.editEndpointHeading", "Edit endpoint") }
        // words: draft
        static var save: String { tr("Agents.save", "Save") }
        // words: draft
        static var saving: String { tr("Agents.saving", "Saving") }
        // words: draft
        static var add: String { tr("Agents.add", "Add") }
        // words: draft
        static var externalAgentsOffState: String { tr("Agents.externalAgentsOffState", "Off") }
        // words: draft
        static func externalAgentsOnState(_ toolCount: Int) -> String {
            trPlural("Agents.externalAgentsOnState", toolCount, "On, {1} tool", "On, {1} tools", "\(CountWords.number(toolCount))")
        }
        // words: draft
        static func externalAgentsClients(_ count: Int) -> String {
            trPlural("CountWords.app_connected", count, "{1} app connected", "{1} apps connected", CountWords.number(count))
        }
        // words: draft
        static var externalAgentsResetTitle: String { tr("Agents.externalAgentsResetTitle", "Reset access key?") }
        // words: draft
        static var externalAgentsResetQuestion: String { tr("Agents.externalAgentsResetQuestion", "Reset the access key for external agents? Apps using the old key will need to reconnect.") }
        // words: draft
        static var externalAgentsResetDone: String { tr("Agents.externalAgentsResetDone", "Access key updated. Copy the setup again if needed.") }
        // words: draft
        static var externalAgentsUnloaded: String { tr("Agents.externalAgentsUnloaded", "Couldn’t load external agents.") } // words: draft
        static var externalAgentsNoSetup: String { tr("Agents.externalAgentsNoSetup", "Turn on external agents to copy the setup.") }
        // words: draft
        static var noCustomACPYet: String { tr("Agents.noCustomACPYet", "No custom ACP agents yet.") }
        // words: draft
        static var noCustomEndpointsYet: String { tr("Agents.noCustomEndpointsYet", "No custom endpoints yet.") }
        // words: draft
        static var accountLabelRequired: String { tr("Agents.accountLabelRequired", "Enter an account name.") }
        // words: draft
        static var acpNameRequired: String { tr("Agents.acpNameRequired", "Enter a name.") }
        // words: draft
        static var acpCommandRequired: String { tr("Agents.acpCommandRequired", "Enter a command path.") }
        // words: draft
        static var endpointNameRequired: String { tr("Agents.endpointNameRequired", "Enter a name.") }
        // words: draft
        static var endpointModelRequired: String { tr("Agents.endpointModelRequired", "Enter a default model.") }
        // words: draft
        static var endpointKeyRequired: String { tr("Agents.endpointKeyRequired", "Enter an API key.") }
        // words: draft
        static var pickerBack: String { tr("Agents.pickerBack", "All agents") }
        // words: draft
        static var pickerClearSearch: String { tr("Agents.pickerClearSearch", "Clear") }
        // words: draft
        static var notConnected: String { tr("Agents.notConnected", "Hypergravity is still starting. Try again in a moment.") }
        // words: draft
        static var tryAgain: String { tr("Agents.tryAgain", "Try again") }
        // words: draft
        static var mcpDisconnected: String { tr("Agents.mcpDisconnected", "Connect to Hypergravity on your computer to manage external agents.") }
    }

    // MARK: - An approval in the conversation

    enum Approval {
        /// Where: small, below a command that waits for a yes. When: macOS lets it write only in
        /// the folder of this work and in the places where build tools keep their files. `folder`
        /// is a path such as "~/Developer/relay-app". Longest without the folder: 60.
        static func stays(in folder: String?) -> String {
            folder.map { tr("Approval.stays", "Can only write inside {1} and build caches.", $0) } ?? tr("Approval.staysHere", "Can only write inside this folder and build caches.")
        }
        /// Where: the same place, in red. When: nothing holds it back. Longest: 60.
        static var anywhere: String { tr("Approval.anywhere", "This command can write anywhere on your computer.") }
        /// Where: the same place, in red. When: the command holds characters that cannot be seen,
        /// which could make it look like another command. Longest: 90.
        static var hidden: String { tr("Approval.hidden", "Command contains invisible characters. Review carefully before allowing.") }

        /// Where: plain words in the box. When: only the beginning is shown. Opens all of it.
        /// Longest: 30.
        static func all(_ lines: Int) -> String { tr("Approval.all", "Show all {1}", "\(CountWords.lines(lines))") }

        /// Where: plain words below the buttons where a change is shown in full. When: it asks
        /// before it changes a file. Says yes to this one and to every later change of files in
        /// this session. Commands are still asked for. Longest: 50.
        static var allChanges: String { tr("Approval.allChanges", "Allow all file changes in this session") }

        /// Where: plain words on the same page. Says no and ends the run. Longest: 20.
        static var stop: String { tr("Approval.stop", "Deny and stop") }

        /// Where: VoiceOver only, the name of the box in the conversation. Longest: 40.
        static var box: String { tr("Approval.box", "Approval request") }
    }

    // MARK: - Questions before something is gone

    /// Taking a model out of memory while a session works with it. Nobody is asked otherwise.
    enum Unload {
        /// Where: the title of the question. `sessions` work with it right now, one at least.
        /// Longest: 48.
        static func question(sessions: Int) -> String {
            sessions > 1 ? tr("Unload.question", "Unload while {1} sessions are working?", "\(CountWords.number(sessions))") : tr("Unload.question.2", "Unload while a session is working?")
        }
        /// Where: below it. Longest: 90.
        static func note(sessions: Int) -> String {
            sessions > 1 ? tr("Unload.note", "The sessions will stop until a model is loaded again.") : tr("Unload.note.2", "The session will stop until a model is loaded again.")
        }
        /// Where: the button in the list of models, and the one that answers the question. All
        /// that are loaded go at once. Longest each: 12.
        static func action(models: Int) -> String { models > 1 ? tr("Unload.action", "Unload all") : tr("Unload.action.2", "Unload") }
        /// When: it is under way.
        static var working: String { tr("Unload.working", "Unloading") }
    }

    /// Before a session is deleted.
    enum Delete {
        /// Where: below the question. `isInCopy`: the session has a folder of its own, a copy of
        /// the project, which goes too. Longest: 210.
        static func note(isWorking: Bool, isInCopy: Bool) -> String {
            (isWorking ? tr("Delete.note", "This stops the session and deletes the conversation on your computer and iPhone. ") : tr("Delete.note.2", "This deletes the conversation on your computer and iPhone. "))
                + (isInCopy ? tr("Delete.note.3", "The session’s copy of the project is deleted too, or kept on disk if it has changes that aren’t merged or committed elsewhere.")
                    : tr("Delete.note.4", "Files in the project won’t be changed or deleted."))
        }
    }

    // MARK: - Putting files back

    /// The question before files are put back to where they were before a message, and what comes
    /// after it. The same on both devices. The titles are at most 28 long.
    enum Restore {
        /// Where: the name of the page, and the title while it looks what would change.
        static var name: String { tr("Restore.name", "Restore files") }
        static var looking: String { tr("Restore.looking", "Checking changes since that message.") }
        /// When: files would change. The message follows below, then the files.
        static var question: String { tr("Restore.question", "Restore files?") }
        static var before: String { tr("Restore.before", "Restore to before this message:") }
        /// When: no file would change. The message follows below.
        static var nothing: String { tr("Restore.nothing", "Nothing to restore") }
        static var nothingNote: String { tr("Restore.nothingNote", "Files already match how they were before this message:") }
        static var working: String { tr("Restore.working", "Restoring files") }
        static var workingNote: String { tr("Restore.workingNote", "This takes a moment.") }
        static var done: String { tr("Restore.done", "Files restored") }
        static var partial: String { tr("Restore.partial", "Some files weren’t restored") } // words: draft
        static var doneNote: String { tr("Restore.doneNote", "Back to how they were before that message.") }
        static var undone: String { tr("Restore.undone", "Undone") }
        static var undoneNote: String { tr("Restore.undoneNote", "Files are back to how they were before you restored them.") }
        /// When: it did not work. What went wrong follows as a sentence of the Mac.
        static var couldNotLook: String { tr("Restore.couldNotLook", "Couldn’t check changes") }
        static var couldNotRestore: String { tr("Restore.couldNotRestore", "Couldn’t restore files") }
        static var couldNotUndo: String { tr("Restore.couldNotUndo", "Couldn’t undo") }
        /// Where: in place of a message that is only an image.
        static var image: String { tr("Restore.image", "Image") }
    }

    // MARK: - Pairing and tips

    enum Pairing {
        /// Where: on the pages where one pairs, in red. When: nothing answered at the addresses
        /// that were tried. `isOnline`: the phone has a network at all. `isNear`: it is on Wi-Fi.
        /// `hasRelay`: the code or the fields hold the relay, so it does not have to be near.
        /// Longest: 180.
        static func noAnswer(isOnline: Bool, isNear: Bool, hasRelay: Bool) -> String {
            if !isOnline {
                return hasRelay ? tr("Pairing.noAnswer", "Offline. Connect to the internet and try again.")
                    : tr("Pairing.noAnswer.2", "Offline. Connect to the same Wi-Fi as your computer and try again.")
            }
            if hasRelay {
                return tr("Pairing.noAnswer.3", "Couldn’t reach your computer directly or through the relay. Check that your computer is awake and online, and that Hypergravity is open.")
            }
            return isNear
                ? tr("Pairing.noAnswer.4", "Couldn’t reach your computer. Check that Hypergravity is open on your computer, both devices are on the same Wi-Fi, and Local Network is turned on in Settings.")
                : tr("Pairing.noAnswer.5", "Couldn’t reach your computer, and this QR code or link has no relay. Join your computer’s Wi-Fi and try again, or turn on “Relay” in Hypergravity Settings on your computer and scan the new QR code or paste the new link.")
        }
        /// Where: the same place. When: someone chose "Paste link" and has copied nothing. Longest: 120.
        // words: draft
        /// Where: large, beside the QR code in the pairing window on the Mac. Longest: 26.
        static var scan: String { tr("Pairing.scan", "Scan with your iPhone") }
        // words: draft
        /// Where: below it. Longest: 170.
        static var scanNote: String { tr("Pairing.scanNote", "Open Hypergravity on your iPhone and scan this QR code. Anyone with this QR code can access this computer’s sessions, so keep it private.") }
        // words: draft
        /// Where: in place of the QR code, for a moment. Longest: 24.
        static var creatingCode: String { tr("Pairing.creatingCode", "Creating QR code") }
        // words: draft
        /// Where: before the choice "View only", "Answer" or "Everything". Longest: 28.
        static var phoneAccess: String { tr("Pairing.phoneAccess", "Access for this iPhone") }
        // words: draft
        /// Where: the same place, for another computer. Longest: 26.
        static var macAccess: String { tr("Pairing.macAccess", "Computer access") } // words: draft
        // words: draft
        /// Where: a quiet button in the pairing window, and its title then. Longest: 24.
        static var anotherMac: String { tr("Pairing.anotherMac", "Pair a computer") } // words: draft
        // words: draft
        /// Where: a quiet button that leads back to the QR code. Longest: 24.
        static var phone: String { tr("Pairing.phone", "Pair an iPhone") }
        // words: draft
        /// Where: large in the pairing window, once the other computer is in. Longest: 26.
        static var macConnected: String { tr("Pairing.macConnected", "Computer connected") } // words: draft
        static var nothingToPaste: String { tr("Pairing.nothingToPaste", "Nothing to paste. Copy the pairing link in Hypergravity on your computer first.") }
        static func computerLimitReached(_ max: Int) -> String { tr("Pairing.computerLimitReached", "You can pair up to {1} computers. Unpair one in Connection first.", CountWords.number(max)) } // words: draft
        static var addComputer: String { tr("Pairing.addComputer", "Add a computer") } // words: draft
        static var switchComputer: String { tr("Pairing.switchComputer", "Switch computer") } // words: draft
        static var computersHeading: String { tr("Pairing.computersHeading", "Computers") } // words: draft
        static func computersCount(_ count: Int, _ max: Int) -> String { tr("Pairing.computersCount", "{1} of {2} paired", CountWords.number(count), CountWords.number(max)) } // words: draft
        static var activeComputer: String { tr("Pairing.activeComputer", "Active") } // words: draft
        static func unpairComputer(_ name: String) -> String { tr("Pairing.unpairComputer", "Unpair {1}", name) } // words: draft
        static var pcKind: String { tr("Pairing.pcKind", "PC") } // words: draft
        static var computerKind: String { tr("Pairing.computerKind", "computer") } // words: draft
        static var windowsKind: String { tr("Pairing.windowsKind", "Windows") } // words: draft
        static var linuxKind: String { tr("Pairing.linuxKind", "Linux") } // words: draft
        static var noAnswerDirectOrRelay: String { tr("Pairing.noAnswerDirectOrRelay", "Couldn’t reach this computer on Wi-Fi or through the relay. Check that Hypergravity is open, the computer is online, and its firewall allows connections.") } // words: draft
    }

    enum Hardware {
        static var heading: String { tr("Hardware.heading", "Hardware") } // words: draft
        static var gpu: String { tr("Hardware.gpu", "GPU") } // words: draft
        static var vram: String { tr("Hardware.vram", "VRAM") } // words: draft
        static var memory: String { tr("Hardware.memory", "RAM") } // words: draft
        static var unifiedMemory: String { tr("Hardware.unifiedMemory", "Unified memory") } // words: draft
        static var system: String { tr("Hardware.system", "System") } // words: draft
        static func vramFree(_ free: String, _ total: String) -> String { tr("Hardware.vramFree", "{1} of {2} VRAM free", free, total) } // words: draft
        static func vramTotal(_ total: String) -> String { tr("Hardware.vramTotal", "{1} VRAM", total) } // words: draft
        static func ramFree(_ free: String, _ total: String) -> String { tr("Hardware.ramFree", "{1} of {2} RAM free", free, total) } // words: draft
        static func unifiedFree(_ free: String, _ total: String) -> String { tr("Hardware.unifiedFree", "{1} of {2} unified memory free", free, total) } // words: draft
        static func ramTotal(_ total: String) -> String { tr("Hardware.ramTotal", "{1} RAM", total) } // words: draft
    }

    enum Relay {
        /// Where: in the settings of the Mac app, below the switch for the relay. When: it was
        /// turned on or the page was opened a few seconds ago, and it is not connected yet.
        /// Longest: 60.
        static var connecting: String { tr("Relay.connecting", "Connecting to the relay") }
        static var connected: String { tr("Relay.connected", "Relay connected.") }
        /// When: the same, for longer.
        static var noAnswer: String { tr("Relay.noAnswer", "Relay isn’t responding. Hypergravity retries automatically.") }
        /// Where: on the page Connection on the iPhone, below the ways to the Mac. `ways` says how
        /// many are set up, the relay is one of them. With only one there is nothing to switch.
        static func ways(_ ways: Int) -> String {
            if ways > 2 {
                return tr("Relay.routes", "Hypergravity switches between routes automatically. The relay forwards encrypted messages and can’t read them.")
            }
            if ways == 2 {
                return tr("Relay.both", "Hypergravity switches between both automatically. The relay forwards encrypted messages and can’t read them.")
            }
            return tr("Relay.only", "The relay forwards encrypted messages and can’t read them.")
        }
    }

    enum Tip {
        /// Where: above the button that tips. When: the App Store answered and has no tips.
        /// Longest: 100.
        static var notAvailable: String { tr("Tip.notAvailable", "Tips aren’t available from the App Store right now.") }
        /// When: the App Store did not answer.
        static var noStore: String { tr("Tip.noStore", "Couldn’t reach the App Store. Check your connection and try again.") }
        static var tryAgain: String { tr("Tip.tryAgain", "Try again") }
        /// Where: the same place, in red. When: the App Store took the money, but the phone could
        /// not note it. The app does that by itself at its next start. Nobody should pay twice.
        /// Longest: 140.
        static var notNoted: String { tr("Tip.notNoted", "Your tip went through, so don’t tip again. Hypergravity couldn’t record it yet and will try again next time you open the app.") }
    }

    // MARK: - Files

    /// The page with the names and values of a project, for the most part keys.
    enum Env {
        /// Where: below "Env", the first row above the files on the iPhone. Longest: 36.
        static var whatItIs: String { tr("Env.whatItIs", "Keys and settings from .env") }
        /// Where: in the question of the system for the face or the code of the iPhone. When: somebody
        /// wants to see or copy a hidden value. Longest: 50.
        static var faceReason: String { tr("Env.faceReason", "View or copy hidden values in .env") }
        /// Where: a notice. When: this iPhone has neither Face ID nor a code. Longest: 70.
        static var noPasscode: String { tr("Env.noPasscode", "Set a passcode on this iPhone to view or copy values here.") }
        /// Where: a tab beside "Files", and the title of the page. Longest: 6.
        static var title: String { tr("Env.title", "Env") }
        /// Where: the list of commands with their keys. Longest: 40.
        static var command: String { tr("Env.command", "Show or hide .env") }
        /// Where: a button above the rows. When: always. It opens the file as it is. Longest: 10.
        static var asText: String { tr("Env.asText", "As text") }
        /// Where: the field of a name nobody has set. When: the example or the code has the name. Longest: 12.
        static var missing: String { tr("Env.missing", "Missing") }
        /// Where: in place of a value. When: the name is there and nothing stands after it. Longest: 8.
        static var empty: String { tr("Env.empty", "Empty") }
        /// Where: a field, before anything is typed. When: the cursor is in it, and the old value stays
        /// hidden. Longest: 12.
        static var newValue: String { tr("Env.newValue", "New value") }
        /// Where: the last row of a file, below the names. When: always. One can type a name there.
        /// Longest: 12.
        static var newName: String { tr("Env.newName", "New key") }
        /// Where: beside that, where the value will stand. When: no name is typed yet. True: many lines
        /// with names and values can be pasted there at once. Longest: 20.
        static var orLines: String { tr("Env.orLines", "or paste .env lines") }
        /// Where: a small heading above closed rows, each with the path of a file. When: the folder of the
        /// session isn't a project itself but holds some, and they have files of their own. Longest: 34.
        static var ofProjects: String { tr("Env.ofProjects", "Project .env files in this folder") }
        /// Where: beside "As text", above the rows. When: names have no value yet. Longest: 14.
        static func missing(_ count: Int) -> String { tr("Env.missing.2", "{1} missing", "\(count)") }
        /// Where: the quiet word beside the name of the file. When: a value was saved in the project,
        /// and copies of sessions got it too. Longest: 26.
        static func savedToo(_ copies: Int) -> String { trPlural("Env.savedToo", copies, "Saved, also in {1} copy", "Saved, also in {1} copies", "\(copies)") }
        /// Where: below that row. When: what was typed can't be a name. Longest: 44.
        static var wrongName: String { tr("Env.wrongName", "Letters, digits, and _. No leading digit.") }
        /// Where: below a missing name, a link to that line. When: we found where it stands. Longest: 44.
        static func reason(_ file: String, _ why: MissingName.Reason) -> String { why == .code ? tr("Env.reason", "{1} reads it", "\(file)") : tr("Env.reason.2", "In {1}", "\(file)") }
        /// Where: a button beside that. When: the project, or the copy of a session, has a value for the
        /// name. A click takes it from there. Longest: 24.
        static var takeFromProject: String { tr("Env.takeFromProject", "Use project value") }
        static var takeFromCopy: String { tr("Env.takeFromCopy", "Use copy’s value") }
        /// Where: below all rows. When: always. True: a program needs its keys, so it can read them, also
        /// when an agent starts it. The agent itself gets only names. Longest: 120.
        static var programs: String { tr("Env.programs", "Agents see keys, not values. Programs an agent runs can still read this file.") }
        /// Where: below a name. When: it sounds secret, and a build puts names like it into the website. Longest: 60.
        static var isPublic: String { tr("Env.isPublic", "Exposed to every browser that opens the site.") }
        /// Where: below a name such as PATH or NODE_OPTIONS. Longest: 50.
        static var risky: String { tr("Env.risky", "Changes how programs start.") }
        /// Where: below a name. When: its value has a character that nobody sees, most often from the
        /// page it was copied from. Longest: 60.
        static var unseen: String { tr("Env.unseen", "Contains an invisible character. Re-enter the value.") }
        /// Where: below a name. When: it stands more than once in the file. True: the last one counts. Longest: 48.
        static var twice: String { tr("Env.twice", "Listed more than once. The last value counts.") }
        /// Where: below a name. When: copies of sessions have another value. Longest: 48.
        static func differs(_ count: Int) -> String { trPlural("Env.differs", count, "Different value in {1} copy", "Different value in {1} copies", "\(count)") }
        /// Where: below a name. When: this is the copy of a session, and the project has another value. Longest: 44.
        static var projectDiffers: String { tr("Env.projectDiffers", "Different value in project") }
        /// Where: the buttons beside these two. The first brings that value here, the second takes the
        /// one from here to the project and into all copies. Longest: 22.
        static var takeIt: String { tr("Env.takeIt", "Use that value") }
        static var everywhere: String { tr("Env.everywhere", "Use this everywhere") }
        /// Where: above the rows. When: Git doesn’t have the file yet, and the rules of the project want
        /// it in there. Longest: 80.
        static var goesToGit: String { tr("Env.goesToGit", "This file isn’t ignored by Git. The next commit will include its values.") }
        /// Where: above the rows. When: Git already has this file. True: whoever has the repository can
        /// read the values, also after they are taken out. Longest: 110.
        static var inGit: String { tr("Env.inGit", "This file is in Git. Anyone with the Git history can read its values, even if removed. Replace any secrets.") }
        /// Where: in place of the rows. When: there is an example and no .env yet. Longest: 24.
        static var none: String { tr("Env.none", "No .env yet") }
        /// Where: below that. Longest: 60.
        static func fromExample(_ file: String) -> String { tr("Env.fromExample", "{1} has the keys this project needs.", "\(file)") }
        /// Where: the button below that. When: one click copies the example. Longest: 14.
        static var make: String { tr("Env.make", "Create .env") }
        /// Where: a notice. When: what was pasted, or added, has another value for names that are there.
        /// All the others are saved already. Longest: 90.
        static func replace(_ names: [String], risky: [String]) -> String {
            let there = names.count == 1 ? tr("Env.replace", "{1} already has a value.", "\(names[0])") : tr("Env.replace.2", "{1} keys already have values: {2}.", "\(names.count)", "\(names.formatted(.list(type: .and).locale(AppLanguage.locale)))")
            let new = trPlural("Env.replace.3", risky.count, "{1} changes how programs start.", "{1} change how programs start.", "\(risky.formatted(.list(type: .and).locale(AppLanguage.locale)))")
            return [names.isEmpty ? nil : there, risky.isEmpty ? nil : new].compactMap(\.self).joined(separator: " ")
        }
        /// Where: the two buttons of that notice. Longest: 14.
        static var replaceButton: String { tr("Env.replaceButton", "Replace") }
        static func keepOld(_ count: Int) -> String { count == 1 ? tr("Env.keepOld", "Keep existing") : tr("Env.keepOld.2", "Keep existing") }
        /// Where: the two buttons in place of those. When: the names are new, and only change how
        /// programs start. Longest: 12.
        static var addButton: String { tr("Env.addButton", "Add") }
        static var leaveOut: String { tr("Env.leaveOut", "Skip") }
        /// VoiceOver: the button "Undo" beside "Saved". When: a value was changed, or a name taken out.
        static func undo(_ name: String) -> String { tr("Env.undo", "Undo change to {1}", "\(name)") }
        /// Where: a notice. When: pasted text had no line with a name and a value, or nothing new. Longest: 60.
        static var nothingToPaste: String { tr("Env.nothingToPaste", "No new KEY=value lines found.") }
        /// Where: the menu of a row. Longest: 14.
        static var copyName: String { tr("Env.copyName", "Copy name") }
        static var remove: String { tr("Env.remove", "Remove") }
        /// Where: a line below the rows. When: values changed or went away while an agent worked, and the
        /// old ones are kept. Longest: 70.
        static func changed(_ names: [String], _ who: String?, isGone: Bool) -> String {
            if isGone { return who.map { tr("Env.changed", "{1} deleted .env", "\($0)") } ?? tr("Env.changed.2", ".env was deleted") }
            if names.count == 1 { return who.map { tr("Env.changed.3", "{1} changed {2}", "\($0)", "\(names[0])") } ?? tr("Env.changed.4", "{1} changed", "\(names[0])") }
            return who.map { tr("Env.changed.5", "{1} changed {2} values: {3}", "\($0)", "\(names.count)", "\(names.formatted(.list(type: .and).locale(AppLanguage.locale)))") } ?? tr("Env.changed.6", "{1} values changed: {2}", "\(names.count)", "\(names.formatted(.list(type: .and).locale(AppLanguage.locale)))")
        }
        /// Where: the button beside that. When: the old values are written back. Longest: 14.
        static var restore: String { tr("Env.restore", "Restore") }
        /// Where: below the rows. When: a line is no name with a value, and no comment. Longest: 50.
        static func oddLine(_ line: Int) -> String { tr("Env.oddLine", "Line {1} isn’t in KEY=value format.", "\(line)") }
        /// Where: a file that has keys and isn’t a list of names, such as server.pem. Longest: 60.
        static var secretFile: String { tr("Env.secretFile", "Hidden by default because this file contains keys.") }
        /// Where: the button below that. Longest: 12.
        static var showText: String { tr("Env.showText", "Show file") }

        // MARK: Only spoken

        /// VoiceOver: the field with the value of a name.
        static func value(of name: String) -> String { tr("Env.value", "Value of {1}", "\(name)") }
        /// VoiceOver: what the field says while the value is hidden.
        static var hidden: String { tr("Env.hidden", "Hidden") }
        /// VoiceOver, and the help of the signs beside a value.
        static func show(_ name: String) -> String { tr("Env.show", "Show {1}", "\(name)") }
        static func hide(_ name: String) -> String { tr("Env.hide", "Hide {1}", "\(name)") }
        static func copy(_ name: String) -> String { tr("Env.copy", "Copy {1} value", "\(name)") }

        // MARK: A key in a message

        // words: draft
        /// Where: above the message box. When: the text that is not sent yet has something that looks like
        /// a key. `shown` is its first four letters and "…". Longest: 40.
        static func keyInMessage(_ shown: String, isStopped: Bool = false) -> String {
            isStopped ? tr("Env.keyInMessage", "Not sent yet. Key: {1}", "\(shown)") : tr("Env.keyInMessage.2", "{1} looks like a key.", "\(shown)")
        }
        // words: draft
        /// Where: above the message box. When: the key's name already has another value in the file.
        /// Longest: 44.
        static func keyTaken(_ name: String, isStopped: Bool = false) -> String {
            isStopped ? tr("Env.keyTaken", "Not sent yet. {1} exists.", "\(name)") : tr("Env.keyTaken.2", "{1} already exists.", "\(name)")
        }
        /// Where: the button beside that. When: a click writes the value into the file under this name and
        /// leaves only the name in the message. Moving never sends the message. Longest: 40.
        static func moveTo(_ file: String, as name: String) -> String { tr("Env.moveTo", "Move to {1} as {2}", "\(file)", "\(name)") }
        /// Where: the other button beside it. When: it is no key, or one wants to send it. Longest: 14.
        static var leaveIt: String { tr("Env.leaveIt", "Keep as is") }
        /// Where: in place of that. When: Return was pressed, and the message waits because of the key. Longest: 14.
        static var sendAnyway: String { tr("Env.sendAnyway", "Send anyway") }
        /// Where: a button beside "Replace". When: the name has another value already. It keeps both. Longest: 30.
        static func addAs(_ name: String) -> String { tr("Env.addAs", "Add as {1}", "\(name)") }

        // MARK: An agent asks for one

        /// Where: the title of a card. When: an agent needs a value that is not there. Longest: 60.
        static func needs(_ who: String, _ name: String) -> String { tr("Env.needs", "{1} needs {2}", "\(who)", "\(name)") }
        /// When: we don’t know which one it is.
        static var someAgent: String { tr("Env.someAgent", "The agent") }
        /// Where: the empty field of that card. When: the name is not in the file yet. Longest: 10.
        static var value: String { tr("Env.value.2", "Value") }
        /// Where: below the field of that card. True: the value goes into the file, and the agent only hears
        /// that it is there. Longest: 90.
        static func goesInto(_ file: String, _ who: String) -> String { tr("Env.goesInto", "Saves to {1}. {2} only sees that it’s set, not the value.", "\(file)", "\(who)") }
        /// Where: the filled button of that card. Longest: 10.
        static var save: String { tr("Env.save", "Save") }
        /// Where: the other button. When: the work goes on without it. Longest: 14.
        static var without: String { tr("Env.without", "Skip") }
    }

    // MARK: Files that a conversation has made

    enum Made {
        // words: draft
        /// Where: under the name of each file at the end of a conversation without a project. Longest: 12 each.
        static var document: String { tr("Made.document", "Document") }
        static var table: String { tr("Made.table", "Table") } // words: draft
        static var slides: String { tr("Made.slides", "Slides") } // words: draft
        static var pdf: String { tr("Made.pdf", "PDF") } // words: draft
        static var picture: String { tr("Made.picture", "Picture") } // words: draft
        static var page: String { tr("Made.page", "Web page") } // words: draft
        static var audio: String { tr("Made.audio", "Audio") } // words: draft
        static var video: String { tr("Made.video", "Video") } // words: draft
        static var archive: String { tr("Made.archive", "Archive") } // words: draft
        static var folder: String { tr("Made.folder", "Folder") } // words: draft
        static var file: String { tr("Made.file", "File") } // words: draft
        /// "Table, 24 KB"
        static func about(_ kind: String, _ size: String) -> String { tr("Made.about", "{1}, {2}", kind, size) } // words: draft
        // words: draft
        /// Where: last line below the files of a conversation, opens all of them. Longest: 24.
        static func others(_ count: Int) -> String { trPlural("Made.others", count, "{1} more file", "{1} more files", CountWords.number(count)) }
        // words: draft
        /// Where: button beside a file on the Mac, opens it in the app that is set for it. Longest: 8.
        static var open: String { tr("Made.open", "Open") }
        // words: draft
        /// Where: VoiceOver label of the share button beside a file, and in the head of its page. Longest name of a file.
        static func share(_ name: String) -> String { tr("Made.share", "Share {1}", name) }
        // words: draft
        /// Where: iPhone, while a file comes from the Mac before it can be shared. Longest: 32.
        static func getting(_ done: String) -> String { tr("Made.getting", "Downloading from your computer, {1}", done) }
        // words: draft
        /// Where: button in the folder menu of a conversation without a project, on the Mac and the iPhone. Longest: 24.
        static var makeProject: String { tr("Made.makeProject", "Make this a project") }
        // words: draft
        /// Where: note under that button on the iPhone. Longest: 70.
        static var makeProjectNote: String { tr("Made.makeProjectNote", "Keeps this conversation and its files where they are.") }
        // words: draft
        /// Where: under the path of such a folder. When: nothing has been made in it. Longest: 40.
        static var notYet: String { tr("Made.notYet", "Created with the first file") }
    }

    /// A document that goes along with a message: a small chip in the message box, and in the message itself.
    enum Given {
        // words: draft
        /// Where: under its name, while it is sent to the Mac. {1} is "40%", {2} the whole size. Longest: 24.
        static func sending(_ part: String, of size: String) -> String { tr("Given.sending", "{1} of {2}", part, size) }
        // words: draft
        /// Where: the same line. When: keys or passwords in it were left out, and the agent gets a copy without them.
        /// {1} is "Document, 12 KB". Longest without it: 16.
        static func hidden(_ about: String) -> String { tr("Given.hidden", "{1}, secrets hidden", about) }
        // words: draft
        /// Where: the same line, in red. When: it can’t be sent. Why stands below. Longest: 16.
        static var failed: String { tr("Given.failed", "Not sent") }
        // words: draft
        /// Where: below the documents. When: the app can’t open the file, or it is gone. Longest without the name: 40.
        static func cantRead(_ name: String) -> String { tr("Given.cantRead", "Couldn’t open {1}. Choose it again.", name) }
        // words: draft
        /// Where: the line for problems. When: the connection was gone for a minute, and the message is still in the box.
        /// Longest without the name: 60.
        static func notSent(_ name: String) -> String { tr("Given.notSent", "Couldn’t send {1} to your computer. Try sending again.", name) }
        // words: draft
        /// Where: under the box. When: more documents were chosen than one message takes. Longest: 50.
        static func most(_ count: Int) -> String { tr("Given.most", "A message can include at most {1} files.", CountWords.number(count)) }
        // words: draft
        /// Where: VoiceOver and under the pointer, for the small x beside a document. Longest without the name: 12.
        static func remove(_ name: String) -> String { tr("Given.remove", "Remove {1}", name) }
        // words: draft
        /// Where: iPhone, VoiceOver only, for the paper clip in the box. It opens the three choices below. Longest: 30.
        static var add: String { tr("Given.add", "Add photos or files") }
        // words: draft
        /// Where: iPhone, the menu behind the paper clip: the photo library, the camera, and the Files app. Longest: 16 each.
        static var photos: String { tr("Given.photos", "Photos") }
        static var camera: String { tr("Given.camera", "Camera") } // words: draft
        static var files: String { tr("Given.files", "Files") } // words: draft
        // words: draft
        /// Where: iPhone, above the box. When: “Camera” was chosen, but iOS doesn’t let the app use it. Longest: 90.
        static var cameraOff: String { tr("Given.cameraOff", "Camera access is off for Hypergravity. Turn it on in Settings.") }
    }

    /// The page for a file that one can type in, the list of files, and finding in them. A file
    /// saves by itself a moment after the last letter. An agent can write into it at the same time.
    enum Files {
        /// Where: the page with all files, on the iPhone. Longest: 10.
        static var title: String { tr("Files.title", "Files") }
        /// Where: a button at the top of a file on the iPhone. When: one only reads yet. Longest: 6.
        static var edit: String { tr("Files.edit", "Edit") }
        /// Where: the same button, and one above the keyboard. When: one types. Longest: 6.
        static var done: String { tr("Files.done", "Done") }
        /// Where: a key above the keyboard of the iPhone. Longest: 4.
        static var tab: String { tr("Files.tab", "Tab") }
        /// VoiceOver: a key above the keyboard of the iPhone.
        static var redo: String { tr("Files.redo", "Redo") }
        /// Where: the empty field above the files on the iPhone. True: it finds names of files, and lines in them. Longest: 32.
        static var searchBoth: String { tr("Files.searchBoth", "Find files or text") }
        /// VoiceOver: a folder in the list.
        static var isOpen: String { tr("Files.isOpen", "Open") }
        /// VoiceOver: a folder in the list.
        static var isClosed: String { tr("Files.isClosed", "Closed") }
        /// Where: small and quiet, at the right of the file's name. When: all that was typed is on
        /// the disk. It stands there most of the time. Longest: 14.
        static var saved: String { tr("Files.saved", "Saved") }
        /// When: something was typed, and it is written a moment later. Longest: 14.
        static var saving: String { tr("Files.saving", "Saving") }
        /// When: it could not be written, in red. The reason stands below. Longest: 14.
        static var notSaved: String { tr("Files.notSaved", "Not saved") }
        /// When: the file belongs to no project, so it is only written with Command S. Longest: 14.
        static var edited: String { tr("Files.edited", "Unsaved") }
        /// Where: a button. When: the same. Longest: 10.
        static var save: String { tr("Files.save", "Save") }
        /// Where: a button beside the reason. When: writing or reading failed. Longest: 14.
        static var tryAgain: String { tr("Files.tryAgain", "Try again") }

        /// Where: small, below the name of the file: the folder it is in, and whether that is the
        /// session's own copy or the folder of the project itself. `folder` is empty at the top.
        /// Longest without the folder: 28.
        static func place(_ folder: String, isInCopy: Bool) -> String {
            let words = isInCopy ? tr("Files.place", "in this session’s copy") : tr("Files.place.2", "in the project folder")
            return folder.isEmpty ? words.prefix(1).uppercased() + words.dropFirst() : tr("Files.place.3", "{1}, {2}", "\(folder)", "\(words)")
        }
        /// When: the file belongs to no project. Longest without the folder: 24.
        static func alone(_ folder: String) -> String { tr("Files.alone", "{1}, not in a project", "\(folder)") }

        /// Where: read aloud for the arrow before the name. It leads to the list. Longest: 30.
        static var back: String { tr("Files.back", "All files") }
        /// Where: read aloud for the three dots at the right, and shown by the pointer. Longest: 30.
        static var more: String { tr("Files.more", "File actions") }
        /// Where: entries of that menu. Longest each: 30.
        static var ownWindow: String { tr("Files.ownWindow", "Open in separate window") }
        static func openIn(_ app: String) -> String { tr("Files.openIn", "Open in {1}", "\(app)") }
        static var openOutside: String { tr("Files.openOutside", "Open in default app") }
        static var showInFinder: String { tr("Files.showInFinder", "Show in Finder") }
        static var copyPath: String { tr("Files.copyPath", "Copy path") }
        static var rename: String { tr("Files.rename", "Rename") }
        static var renameOne: String { tr("Files.renameOne", "Rename…") }
        static var toTrash: String { tr("Files.toTrash", "Move to Trash") }
        static var newFile: String { tr("Files.newFile", "New file") }
        static var make: String { tr("Files.make", "Create") }
        static var cancel: String { tr("Files.cancel", "Cancel") }
        static var newFolder: String { tr("Files.newFolder", "New folder") }
        static var undo: String { tr("Files.undo", "Undo") }

        /// Where: in place of the text. When: it is being read, longer than a moment. Longest: 40.
        static var opening: String { tr("Files.opening", "Opening file") }
        /// Where: a line above the text. When: the file is larger than 2 MB. Longest: 90.
        static var large: String { tr("Files.large", "Files over 2 MB can be viewed here, not edited.") }
        /// When: its letters are not written as UTF-8, so saving could damage them. Longest: 90.
        static var encoding: String { tr("Files.encoding", "This file isn’t UTF-8. View-only here because saving could damage text.") }
        /// When: the file is locked for this person. Longest: 90.
        static var readOnly: String { tr("Files.readOnly", "This file is read-only.") }
        /// Where: in place of the text. When: it is no text, or larger than 5 MB. Longest: 60.
        static var noText: String { tr("Files.noText", "This isn’t a text file.") }
        static var tooLarge: String { tr("Files.tooLarge", "Files over 5 MB can’t be shown here.") }

        /// Where: a line above the text. When: an agent wrote the whole file and left out lines
        /// that the person had typed before. They stand below. `who` is its name if it is known.
        /// Longest without the name: 60.
        static func dropped(_ count: Int, _ who: String?) -> String {
            let lines = trPlural("Files.dropped", count, "{1} line", "{1} lines", "\(count)")
            return who.map { tr("Files.dropped.2", "{1} removed {2} you typed", "\($0)", "\(lines)") } ?? trPlural("Files.dropped.3", count, "{1} you typed was removed", "{1} you typed were removed", "\(lines)")
        }
        /// Where: above the list of files, and at the end of a run. When: the same, in a file that is not open.
        static func dropped(_ count: Int, _ who: String?, in file: String) -> String { tr("Files.dropped.4", "{1} in {2}", "\(dropped(count, who))", "\(file)") }
        /// Where: a button beside it that opens the file, where the lines can come back. Longest: 14.
        static var look: String { tr("Files.look", "Open file") }
        /// Where: two buttons beside it. Longest each: 14.
        static var putBack: String { tr("Files.putBack", "Restore") }
        static var letGo: String { tr("Files.letGo", "Dismiss") }
        /// Where: in place of that line, with only "Dismiss" beside it. When: the lines were typed
        /// on another branch than the one the folder is on now. Longest without the name: 70.
        static func droppedElsewhere(_ branch: String) -> String { tr("Files.droppedElsewhere", "You typed these lines on another branch. The folder is on {1} now.", "\(branch)") }

        /// Where: a line above the text, which can't be edited until it is answered. When: Git
        /// changed the branch in this folder while something typed was not saved yet. Longest
        /// without the name: 80.
        static func otherBranch(_ branch: String) -> String { tr("Files.otherBranch", "Branch changed to {1}. You have unsaved edits.", "\(branch)") }
        /// Where: two buttons beside it. The first puts what was typed into the file of the new
        /// branch, the second shows that file as it is. Longest each without the name: 16.
        static func intoBranch(_ branch: String) -> String { tr("Files.intoBranch", "Save to {1}", "\(branch)") }
        static var discard: String { tr("Files.discard", "Discard edits") }

        /// Where: a line above the text. When: the file is no longer there. Its text still is, here.
        /// Longest without the name: 60.
        static func gone(_ name: String) -> String { tr("Files.gone", "{1} is no longer on disk. Its text is still here.", "\(name)") }
        /// Where: a button beside it. Longest: 18.
        static var makeAgain: String { tr("Files.makeAgain", "Save new file") }

        /// Where: the large title in place of the text. When: the person and somebody else changed
        /// the same lines. Longest without the name: 40.
        static func clash(_ who: String?) -> String { who.map { tr("Files.clash", "{1} changed the same lines", "\($0)") } ?? tr("Files.clash.2", "The same lines changed on disk") }
        /// Where: the sentence below. Longest: 100.
        static func clashNote(_ places: Int) -> String {
            places == 1 ? tr("Files.clashNote", "Choose what to keep. Until then, neither version changes.")
                : tr("Files.clashNote.2", "Choose what to keep in each of {1} places. Until then, neither version changes.", "\(places)")
        }
        /// Where: small, above the person's lines of a place. Longest: 20.
        static var you: String { tr("Files.you", "You") }
        /// Where: above the other lines. When: nobody knows who wrote them. Longest: 20.
        static var onDisk: String { tr("Files.onDisk", "On disk") }
        /// Where: three buttons below each place. Longest each without the name: 14.
        static var keepMine: String { tr("Files.keepMine", "Keep mine") }
        static func useTheirs(_ who: String?) -> String { who.map { tr("Files.useTheirs", "Use {1}’s", "\($0)") } ?? tr("Files.useTheirs.2", "Use other") }
        static var keepBoth: String { tr("Files.keepBoth", "Keep both") }

        /// Where: the quiet words in an empty field above the list of files. Longest: 24.
        static var find: String { tr("Files.find", "Find file") }
        /// Where: in place of the list. When: nothing has that name. Longest: 40.
        static var nothing: String { tr("Files.nothing", "No matching files") }
        /// When: the folder has no files. Longest: 40.
        static var empty: String { tr("Files.empty", "Empty folder") }
        /// Where: small, at the right of a file in the list. When: it is new, or changed, since the
        /// session began or since the last commit. Longest: 8.
        static var isNew: String { tr("Files.isNew", "New") }
        static var isChanged: String { tr("Files.isChanged", "Changed") }
        /// Where: a command of the menu and the page with all keys. When: one looks for a file by
        /// its name. In the empty field of that panel too. Longest: 24.
        static var goToFile: String { tr("Files.goToFile", "Go to file") }
        /// The same for words in all files of the folder. Longest: 24.
        static var findWords: String { tr("Files.findWords", "Find in files") }
        /// The same for a line of the open file. Longest: 24.
        static var goToLine: String { tr("Files.goToLine", "Go to line") }
        /// Where: the page with all keys. When: everything saves by itself, and this does it at once. Longest: 24.
        static var saveNow: String { tr("Files.saveNow", "Save file now") }
        /// Where: what VoiceOver says for the name of a file that leads there.
        static func open(_ name: String) -> String { tr("Files.open", "Open {1}", "\(name)") }
        /// Where: three small switches beside the field for words in files, seen as signs. When:
        /// the pointer rests on one, and what VoiceOver says. Longest: 24.
        static var matchCase: String { tr("Files.matchCase", "Match case") }
        static var wholeWords: String { tr("Files.wholeWords", "Whole words") }
        static var pattern: String { tr("Files.pattern", "Regular expression") }
        /// Where: under that field. When: no file has these words. Longest: 40.
        static var noWords: String { tr("Files.noWords", "No matches") }
        /// Where: under the last line that was found. When: there are more than are shown. Longest: 60.
        static func moreWords(_ count: Int) -> String { tr("Files.moreWords", "First {1} matches. Keep typing to narrow results.", "\(count)") }
        /// Where: what VoiceOver says for a line that was found.
        static func lineSays(_ line: Int, _ text: String) -> String { tr("Files.lineSays", "Line {1}: {2}", "\(line)", "\(text)") }
        /// Where: under a picture. Longest: 24.
        static func size(_ size: (Int, Int)) -> String { tr("Files.size", "{1} × {2}", "\(size.0)", "\(size.1)") }
        /// Where: in place of a picture. When: the file can’t be read as one. Longest: 60.
        static var noPicture: String { tr("Files.noPicture", "Can’t read this file as an image.") }
        /// Where: a line below the list, with "Undo". When: a file was just deleted. Longest
        /// without the name: 24.
        static func trashed(_ name: String) -> String { tr("Files.trashed", "Moved {1} to Trash", "\(name)") }

        /// Where: the menu that opens with a click of the right button in the text. Longest: 14.
        static var cut: String { tr("Files.cut", "Cut") }
        static var copy: String { tr("Files.copy", "Copy") }
        static var paste: String { tr("Files.paste", "Paste") }
        static var selectAll: String { tr("Files.selectAll", "Select all") }

        /// Where: read aloud as the name of the text one types in. Longest without the name: 20.
        static func textOf(_ name: String) -> String { tr("Files.textOf", "Contents of {1}", "\(name)") }

        // words: draft
        /// Where: above the message box when files were changed by hand since the last message, and
        /// above a sent message that took them along. When: 1 to 3 files were changed. True: the
        /// agent hears about these files with the message. Longest without the file names: 34.
        static func changedByHand(_ names: [String]) -> String {
            if AppLanguage.current != "en" {
                return tr("Files.changedByHand.3", "You changed {1}", names.formatted(.list(type: .and).locale(AppLanguage.locale)))
            }
            let list: String
            switch names.count {
            case 0: list = ""
            case 1: list = names[0]
            case 2: list = tr("Files.changedByHand", "{1} and {2}", "\(names[0])", "\(names[1])")
            default: list = tr("Files.changedByHand.2", "{1}, and {2}", "\(names.dropLast().joined(separator: ", "))", "\(names[names.count - 1])")
            }
            return tr("Files.changedByHand.3", "You changed {1}", "\(list)")
        }
        // words: draft
        /// Where: the same place. When: more than 3 files were changed by hand. True: the agent
        /// hears about all of them with the message. Longest: 34.
        static func changedByHand(_ count: Int) -> String { tr("Files.changedByHand.4", "You changed {1}", "\(CountWords.files(count))") }
    }

    // MARK: - Conversation length

    /// Choosing how long a conversation a local model holds.
    enum Length {
        // words: draft
        /// Where: heading above the control, and VoiceOver label of the field and slider.
        /// Longest: 24.
        static var title: String { tr("Length.title", "Conversation length") }
        // words: draft
        /// Where: row that lets the Mac pick a length up to 128K that fits. Longest: 14.
        static var automatic: String { tr("Length.automatic", "Automatic") }
        // words: draft
        /// Where: in the mono field when automatic is chosen and no length is known for it.
        /// Longest: 8.
        static var automaticShort: String { tr("Length.automaticShort", "Auto") }
        // words: draft
        /// Where: note below Automatic when the length for this model is known, such as "128K".
        /// Longest without the length: 20.
        static func automaticNote(_ length: String) -> String { tr("Length.automaticNote", "{1} with this model", "\(length)") }
        // words: draft
        /// Where: quiet line below the slider. True: this is what the model needs once the
        /// conversation fills up, not when it starts. `memory` is like "23.4 GB". Longest: 60.
        static func memoryWhenFull(_ memory: String) -> String { tr("Length.memoryWhenFull", "Needs {1} of memory when full.", "\(memory)") }
        // words: draft
        /// Where: quiet line below the slider when the person asked for more than this Mac fits
        /// with this model. `length` is like "745K". Longest: 64.
        static func mostPossible(_ length: String, on device: AgentInfo.Device = .this) -> String {
            device == .mac
                ? tr("Length.mostPossible.mac", "Up to {1} fits on this computer with this model.", "\(length)")
                : tr("Length.mostPossible.phone", "Up to {1} fits on your computer with this model.", "\(length)")
        }
        // words: draft
        /// Where: quiet line below the slider for a model that reports no maximum length.
        /// Longest: 44.
        static var noLimit: String { tr("Length.noLimit", "This model doesn’t list a limit.") }
        // words: draft
        /// Where: button beside a loaded model in This Mac when another length is chosen.
        /// `length` is nil for automatic, or a length like "256K". Longest: 28.
        static func reload(_ length: String?) -> String {
            length.map { tr("Length.reload", "Reload with {1}", "\($0)") } ?? tr("Length.reload.2", "Reload with automatic")
        }
        // words: draft
        /// Where: VoiceOver value of the slider. Speaks the length and memory when full, never a
        /// percentage.
        static func spoken(_ length: String, memory: String?) -> String {
            memory.map { tr("Length.spoken", "{1}, {2} of memory when full", "\(length)", "\($0)") } ?? length
        }
        // words: draft
        /// Where: VoiceOver hint on a quick button that is longer than what fits on this Mac.
        static func exceedsHint(_ possible: String) -> String { tr("Length.exceedsHint", "Uses {1}, the most that fits", "\(possible)") }
    }

    // MARK: - Models on this Mac

    /// The page for this Mac and the page of one model. Helper sentences (`line`, `notes`,
    /// `left_line`, `room_line`, `memory_note`, Trash questions) are shown as the helper sends them.
    enum Models {
        // words: draft
        /// Where: back button at the top of a model's page and the get-a-model page. Longest: 16.
        static var back: String { tr("Models.back", "This computer") }
        // words: draft
        /// Where: heading above the list of models. Longest: 24.
        static func listHeading(on device: AgentInfo.Device = .this) -> String {
            device == .mac ? tr("Models.listHeading", "Models on this computer") : tr("Models.listHeading.2", "Models on your computer")
        }
        // words: draft
        /// Where: quiet prompt in the search field above the list when there are more than six.
        /// Longest: 12.
        static var search: String { tr("Models.search", "Search") }
        // words: draft
        /// Where: VoiceOver label for the search field. Longest: 20.
        static var searchLabel: String { tr("Models.searchLabel", "Search models") }
        // words: draft
        /// Where: in place of the list when search matches nothing. Longest: 30.
        static var noMatch: String { tr("Models.noMatch", "No matching models.") }
        // words: draft
        /// Where: heading above the thinking effort chooser in both pickers. Longest: 20.
        static var thinkingEffort: String { tr("Models.thinkingEffort", "Thinking effort") }
        // words: draft
        /// Where: quiet disclosure row above older model versions of an agent. Longest: 20.
        static var olderVersions: String { tr("Models.olderVersions", "Older versions") }
        // words: draft
        /// Where: quiet word at the right of an agent's default model. Longest: 12.
        static var defaultTag: String { tr("Models.defaultTag", "Default") }
        // words: draft
        /// Where: in place of the list when there are no models on this Mac at all. Longest: 40.
        static var none: String { tr("Models.none", "No models on this computer yet.") }
        // words: draft
        /// Where: in place of an empty model list when all places are readable. Longest: 64.
        static func noModels(on device: AgentInfo.Device = .this) -> String {
            device == .mac
                ? tr("Models.noModels.mac", "No models on this computer. Download one or add a model folder.")
                : tr("Models.noModels.phone", "No models on your computer. Download one or add a model folder.")
        }
        // words: draft
        /// Where: in place of an empty model list only when the helper runs models with LM Studio
        /// and LM Studio is closed. Longest: 44.
        static func lmStudioClosed(on device: AgentInfo.Device = .this) -> String {
            device == .mac
                ? tr("Models.lmStudioClosed.mac", "LM Studio isn’t open on this computer.")
                : tr("Models.lmStudioClosed.phone", "LM Studio isn’t open on your computer.")
        }
        // words: draft
        /// Where: below a `drive_silent` or `no_access` place line above the model list.
        /// True: macOS often shows a permission prompt on the Mac's screen after an update.
        /// Longest: 140.
        static func placeAccessHelp(forDrive: Bool, on device: AgentInfo.Device = .this) -> String {
            let target = forDrive ? tr("Models.placeAccessHelp", "that drive") : tr("Models.placeAccessHelp.2", "that folder")
            if device == .mac {
                return tr("Models.placeAccessHelp.3", "macOS may be asking whether Hypergravity can read {1}. Allow it, or turn it on in Privacy & Security, Files & Folders.", "\(target)")
            }
            return tr("Models.placeAccessHelp.4", "Check your computer’s screen for a request to let Hypergravity read {1}. Allow access there.", "\(target)")
        }
        // words: draft
        /// Where: in place of the list while the helper is still looking for the first time.
        /// Longest: 30.
        static var looking: String { tr("Models.looking", "Looking for models") }
        // words: draft
        static var searchOrPaste: String { tr("Models.searchOrPaste", "Search for a model, or paste a link to one.") }
        // words: draft
        /// Where: filled button when there are no models on this Mac yet. Longest: 16.
        static var getAModel: String { tr("Models.getAModel", "Search models") }
        // words: draft
        /// Where: placeholder page until the get-a-model page is built. Longest: 60.
        static var getModelNote: String { tr("Models.getModelNote", "Downloading models from here isn’t available yet.") }
        // words: draft
        /// Where: quiet word beside the places line below the list. Opens model settings.
        /// Longest: 12.
        static var folders: String { tr("Models.folders", "Folders") }

        // MARK: Offers

        // words: draft
        /// Where: quiet word in a row and filled button on a model's page. Longest each: 20.
        static var load: String { tr("Models.load", "Load") }
        // words: draft
        static var unload: String { tr("Models.unload", "Unload") }
        // words: draft
        static var cancel: String { tr("Models.cancel", "Cancel") }
        // words: draft
        static var pause: String { tr("Models.pause", "Pause") }
        // words: draft
        static var resume: String { tr("Models.resume", "Resume") }
        // words: draft
        static var downloadRest: String { tr("Models.downloadRest", "Finish download") }
        // words: draft
        static var openSetting: String { tr("Models.openSetting", "Open Settings") }
        // words: draft
        /// Where: quiet word in the helper section when a helper model can be fetched.
        /// `size` is like "1.1 GB", or nil if unknown. Longest: 18.
        static func getHelper(_ size: String?) -> String {
            size.map { tr("Models.getHelper", "Download, {1}", "\($0)") } ?? tr("Models.getHelper.2", "Download")
        }

        // MARK: Now line

        // words: draft
        /// Where: the line under the memory numbers when a model is loaded or loading.
        static var loaded: String { tr("Models.loaded", "Loaded") }
        // words: draft
        static var loading: String { tr("Models.loading", "Loading") }
        // words: draft
        static func loading(percent: Int) -> String { tr("Models.loading.2", "Loading, {1}%", "\(percent)") }
        // words: draft
        static var reading: String { tr("Models.reading", "Reading") }
        // words: draft
        static func reading(percent: Int) -> String { tr("Models.reading.2", "Reading, {1}%", "\(percent)") }
        // words: draft
        static var writing: String { tr("Models.writing", "Writing") }
        // words: draft
        static func writing(wordsPerSecond: Int) -> String {
            trPlural("Models.writing.2", wordsPerSecond, "Writing, {1} word a second", "Writing, {1} words a second", "\(CountWords.number(wordsPerSecond))")
        }
        // words: draft
        static var preparing: String { tr("Models.preparing", "Preparing") }
        // words: draft
        static func unloadsIn(minutes: Int) -> String {
            trPlural("Models.unloadsIn", minutes, "Unloads in {1} minute if unused", "Unloads in {1} minutes if unused", "\(CountWords.number(minutes))")
        }
        // words: draft
        static var unloadsSoon: String { tr("Models.unloadsSoon", "Unloads in under a minute if unused") }

        // MARK: Fallback state lines (when a helper sends no `line`)

        // words: draft
        static var downloading: String { tr("Models.downloading", "Downloading") }
        // words: draft
        static var incomplete: String { tr("Models.incomplete", "Download stopped, missing files") }
        // words: draft
        static var driveMissing: String { tr("Models.driveMissing", "Drive disconnected") }
        // words: draft
        static var driveSilent: String { tr("Models.driveSilent", "Drive not responding") }
        // words: draft
        static var placeUnavailable: String { tr("Models.placeUnavailable", "Folder isn’t available") }
        // words: draft
        static var noAccess: String { tr("Models.noAccess", "macOS doesn’t allow access to its folder") }
        // words: draft
        static var unsupported: String { tr("Models.unsupported", "Not supported in this version") }

        // MARK: Facts on a model's page

        // words: draft
        static var sizeOnDisk: String { tr("Models.sizeOnDisk", "Size on disk") }
        // words: draft
        static var memoryWhenLoaded: String { tr("Models.memoryWhenLoaded", "Memory when loaded") }
        // words: draft
        static var longestConversation: String { tr("Models.longestConversation", "Longest conversation") }
        // words: draft
        static var canUseTools: String { tr("Models.canUseTools", "Can use tools") }
        // words: draft
        static var thinksFirst: String { tr("Models.thinksFirst", "Thinks first") }
        // words: draft
        static var canReadImages: String { tr("Models.canReadImages", "Can read images") }
        // words: draft
        static var location: String { tr("Models.location", "Location") }
        // words: draft
        static var sharedWith: String { tr("Models.sharedWith", "Also used by") }
        // words: draft
        static var showInFinder: String { tr("Models.showInFinder", "Show in Finder") }
        // words: draft
        static var yes: String { tr("Models.yes", "Yes") }
        // words: draft
        static var no: String { tr("Models.no", "No") }
        // words: draft
        /// Where: value of Longest conversation when this Mac fits less than the model's limit.
        static func longestCapped(max: String, possible: String) -> String { tr("Models.longestCapped", "{1}, {2} fits", "\(max)", "\(possible)") }
        // words: draft
        /// Where: value of Longest conversation when the model lists no limit of its own.
        static func longestPossible(_ possible: String) -> String { tr("Models.longestPossible", "{1} fits", "\(possible)") }

        // MARK: Helper model

        // words: draft
        /// Where: heading above the helper model section on a model's page. Longest: 20.
        static var helperHeading: String { tr("Models.helperHeading", "Helper model") }
        // words: draft
        /// Where: one sentence under the heading explaining what a helper model does. Longest: 120.
        static var helperNote: String { tr("Models.helperNote", "A small second model guesses the next words ahead so replies arrive faster. Answers stay the same.") }
        // words: draft
        /// Where: heading for the context size in model settings. Longest: 30.
        static var defaultContext: String { tr("Models.defaultContext", "Default context window") }
        // words: draft
        /// Where: note below the default context window. Longest: 135.
        static var defaultContextNote: String { tr("Models.defaultContextNote", "Automatic uses the model’s limit and available memory. A fixed size may be reduced to fit. Changes apply on the next load.") }
        // words: draft
        /// Where: switch label inside the helper model section on a model's page. Longest: 24.
        static var useHelperModel: String { tr("Models.useHelperModel", "Use helper model") }
        // words: draft
        /// Where: switch label in Model Settings to opt in to helper models. Longest: 24.
        static var useHelperModels: String { tr("Models.useHelperModels", "Use helper models") }
        // words: draft
        /// Where: note under the opt-in switch in Model Settings. Longest: 140.
        static var useHelperModelsNote: String { tr("Models.useHelperModelsNote", "Download and run small helper models alongside compatible models for faster replies. Answers stay the same.") }

        // MARK: Trash

        // words: draft
        /// Where: quiet red word at the bottom of a model's page, and confirming button in its sheet.
        static var moveToTrash: String { tr("Models.moveToTrash", "Move to Trash") }
        // words: draft
        /// Where: fallback title of the confirmation sheet if the helper's question has no question mark.
        static var trashTitle: String { tr("Models.trashTitle", "Move to Trash?") }

        // MARK: Places summary

        // words: draft
        /// Where: quiet line below the list of models. `places` is like "LM Studio and Hugging Face".
        static func lookedIn(_ places: String) -> String { tr("Models.lookedIn", "Checked {1}.", "\(places)") }
        // words: draft
        /// Where: second sentence of that quiet line when non-chat files were skipped.
        static func leftOut(_ count: Int) -> String {
            count == 1
                ? tr("Models.leftOut", "Skipped 1 file that isn’t a conversation model.")
                : tr("Models.leftOut.2", "Skipped {1} that aren’t conversation models.", "\(CountWords.files(count))")
        }

        // MARK: Get a model

        // words: draft
        /// Where: quiet prompt in the search field at the top of the get-a-model page. Longest: 40.
        static var searchHubPrompt: String { tr("Models.searchHubPrompt", "Search models or paste a link") }
        // words: draft
        /// Where: VoiceOver label for the search field on the get-a-model page. Longest: 34.
        static var searchHubLabel: String { tr("Models.searchHubLabel", "Search models on huggingface.co") }
        // words: draft
        /// Where: quiet word inside the search field to clear it. Longest: 8.
        static var clear: String { tr("Models.clear", "Clear") }
        // words: draft
        /// Where: error when an action is requested while another one is running on that model.
        static var busy: String { tr("Models.busy", "Another action is running on this model. Try again when it finishes.") }
        // words: draft
        /// Where: quiet note on a model's page on the iPhone when macOS blocks access to its folder.
        static var noAccessOnMac: String { tr("Models.noAccessOnMac", "Allow Hypergravity to read this folder in Privacy & Security, Files & Folders on your computer.") }
        // words: draft
        /// Where: heading above the helper's suggestions when the search field is empty. Longest: 28.
        static var suggestedHeading: String { tr("Models.suggestedHeading", "Suggested for this computer") }
        // words: draft
        /// Where: heading above the helper's suggestions on the Mac or iPhone. Longest: 28.
        static func suggestedHeading(on device: AgentInfo.Device) -> String {
            device == .mac ? tr("Models.suggestedHeading.2", "Suggested for this computer") : tr("Models.suggestedHeading.3", "Suggested for your computer")
        }
        // words: draft
        /// Where: heading above search results on the get-a-model page. Longest: 16.
        static var searchResultsHeading: String { tr("Models.searchResultsHeading", "Results") }
        // words: draft
        /// Where: heading and status line while huggingface.co is being searched. Longest: 16.
        static var searching: String { tr("Models.searching", "Searching") }
        // words: draft
        /// Where: button at the right of an offer row to download the model. Longest: 8.
        static var get: String { tr("Models.get", "Download") }
        // words: draft
        /// Where: button in place of Get when a model requires an account on huggingface.co. Longest: 14.
        static var openPage: String { tr("Models.openPage", "Open page") }
        // words: draft
        /// Where: quiet link in an offer's expanded details. Longest: 26.
        static var showOnHuggingFace: String { tr("Models.showOnHuggingFace", "Show on huggingface.co") }
        // words: draft
        /// Where: status line on a row in Get a model once its download finishes and it can be loaded. Longest: 12.
        static var ready: String { tr("Models.ready", "Ready") }
        // words: draft
        /// Where: status line when a downloaded model fits only if other apps close. Longest: 42.
        static var readyTight: String { tr("Models.readyTight", "Ready, fits if you close other apps") }
        // words: draft
        /// Where: fallback line on a gated offer if the helper sent no `gated_line`. Longest: 90.
        static var gatedLine: String { tr("Models.gatedLine", "Sign in at huggingface.co and accept the model’s terms.") }
        // words: draft
        /// Where: fit description for a model or variant that fits comfortably in memory. Longest: 24.
        static var fitYes: String { tr("Models.fitYes", "Fits in memory") }
        // words: draft
        /// Where: fit description when other apps must give memory back. Longest: 36.
        static var fitTight: String { tr("Models.fitTight", "Fits if you close other apps") }
        // words: draft
        /// Where: fit description when a variant does not fit on this Mac. Longest: 40.
        static var fitTooLarge: String { tr("Models.fitTooLarge", "Too large for your computer’s memory") }
        // words: draft
        /// Where: download speed appended to a running download line, such as "50 MB a second".
        static func speed(_ rate: String) -> String { tr("Models.speed", "{1} a second", "\(rate)") }
        // words: draft
        /// Where: fact labels inside an offer's expanded details on the get-a-model page. Longest each: 24.
        static var publisher: String { tr("Models.publisher", "Publisher") }
        // words: draft
        static var format: String { tr("Models.format", "Format") }
        // words: draft
        static var memory: String { tr("Models.memory", "Memory") }
        // words: draft
        static var variants: String { tr("Models.variants", "Variants") }
        // words: draft
        /// Where: fallback license line if the helper sent `licence` without `licence_line`.
        static func license(_ name: String) -> String { tr("Models.license", "Model license, {1}", "\(name)") }
        // words: draft
        /// Where: fallback helper line if the helper sent `helper_bytes` without `helper_line`.
        static func helperAlong(_ size: String) -> String { tr("Models.helperAlong", "Includes a helper model ({1}) for faster replies", "\(size)") }
        // words: draft
        /// Where: VoiceOver hints on an offer row that expands and collapses details in place. Longest each: 30.
        static var showsDetails: String { tr("Models.showsDetails", "Shows model details") }
        // words: draft
        static var hidesDetails: String { tr("Models.hidesDetails", "Hides model details") }

        // MARK: Settings

        // words: draft
        /// Where: entry in the settings sidebar of the Mac app. Longest: 12.
        static var settingsName: String { tr("Models.settingsName", "Models") }
        // words: draft
        /// Where: quiet line in model settings while settings are loading from this Mac. Longest: 24.
        static var loadingSettings: String { tr("Models.loadingSettings", "Loading settings") }

        // words: draft
        /// Where: heading of the folders section in model settings. Longest: 16.
        static var foldersHeading: String { tr("Models.foldersHeading", "Folders") }
        // words: draft
        /// Where: count beside a folder name in model settings. Longest: 18.
        static func folderModelCount(_ count: Int) -> String {
            count == 0 ? "No models" : trPlural("CountWords.model", count, "{1} model", "{1} models", CountWords.number(count))
        }
        // words: draft
        /// Where: fallback line on a folder row when macOS blocks access and the helper sent no line.
        /// Longest: 50.
        static var placeNoAccess: String { tr("Models.placeNoAccess", "macOS doesn’t allow access to this folder.") }
        // words: draft
        /// Where: in place of the folder list when no model folders exist yet. Longest: 44.
        static var noFolders: String { tr("Models.noFolders", "No model folders found yet.") }
        // words: draft
        /// Where: button under the list of folders in model settings. Longest: 18.
        static var addFolder: String { tr("Models.addFolder", "Add folder") }
        // words: draft
        /// Where: confirm button and message of the folder panel for adding a model folder.
        static var addFolderPrompt: String { tr("Models.addFolderPrompt", "Add") }
        // words: draft
        static var addFolderMessage: String { tr("Models.addFolderMessage", "Choose a folder that holds models.") }
        // words: draft
        /// Where: quiet button on a folder row that the person added in Hypergravity. Longest: 12.
        static var forgetFolder: String { tr("Models.forgetFolder", "Forget") }
        // words: draft
        /// Where: quiet line below added folders in model settings. True: forgetting only removes
        /// the folder from Hypergravity's list and never touches files. Longest: 100.
        static var forgetFolderNote: String { tr("Models.forgetFolderNote", "Forgetting a folder stops Hypergravity from looking there. Its files stay on disk.") }

        // words: draft
        /// Where: heading above the download destination folder in model settings. Longest: 24.
        static var newModelsGoTo: String { tr("Models.newModelsGoTo", "Download folder") }
        // words: draft
        /// Where: button beside the download destination folder in model settings. Longest: 12.
        static var changeFolder: String { tr("Models.changeFolder", "Change") }
        // words: draft
        /// Where: confirm button and message of the folder panel for choosing where new models go.
        static var chooseFolderPrompt: String { tr("Models.chooseFolderPrompt", "Choose") }
        // words: draft
        static var chooseFolderMessage: String { tr("Models.chooseFolderMessage", "Choose where new models are saved.") }
        // words: draft
        /// Where: button shown beside Change only after the person chose a custom folder. Longest: 16.
        static var useDefaultFolder: String { tr("Models.useDefaultFolder", "Use default") }

        // words: draft
        /// Where: heading above the idle unload picker in model settings. Longest: 28.
        static var unloadAfter: String { tr("Models.unloadAfter", "Unload unused models after") }
        // words: draft
        /// Where: one sentence below the idle unload heading in model settings. Longest: 90.
        static var unloadAfterNote: String { tr("Models.unloadAfterNote", "Frees memory for other apps when no session is using the model.") }
        // words: draft
        /// Where: option in the idle unload picker in model settings. Longest: 10.
        static func idleMinutes(_ minutes: Int) -> String { tr("Models.idleMinutes", "{1} min", "\(CountWords.number(minutes))") }
        // words: draft
        static var idleNever: String { tr("Models.idleNever", "Never") }

        // words: draft
        /// Where: heading above the disk space setting for saved conversation state in model settings.
        /// Longest: 44.
        static var keepReadHeading: String { tr("Models.keepReadHeading", "Disk space for what models have read") }
        // words: draft
        /// Where: one sentence below the disk space heading in model settings. Longest: 110.
        static var keepReadNote: String { tr("Models.keepReadNote", "Lets a long conversation continue right away after a pause instead of being read again.") }
        // words: draft
        /// Where: VoiceOver label for the GB text field in model settings. Longest: 44.
        static var keepReadFieldLabel: String { tr("Models.keepReadFieldLabel", "Disk space in gigabytes") }
        // words: draft
        /// Where: unit beside the GB text field in model settings. Longest: 4.
        static var gigabytesUnit: String { tr("Models.gigabytesUnit", "GB") }
        // words: draft
        /// Where: options in the disk space picker in model settings. Longest: 10.
        static var keepReadOff: String { tr("Models.keepReadOff", "Off") }
        // words: draft
        static func keepReadAmount(_ gigabytes: Int) -> String { tr("Models.keepReadAmount", "{1} GB", "\(CountWords.number(gigabytes))") }

        // words: draft
        /// Where: heading above the choice of program that runs models in model settings. Longest: 24.
        static var runWithHeading: String { tr("Models.runWithHeading", "Run models with") }
        // words: draft
        /// Where: option in model settings for Hypergravity's built-in model runner. This is the only
        /// place in the app where the name Perigee appears. Longest: 12.
        static var runnerPerigee: String { tr("Models.runnerPerigee", "Perigee") }
        // words: draft
        /// Where: one sentence below Perigee in model settings. Longest: 90.
        static var runnerPerigeeNote: String { tr("Models.runnerPerigeeNote", "Runs models directly in Hypergravity without another app.") }
        // words: draft
        /// Where: option in model settings when LM Studio is installed or chosen. Longest: 14.
        static var runnerLMStudio: String { tr("Models.runnerLMStudio", "LM Studio") }
        // words: draft
        /// Where: one sentence below LM Studio in model settings. Longest: 90.
        static var runnerLMStudioNote: String { tr("Models.runnerLMStudioNote", "Uses LM Studio to run models from its folder.") }

        // words: draft
        /// Where: heading above the LM Studio address field in model settings, shown only when
        /// LM Studio is chosen or installed. Longest: 24.
        static var lmStudioAddress: String { tr("Models.lmStudioAddress", "LM Studio address") }
        // words: draft
        /// Where: note below LM Studio address in model settings. Longest: 70.
        static var lmStudioAddressNote: String { tr("Models.lmStudioAddressNote", "LM Studio can also run on another computer on your network.") } // words: draft
        // words: draft
        /// Where: button beside the LM Studio address field in model settings. Longest: 10.
        static var save: String { tr("Models.save", "Save") }
    }

    // MARK: - The project page

    enum Project {
        static var missingFolder: String { tr("Project.missingFolder", "Folder not found") } // words: draft
        static var findFolder: String { tr("Project.findFolder", "Find folder") } // words: draft
        static var archiveMissing: String { tr("Project.archiveMissing", "Remove from list and keep sessions") } // words: draft
        static var changeIcon: String { tr("Project.changeIcon", "Change icon") } // words: draft
        static var chooseIcon: String { tr("Project.chooseIcon", "Choose image…") } // words: draft
        static var automaticIcon: String { tr("Project.automaticIcon", "Use project icon") } // words: draft
        static var savedIcon: String { tr("Project.savedIcon", "Use saved icon") } // words: draft
        static var refreshIcon: String { tr("Project.refreshIcon", "Refresh icon") } // words: draft
        static var fromProject: String { tr("Project.fromProject", "Updates with the project") } // words: draft
        static var noIcon: String { tr("Project.noIcon", "No project icon found") } // words: draft
        static var customIcon: String { tr("Project.customIcon", "Custom icon") } // words: draft
        static var initialIcon: String { tr("Project.initialIcon", "Showing the initial") } // words: draft
        static var hideIcon: String { tr("Project.hideIcon", "Show initial") } // words: draft
        static var removeIcon: String { tr("Project.removeIcon", "Remove this icon?") } // words: draft
        static var badIcon: String { tr("Project.badIcon", "Choose a PNG, JPEG or HEIC up to 16 MB and 8,192 pixels per side.") } // words: draft
        static var ignoredMissing: String { tr("Project.ignoredMissing", "Can’t restore these ignored files") }  // words: draft
        static var checkpointLimit: String { tr("Project.checkpointLimit", "Private files and ignored files outside the checkpoint can’t be restored.") }  // words: draft
        static var ignoredHint: String { tr("Project.ignoredHint", "One path per line, inside this project. Saved for future checkpoints. Leave out private files.") }  // words: draft
        static var ignoredFiles: String { tr("Project.ignoredFiles", "Ignored files to keep") }  // words: draft
        static var fetchUndo: String { tr("Project.fetchUndo", "You can delete the new folder in Finder.") }  // words: draft
        static var fetchQuestion: String { tr("Project.fetchQuestion", "Fetch this project?") }  // words: draft
        static var fetchProject: String { tr("Project.fetchProject", "Fetch project") }  // words: draft
        static var repoAddress: String { tr("Project.repoAddress", "Git address or owner/name") }  // words: draft
        static var fromAddress: String { tr("Project.fromAddress", "From a Git address") }  // words: draft
        // words: draft
        /// Where: sidebar section heading on Mac and entry row on iPhone. Longest: 20.
        static var name: String { tr("Project.name", "Projects") }
        // words: draft
        /// Where: session menu item on Mac. Longest: 20.
        static var openProject: String { tr("Project.openProject", "Open project") }
        // words: draft
        /// Where: bar button to start a session in this project. Longest: 20.
        static var newSession: String { tr("Project.newSession", "New session") }

        // words: draft
        /// Where: filled main button when two or more sessions are ready to merge. Longest: 18.
        static func mergeReady(_ count: Int) -> String { tr("Project.mergeReady", "Merge {1} ready", "\(CountWords.number(count))") }
        // words: draft
        /// Where: disabled main button while queued merges run. Longest: 18.
        static var merging: String { tr("Project.merging", "Merging") }

        // words: draft
        /// Where: filled main button in a folder without Git. Longest: 16.
        static var startGit: String { tr("Project.startGit", "Start Git") }
        // words: draft
        /// Where: disabled main button while Git starts in the folder. Longest: 16.
        static var startingGit: String { tr("Project.startingGit", "Starting Git") }
        // words: draft
        /// Where: inline confirmation title before running git init. Longest: 120.
        static func startGitTitle(_ name: String) -> String { tr("Project.startGitTitle", "Start Git in {1}?", "\(name)") }
        // words: draft
        /// Where: inline confirmation explanation before running git init. Longest: 120.
        static var startGitNote: String { tr("Project.startGitNote", "Creates an empty Git repository here. No files are changed or committed.") }

        // words: draft
        /// Where: section headings on the project page. Longest each: 20.
        static var toCleanUp: String { tr("Project.toCleanUp", "To clean up") }
        // words: draft
        static var running: String { tr("Project.running", "Running") }
        // words: draft
        static var checkpoints: String { tr("Project.checkpoints", "Checkpoints") }
        // words: draft
        static var preferences: String { tr("Project.preferences", "Settings") }

        // words: draft
        /// Where: placeholder in the filter field when a project has many graph items. Longest: 40.
        static var filterPlaceholder: String { tr("Project.filterPlaceholder", "Filter items") }
        // words: draft
        /// Where: footer below landed items when older merges were capped. Longest: 40.
        static func moreInMain(_ count: Int, _ branch: String) -> String { tr("Project.moreInMain", "{1} older in {2}", "\(CountWords.number(count))", "\(branch)") }
        // words: draft
        /// Where: clash note below a piece row in the project picture. Longest: 80.
        static func clashesWith(_ title: String, _ files: String) -> String { tr("Project.clashesWith", "Clashes with {1}: {2}", "\(title)", "\(files)") }

        // words: draft
        /// Where: quiet action on a landed session copy row. Longest each: 16.
        static var removeCopy: String { tr("Project.removeCopy", "Remove copy") }
        // words: draft
        static var removing: String { tr("Project.removing", "Removing") }
        // words: draft
        /// Where: quiet action on a running port or root web page on Mac. Longest: 16.
        static var openInBrowser: String { tr("Project.openInBrowser", "Open") }
        // words: draft
        /// Where: quiet action for one port when a running program listens on several. Longest: 16.
        static func openPort(_ port: Int) -> String { tr("Project.openPort", "Open {1}", "\(port)") }
        // words: draft
        /// Where: second-press stop action on a program that did not exit. Longest each: 16.
        static var forceStop: String { tr("Project.forceStop", "Force stop") }
        // words: draft
        static var stopping: String { tr("Project.stopping", "Stopping") }
        // words: draft
        /// Where: action in piece detail when linked to a session. Longest: 16.
        static var openSession: String { tr("Project.openSession", "Open session") }

        // words: draft
        /// Where: checkpoint section action and inline label field. Longest each: 24.
        static var saveCheckpoint: String { tr("Project.saveCheckpoint", "Save checkpoint") }
        // words: draft
        static var saving: String { tr("Project.saving", "Saving") }
        // words: draft
        static var checkpointLabel: String { tr("Project.checkpointLabel", "Optional name") }
        // words: draft
        /// Where: empty state in the checkpoints section. Longest: 90.
        static var noCheckpoints: String { tr("Project.noCheckpoints", "No checkpoints saved yet. Save one before a risky change.") }

        // words: draft
        /// Where: title and fallback button label in the checkpoint restore sheet. Longest each: 20.
        static var restoreTitle: String { tr("Project.restoreTitle", "Restore files?") }
        // words: draft
        static var restoreButton: String { tr("Project.restoreButton", "Restore files") }
        // words: draft
        /// Where: restore button showing how many files are selected. Longest: 22.
        static func restoreSelected(_ count: Int) -> String {
            trPlural("Project.restoreSelected", count, "Restore {1} file", "Restore {1} files", "\(CountWords.number(count))")
        }
        // words: draft
        /// Where: note shown when HEAD moved since the checkpoint was saved. Longest: 90.
        static var branchMovedNote: String { tr("Project.branchMovedNote", "Commits stay unchanged. Only the selected files change.") }
        // words: draft
        /// Where: note shown after a checkpoint restore completes. Longest: 90.
        static var restoredNote: String { tr("Project.restoredNote", "Files restored. A safety checkpoint was saved first.") }
        // words: draft
        /// Where: note shown when restore moved new files into quarantine. Longest: 100.
        static func movedAside(_ count: Int, _ folder: String) -> String {
            trPlural("Project.movedAside", count, "Moved {1} new file to {2}.", "Moved {1} new files to {2}.", "\(CountWords.number(count))", "\(folder)")
        }

        // words: draft
        /// Where: landing-mode choices in preferences. Longest each: 24.
        static func landsByMerge(_ branch: String) -> String { tr("Project.landsByMerge", "Merge into {1}", "\(branch)") }
        // words: draft
        static var landsByPR: String { tr("Project.landsByPR", "Open pull request") }
        // words: draft
        /// Where: always-allowed commands list and remove action. Longest each: 20.
        static var alwaysAllowed: String { tr("Project.alwaysAllowed", "Always allowed") }
        // words: draft
        static var removeAllowed: String { tr("Project.removeAllowed", "Remove") }

        // words: draft
        /// Where: iPhone fallback when the Mac helper predates project routes. Longest: 80.
        static var updateMac: String { tr("Project.updateMac", "Update Hypergravity on your computer to view projects.") }

        // words: draft
        /// Where: filled main button when any piece has missing lines. Longest: 20.
        static var showMissingLines: String { tr("Project.showMissingLines", "Show missing lines") }
        // words: draft
        /// Where: quiet status beside the orbit ring while scanning a project. Longest: 24.
        static var scanning: String { tr("Project.scanning", "Scanning project") }
        // words: draft
        /// Where: fallback button when a project folder no longer exists. Longest: 12.
        static var back: String { tr("Project.back", "Back") }
        // words: draft
        /// Where: section heading for root HTML files when no programs run. Longest: 16.
        static var webPages: String { tr("Project.webPages", "Pages") }
        // words: draft
        /// Where: inline save button for a new checkpoint. Longest: 12.
        static var save: String { tr("Project.save", "Save") }
        // words: draft
        /// Where: save button in the inline project checks picker. Longest: 16.
        static var saveChecks: String { tr("Project.saveChecks", "Save checks") }
        // words: draft
        /// Where: shown when the project graph filter matches nothing. Longest: 30.
        static var noMatches: String { tr("Project.noMatches", "No matching items.") }
        // words: draft
        /// Where: clash note when no file names were returned. Longest: 60.
        static func clashesWithTitle(_ title: String) -> String { tr("Project.clashesWithTitle", "Clashes with {1}", "\(title)") }
        // words: draft
        /// Where: running program port label without thousands separators. Longest: 16.
        static func port(_ port: Int) -> String { tr("Project.port", "port {1}", "\(port)") }
        // words: draft
        /// Where: running program ports label without thousands separators. Longest: 32.
        static func ports(_ ports: String) -> String { tr("Project.ports", "ports {1}", "\(ports)") }
        // words: draft
        /// Where: running program process identifier label. Longest: 18.
        static func pid(_ pid: Int) -> String { tr("Project.pid", "PID {1}", "\(pid)") }
        // words: draft
        /// Where: quiet notice above a cached project when the Mac cannot be reached. Longest: 70.
        static var offlineNote: String { tr("Project.offlineNote", "Can’t reach your computer. Showing last known state.") }
        // words: draft
        /// Where: timestamp below the offline notice. Longest: 40.
        static func lastUpdated(_ time: String) -> String { tr("Project.lastUpdated", "Last updated {1}", "\(time)") }
        // words: draft
        /// Where: VoiceOver container label for the main-branch picture.
        static func graphLabel(_ target: String, in project: String) -> String { tr("Project.graphLabel", "Work heading to {1} in {2}", "\(target)", "\(project)") }
        // words: draft
        /// Where: VoiceOver hint on a piece row in the main-branch picture.
        static var pieceHint: String { tr("Project.pieceHint", "Shows details") }
        // words: draft
        /// Where: VoiceOver stage words for piece rows.
        static var stageLost: String { tr("Project.stageLost", "missing lines") }
        // words: draft
        static var stageCommitted: String { tr("Project.stageCommitted", "committed") }
        // words: draft
        static var stageWorking: String { tr("Project.stageWorking", "working") }
        // words: draft
        static func stageUnclear(_ target: String) -> String { tr("Project.stageUnclear", "unclear in {1}", "\(target)") }
        // words: draft
        static func stageLanded(_ target: String) -> String { tr("Project.stageLanded", "in {1}", "\(target)") }

        // words: draft
        /// Where: loading line while piece detail loads. Longest: 24.
        static var loadingDetails: String { tr("Project.loadingDetails", "Loading details") }
        // words: draft
        /// Where: quiet action in piece detail on Mac. Longest: 20.
        static var openTerminal: String { tr("Project.openTerminal", "Open Terminal") }
        // words: draft
        /// Where: section heading above missing lines in piece detail. Longest: 20.
        static var missingLines: String { tr("Project.missingLines", "Missing lines") }
        // words: draft
        /// Where: fact labels in piece detail. Longest each: 20.
        static var branch: String { tr("Project.branch", "Branch") }
        // words: draft
        static var folder: String { tr("Project.folder", "Folder") }
        // words: draft
        static var uncommitted: String { tr("Project.uncommitted", "Uncommitted") }
        // words: draft
        static var changes: String { tr("Project.changes", "Changes") }
        // words: draft
        /// Where: note in piece detail when a scan did not finish. Longest: 80.
        static var incompleteNote: String { tr("Project.incompleteNote", "Scan was incomplete. Some commits or lines may be missing.") }
        // words: draft
        /// Where: empty state in piece detail with no commits, missing lines, or clashes. Longest: 40.
        static var noCommitsYet: String { tr("Project.noCommitsYet", "No commits yet.") }
        // words: draft
        /// Where: stage labels in piece detail. Longest each: 20.
        static var pieceStageLost: String { tr("Project.pieceStageLost", "Missing lines") }
        // words: draft
        static var pieceStageCommitted: String { tr("Project.pieceStageCommitted", "Committed") }
        // words: draft
        static var pieceStageWorking: String { tr("Project.pieceStageWorking", "Working") }
        // words: draft
        static var pieceStageUnclear: String { tr("Project.pieceStageUnclear", "Unclear") }
        // words: draft
        static func inBranch(_ branch: String) -> String { tr("Project.inBranch", "In {1}", "\(branch)") }

        // words: draft
        /// Where: loading line while checkpoint restore previews files. Longest: 24.
        static var checkingFiles: String { tr("Project.checkingFiles", "Checking files") }
        // words: draft
        /// Where: note when restoring a checkpoint would change no files. Longest: 60.
        static var checkpointNoChanges: String { tr("Project.checkpointNoChanges", "Files already match this checkpoint.") }
        // words: draft
        /// Where: quiet button to untick all files in checkpoint restore. Longest: 18.
        static var selectNone: String { tr("Project.selectNone", "Select none") }
        // words: draft
        /// Where: file change descriptions in checkpoint preview. Longest each: 28.
        static var changeModified: String { tr("Project.changeModified", "Restores saved version") }
        // words: draft
        static var changeCreated: String { tr("Project.changeCreated", "Restores deleted file") }
        // words: draft
        static var changeRemoved: String { tr("Project.changeRemoved", "Moves new file aside") }
        // words: draft
        /// Where: checkpoint origin labels. Longest each: 20.
        static var checkpointByHand: String { tr("Project.checkpointByHand", "Saved by you") }
        // words: draft
        static var checkpointByItself: String { tr("Project.checkpointByItself", "Automatic") }
        // words: draft
        static var checkpointBefore: String { tr("Project.checkpointBefore", "Before restore") }
        // words: draft
        /// Where: section headings in checkpoint restore summary. Longest each: 24.
        static var restoredFilesHeading: String { tr("Project.restoredFilesHeading", "Restored files") }
        // words: draft
        static var movedAsideHeading: String { tr("Project.movedAsideHeading", "Moved aside") }
        // words: draft
        /// Where: fallback shown when checkpoints route returns 404 on an older helper. Longest: 80.
        static var checkpointsUnavailableTitle: String { tr("Project.checkpointsUnavailableTitle", "Checkpoints unavailable") }
        // words: draft
        static var checkpointsUnavailable: String { tr("Project.checkpointsUnavailable", "Update Hypergravity on your computer to use checkpoints.") }
        // words: draft
        /// Where: notice when opening another checkpoint while a restore is running. Longest: 90.
        static var restoreBusyTitle: String { tr("Project.restoreBusyTitle", "Restore in progress") }
        // words: draft
        static var anotherRestoreRunning: String { tr("Project.anotherRestoreRunning", "Another restore is in progress. Wait for it to finish and try again.") }
        // words: draft
        /// Where: Mac search panel placeholder and empty-match line when projects are included. Longest: 40.
        static var searchPlaceholder: String { tr("Project.searchPlaceholder", "Search sessions or projects") }
        // words: draft
        static var searchNoMatch: String { tr("Project.searchNoMatch", "No matching sessions or projects.") }
        // words: draft
        static var overviewTab: String { tr("Project.overviewTab", "Overview") }
    }

    // MARK: - First start

    enum Opening {
        static var settings: String { tr("Opening.settings", "Reading settings") } // words: draft
        static var waitSettings: String { tr("Opening.waitSettings", "Waiting for the settings file") } // words: draft
        static var checking: String { tr("Opening.checking", "Checking if Hypergravity is running") } // words: draft
        static var waitCheck: String { tr("Opening.waitCheck", "Waiting for Hypergravity on this computer to respond") } // words: draft
        static var launching: String { tr("Opening.launching", "Starting Hypergravity") } // words: draft
        static var waitLaunch: String { tr("Opening.waitLaunch", "Waiting for macOS to start Hypergravity") } // words: draft
        static var waiting: String { tr("Opening.waiting", "Connecting to Hypergravity on this computer") } // words: draft
        static var waitHelper: String { tr("Opening.waitHelper", "Waiting for Hypergravity to finish starting") } // words: draft
        static var retrying: String { tr("Opening.retrying", "Hypergravity stopped. Trying again.") } // words: draft
        static var work: String { tr("Opening.work", "Loading your work") } // words: draft
        static var waitWork: String { tr("Opening.waitWork", "Waiting for your work to load") } // words: draft
        static var waitModels: String { tr("Opening.waitModels", "Waiting for agents and models on this computer") } // words: draft
        static var waitSession: String { tr("Opening.waitSession", "Waiting for the session to connect") } // words: draft
        static var history: String { tr("Opening.history", "Reading the conversation") } // words: draft
        static var waitHistory: String { tr("Opening.waitHistory", "Waiting for the conversation history") } // words: draft
    }

    enum FirstStart {
        static var loadingWork: String { tr("FirstStart.loadingWork", "Looking for agents and models on this computer") } // words: draft
        // words: draft
        /// Where: StartView and HomeScreen section 1 heading. Longest: 30.
        static var whoHeading: String { tr("FirstStart.whoHeading", "Agent") }
        // words: draft
        /// Where: StartView and HomeScreen section 2 heading. Longest: 12.
        static var whereHeading: String { tr("FirstStart.whereHeading", "Folder") }
        // words: draft
        /// Where: StartView and HomeScreen starters heading. Longest: 24.
        static var startersHeading: String { tr("FirstStart.startersHeading", "Try starting with") }
        // words: draft
        /// Where: StartView and HomeScreen empty message box prompt. Longest: 28.
        static var prompt: String { tr("FirstStart.prompt", "What do you want to work on?") }
        // words: draft
        /// Where: StartView and HomeScreen folder picker row when choosing manually. Longest: 20.
        static var chooseFolder: String { tr("FirstStart.chooseFolder", "Choose folder") }
        // words: draft
        /// Where: StartView and HomeScreen worker picker when no worker is ready. Longest: 12.
        static var noAgent: String { tr("FirstStart.noAgent", "No agent") }

        // words: draft
        /// Where: empty Mac suggested free-model row subtitle. Longest: 60.
        static func suggestedModel(size: String, minMinutes: Int, maxMinutes: Int, on device: AgentInfo.Device = .this) -> String {
            let whereText = device == .mac ? tr("FirstStart.suggestedModel", "this computer") : tr("FirstStart.suggestedModel.2", "your computer")
            let range = minMinutes == maxMinutes ? tr("FirstStart.suggestedModel.3", "about {1} min", "\(minMinutes)") : tr("FirstStart.suggestedModel.4", "about {1} to {2} min", "\(minMinutes)", "\(maxMinutes)")
            return tr("FirstStart.suggestedModel.5", "Free model on {1}, {2}, {3}", "\(whereText)", "\(size)", "\(range)")
        }
        // words: draft
        /// Where: empty Mac suggested free-model row subtitle when under 1 minute. Longest: 50.
        static func suggestedModelUnderMinute(size: String, on device: AgentInfo.Device = .this) -> String {
            device == .mac
                ? tr("FirstStart.suggestedModelUnderMinute.mac", "Free model on this computer, {1}, under 1 min", "\(size)")
                : tr("FirstStart.suggestedModelUnderMinute.phone", "Free model on your computer, {1}, under 1 min", "\(size)")
        }
        // words: draft
        /// Where: quiet link beside the suggested free model on first start. Longest: 16.
        static var moreModels: String { tr("FirstStart.moreModels", "More models") }
        // words: draft
        /// Where: fallback line when suggested models return an empty list without a helper line. Longest: 44.
        static var noSuggestedModels: String { tr("FirstStart.noSuggestedModels", "No suggested models fit this computer.") }
        // words: draft
        /// Where: fallback line when suggested models return an empty list on Mac or iPhone. Longest: 44.
        static func noSuggestedModels(on device: AgentInfo.Device) -> String {
            device == .mac
                ? tr("FirstStart.noSuggestedModels.mac", "No suggested models fit this computer.")
                : tr("FirstStart.noSuggestedModels.phone", "No suggested models fit your computer.")
        }
        // words: draft
        /// Where: fallback line when /api/models/suggested returns 409 without a detail message. Longest: 50.
        static var localModelsUnavailable: String { tr("FirstStart.localModelsUnavailable", "Models on this computer aren’t available yet.") }
        // words: draft
        /// Where: fallback line when /api/models/suggested returns 409 without a detail message on Mac or iPhone. Longest: 50.
        static func localModelsUnavailable(on device: AgentInfo.Device) -> String {
            device == .mac
                ? tr("FirstStart.localModelsUnavailable.mac", "Models on this computer aren’t available yet.")
                : tr("FirstStart.localModelsUnavailable.phone", "Models on your computer aren’t available yet.")
        }

        // words: draft
        /// Where: filled box button while the selected model is downloading. Longest: 20.
        static var startWhenReady: String { tr("FirstStart.startWhenReady", "Start when ready") }
        // words: draft
        /// Where: queued start status line above the box while download runs. Longest: 56.
        static func startsWhenReady(_ model: String) -> String {
            tr("FirstStart.startsWhenReady", "Starting when {1} is ready", "\(model)")
        }
        // words: draft
        /// Where: queued start status line above the box while download is paused or offline. Longest: 56.
        static func waitingForDownload(_ model: String) -> String {
            tr("FirstStart.waitingForDownload", "Waiting for {1} download to resume", "\(model)")
        }
        // words: draft
        /// Where: error line when a queued start is cleared after a failed or canceled download. Longest: 90.
        static func notStartedDownloadFailed(_ model: String) -> String {
            tr("FirstStart.notStartedDownloadFailed", "Session not started because {1} didn’t finish downloading.", "\(model)")
        }

        // words: draft
        /// Where: count of uncommitted changes in a suggested folder row or starter. Longest: 30.
        static func uncommittedChanges(_ count: Int) -> String {
            trPlural("CountWords.uncommitted_change", count, "{1} uncommitted change", "{1} uncommitted changes", CountWords.number(count))
        }
        // words: draft
        /// Where: suggested folder row subtitle on Mac, with optional uncommitted count. Longest: 60.
        static func folderSubtitle(shortPath: String, openFiles: Int?) -> String {
            guard let openFiles, openFiles > 0 else { return shortPath }
            return tr("FirstStart.folderSubtitle", "{1}, {2}", "\(shortPath)", "\(uncommittedChanges(openFiles))")
        }
        // words: draft
        /// Where: folder row while /api/workspaces/suggested is still scanning. Longest: 24.
        static var lookingForFolders: String { tr("FirstStart.lookingForFolders", "Looking for folders") }

        // words: draft
        /// Where: fallback starter labels and prompts (labels at most 46 characters).
        static func starterUncommitted(_ count: Int) -> String {
            tr("FirstStart.starterUncommitted", "Continue with my {1}", "\(uncommittedChanges(count))")
        }
        // words: draft
        static func starterUncommittedPrompt(_ count: Int) -> String {
            let number = count.formatted(.number.locale(CountWords.english))
            return "Review my \(number) \(count == 1 ? "uncommitted change" : "uncommitted changes") in this folder and help finish what is left."
        }
        // words: draft
        static var starterWebColors: String { tr("FirstStart.starterWebColors", "Change the colors on the main page") }
        // words: draft
        static let starterWebColorsPrompt = "Suggest and apply an updated color palette on the main page."
        // words: draft
        static var starterWebPhone: String { tr("FirstStart.starterWebPhone", "Make this page work better on a phone") }
        // words: draft
        static let starterWebPhonePrompt = "Update the layout of this page so it works well on a phone screen."
        // words: draft
        static var starterWebOverview: String { tr("FirstStart.starterWebOverview", "Explain how this site is put together") }
        // words: draft
        static let starterWebOverviewPrompt = "Explain how this site is structured and where the main pages live."
        // words: draft
        static var starterChecksFail: String { tr("FirstStart.starterChecksFail", "Explain why a check fails") }
        // words: draft
        static let starterChecksFailPrompt = "Run the project checks and explain any failure you find."
        // words: draft
        static var starterChecksTests: String { tr("FirstStart.starterChecksTests", "Add tests for the newest changes") }
        // words: draft
        static let starterChecksTestsPrompt = "Add tests covering the newest changes in this project."
        // words: draft
        static var starterOverview: String { tr("FirstStart.starterOverview", "Explain how this project works") }
        // words: draft
        static let starterOverviewPrompt = "Explain the layout of this project and where the main files live."
        // words: draft
        static var starterEmptyWebsite: String { tr("FirstStart.starterEmptyWebsite", "Create a small website here") }
        // words: draft
        static let starterEmptyWebsitePrompt = "Create a simple website with an index page and clean styling in this folder."
        // words: draft
        static var starterEmptyScript: String { tr("FirstStart.starterEmptyScript", "Start a Python script in this folder") }
        // words: draft
        static let starterEmptyScriptPrompt = "Create a small Python script in this folder and explain how to run it."
        // words: draft
        static var starterEmptyProject: String { tr("FirstStart.starterEmptyProject", "Set up a new project here") }
        // words: draft
        static let starterEmptyProjectPrompt = "Set up a starter project layout in this folder and tell me what was added."
        // words: draft
        static var starterSummarize: String { tr("FirstStart.starterSummarize", "Summarize the files in this folder") }
        // words: draft
        static let starterSummarizePrompt = "Summarize what the files in this folder are for."
        // words: draft
        static var starterOrganize: String { tr("FirstStart.starterOrganize", "Clean up and organize these files") }
        // words: draft
        static let starterOrganizePrompt = "Suggest a cleaner organization for the files in this folder and apply it."

        // words: draft
        /// Where: pre-prompt under Choose a folder in StartView. Longest: 80.
        static var macFoldersHint: String { tr("FirstStart.macFoldersHint", "macOS may ask for access so Hypergravity can read and edit files there.") }
        // words: draft
        /// Where: pre-prompt beside Add folder in MacView Model folders. Longest: 90.
        static var macDrivesHint: String { tr("FirstStart.macDrivesHint", "macOS may ask for drive access so Hypergravity can read projects or models there.") }
        // words: draft
        /// Where: pre-prompt in PairView beside the phone row. Longest: 86.
        static var macLocalNetworkHint: String { tr("FirstStart.macLocalNetworkHint", "macOS may ask for local network access so your iPhone can connect on Wi-Fi.") }
        // words: draft
        /// Where: pre-prompt on PairScreen below Scan pairing code. Longest: 50.
        static var iosCameraHint: String { tr("FirstStart.iosCameraHint", "Your camera scans the QR code.") }
        // words: draft
        /// Where: pre-prompt on PairScreen and ScanScreen before local network prompt. Longest: 74.
        static var iosLocalNetworkHint: String { tr("FirstStart.iosLocalNetworkHint", "Local network access lets you connect over Wi-Fi.") }

        // words: draft
        static var pairHelp: String { tr("FirstStart.pairHelp", "Pairing help") }
        /// Where: PairScreen instructions for showing a pairing code on the computer.
        static var pairMacRequirement: String { tr("FirstStart.pairMacRequirement", "On your computer, choose “Pair a device” in Hypergravity to show the QR code.") }
        // words: draft
        /// Where: This Mac (MacView and MacScreen) agents section heading. Longest: 14.
        static var agentsHeading: String { tr("FirstStart.agentsHeading", "Agents") }
        // words: draft
        /// Where: This Mac empty agents note on an older helper. Longest: 64.
        static var updateMacForAgents: String { tr("FirstStart.updateMacForAgents", "Update Hypergravity on your computer to manage agents here.") }
        // words: draft
        /// Where: This Mac empty agents note when a current helper returns an empty list. Longest: 48.
        static var noAgentsFound: String { tr("FirstStart.noAgentsFound", "No agents available on your computer.") }
        // words: draft
        /// Where: This Mac agents note when fetching agents fails with a non-404 error. Longest: 48.
        static var agentsLoadFailed: String { tr("FirstStart.agentsLoadFailed", "Couldn’t load agents from your computer.") }

        // words: draft
        /// Where: Sidebar This Mac subtitle when no model is loaded and nothing is ready. Longest: 30.
        static var noAgentOrModel: String { tr("FirstStart.noAgentOrModel", "Not set up yet") }
        // words: draft
        /// Where: Sidebar This Mac subtitle when one agent is ready. Longest: 30.
        static func agentReady(_ name: String) -> String { tr("FirstStart.agentReady", "{1} ready", "\(name)") }
        // words: draft
        /// Where: Sidebar This Mac subtitle and PairView row note for ready agents. Longest: 30.
        static func agentsReady(_ count: Int) -> String { trPlural("CountWords.agent_ready", count, "{1} agent ready", "{1} agents ready", CountWords.number(count)) }
        // words: draft
        /// Where: Sidebar This Mac subtitle and PairView row note for ready models. Longest: 30.
        static func modelsReady(_ count: Int) -> String { trPlural("CountWords.model_ready", count, "{1} model ready", "{1} models ready", CountWords.number(count)) }

        // words: draft
        /// Where: PairView ready-to-work row title when at least one agent or model is ready. Longest: 60.
        static var pairReadyTitle: String { tr("FirstStart.pairReadyTitle", "Ready to work") }
        // words: draft
        /// Where: PairView ready-to-work row title when nothing is ready. Longest: 60.
        static var pairNotReadyTitle: String { tr("FirstStart.pairNotReadyTitle", "No agent or model ready") }
        // words: draft
        /// Where: PairView ready-to-work row note when nothing is ready. Longest: 60.
        static var pairNotReadyNote: String { tr("FirstStart.pairNotReadyNote", "Sign in to an agent or download a model on your computer.") }
        // words: draft
        /// Where: StartView error line when Start is triggered with no ready agent or model. Longest: 60.
        static var noWorkerToStart: String { tr("FirstStart.noWorkerToStart", "Sign in to an agent or download a model first.") }
    }

    // MARK: - Agreed goal and review

    enum Agreed {
        // words: draft
        static var label: String { tr("Agreed.label", "Agreed") }
        // words: draft
        static var empty: String { tr("Agreed.empty", "No agreed goal yet") }
        // words: draft
        static var edit: String { tr("Agreed.edit", "Edit") }
        // words: draft
        static var goal: String { tr("Agreed.goal", "Goal") }
        // words: draft
        static var decisions: String { tr("Agreed.decisions", "Decisions") }
        // words: draft
        static var boundaries: String { tr("Agreed.boundaries", "Boundaries") }
        // words: draft
        static var failed: String { tr("Agreed.failed", "Tried and failed") }
        // words: draft
        static var checks: String { tr("Agreed.checks", "Checks") }
        // words: draft
        static var save: String { tr("Agreed.save", "Save") }
        // words: draft
        static var cancel: String { tr("Agreed.cancel", "Cancel") }
        // words: draft
        static var saving: String { tr("Agreed.saving", "Saving") }
        // words: draft
        static func decisionsCount(_ count: Int) -> String { trPlural("CountWords.decision", count, "{1} decision", "{1} decisions", CountWords.number(count)) }
        // words: draft
        static func boundariesCount(_ count: Int) -> String { trPlural("CountWords.boundary", count, "{1} boundary", "{1} boundaries", CountWords.number(count)) }
        // words: draft
        static var goalPlaceholder: String { tr("Agreed.goalPlaceholder", "What this work should accomplish") }
        // words: draft
        static var decisionsPlaceholder: String { tr("Agreed.decisionsPlaceholder", "One decision per line") }
        // words: draft
        static var boundariesPlaceholder: String { tr("Agreed.boundariesPlaceholder", "One boundary per line") }
        // words: draft
        static var checksPlaceholder: String { tr("Agreed.checksPlaceholder", "One check per line") }
        // words: draft
        static var dismiss: String { tr("Agreed.dismiss", "Dismiss") }
        // words: draft
        static var loadLatest: String { tr("Agreed.loadLatest", "Load latest") }
        // words: draft
        static var opensDetails: String { tr("Agreed.opensDetails", "Shows or hides agreed details") }
        // words: draft
        static var reload: String { tr("Agreed.reload", "Reload") }
        // words: draft
        static var clearFailed: String { tr("Agreed.clearFailed", "Dismiss") }
        // words: draft
        static var hide: String { tr("Agreed.hide", "Done") }
        // words: draft
        static var conflict: String { tr("Agreed.conflict", "Updated elsewhere. Reload to review the latest version before saving.") }
    }

    /// The finished work held against what the person asked for.
    enum Finished {
        // words: draft
        static var allThere: String { tr("Finished.allThere", "Everything you asked for is done") }
        // words: draft
        static var settled: String { tr("Finished.settled", "Nothing left to finish") }
        // words: draft
        static func missing(_ missing: Int, of total: Int) -> String {
            total == 1
                ? tr("Finished.missingOne", "What you asked for is missing")
                : tr("Finished.missing", "{1} of {2} points missing", "\(CountWords.number(missing))", "\(CountWords.number(total))")
        }
        // words: draft
        static var unclear: String { tr("Finished.unclear", "Couldn’t check everything") }
        // words: draft
        static var noPoints: String { tr("Finished.noPoints", "No clear points to check") }
        // words: draft
        static var notChecked: String { tr("Finished.notChecked", "Not checked against what you asked for") }
        // words: draft
        static var failed: String { tr("Finished.failed", "Couldn’t check the work.") }
        // words: draft
        static func reading(_ name: String) -> String { tr("Finished.reading", "Checking with {1}", "\(name)") }
        // words: draft
        static func reads(_ name: String) -> String { tr("Finished.reads", "Checks with {1}", "\(name)") }
        // words: draft
        static var check: String { tr("Finished.check", "Check it") }
        // words: draft
        static var again: String { tr("Finished.again", "Look again") }
        // words: draft
        static var stale: String { tr("Finished.stale", "Checked before the latest changes") }
        // words: draft
        static var shown: String { tr("Finished.shown", "Shown") }
        // words: draft
        static var hidden: String { tr("Finished.hidden", "Hidden") }
        // words: draft
        static var finish: String { tr("Finished.finish", "Finish what’s missing") }
        // words: draft
        static var finishIntro: String { tr("Finished.finishIntro", "Finish what’s missing from what I asked for:") }
        // words: draft
        static var fine: String { tr("Finished.fine", "Skip") }
        // words: draft
        static var bringBack: String { tr("Finished.bringBack", "Include again") }
        // words: draft
        static var yourWords: String { tr("Finished.yourWords", "What you asked for") }
        // words: draft
        static var code: String { tr("Finished.code", "Code to review") }
        // words: draft
        static var extra: String { tr("Finished.extra", "Changed, though you didn’t ask") }
        // words: draft
        static var inTheAnswer: String { tr("Finished.inTheAnswer", "In the reply") }
        // words: draft
        static var done: String { tr("Finished.done", "Done") }
        // words: draft
        static var partly: String { tr("Finished.partly", "Partly done") }
        // words: draft
        static var isMissing: String { tr("Finished.isMissing", "Missing") }
        // words: draft
        static var unsure: String { tr("Finished.unsure", "Can’t tell") }
        // words: draft
        static var setAside: String { tr("Finished.setAside", "Skipped") }
        // words: draft
        static var setting: String { tr("Finished.setting", "Check finished work") }
        // words: draft
        static var settingWhy: String { tr("Finished.settingWhy", "Compares what you asked for with what was done. “When it’s free” uses a model already loaded on this computer.") }
        // words: draft
        static var settingOff: String { tr("Finished.settingOff", "Off") }
        // words: draft
        static var settingFree: String { tr("Finished.settingFree", "When it’s free") }
        // words: draft
        static var settingAlways: String { tr("Finished.settingAlways", "Always") }
    }

    enum Review {
        // words: draft
        static func readFirst(first: Int, total: Int) -> String {
            tr("Review.readFirst", "{1} of {2} lines to read first", "\(CountWords.number(first))", "\(CountWords.number(total))")
        }
        // words: draft
        static var packages: String { tr("Review.packages", "New packages") }
        // words: draft
        static var database: String { tr("Review.database", "Database change") }
        // words: draft
        static var auth: String { tr("Review.auth", "Sign-in change") }
        // words: draft
        static var money: String { tr("Review.money", "Payment or billing") }
        // words: draft
        static var key: String { tr("Review.key", "Key or secret change") }
        // words: draft
        static var command: String { tr("Review.command", "Runs a command") }
        // words: draft
        static var network: String { tr("Review.network", "New network address") }
        // words: draft
        static var build: String { tr("Review.build", "Build setting") }
        // words: draft
        static var agent: String { tr("Review.agent", "Agent instruction") }
        // words: draft
        static var deleted: String { tr("Review.deleted", "File removed") }
        // words: draft
        static var interface: String { tr("Review.interface", "Public interface") }
        // words: draft
        static var untested: String { tr("Review.untested", "Untested branch") }
        // words: draft
        static var moved: String { tr("Review.moved", "Moved code folded") }
        // words: draft
        static func reviewWith(_ agent: String) -> String { tr("Review.reviewWith", "Review with {1}", "\(agent)") }
        // words: draft
        static var reviewLocal: String { tr("Review.reviewLocal", "Review locally") }
        // words: draft
        static var reviewing: String { tr("Review.reviewing", "Reviewing changes against the goal") }
        // words: draft
        static var stale: String { tr("Review.stale", "Out of date after edits") }
        // words: draft
        static var reviewAgain: String { tr("Review.reviewAgain", "Review again") }
        // words: draft
        static var stop: String { tr("Review.stop", "Stop") }
        // words: draft
        static var noAgent: String { tr("Review.noAgent", "No agent ready on this computer to review these changes.") }
        // words: draft
        static var rounds: String { tr("Review.rounds", "Fix failed checks") } // words: draft
        static var roundsOff: String { tr("Review.roundsOff", "Off") } // words: draft
        static var roundsOn: String { tr("Review.roundsOn", "On") } // words: draft
        // words: draft
        static var roundsNote: String { tr("Review.roundsNote", "Sends failed checks back to the agent while each attempt makes progress.") } // words: draft
        // words: draft
        static var readFirstLabel: String { tr("Review.readFirstLabel", "Read first") }
        // words: draft
        static func readFirstHint(_ file: String) -> String { tr("Review.readFirstHint", "Opens {1}", "\(file)") }
        // words: draft
        static var findPlaceholder: String { tr("Review.findPlaceholder", "Find file or changed line") }
        // words: draft
        static var clear: String { tr("Review.clear", "Clear") }
        // words: draft
        static func showMore(_ count: Int) -> String { tr("Review.showMore", "Show {1} more", "\(CountWords.number(count))") }
        // words: draft
        static var reviewFailed: String { tr("Review.reviewFailed", "Review failed.") }
        // words: draft
        static var reviewCancelled: String { tr("Review.reviewCancelled", "Review stopped.") }
        // words: draft
        static func reviewSheetTitle(_ agent: String) -> String { tr("Review.reviewSheetTitle", "Review with {1}?", "\(agent)") }
        // words: draft
        static var reviewSheetLocalTitle: String { tr("Review.reviewSheetLocalTitle", "Review locally?") }
        // words: draft
        static func reviewSheetNote(_ agent: String) -> String {
            tr("Review.reviewSheetNote", "Sends these changes to {1} in read-only mode to compare against the agreed goal.", "\(agent)")
        }
        // words: draft
        static var reviewSheetLocalNote: String { tr("Review.reviewSheetLocalNote", "Uses the model on your computer in read-only mode. Nothing leaves your computer.") }
        // words: draft
        static var startReview: String { tr("Review.startReview", "Review") }
        // words: draft
        static func folded(_ why: String) -> String {
            switch why {
            case "moved": return moved
            case "lock": return tr("Review.folded", "Lock file folded")
            case "generated": return tr("Review.folded.2", "Generated file folded")
            case "whitespace": return tr("Review.folded.3", "Whitespace folded")
            case "renamed": return tr("Review.folded.4", "Renamed file folded")
            default: return why
            }
        }
        // words: draft
        static var blockedBucket: String { tr("Review.blockedBucket", "Needs you") }
        // words: draft
        static var flaggedBucket: String { tr("Review.flaggedBucket", "Read first") }
        // words: draft
        static var otherBucket: String { tr("Review.otherBucket", "Other files") }
        // words: draft
        static var fineBucket: String { tr("Review.fineBucket", "Reviewed and folded") }
        // words: draft
        static func fineWithReason(_ reason: String) -> String { tr("Review.fineWithReason", "{1}, {2}", "\(Copy.Changes.isFine)", "\(reason)") }
        // words: draft
        static func noteOnLine(_ line: Int) -> String { tr("Review.noteOnLine", "Line {1}", "\(CountWords.number(line))") }
    }

    // MARK: - Merge queue, hooks, pull requests, issues, and line origin

    enum MergeQueue {
        // words: draft
        static func mergeAll(_ count: Int, branch: String = "main") -> String {
            count == 1 ? tr("MergeQueue.mergeAll", "Merge into {1}", "\(branch)") : tr("MergeQueue.mergeAll.2", "Merge all {1}", "\(CountWords.number(count))")
        }
        // words: draft
        static func confirmTitle(_ count: Int, branch: String = "main") -> String {
            trPlural("MergeQueue.confirmTitle", count, "Merge {1} session into {2}?", "Merge {1} sessions into {2}?", "\(CountWords.number(count))", "\(branch)")
        }
        // words: draft
        static func confirmNote(branch: String = "main") -> String {
            tr("MergeQueue.confirmNote", "Merges in order, runs checks, and verifies lines in {1}.", "\(branch)")
        }
        // words: draft
        static var autoResolve: String { tr("MergeQueue.autoResolve", "Ask agents to resolve clashes") }
        // words: draft
        static var autoResolveNote: String { tr("MergeQueue.autoResolveNote", "Sends both versions and both goals.") }
        // words: draft
        static func confirmButton(_ count: Int) -> String { tr("MergeQueue.confirmButton", "Merge {1}", "\(CountWords.number(count))") }
        // words: draft
        static var heading: String { tr("MergeQueue.heading", "Merge queue") }
        // words: draft
        static func waitingFor(_ title: String) -> String { tr("MergeQueue.waitingFor", "Waiting for {1}", "\(title)") }
        // words: draft
        static var resolvingClash: String { tr("MergeQueue.resolvingClash", "Resolving clash") }
        // words: draft
        static func stackedOn(_ title: String) -> String { tr("MergeQueue.stackedOn", "Stacked on {1}", "\(title)") }
        // words: draft
        static var cancel: String { tr("MergeQueue.cancel", "Cancel") }
        // words: draft
        static func haltedLost(_ lines: Int, branch: String = "main") -> String {
            trPlural("MergeQueue.haltedLost", lines, "Merge queue stopped because {1} is missing from {2}.", "Merge queue stopped because {1} are missing from {2}.", "\(CountWords.lines(lines))", "\(branch)")
        }
        // words: draft
        static func trashIn(hours: Int) -> String { tr("MergeQueue.trashIn", "Moves to Trash in {1} h", "\(CountWords.number(hours))") }
        // words: draft
        static func trashedAfterDay(branch: String = "main") -> String {
            tr("MergeQueue.trashedAfterDay", "Moved copy to Trash after 1 day in {1}", "\(branch)")
        }
        // words: draft
        static var autoTrashRule: String { tr("MergeQueue.autoTrashRule", "Move verified copies to Trash") }
        // words: draft
        static var stripNamesRule: String { tr("MergeQueue.stripNamesRule", "Leave agent names out of commits") }
        // words: draft
        static func fetchRule(branch: String = "main") -> String {
            tr("MergeQueue.fetchRule", "Fetch {1} before starting or merging", "\(branch)")
        }
        // words: draft
        static var hostAccountRule: String { tr("MergeQueue.hostAccountRule", "Account for this project") }
        // words: draft
        static var changeOnMac: String { tr("MergeQueue.changeOnMac", "Change on your computer.") }
        // words: draft
        static var cancelling: String { tr("MergeQueue.cancelling", "Canceling") }
        // words: draft
        static var autoTrashOff: String { tr("MergeQueue.autoTrashOff", "Off") }
        // words: draft
        static func autoTrashHours(_ hours: Int) -> String {
            if hours == 1 { return tr("MergeQueue.autoTrashHours", "1 hour") }
            if hours == 24 { return tr("MergeQueue.autoTrashHours.2", "1 day") }
            if hours % 24 == 0 { return tr("MergeQueue.autoTrashHours.3", "{1} days", "\(CountWords.number(hours / 24))") }
            return tr("MergeQueue.autoTrashHours.4", "{1} hours", "\(CountWords.number(hours))")
        }
        // words: draft
        static var ruleOn: String { tr("MergeQueue.ruleOn", "On") }
        // words: draft
        static var ruleOff: String { tr("MergeQueue.ruleOff", "Off") }
        // words: draft
        static var fetchRuleOn: String { tr("MergeQueue.fetchRuleOn", "Fetches before starting or merging.") }
        // words: draft
        static var fetchRuleOff: String { tr("MergeQueue.fetchRuleOff", "Uses the local branch until you fetch.") }
        // words: draft
        static func everythingIn(_ branch: String = "main") -> String { tr("MergeQueue.everythingIn", "Everything is in {1}", "\(branch)") }
        // words: draft
        static var readyOutsideQueue: String { tr("MergeQueue.readyOutsideQueue", "Ready outside queue") }
        // words: draft
        static func inMainTrashNote(_ branch: String = "main") -> String {
            tr("MergeQueue.inMainTrashNote", "In {1}, copies move to Trash after 1 day.", "\(branch)")
        }
        // words: draft
        static var autoTrashNever: String { tr("MergeQueue.autoTrashNever", "Never") }
        // words: draft
        static var autoTrashDay: String { tr("MergeQueue.autoTrashDay", "1 day") }
        // words: draft
        static var autoTrashWeek: String { tr("MergeQueue.autoTrashWeek", "7 days") }
        // words: draft
        static var revokeHooks: String { tr("MergeQueue.revokeHooks", "Revoke trusted hooks") }
        // words: draft
        static var publishProject: String { tr("MergeQueue.publishProject", "Publish repository") }
        // words: draft
        static var publishName: String { tr("MergeQueue.publishName", "Repository name") }
        // words: draft
        static var publishPrivate: String { tr("MergeQueue.publishPrivate", "Private") }
        // words: draft
        static var publishPublic: String { tr("MergeQueue.publishPublic", "Public") }
        // words: draft
        static var publishButton: String { tr("MergeQueue.publishButton", "Publish") }
        // words: draft
        static var publishing: String { tr("MergeQueue.publishing", "Publishing") }
        // words: draft
        static var showMore: String { tr("MergeQueue.showMore", "Show more") }
        // words: draft
        static var checkingRequests: String { tr("MergeQueue.checkingRequests", "Checking pull requests") }
        // words: draft
        static var checkingIssues: String { tr("MergeQueue.checkingIssues", "Checking issues") }
        // words: draft
        static var rulesHeading: String { tr("MergeQueue.rulesHeading", "Settings") }
        // words: draft
        static var pullRequestsHeading: String { tr("MergeQueue.pullRequestsHeading", "Pull requests") }
        // words: draft
        static var issuesSearch: String { tr("MergeQueue.issuesSearch", "Search issues") }
        // words: draft
        static var targetBranch: String { tr("MergeQueue.targetBranch", "Target branch") }
        // words: draft
        static var remoteCreated: String { tr("MergeQueue.remoteCreated", "Repository published") }
        // words: draft
        static func issuePrompt(number: Int, title: String) -> String {
            "Work on issue #\(number): \(title)"
        }
    }

    enum Hook {
        // words: draft
        static func runs(_ name: String, _ summary: String) -> String {
            tr("Hook.runs", "Hook {1} runs `{2}`", "\(name)", "\(summary)")
        }
        // words: draft
        static var trust: String { tr("Hook.trust", "Allow hook") }
        // words: draft
        static var changed: String { tr("Hook.changed", "This hook changed since you allowed it.") }
        // words: draft
        static var missingHash: String { tr("Hook.missingHash", "This hook wasn’t allowed because its approval has no file hash. Review and trust it again.") }
        // words: draft
        static var show: String { tr("Hook.show", "Show hook") }
        // words: draft
        static var hide: String { tr("Hook.hide", "Hide hook") }
    }

    enum PullRequest {
        static var openPage: String { tr("PullRequest.openPage", "Walk through") } // words: draft
        static var bitbucketSignIn: String { tr("PullRequest.bitbucketSignIn", "Add your Bitbucket Cloud key in Task tools on your computer.") } // words: draft
        // words: draft
        static func tab(_ number: Int) -> String { tr("PullRequest.tab", "PR {1}", "\(number)") }
        // words: draft
        static var wakeToggle: String { tr("PullRequest.wakeToggle", "Wake agent on failures") }
        // words: draft
        static var wakeNote: String { tr("PullRequest.wakeNote", "Edits and checks locally. Never pushes or replies on its own.") }
        // words: draft
        static var merge: String { tr("PullRequest.merge", "Merge pull request") }
        // words: draft
        static var squash: String { tr("PullRequest.squash", "Squash and merge") }
        // words: draft
        static var enableAutoMerge: String { tr("PullRequest.enableAutoMerge", "Enable auto-merge") }
        // words: draft
        static var disableAutoMerge: String { tr("PullRequest.disableAutoMerge", "Disable auto-merge") }
        // words: draft
        static var markReady: String { tr("PullRequest.markReady", "Mark ready") }
        // words: draft
        static var close: String { tr("PullRequest.close", "Close") }
        // words: draft
        static var reopen: String { tr("PullRequest.reopen", "Reopen") }
        // words: draft
        static var postReply: String { tr("PullRequest.postReply", "Post reply") }
        // words: draft
        static var pushUpdate: String { tr("PullRequest.pushUpdate", "Push update") }
        // words: draft
        static func retargetTo(_ branch: String) -> String { tr("PullRequest.retargetTo", "Retarget to {1}", "\(branch)") }
        // words: draft
        static var filterMine: String { tr("PullRequest.filterMine", "Mine") }
        // words: draft
        static var filterReview: String { tr("PullRequest.filterReview", "Needs review") }
        // words: draft
        static var filterOpen: String { tr("PullRequest.filterOpen", "All open") }
        // words: draft
        static var empty: String { tr("PullRequest.empty", "No open pull requests") }
        // words: draft
        static func openOn(_ host: String) -> String { tr("PullRequest.openOn", "Open on {1}", "\(host)") }
        // words: draft
        static func notSignedIn(host: String, command: String) -> String {
            tr("PullRequest.notSignedIn", "Not signed in to {1}. Run `{2}` in Terminal.", "\(host)", "\(command)")
        }
        // words: draft
        static var draftLabel: String { tr("PullRequest.draftLabel", "Suggested text, edit before sending") }
        // words: draft
        static var heading: String { tr("PullRequest.heading", "Pull requests") }
        // words: draft
        static var checking: String { tr("PullRequest.checking", "Checking pull requests") }
        // words: draft
        static var showMore: String { tr("PullRequest.showMore", "Show more") }
        // words: draft
        static func commentsHeading(_ unresolved: Int) -> String {
            unresolved > 0 ? tr("PullRequest.commentsHeading", "Comments, {1} unresolved", "\(CountWords.number(unresolved))") : tr("PullRequest.commentsHeading.2", "Comments")
        }
        // words: draft
        static var replyPlaceholder: String { tr("PullRequest.replyPlaceholder", "Write a reply") }
        // words: draft
        static var posting: String { tr("PullRequest.posting", "Posting") }
        // words: draft
        static var localEditsOnly: String { tr("PullRequest.localEditsOnly", "Local edits only until you push.") }
        // words: draft
        static var watchStopped: String { tr("PullRequest.watchStopped", "Stopped. The last attempts made no changes.") }
        // words: draft
        static var resolved: String { tr("PullRequest.resolved", "Resolved") }
        static var outdated: String { tr("PullRequest.outdated", "Earlier version") } // words: draft
        // words: draft
        static var drafting: String { tr("PullRequest.drafting", "Drafting") }
        // words: draft
        static var draftText: String { tr("PullRequest.draftText", "Draft text") }
        // words: draft
        static var gitOptions: String { tr("PullRequest.gitOptions", "Git options") }
        // words: draft
        static var autoMergeOn: String { tr("PullRequest.autoMergeOn", "Auto-merge on") }
        // words: draft
        static var autoMergeOff: String { tr("PullRequest.autoMergeOff", "Auto-merge off") }
        // words: draft
        static var reviewers: String { tr("PullRequest.reviewers", "Reviewers") }
        // words: draft
        static func confirmMerge(_ number: Int, sha: String?) -> String {
            if let sha, !sha.isEmpty { return tr("PullRequest.confirmMerge", "Merge pull request {1} at {2}?", "\(number)", "\(sha)") }
            return tr("PullRequest.confirmMerge.2", "Merge pull request {1}?", "\(number)")
        }
        // words: draft
        static func confirmSquash(_ number: Int, sha: String?) -> String {
            if let sha, !sha.isEmpty { return tr("PullRequest.confirmSquash", "Squash and merge pull request {1} at {2}?", "\(number)", "\(sha)") }
            return tr("PullRequest.confirmSquash.2", "Squash and merge pull request {1}?", "\(number)")
        }
        // words: draft
        static func confirmClose(_ number: Int) -> String {
            tr("PullRequest.confirmClose", "Close pull request {1}?", "\(number)")
        }
        // words: draft
        static var confirmNote: String { tr("PullRequest.confirmNote", "This runs on the remote host right away.") }
        // words: draft
        static var noDetails: String { tr("PullRequest.noDetails", "Update Hypergravity on your computer to use pull request actions.") }
        // words: draft
        static var noPullRequest: String { tr("PullRequest.noPullRequest", "No pull request") }
        // words: draft
        static var loading: String { tr("PullRequest.loading", "Checking pull request") }
        // words: draft
        static var checksHeading: String { tr("PullRequest.checksHeading", "Checks") }
        // words: draft
        static var noChecks: String { tr("PullRequest.noChecks", "No checks reported") }
        // words: draft
        static var allChecksPassed: String { tr("PullRequest.allChecksPassed", "All checks passed") }
        // words: draft
        static var checksRunning: String { tr("PullRequest.checksRunning", "Checks running") }
        // words: draft
        static var commentsHeading: String { tr("PullRequest.commentsHeading.3", "Comments") }
        // words: draft
        static func commentsUnresolved(_ count: Int) -> String {
            tr("PullRequest.commentsUnresolved", "Comments, {1} unresolved", "\(CountWords.number(count))")
        }
        // words: draft
        static var noComments: String { tr("PullRequest.noComments", "No comments") }
        // words: draft
        static func intoBranch(_ branch: String) -> String { tr("PullRequest.intoBranch", "Into {1}", "\(branch)") }
        // words: draft
        static var fallbackTab: String { tr("PullRequest.fallbackTab", "PR") }
    }

    enum Issues {
        // words: draft
        static var heading: String { tr("Issues.heading", "Issues") }
        // words: draft
        static var empty: String { tr("Issues.empty", "No open issues") }
        // words: draft
        static var startSession: String { tr("Issues.startSession", "Start session") }
        // words: draft
        static var taintedNote: String { tr("Issues.taintedNote", "This session read outside text. Commands and sends ask first.") }
        // words: draft
        static var searchPrompt: String { tr("Issues.searchPrompt", "Search issues") }
        // words: draft
        static var checking: String { tr("Issues.checking", "Checking issues") }
        // words: draft
        static var starting: String { tr("Issues.starting", "Starting") }
    }

    enum WhyLine {
        // words: draft
        static var menuItem: String { tr("WhyLine.menuItem", "Why is this line here?") }
        // words: draft
        static var heading: String { tr("WhyLine.heading", "Why is this line here?") }
        // words: draft
        static var checking: String { tr("WhyLine.checking", "Checking history") }
        // words: draft
        static var missing: String { tr("WhyLine.missing", "Not committed yet") }
        // words: draft
        static var openMessage: String { tr("WhyLine.openMessage", "Open message") }
        // words: draft
        static var commit: String { tr("WhyLine.commit", "Commit") }
        // words: draft
        static var earlierHistory: String { tr("WhyLine.earlierHistory", "Earlier history") }
        // words: draft
        static var heldBackNote: String { tr("WhyLine.heldBackNote", "Request text is hidden.") }
        // words: draft
        static var timedOut: String { tr("WhyLine.timedOut", "Still reading history. Try again in a moment.") }
        // words: draft
        static var cancel: String { tr("WhyLine.cancel", "Cancel") }
        // words: draft
        static func outside(author: String?, date: String?) -> String {
            if let author, !author.isEmpty, let date, !date.isEmpty {
                return tr("WhyLine.outside", "Committed by {1} on {2}, outside Hypergravity", "\(author)", "\(date)")
            }
            if let author, !author.isEmpty {
                return tr("WhyLine.outside.2", "Committed by {1}, outside Hypergravity", "\(author)")
            }
            if let date, !date.isEmpty {
                return tr("WhyLine.outside.3", "Committed on {1}, outside Hypergravity", "\(date)")
            }
            return tr("WhyLine.outside.4", "Committed outside Hypergravity")
        }
    }

    // MARK: - Web, tools, and skills

    enum Tools {
        // words: draft
        /// Where: row under models on This Mac / Your Mac, and the Tools page title. Longest: 12.
        static var title: String { tr("Tools.title", "Tools") }
        // words: draft
        /// Where: back button on Mac Tools page. Longest: 16.
        static var back: String { tr("Tools.back", "This computer") }
        // words: draft
        /// Where: search field prompt and VoiceOver label on Tools. Longest: 30.
        static var searchPlaceholder: String { tr("Tools.searchPlaceholder", "Search servers and skills") }
        // words: draft
        static var searchLabel: String { tr("Tools.searchLabel", "Search servers and skills") }
        // words: draft
        /// Where: shown when search matches no servers or skills. Longest: 36.
        static var noMatch: String { tr("Tools.noMatch", "No matching servers or skills") }
        // words: draft
        /// Where: filled primary button on Tools. Longest: 16.
        static var addServer: String { tr("Tools.addServer", "Add server") }
        // words: draft
        /// Where: filled button when the helper cannot be reached. Longest: 14.
        static var tryAgain: String { tr("Tools.tryAgain", "Try again") }

        // words: draft
        /// Where: Web section heading and toggle title. Longest: 28.
        static var webHeading: String { tr("Tools.webHeading", "Web") }
        // words: draft
        static var webTitle: String { tr("Tools.webTitle", "Web search and reading") }
        // words: draft
        /// Where: explanation below the Web switch on Mac and iPhone. Longest: 120.
        static var webNote: String { tr("Tools.webNote", "Search terms and page addresses go online. Ask and Plan keep web tools off.") }
        // words: draft
        static var webNotePhone: String { tr("Tools.webNotePhone", "Search terms and page addresses go online. Ask and Plan keep web tools off.") }
        // words: draft
        /// Where: Web provider and domain configuration rows. Longest: 24 each.
        static var provider: String { tr("Tools.provider", "Provider") }
        // words: draft
        static var providerDuckDuckGo: String { tr("Tools.providerDuckDuckGo", "DuckDuckGo") }
        // words: draft
        static var providerCustom: String { tr("Tools.providerCustom", "Custom") }
        // words: draft
        static var providerChange: String { tr("Tools.providerChange", "Change") }
        // words: draft
        static var allowedDomains: String { tr("Tools.allowedDomains", "Allowed domains") }
        // words: draft
        static var allowedDomainsEmpty: String { tr("Tools.allowedDomainsEmpty", "None yet") }
        // words: draft
        static var allowedDomainsEdit: String { tr("Tools.allowedDomainsEdit", "Edit") }
        // words: draft
        static var blockedDomains: String { tr("Tools.blockedDomains", "Blocked domains") }
        // words: draft
        /// Where: warning when editing a custom web search address with a new origin. Longest: 60.
        static var originChangeWarning: String { tr("Tools.originChangeWarning", "Changing this address deletes the saved key.") }

        // words: draft
        /// Where: MCP servers section heading and empty state. Longest: 36.
        static var serversHeading: String { tr("Tools.serversHeading", "MCP servers") }
        // words: draft
        static var serversEmpty: String { tr("Tools.serversEmpty", "No MCP servers added yet") }
        // words: draft
        /// Where: trailing summary counts beside MCP servers heading. Longest: 24 each.
        static func serversActive(_ count: Int) -> String { tr("Tools.serversActive", "{1} active", "\(CountWords.number(count))") }
        // words: draft
        static func serversNeedSignIn(_ count: Int) -> String {
            trPlural("Tools.serversNeedSignIn", count, "{1} needs sign-in", "{1} need sign-in", "\(CountWords.number(count))")
        }

        // words: draft
        /// Where: MCP server status labels. Longest: 24 each.
        static var stateReady: String { tr("Tools.stateReady", "Ready") }
        // words: draft
        static var stateConnecting: String { tr("Tools.stateConnecting", "Connecting") }
        // words: draft
        static var stateSigningIn: String { tr("Tools.stateSigningIn", "Waiting for sign-in") }
        // words: draft
        static var stateSignInNeeded: String { tr("Tools.stateSignInNeeded", "Sign-in needed") }
        // words: draft
        static var stateOff: String { tr("Tools.stateOff", "Off") }
        // words: draft
        static var stateStopped: String { tr("Tools.stateStopped", "Stopped") }
        // words: draft
        static var stateFailed: String { tr("Tools.stateFailed", "Failed") }
        // words: draft
        static var stateTooManyTools: String { tr("Tools.stateTooManyTools", "Too many tools") }

        // words: draft
        /// Where: warning shown before saving a local command MCP server. Longest: 110.
        static var stdioWarning: String { tr("Tools.stdioWarning", "This command runs on your computer with your account. It does not receive your Hypergravity pairing key.") }
        // words: draft
        /// Where: note beside a tool whose server marks it read-only. Longest: 32.
        static var claimsReadOnly: String { tr("Tools.claimsReadOnly", "Server claims read-only") }
        // words: draft
        /// Where: warning on a tool whose schema changed after approval. Longest: 80.
        static var schemaChanged: String { tr("Tools.schemaChanged", "This tool changed since you allowed it. Review before allowing again.") }
        // words: draft
        /// Where: notice on a server exposing more than 64 tools. Longest: 90.
        static func tooManyTools(_ count: Int) -> String {
            tr("Tools.tooManyTools", "This server lists {1} tools. Choose up to 64 to save conversation length.", "\(CountWords.number(count))")
        }
        // words: draft
        /// Where: agent coverage line on server detail. Longest: 30.
        static func agentCoverage(_ count: Int, of total: Int = 4) -> String {
            tr("Tools.agentCoverage", "Used by {1} of {2} agents", "\(CountWords.number(count))", "\(CountWords.number(total))")
        }

        // words: draft
        /// Where: buttons and trust segments on server detail. Longest: 16 each.
        static var signIn: String { tr("Tools.signIn", "Sign in") }
        // words: draft
        static var signInFailed: String { tr("Tools.signInFailed", "Sign-in failed") }
        // words: draft
        static var cancel: String { tr("Tools.cancel", "Cancel") }
        // words: draft
        static var save: String { tr("Tools.save", "Save") }
        // words: draft
        static var add: String { tr("Tools.add", "Add") }
        // words: draft
        static var stop: String { tr("Tools.stop", "Stop") }
        // words: draft
        static var retry: String { tr("Tools.retry", "Retry") }
        // words: draft
        static var remove: String { tr("Tools.remove", "Remove") }
        // words: draft
        static var trustAsk: String { tr("Tools.trustAsk", "Ask") }
        // words: draft
        static var trustAllow: String { tr("Tools.trustAllow", "Allow") }
        // words: draft
        static var trustBlocked: String { tr("Tools.trustBlocked", "Block") }

        // words: draft
        /// Where: confirmation before removing an MCP server. Longest: 100.
        static func removeServerTitle(_ name: String) -> String { tr("Tools.removeServerTitle", "Remove {1} server?", "\(name)") }
        // words: draft
        static var removeServerNote: String { tr("Tools.removeServerNote", "Stops its connection and deletes saved keys. Existing sessions keep their history.") }

        // words: draft
        /// Where: Skills section heading, empty state, actions, and overflow links.
        static var skillsHeading: String { tr("Tools.skillsHeading", "Skills") }
        // words: draft
        static var skillsEmpty: String { tr("Tools.skillsEmpty", "No skills found. Add a folder or place a SKILL.md in a project.") }
        // words: draft
        static var addFolder: String { tr("Tools.addFolder", "Add folder") }
        // words: draft
        static var forgetFolder: String { tr("Tools.forgetFolder", "Forget") }
        // words: draft
        static var enable: String { tr("Tools.enable", "Enable") }
        // words: draft
        static var hide: String { tr("Tools.hide", "Hide") }
        // words: draft
        static var revealInFinder: String { tr("Tools.revealInFinder", "Reveal in Finder") }
        // words: draft
        static func showAll(_ count: Int) -> String { tr("Tools.showAll", "Show all {1}", "\(CountWords.number(count))") }
        // words: draft
        static var showFewer: String { tr("Tools.showFewer", "Show fewer") }

        // words: draft
        /// Where: skill detail capability cues and warnings.
        static var cueCommands: String { tr("Tools.cueCommands", "Mentions commands") }
        // words: draft
        static var cueNetwork: String { tr("Tools.cueNetwork", "Mentions network") }
        // words: draft
        static var cueOutsideFiles: String { tr("Tools.cueOutsideFiles", "Mentions outside files") }
        // words: draft
        static var skillUnseenWarning: String { tr("Tools.skillUnseenWarning", "This skill contains invisible characters. Review before enabling.") }
        // words: draft
        static var skillShadowed: String { tr("Tools.skillShadowed", "Hidden by a project skill with the same name.") }

        // words: draft
        /// Where: scanning state and phone-only boundary note. Longest: 40 each.
        static var looking: String { tr("Tools.looking", "Checking MCP servers and skills") }
        // words: draft
        static var finishOnMac: String { tr("Tools.finishOnMac", "Use Hypergravity on your computer for this.") }

        // words: draft
        /// Where: approval lines for web searches, web reads, and MCP tools.
        static func approveSearch(_ query: String) -> String { tr("Tools.approveSearch", "Waiting to search the web for “{1}”", "\(query)") }
        // words: draft
        static func approveFetch(_ place: String) -> String { tr("Tools.approveFetch", "Waiting to read {1}", "\(place)") }
        // words: draft
        static func approveTool(_ tool: String, on server: String) -> String { tr("Tools.approveTool", "Waiting to run `{1}` on {2}", "\(tool)", "\(server)") }

        // words: draft
        /// Where: session taint banner and external-agent note. Longest: 110.
        static func outsideReadNotice(_ first: String, moreCount: Int = 0) -> String {
            if moreCount <= 0 {
                return tr("Tools.outsideReadNotice", "Read outside text from {1}. Every command now asks for approval.", "\(first)")
            }
            return trPlural("Tools.outsideReadNotice.2", moreCount, "Read outside text from {1} and {2} more. Every command now asks for approval.", "Read outside text from {1} and {2} more. Every command now asks for approval.", "\(first)", "\(CountWords.number(moreCount))")
        }
        // words: draft
        static var outsideReadExternalNote: String { tr("Tools.outsideReadExternalNote", "Commands already started by this agent may finish.") }

        // words: draft
        /// Where: Reset care button and confirmation on a tainted session.
        static var resetCare: String { tr("Tools.resetCare", "Restore mode") }
        // words: draft
        static var resetCareTitle: String { tr("Tools.resetCareTitle", "Restore session mode?") }
        // words: draft
        static var resetCareNote: String { tr("Tools.resetCareNote", "Commands and sends follow your session mode again.") }

        // words: draft
        /// Where: errors for disabled web access, older helpers, and failed servers.
        static var webDisabled: String { tr("Tools.webDisabled", "Web access is turned off. Turn it on under This computer, Tools.") }
        // words: draft
        static var updateMac: String { tr("Tools.updateMac", "Update Hypergravity on your computer to manage web access, MCP servers, and skills.") }
        // words: draft
        static func serverFailed(_ name: String) -> String { tr("Tools.serverFailed", "{1} couldn’t start. Other MCP servers still work.", "\(name)") }

        // words: draft
        /// Where: Mac Tools forms, detail rows, and inline notes.
        static var serverName: String { tr("Tools.serverName", "Name") }
        // words: draft
        static let serverNamePlaceholder = "Linear"
        // words: draft
        static var transport: String { tr("Tools.transport", "Connection") }
        // words: draft
        static var transportHTTP: String { tr("Tools.transportHTTP", "Remote address") }
        // words: draft
        static var transportStdio: String { tr("Tools.transportStdio", "Local command") }
        // words: draft
        static var serverURL: String { tr("Tools.serverURL", "Address") }
        // words: draft
        static let serverURLPlaceholder = "https://mcp.example.com/mcp"
        // words: draft
        static var serverCommand: String { tr("Tools.serverCommand", "Command") }
        // words: draft
        static let serverCommandPlaceholder = "npx"
        // words: draft
        static var serverArgs: String { tr("Tools.serverArgs", "Arguments") }
        // words: draft
        static let serverArgsPlaceholder = "-y server-package"
        // words: draft
        static var serverEnvKeys: String { tr("Tools.serverEnvKeys", "Environment variables") }
        // words: draft
        static var serverEnvKeysPlaceholder: String { tr("Tools.serverEnvKeysPlaceholder", "One name per line") }
        // words: draft
        static var serverAuth: String { tr("Tools.serverAuth", "Sign-in") }
        // words: draft
        static var authNone: String { tr("Tools.authNone", "None") }
        // words: draft
        static var authOAuth: String { tr("Tools.authOAuth", "OAuth") }
        // words: draft
        static var authHeader: String { tr("Tools.authHeader", "Header key") }
        // words: draft
        static var authEnv: String { tr("Tools.authEnv", "Environment key") }
        // words: draft
        static var serverHeaderName: String { tr("Tools.serverHeaderName", "Header name") }
        // words: draft
        static let serverHeaderPlaceholder = "Authorization"
        // words: draft
        static var serverScope: String { tr("Tools.serverScope", "Scope") }
        // words: draft
        static var scopeGlobal: String { tr("Tools.scopeGlobal", "Global") }
        // words: draft
        static var scopeProject: String { tr("Tools.scopeProject", "Project") }
        // words: draft
        static var serverProject: String { tr("Tools.serverProject", "Project folder") }
        // words: draft
        static let serverProjectPlaceholder = "/path/to/project"
        // words: draft
        static var chooseFolder: String { tr("Tools.chooseFolder", "Choose") }
        // words: draft
        static var serverTimeout: String { tr("Tools.serverTimeout", "Timeout (seconds)") }
        // words: draft
        static var customURL: String { tr("Tools.customURL", "Search address") }
        // words: draft
        static let customURLPlaceholder = "https://search.example.com/query"
        // words: draft
        static let allowedDomainsPlaceholder = "docs.rs, github.com"
        // words: draft
        static var blockedDomainsPlaceholder: String { tr("Tools.blockedDomainsPlaceholder", "One domain per line") }
        // words: draft
        static var webKeyLabel: String { tr("Tools.webKeyLabel", "API key") }
        // words: draft
        static var webKeyPlaceholder: String { tr("Tools.webKeyPlaceholder", "Paste key") }
        // words: draft
        static var clearKey: String { tr("Tools.clearKey", "Clear key") }
        // words: draft
        static var secretHeading: String { tr("Tools.secretHeading", "Sign-in") }
        // words: draft
        static var secretSaved: String { tr("Tools.secretSaved", "Saved") }
        // words: draft
        static var secretNotSet: String { tr("Tools.secretNotSet", "Not set") }
        // words: draft
        static var secretValuePlaceholder: String { tr("Tools.secretValuePlaceholder", "Paste value") }
        // words: draft
        static var envKeyName: String { tr("Tools.envKeyName", "Variable name") }
        // words: draft
        static let envKeyPlaceholder = "API_TOKEN"
        // words: draft
        static var processHeading: String { tr("Tools.processHeading", "Running process") }
        // words: draft
        static var toolsListHeading: String { tr("Tools.toolsListHeading", "Tools") }
        // words: draft
        static var noToolsYet: String { tr("Tools.noToolsYet", "No tools reported yet") }
        // words: draft
        static var scriptsHeading: String { tr("Tools.scriptsHeading", "Scripts") }
        // words: draft
        static var allowedToolsHeading: String { tr("Tools.allowedToolsHeading", "Allowed tools") }
        // words: draft
        static var previewHeading: String { tr("Tools.previewHeading", "SKILL.md") }
        // words: draft
        static var detailsHeading: String { tr("Tools.detailsHeading", "Details") }
        // words: draft
        static var cuesHeading: String { tr("Tools.cuesHeading", "Capabilities") }
        // words: draft
        static var skillFoldersHeading: String { tr("Tools.skillFoldersHeading", "Skill folders") }
        // words: draft
        static var forgetFolderTitle: String { tr("Tools.forgetFolderTitle", "Forget this folder?") }
        // words: draft
        static var forgetFolderNote: String { tr("Tools.forgetFolderNote", "Hypergravity stops looking here. Files on disk stay untouched.") }
        // words: draft
        static var done: String { tr("Tools.done", "Done") }
        // words: draft
        static var clear: String { tr("Tools.clear", "Clear") }
        // words: draft
        static var missingServer: String { tr("Tools.missingServer", "This server is no longer available.") }
        // words: draft
        static var missingSkill: String { tr("Tools.missingSkill", "This skill is no longer available.") }
        // words: draft
        static var invalidURL: String { tr("Tools.invalidURL", "Enter an HTTPS address, or an HTTP address on localhost.") }
        // words: draft
        static var nameRequired: String { tr("Tools.nameRequired", "Enter a name.") }
        // words: draft
        static var commandRequired: String { tr("Tools.commandRequired", "Enter a command.") }
        // words: draft
        static var projectRequired: String { tr("Tools.projectRequired", "Choose a project folder.") }
        // words: draft
        static var invalidTimeout: String { tr("Tools.invalidTimeout", "Enter a timeout from 5 to 3,600 seconds.") }
        // words: draft
        static var envKeyRequired: String { tr("Tools.envKeyRequired", "Enter a variable name.") }
        // words: draft
        static var headerNameRequired: String { tr("Tools.headerNameRequired", "Enter a header name.") }
        // words: draft
        static var requestTimedOut: String { tr("Tools.requestTimedOut", "Request timed out. Try again.") }
        // words: draft
        static var webSaving: String { tr("Tools.webSaving", "Web settings are still saving. Try again in a moment.") }
        // words: draft
        static func loadedLimit(_ count: Int) -> String {
            tr("Tools.loadedLimit", "This MCP server lists {1} tools. Only the first 64 are loaded here.", CountWords.number(count)) // words: draft
        }
        static var tooManyToolsCapped: String { tr("Tools.tooManyToolsCapped", "This server lists more than 64 tools. Only the first 64 are loaded here.") }
    }

    // MARK: - Limits, hand-over, guards, races, and split work

    enum Limits {
        // words: draft
        static var thisWeek: String { tr("Limits.thisWeek", "This week") } // words: draft
        // words: draft
        static var heading: String { tr("Limits.heading", "Plan limits") } // words: draft
        // words: draft
        static var usedThisWeek: String { tr("Limits.usedThisWeek", "Used this week") } // words: draft
        // words: draft
        static var resets: String { tr("Limits.resets", "Resets") } // words: draft
        // words: draft
        static var week: String { tr("Limits.week", "Week") } // words: draft
        // words: draft
        static func weekOf(_ model: String) -> String { tr("Limits.weekOf", "Week, {1}", "\(model)") } // words: draft
        // words: draft
        static func percent(_ percent: Int) -> String { tr("Limits.percent", "{1}%", "\(CountWords.number(percent))") } // words: draft
        // words: draft
        static var startedOverUnchecked: String { tr("Limits.startedOverUnchecked", "limit reset, not checked yet") } // words: draft
        // words: draft
        static var notCheckedYet: String { tr("Limits.notCheckedYet", "Not checked since reset") } // words: draft
        // words: draft
        static func named(_ name: String, _ value: String) -> String { tr("Limits.named", "{1}: {2}", "\(name)", "\(value)") } // words: draft
        // words: draft
        static func resetsAfter(_ line: String, _ moment: String) -> String { tr("Limits.resetsAfter", "{1}, resets {2}", "\(line)", "\(moment)") } // words: draft
        // words: draft
        static func lastsUntil(_ moment: String) -> String { tr("Limits.lastsUntil", "At this pace, it lasts until {1}", "\(moment)") } // words: draft
        // words: draft
        static func asOf(_ moment: String) -> String { tr("Limits.asOf", "Updated {1}", "\(moment)") } // words: draft
    }

    enum Workers {
        // words: draft
        static var heading: String { tr("Workers.heading", "Agents and limits") }
        // words: draft
        static var aheadOfPace: String { tr("Workers.aheadOfPace", "Running ahead of pace") }
        // words: draft
        static var roomForLongWork: String { tr("Workers.roomForLongWork", "Room for long work") }
        // words: draft
        static var paceTight: String { tr("Workers.paceTight", "Usage pace is tight") }
        // words: draft
        static var noFinishedSessions: String { tr("Workers.noFinishedSessions", "No finished sessions yet") }
        // words: draft
        static var deletedSession: String { tr("Workers.deletedSession", "Deleted session") }
        // words: draft
        static var usageHeading: String { tr("Workers.usageHeading", "Usage, last 7 days") }
        // words: draft
        static func writtenTokens(_ value: String) -> String { tr("Workers.writtenTokens", "{1} written", value) }  // words: draft
        static var unknownModel: String { tr("Workers.unknownModel", "Model not reported") }  // words: draft
        static var noUsageRecorded: String { tr("Workers.noUsageRecorded", "No usage recorded in the last 7 days") }
        // words: draft
        static var noCostReported: String { tr("Workers.noCostReported", "Doesn’t report cost") }
        // words: draft
        static var checkingStatus: String { tr("Workers.checkingStatus", "Checking status") }
        // words: draft
        static var loadingUsage: String { tr("Workers.loadingUsage", "Loading usage") }
        // words: draft
        static var autoHandOver: String { tr("Workers.autoHandOver", "Hand over automatically when a limit is reached") }
        // words: draft
        static var suggestLocal: String { tr("Workers.suggestLocal", "Suggest a model on this computer when a limit is low") }
        // words: draft
        static var changeDefaultsOnMac: String { tr("Workers.changeDefaultsOnMac", "Change defaults on your computer.") }
        // words: draft
        static var stopGuards: String { tr("Workers.stopGuards", "Stop guards") }
        // words: draft
        static var noSnapshotNote: String { tr("Workers.noSnapshotNote", "No checkpoint for this folder. Check changed files before continuing.") }
        // words: draft
        static var cleanHandOver: String { tr("Workers.cleanHandOver", "Clean handover") }
        // words: draft
        static var startRace: String { tr("Workers.startRace", "Start race") }
        // words: draft
        static var copyRemoved: String { tr("Workers.copyRemoved", "Copy removed") }
        // words: draft
        static var removeOtherCopy: String { tr("Workers.removeOtherCopy", "Remove other copy") }
        // words: draft
        static var raceNeedsGit: String { tr("Workers.raceNeedsGit", "Races require a Git project so each agent works in its own copy.") }
        // words: draft
        static var splitPlan: String { tr("Workers.splitPlan", "Split plan") }
        // words: draft
        static var splitNeedsGit: String { tr("Workers.splitNeedsGit", "Split plans require a Git project.") }
        // words: draft
        static var mergeIntoMain: String { tr("Workers.mergeIntoMain", "Merge into main") }
        // words: draft
        static func keepRace(_ agent: String) -> String { tr("Workers.keepRace", "Keep {1}", "\(agent)") }
        // words: draft
        static func startParts(_ count: Int) -> String {
            trPlural("Workers.startParts", count, "Start {1} part", "Start {1} parts", "\(CountWords.number(count))") // words: draft
        }
        static var startAnyway: String { tr("Workers.startAnyway", "Start anyway") } // words: draft
        // words: draft
        static func mergeInto(_ branch: String) -> String { tr("Workers.mergeInto", "Merge into {1}", "\(branch)") }
        // words: draft
        static func handingOver(to agent: String, step: String?) -> String {
            let place = step.flatMap { $0.isEmpty ? nil : tr("Workers.handingOver", " at {1}", "\($0)") } ?? ""
            return tr("Workers.handingOver.2", "Handing over to {1}{2}", "\(agent)", "\(place)") // words: draft
        }
        // words: draft
        static func handOverFailed(_ agent: String) -> String {
            tr("Workers.handOverFailed", "Couldn’t hand over to {1}. Files are unchanged. Try again or pick another agent.", "\(agent)") // words: draft
        }
        // words: draft
        static func guardsSummary(sameError: Int, minFreeGB: Double) -> String {
            let free = MemoryWords.number(minFreeGB)
            return tr("Workers.guardsSummary", "Warns an agent if the same error happens {1} times. Stops work below {2} GB of free disk space.", "\(CountWords.number(sameError))", "\(free)") // words: draft
        }
        // words: draft
        static func record(
            project: String?,
            landed: Int,
            sessions: Int,
            medianMinutes: Double?,
            medianRounds: Double?
        ) -> String {
            guard sessions > 0 else { return noFinishedSessions }
            let core = tr("Workers.record", "{1} of {2} reached main", "\(CountWords.number(landed))", "\(CountWords.number(sessions))")
            var parts: [String] = []
            if let project, !project.isEmpty {
                parts.append(tr("Workers.record.2", "In {1}, {2}", "\(project)", "\(core)"))
            } else {
                parts.append(core)
            }
            if let medianMinutes {
                parts.append(tr("Workers.record.3", "{1} min median", "\(Int(max(0, medianMinutes).rounded()))"))
            }
            if let medianRounds {
                let count = Int(max(0, medianRounds).rounded())
                parts.append(trPlural("CountWords.round", count, "{1} round", "{1} rounds", CountWords.number(count)))
            }
            return parts.joined(separator: ", ")
        }
        // words: draft
        static func localCost(read: String) -> String { tr("Workers.localCost", "{1}, $0", "\(read)") }
        // words: draft
        static func apiCost(read: String, cachePercent: Int?, usd: String?) -> String {
            var parts = [tr("Workers.apiCost", "{1} read", "\(read)")]
            if let cachePercent, cachePercent > 0 { parts.append(tr("Workers.apiCost.2", "{1}% cached", "\(cachePercent)")) }
            if let usd { parts.append(tr("Workers.apiCost.3", "about {1} if billed by API", "\(usd)")) }
            return parts.joined(separator: ", ")
        }
        // words: draft
        static var raceHeading: String { tr("Workers.raceHeading", "Race") }
        // words: draft
        static var splitPlanHeading: String { tr("Workers.splitPlanHeading", "Split plan") }
        // words: draft
        static var recommended: String { tr("Workers.recommended", "Recommended") }
        // words: draft
        static var kept: String { tr("Workers.kept", "Kept") }
        // words: draft
        static var removeLoserTitle: String { tr("Workers.removeLoserTitle", "Remove the other copy?") }
        // words: draft
        static var removeLoserNote: String { tr("Workers.removeLoserNote", "Moves the other copy to Trash and archives its session. Race results stay saved.") }
        // words: draft
        static var removeLoserConfirm: String { tr("Workers.removeLoserConfirm", "Remove copy") }
        // words: draft
        static var racesUnavailable: String { tr("Workers.racesUnavailable", "Update Hypergravity on your computer to use races.") }
        // words: draft
        static var groupsUnavailable: String { tr("Workers.groupsUnavailable", "Update Hypergravity on your computer to use split plans.") }
        // words: draft
        static var runsUnavailable: String { tr("Workers.runsUnavailable", "Update Hypergravity on your computer to see session history.") }
        // words: draft
        static var updateMacForWorkers: String { tr("Workers.updateMacForWorkers", "Update Hypergravity on your computer to see pacing, records, and usage.") }
        // words: draft
        static var viewSessions: String { tr("Workers.viewSessions", "Sessions") }
        // words: draft
        static var viewGroup: String { tr("Workers.viewGroup", "View plan") }
        // words: draft
        static var viewRace: String { tr("Workers.viewRace", "View race") }
        // words: draft
        static var loadingRace: String { tr("Workers.loadingRace", "Loading race") }
        // words: draft
        static var loadingGroup: String { tr("Workers.loadingGroup", "Loading plan") }
        // words: draft
        static var draftingParts: String { tr("Workers.draftingParts", "Drafting parts") }
        // words: draft
        static var startingRace: String { tr("Workers.startingRace", "Starting 2 copies") }
        // words: draft
        static var removingCopy: String { tr("Workers.removingCopy", "Removing copy") }
        // words: draft
        static var racePromptPlaceholder: String { tr("Workers.racePromptPlaceholder", "What should the agents do?") }
        // words: draft
        static var raceNeedTwoAgents: String { tr("Workers.raceNeedTwoAgents", "Choose 2 or 3 agents to compare.") }
        // words: draft
        static var racePromptRequired: String { tr("Workers.racePromptRequired", "Enter a task before starting.") }
        /// Where: above the field with the models of a comparison. Longest: 26.
        static var raceWho: String { tr("Workers.raceWho", "Agents, 2 or 3") }  // words: draft
        // words: draft
        static var touchesLabel: String { tr("Workers.touchesLabel", "Touches") }
        // words: draft
        static var afterLabel: String { tr("Workers.afterLabel", "After") }
        // words: draft
        static var readOnlyOn: String { tr("Workers.readOnlyOn", "On") }
        // words: draft
        static var readOnlyOff: String { tr("Workers.readOnlyOff", "Off") }
        // words: draft
        static var cancel: String { tr("Workers.cancel", "Cancel") }
        // words: draft
        static var done: String { tr("Workers.done", "Done") }
        // words: draft
        static var tryAgain: String { tr("Workers.tryAgain", "Try again") }
        // words: draft
        static var close: String { tr("Workers.close", "Close") }
        // words: draft
        static var showMore: String { tr("Workers.showMore", "Show more") }
        // words: draft
        static func planTitle(_ title: String, parts: Int) -> String {
            parts > 1 ? tr("Workers.planTitle", "{1} ({2} parts)", "\(title)", "\(CountWords.number(parts))") : title
        }
        // words: draft
        static func partProgress(_ part: Int, of total: Int) -> String {
            guard part > 0, total > 0 else { return "" }
            return tr("Workers.partProgress", "Part {1} of {2}", "\(CountWords.number(part))", "\(CountWords.number(total))")
        }
        // words: draft
        static func groupWaitsFor(_ title: String) -> String { tr("Workers.groupWaitsFor", "Waiting for {1}", "\(title)") }
        // words: draft
        static func stageLabel(_ stage: String) -> String {
            switch stage {
            case "draft": return tr("Workers.stageLabel", "Draft")
            case "waiting": return tr("Workers.stageLabel.2", "Waiting")
            case "starting": return tr("Workers.stageLabel.3", "Starting")
            case "working": return tr("Workers.stageLabel.4", "Working")
            case "landing": return tr("Workers.stageLabel.5", "Merging")
            case "ready": return tr("Workers.stageLabel.6", "Ready")
            case "needs_you": return tr("Workers.stageLabel.7", "Needs you")
            case "failed": return tr("Workers.stageLabel.8", "Failed")
            case "blocked": return tr("Workers.stageLabel.9", "Needs you")
            case "done": return tr("Workers.stageLabel.10", "Done")
            case "merged": return tr("Workers.stageLabel.11", "Merged") // words: draft
            case "landed": return tr("Workers.stageLabel.12", "In main")
            default: return stage
            }
        }
        // words: draft
        static func raceBadge(recommended: Bool, kept: Bool) -> String? {
            if kept { return Self.kept }
            if recommended { return Self.recommended }
            return nil
        }
    }

    // MARK: - The voice that reads aloud

    enum Voices {
        static var untilReady: String { tr("Voices.untilReady", "You can try voices now. The system voice reads until the download finishes.") } // words: draft
        static var update: String { tr("Voices.update", "Update Hypergravity on your computer to choose a voice.") } // words: draft
        static var sampleFailed: String { tr("Voices.sampleFailed", "Couldn’t play the sample. Tap the voice to try again.") } // words: draft
        // words: draft
        /// Where: name of the settings page and of the row that leads there. Longest: 16.
        static var title: String { tr("Voices.title", "Voice") }
        // words: draft
        /// Where: one quiet line on top of the page. Longest: 60.
        static var note: String { tr("Voices.note", "Reads answers aloud on your computer and iPhone.") }
        // words: draft
        /// Where: above the two groups of voices. Longest: 14 each.
        static var women: String { tr("Voices.women", "Women") }
        // words: draft
        static var men: String { tr("Voices.men", "Men") }
        // words: draft
        /// Where: small note below the name of a voice. All others are American. Longest: 14.
        static var british: String { tr("Voices.british", "British") }
        // words: draft
        /// Where: last choice of the list, the voice that comes with the iPhone or the Mac. Longest: 24.
        static var system: String { tr("Voices.system", "System voice") }
        // words: draft
        /// Where: above four choices from 0.8 to 1.5 times as fast. Longest: 14.
        static var speed: String { tr("Voices.speed", "Speed") }
        // words: draft
        /// Where: one of the four choices. {1} is a number such as 1.2.
        static func times(_ number: String) -> String { tr("Voices.times", "{1}×", number) }
        // words: draft
        /// Where: the filled button at the foot of the page while the voices are not on the Mac yet. Longest: 22.
        static var download: String { tr("Voices.download", "Download voices") }
        // words: draft
        /// Where: below that button. {1} is a size such as 331 MB. Longest: 78.
        static func downloadNote(_ size: String) -> String {
            tr("Voices.downloadNote", "{1}, once. They stay on your computer and need no internet.", size)
        }
        // words: draft
        /// Where: quiet button at the foot of the page once they are there, then the question and its button.
        static var remove: String { tr("Voices.remove", "Remove voices") }
        // words: draft
        static var removeQuestion: String { tr("Voices.removeQuestion", "Remove these voices from your computer?") }
        // words: draft
        static var removeNote: String { tr("Voices.removeNote", "You can download them again at any time.") }
        // words: draft
        /// Where: quiet link beside the speaker while the system voice reads and better ones could be had. Longest: 18.
        static var better: String { tr("Voices.better", "Better voices") }
        // words: draft
        /// Where: spoken by VoiceOver on a voice. Longest: 48.
        static var hint: String { tr("Voices.hint", "Chooses this voice and plays a sample") }
    }

    // MARK: - Speaking and listening

    enum Speaking {
        static var nothingToRead: String { tr("Speaking.nothingToRead", "Nothing to read aloud yet.") } // words: draft
        static var readAloudHint: String { tr("Speaking.readAloudHint", "Reads the last answer aloud") } // words: draft
        static var readSummaryHint: String { tr("Speaking.readSummaryHint", "Reads a summary of these changes aloud") } // words: draft
        static var micMode: String { tr("Speaking.micMode", "Microphone mode") } // words: draft
        static var firstMessage: String { tr("Speaking.firstMessage", "First message") } // words: draft
        static var morningReport: String {
            NightLimits.nightHours.contains(NightLimits.chosenHour) ? tr("Speaking.morningReport", "Morning report") : tr("Speaking.morningReport.2", "Report") // words: draft
        }
        // words: draft
        /// Where: mic button label. Longest: 16.
        static var dictate: String { tr("Speaking.dictate", "Dictate") }
        // words: draft
        /// Where: VoiceOver hint and tooltip on the mic button. Longest: 48.
        static var holdHint: String { tr("Speaking.holdHint", "Hold to speak, or tap to start and stop") }
        // words: draft
        /// Where: mic mode picker options. Longest: 26 each.
        static var modeDictate: String { tr("Speaking.modeDictate", "Dictate on this device") }
        // words: draft
        static var modeRecordAudio: String { tr("Speaking.modeRecordAudio", "Record audio") }
        // words: draft
        /// Where: inline status while listening or preparing speech packs. Longest: 36 each.
        static var listening: String { tr("Speaking.listening", "Listening") }
        // words: draft
        static var listeningWithDictionary: String { tr("Speaking.listeningWithDictionary", "Listening, project dictionary active") }
        // words: draft
        static var listeningForAnswer: String { tr("Speaking.listeningForAnswer", "Listening for your answer") }
        // words: draft
        static var confirming: String { tr("Speaking.confirming", "Confirming") }
        // words: draft
        static var preparingSpeech: String { tr("Speaking.preparingSpeech", "Preparing speech recognition") }
        // words: draft
        static var preparingVoice: String { tr("Speaking.preparingVoice", "Preparing voice") }
        // words: draft
        static var recordingAudio: String { tr("Speaking.recordingAudio", "Recording audio") }
        // words: draft
        static var stop: String { tr("Speaking.stop", "Stop") }
        // words: draft
        static var releaseHint: String { tr("Speaking.releaseHint", "Release to finish") }
        // words: draft
        /// Where: quiet note on an attached audio clip pill. Longest: 48.
        static var clip: String { tr("Speaking.clip", "Audio clip") } // words: draft
        static var audioClipNote: String { tr("Speaking.audioClipNote", "Audio clip, leaves this device when sent") }
        // words: draft
        /// Where: error lines for audio size, duration, frame cap, and model support. Longest: 80 each.
        static var audioTooLarge: String { tr("Speaking.audioTooLarge", "This audio clip is over the 4 MB limit. Shorten it and try again.") }
        // words: draft
        static var audioTooLong: String { tr("Speaking.audioTooLong", "This audio clip is over 5 minutes. Shorten it and try again.") }
        // words: draft
        static var messageTooLarge: String { tr("Speaking.messageTooLarge", "This message is over the 12 MB limit. Remove an image or shorten the clip.") }
        // words: draft
        static var audioUnsupported: String { tr("Speaking.audioUnsupported", "This model doesn’t support audio. Choose another model or dictate instead.") }
        // words: draft
        /// Where: error line when a dictation language pack is not installed locally. Longest: 80.
        static func missingLanguage(_ language: String) -> String {
            tr("Speaking.missingLanguage", "Speech recognition for {1} isn’t installed.", "\(language)")
        }
        // words: draft
        /// Where: recovery buttons beside dictation errors. Longest: 20 each.
        static var downloadLanguage: String { tr("Speaking.downloadLanguage", "Download language") }
        // words: draft
        static var openSettings: String { tr("Speaking.openSettings", "Open Settings") }
        // words: draft
        /// Where: inline undo button after filler cleanup and dictionary formatting. Longest: 16.
        static var undoCleanup: String { tr("Speaking.undoCleanup", "Undo cleanup") }
        // words: draft
        /// Where: pre-prompt note before microphone permission request. Longest: 90.
        static var micPermissionNote: String { tr("Speaking.micPermissionNote", "Microphone audio stays on this device unless you record a clip to send.") }
        // words: draft
        /// Where: errors when permissions or speech engines are unavailable. Longest: 70 each.
        static var micDenied: String { tr("Speaking.micDenied", "Microphone access is off in Settings. Turn it on to speak.") }
        // words: draft
        static var speechDenied: String { tr("Speaking.speechDenied", "Speech recognition is off in Settings. Turn it on to dictate.") }
        // words: draft
        static var micUnavailable: String { tr("Speaking.micUnavailable", "Speech recognition isn’t available on this device.") }
        // words: draft
        static var recordingFailed: String { tr("Speaking.recordingFailed", "Couldn’t record audio. No clip was attached.") }
        // words: draft
        static var dictationFailed: String { tr("Speaking.dictationFailed", "Couldn’t recognize speech. Your draft is unchanged.") }
        // words: draft
        static var noVoiceAvailable: String { tr("Speaking.noVoiceAvailable", "No system voice is available to read this aloud.") }
        // words: draft
        /// Where: read-aloud controls. Longest: 16 each.
        static var readAloud: String { tr("Speaking.readAloud", "Read aloud") }
        // words: draft
        static var readSummary: String { tr("Speaking.readSummary", "Read summary") }
        // words: draft
        static var stopReading: String { tr("Speaking.stopReading", "Stop reading") }
        // words: draft
        static var readingAloud: String { tr("Speaking.readingAloud", "Reading aloud") }
        // words: draft
        /// Where: disabled composer note on an imported iPhone session. Longest: 70.
        static var importedPhoneNote: String { tr("Speaking.importedPhoneNote", "Copied from your iPhone. Choose an agent to continue here.") }
        // words: draft
        /// Where: VoiceOver label and hint for removing an attached audio clip.
        static var removeClip: String { tr("Speaking.removeClip", "Remove audio clip") }
        // words: draft
        static var removeClipHint: String { tr("Speaking.removeClipHint", "Deletes the attached audio clip") }
    }

    // MARK: - Terminal, actions, setup, and disk space

    enum Terminal {
        // words: draft
        static var title: String { tr("Terminal.title", "Terminal") }
        // words: draft
        static var newTab: String { tr("Terminal.newTab", "New terminal") }
        // words: draft
        static var close: String { tr("Terminal.close", "Close") }
        // words: draft
        static var askAbout: String { tr("Terminal.askAbout", "Ask about this") }
        // words: draft
        static var opening: String { tr("Terminal.opening", "Opening shell") }
        // words: draft
        static var loadingSaved: String { tr("Terminal.loadingSaved", "Loading saved output") }
        // words: draft
        static var previousOutput: String { tr("Terminal.previousOutput", "Previous output, shell ended") }
        // words: draft
        static var startShell: String { tr("Terminal.startShell", "Start shell") }
        // words: draft
        static var endShellAsk: String { tr("Terminal.endShellAsk", "End running shell?") }
        // words: draft
        static var empty: String { tr("Terminal.empty", "No terminals yet") }
        // words: draft
        static var disconnected: String { tr("Terminal.disconnected", "Disconnected") }
        // words: draft
        static var closing: String { tr("Terminal.closing", "Closing") }
        // words: draft
        static var preparingExcerpt: String { tr("Terminal.preparingExcerpt", "Preparing excerpt") }
        // words: draft
        static var connecting: String { tr("Terminal.connecting", "Connecting") }
        // words: draft
        static var phoneOff: String { tr("Terminal.phoneOff", "Terminal access is off for this iPhone. Allow it on your computer under Settings, Connection, Phones.") }
        // words: draft
        static var allowPhone: String { tr("Terminal.allowPhone", "Allow terminal") }
        // words: draft
        static var allowPhoneNote: String { tr("Terminal.allowPhoneNote", "Gives this phone full shell access on your computer. Turn off anytime to disconnect.") }
        // words: draft
        static var updateMac: String { tr("Terminal.updateMac", "Update Hypergravity on your computer to use the terminal.") }
        // words: draft
        static var closeTab: String { tr("Terminal.closeTab", "Close tab") }
        // words: draft
        static var endShell: String { tr("Terminal.endShell", "End shell") }
        // words: draft
        static var resize: String { tr("Terminal.resize", "Resize terminal") }
        // words: draft
        static var openTermNote: String { tr("Terminal.openTermNote", "Open terminal") }
        // words: draft
        static var sessionMenu: String { tr("Terminal.sessionMenu", "Session actions") }
        // words: draft
        static var phoneNeedsFullAccess: String { tr("Terminal.phoneNeedsFullAccess", "Requires full access on this phone.") }
        // words: draft
        static var phoneNotPaired: String { tr("Terminal.phoneNotPaired", "That phone isn’t paired anymore.") }
        // words: draft
        static var couldNotTurnOff: String { tr("Terminal.couldNotTurnOff", "Couldn’t turn off terminal access for this phone. Try again.") }
        // words: draft
        static var notConnected: String { tr("Terminal.notConnected", "Not connected") }
        // words: draft
        static func lastSeen(_ time: String) -> String { tr("Terminal.lastSeen", "Last seen {1}", "\(time)") }
    }

    enum Actions {
        // words: draft
        static var title: String { tr("Actions.title", "Actions") }
        // words: draft
        static var fromT3: String { tr("Actions.fromT3", "From t3.json") }
        // words: draft
        static var suggested: String { tr("Actions.suggested", "Suggested") }
        // words: draft
        static var empty: String { tr("Actions.empty", "No actions yet. Add t3.json or use suggestions.") }
        // words: draft
        static var run: String { tr("Actions.run", "Run") }
        // words: draft
        static var stop: String { tr("Actions.stop", "Stop") }
        // words: draft
        static var open: String { tr("Actions.open", "Open") }
        // words: draft
        static var add: String { tr("Actions.add", "Add") }
        // words: draft
        static var addTitle: String { tr("Actions.addTitle", "Add action") }
        // words: draft
        static var addSave: String { tr("Actions.addSave", "Save action") }
        // words: draft
        static var addNote: String { tr("Actions.addNote", "Saves to t3.json. Asks before first run.") }
        // words: draft
        static func trustAsk(_ name: String) -> String { tr("Actions.trustAsk", "Allow “{1}” to run on your computer?", "\(name)") }
        // words: draft
        static var trustNote: String { tr("Actions.trustNote", "Runs this exact command in the project folder. Asks again if t3.json changes.") }
        // words: draft
        static var trustRun: String { tr("Actions.trustRun", "Allow and run") }
        // words: draft
        static var needsApproval: String { tr("Actions.needsApproval", "Needs approval") }
        // words: draft
        static var starting: String { tr("Actions.starting", "Starting") }
        // words: draft
        static var stopping: String { tr("Actions.stopping", "Stopping") }
        // words: draft
        static var saving: String { tr("Actions.saving", "Saving") }
        // words: draft
        static var showAll: String { tr("Actions.showAll", "Show all") }
        // words: draft
        static var runsOnNewCopy: String { tr("Actions.runsOnNewCopy", "runs on new copy") }
        // words: draft
        static var searchPlaceholder: String { tr("Actions.searchPlaceholder", "Search actions") }
        // words: draft
        static var noMatches: String { tr("Actions.noMatches", "No matching actions") }
        // words: draft
        static func running(_ age: String) -> String { tr("Actions.running", "running {1}", "\(age)") }
        // words: draft
        static var commandLabel: String { tr("Actions.commandLabel", "Command") }
        // words: draft
        static var previewURLLabel: String { tr("Actions.previewURLLabel", "Preview URL") }
        // words: draft
        static func exited(code: Int) -> String { tr("Actions.exited", "Action exited with code {1}.", "\(code)") }

        // words: draft
        static var nameField: String { tr("Actions.nameField", "Name") }
        // words: draft
        static var commandField: String { tr("Actions.commandField", "Command") }
        // words: draft
        static var previewURLField: String { tr("Actions.previewURLField", "Preview URL") }
        // words: draft
        static let previewURLPlaceholder = "http://localhost:5173"
        // words: draft
        static var runOnCreate: String { tr("Actions.runOnCreate", "Run on new copy") }
        // words: draft
        static var runAsync: String { tr("Actions.runAsync", "Run in background") }
        // words: draft
        static var stopOnSettle: String { tr("Actions.stopOnSettle", "Stop when merged") }
        // words: draft
        static var runOnSettle: String { tr("Actions.runOnSettle", "Run when merged") }
        // words: draft
        static var nameRequired: String { tr("Actions.nameRequired", "Enter a name for this action.") }
        // words: draft
        static var commandRequired: String { tr("Actions.commandRequired", "Enter a command to run.") }
        // words: draft
        static var invalidPreviewURL: String { tr("Actions.invalidPreviewURL", "Preview URL must start with http:// or https://.") }
        // words: draft
        static var notConnected: String { tr("Actions.notConnected", "Hypergravity isn’t connected right now.") }
        // words: draft
        static var badT3JSON: String { tr("Actions.badT3JSON", "Couldn’t read t3.json. Fix it before adding an action.") }
        // words: draft
        static var cancel: String { tr("Actions.cancel", "Cancel") }
    }

    enum Setup {
        // words: draft
        static func running(_ step: String) -> String { tr("Setup.running", "Setting up copy, running {1}", "\(step)") }
        // words: draft
        static func failed(_ why: String) -> String { tr("Setup.failed", "Setup failed: {1}. Copy is ready.", "\(why)") }
        // words: draft
        static var openOutput: String { tr("Setup.openOutput", "Open output") }
        // words: draft
        static var open: String { tr("Setup.open", "Open") }
        // words: draft
        static var retry: String { tr("Setup.retry", "Retry") }
        // words: draft
        static var dismiss: String { tr("Setup.dismiss", "Dismiss") }
        // words: draft
        static var stop: String { tr("Setup.stop", "Stop") }
    }

    enum Space {
        // words: draft
        static var title: String { tr("Space.title", "Disk space") }
        // words: draft
        static var clearCaches: String { tr("Space.clearCaches", "Clear caches") }
        // words: draft
        static func summary(_ count: Int, _ size: String) -> String {
            trPlural("Space.summary", count, "{1} copy uses {2}", "{1} copies use {2}", "\(CountWords.number(count))", "\(size)")
        }
        // words: draft
        static func clearable(_ size: String) -> String {
            tr("Space.clearable", "{1} in package and build folders, work stays safe", "\(size)")
        }
        // words: draft
        static func clearAsk(_ size: String, _ count: Int) -> String {
            trPlural("Space.clearAsk", count, "Clear {1} from {2} copy?", "Clear {1} from {2} copies?", "\(size)", "\(CountWords.number(count))")
        }
        // words: draft
        static var clearNote: String { tr("Space.clearNote", "Removes only reinstallable package and build folders. Uncommitted changes stay untouched.") }
        // words: draft
        static var empty: String { tr("Space.empty", "No extra copies on disk") }
        // words: draft
        static func andMore(_ count: Int) -> String { trPlural("Space.andMore", count, "and {1} more", "and {1} more", "\(CountWords.number(count))") }
        // words: draft
        static var measuring: String { tr("Space.measuring", "Measuring copies") }
        // words: draft
        static var clearing: String { tr("Space.clearing", "Clearing caches") }
        // words: draft
        static var reinstallNote: String { tr("Space.reinstallNote", "Packages must be reinstalled when a copy is reopened.") }
    }

    // MARK: - Places, device rights, and guest links

    enum Places {
        // words: draft
        static var title: String { tr("Places.title", "Places") }
        // words: draft
        static var addOnMac: String { tr("Places.addOnMac", "On your computer, open Settings, then Other computers to add one.") } // words: draft
        static var addPlace: String { tr("Places.addPlace", "Add place") }
        // words: draft
        static var computersHeading: String { tr("Places.computersHeading", "Computers") }
        static var otherComputers: String { tr("Places.otherComputers", "Other computers") } // words: draft
        // words: draft
        static var pairedDevicesHeading: String { tr("Places.pairedDevicesHeading", "Paired devices") }
        // words: draft
        static var thisDeviceHeading: String { tr("Places.thisDeviceHeading", "This device") }
        // words: draft
        static var guestLinksHeading: String { tr("Places.guestLinksHeading", "Guest links") }
        // words: draft
        static var pairDevice: String { tr("Places.pairDevice", "Pair device") }
        // words: draft
        static var emptyComputers: String { tr("Places.emptyComputers", "Pair a computer or add one over SSH.") } // words: draft
        // words: draft
        static var thisMac: String { tr("Places.thisMac", "This computer") }
        // words: draft
        static func local(on device: AgentInfo.Device = .this) -> String {
            device == .mac ? tr("Places.local", "This computer") : tr("Places.local.2", "Your computer")
        }
        // words: draft
        static var pairComputer: String { tr("Places.pairComputer", "On the other computer, make a pairing link with Everything selected. Paste it here to use its models.") } // words: draft
        static var windowsPC: String { tr("Places.windowsPC", "Windows PC") } // words: draft
        static var windowsLimits: String { tr("Places.windowsLimits", "You can use this PC’s models here. Moving sessions and setting up SSH on Windows aren’t available yet.") } // words: draft
        static var pairedComputer: String { tr("Places.pairedComputer", "Paired computer") } // words: draft
        static var pairedMac: String { tr("Places.pairedMac", "Paired computer") }
        // words: draft
        static var ssh: String { tr("Places.ssh", "SSH") }
        // words: draft
        static var computer: String { tr("Places.computer", "Computer") }
        // words: draft
        static var checkingComputer: String { tr("Places.checkingComputer", "Checking computer") }
        // words: draft
        static var helperMissing: String { tr("Places.helperMissing", "Hypergravity not installed") }
        // words: draft
        static var offline: String { tr("Places.offline", "Offline") }
        // words: draft
        static var needsRemoval: String { tr("Places.needsRemoval", "Needs removal") }
        // words: draft
        static var installHelper: String { tr("Places.installHelper", "Install Hypergravity") }
        // words: draft
        static var removeHelper: String { tr("Places.removeHelper", "Remove Hypergravity") }
        // words: draft
        static var checkAgain: String { tr("Places.checkAgain", "Check again") }
        // words: draft
        static var forgetPlace: String { tr("Places.forgetPlace", "Forget place") }
        // words: draft
        static var sshTrustNote: String { tr("Places.sshTrustNote", "SSH setup works on macOS and Linux. It uses your SSH config, SSH agent and host keys.") } // words: draft
        // words: draft
        static func installConfirmTitle(_ name: String) -> String { tr("Places.installConfirmTitle", "Install Hypergravity on {1}?", "\(name)") }
        // words: draft
        static var installConfirmNote: String { tr("Places.installConfirmNote", "Uses about 45 MB at ~/.hypergravity/remote. Opens no network ports.") }
        // words: draft
        static func removeConfirmTitle(_ name: String) -> String { tr("Places.removeConfirmTitle", "Remove Hypergravity from {1}?", "\(name)") }
        // words: draft
        static var removeConfirmNote: String { tr("Places.removeConfirmNote", "Sessions stay on your computer.") }
        // words: draft
        static func missingAgent(agent: String, place: String) -> String {
            tr("Places.missingAgent", "{1} isn’t installed on {2}. Install it there or choose another agent.", "\(agent)", "\(place)")
        }
        // words: draft
        static var rightsLookOnly: String { tr("Places.rightsLookOnly", "View only") }
        // words: draft
        static var rightsLookOnlyNote: String { tr("Places.rightsLookOnlyNote", "View sessions and changes.") }
        // words: draft
        static var rightsAnswer: String { tr("Places.rightsAnswer", "Answer") }
        // words: draft
        static var rightsAnswerNote: String { tr("Places.rightsAnswerNote", "View, answer approvals, and stop runs.") }
        // words: draft
        static var rightsAll: String { tr("Places.rightsAll", "Everything") }
        // words: draft
        static var rightsAllNote: String { tr("Places.rightsAllNote", "Full control, including edits and keys.") }
        // words: draft
        static var rightsMacOnly: String { tr("Places.rightsMacOnly", "This computer") }
        // words: draft
        static var rightsGuest: String { tr("Places.rightsGuest", "Guest") }
        // words: draft
        static var rightsUnknown: String { tr("Places.rightsUnknown", "Restricted") }
        // words: draft
        static var rightsUnknownNote: String { tr("Places.rightsUnknownNote", "Unrecognized rights. Update Hypergravity on both devices.") }
        // words: draft
        static var changeRightsOnMac: String { tr("Places.changeRightsOnMac", "Change rights on your computer.") }
        // words: draft
        static var moveToPlace: String { tr("Places.moveToPlace", "Move to place") }
        // words: draft
        static var move: String { tr("Places.move", "Move") }
        // words: draft
        static func moveConfirmTitle(_ place: String) -> String { tr("Places.moveConfirmTitle", "Move session to {1}?", "\(place)") }
        // words: draft
        static var moveConfirmNote: String { tr("Places.moveConfirmNote", "Secrets and .env files stay on this computer.") }
        // words: draft
        static func movingTo(_ place: String) -> String { tr("Places.movingTo", "Moving to {1}", "\(place)") }
        // words: draft
        static func moveBlockedSecrets(_ paths: [String]) -> String {
            let list = paths.joined(separator: ", ")
            guard !list.isEmpty else { return tr("Places.moveBlockedSecrets", "Can’t move because Git tracks secret files.") }
            return tr("Places.moveBlockedSecrets.2", "Can’t move because Git tracks secret files: {1}.", "\(list)")
        }
        // words: draft
        static func moveMissingEnv(keys: [String], place: String) -> String {
            let list = keys.joined(separator: ", ")
            guard !list.isEmpty else { return tr("Places.moveMissingEnv", "Missing environment keys on {1}. Add them there before running.", "\(place)") }
            return tr("Places.moveMissingEnv.2", "Missing environment keys on {1}: {2}. Add them there before running.", "\(place)", "\(list)")
        }
        // words: draft
        static var moveDropped: String { tr("Places.moveDropped", "Connection dropped during the move.") }
        // words: draft
        static var forkHere: String { tr("Places.forkHere", "Fork here") }
        // words: draft
        static var forkConfirmTitle: String { tr("Places.forkConfirmTitle", "Fork this session here?") }
        // words: draft
        static var forkConfirmNote: String { tr("Places.forkConfirmNote", "Creates a separate copy on this computer so both sides never overwrite each other.") }
        // words: draft
        static var moved: String { tr("Places.moved", "Moved") }
        // words: draft
        static func movedTo(_ place: String) -> String { tr("Places.movedTo", "Moved to {1}", "\(place)") }
        // words: draft
        static func portForwardError(port: Int, place: String) -> String {
            tr("Places.portForwardError", "Couldn’t reach port {1} on {2}. The tunnel was closed.", "\(port)", "\(place)")
        }
        // words: draft
        static var share: String { tr("Places.share", "Share") }
        // words: draft
        static var ttlOneDay: String { tr("Places.ttlOneDay", "1 day") }
        // words: draft
        static var ttlSevenDays: String { tr("Places.ttlSevenDays", "7 days") }
        // words: draft
        static var createLink: String { tr("Places.createLink", "Create link") }
        // words: draft
        static var revoke: String { tr("Places.revoke", "Revoke") }
        // words: draft
        static var guestPrivacyNote: String { tr("Places.guestPrivacyNote", "Shows this session and its changes only. Never keys, other sessions, or files outside it.") }
        // words: draft
        static func expiresIn(_ span: String) -> String { tr("Places.expiresIn", "Expires in {1}", "\(span)") }
        // words: draft
        static var expired: String { tr("Places.expired", "Expired") }
        // words: draft
        static var revoked: String { tr("Places.revoked", "Revoked") }
        // words: draft
        static func waitingSuggestions(_ count: Int) -> String {
            count == 1
                ? tr("Places.waitingSuggestions", "1 suggestion waiting for review")
                : tr("Places.waitingSuggestions.2", "{1} suggestions waiting for review", "\(CountWords.number(count))")
        }
        // words: draft
        static func guestSuggested(_ label: String) -> String {
            tr("Places.guestSuggested", "{1} suggested a message. Nothing runs until you accept.", "\(label)")
        }
        // words: draft
        static var guestFallback: String { tr("Places.guestFallback", "Guest") }
        // words: draft
        static var accept: String { tr("Places.accept", "Accept") }
        // words: draft
        static var dismiss: String { tr("Places.dismiss", "Dismiss") }
        // words: draft
        static var olderHelper: String { tr("Places.olderHelper", "Update Hypergravity on your computer to manage places, device rights, and guest links.") }
        // words: draft
        static var placeSearch: String { tr("Places.placeSearch", "Search places or models") }
        // words: draft
        static var placeNoMatch: String { tr("Places.placeNoMatch", "No matching places or models") }
        // words: draft
        static func remoteModelLabel(model: String, place: String) -> String { tr("Places.remoteModelLabel", "{1}, {2}", "\(model)", "\(place)") }
        // words: draft
        static func showAll(_ count: Int) -> String { tr("Places.showAll", "Show all {1}", "\(CountWords.number(count))") }
        // words: draft
        static var showFewer: String { tr("Places.showFewer", "Show fewer") }
        // words: draft
        static var waitingForDevice: String { tr("Places.waitingForDevice", "Waiting for the computer") } // words: draft
        // words: draft
        static var pairingExpired: String { tr("Places.pairingExpired", "Pairing code expired. Make a new one.") }
        // words: draft
        static var kindPhone: String { tr("Places.kindPhone", "Phone") }
        // words: draft
        static var kindMac: String { tr("Places.kindMac", "Computer") } // words: draft
        // words: draft
        static var kindGuest: String { tr("Places.kindGuest", "Guest") }
        // words: draft
        static var kindDevice: String { tr("Places.kindDevice", "Device") }
        // words: draft
        static var connected: String { tr("Places.connected", "Connected") }
        // words: draft
        static var viaRelay: String { tr("Places.viaRelay", "Via relay") }
        // words: draft
        static var viaTailscale: String { tr("Places.viaTailscale", "Via Tailscale") }
        // words: draft
        static var sameNetwork: String { tr("Places.sameNetwork", "Same network") }
        // words: draft
        static var here: String { tr("Places.here", "Here") }
        // words: draft
        static func routeLabel(_ route: String?) -> String {
            switch route {
            case "relay": return viaRelay
            case "tailscale": return viaTailscale
            case "lan": return sameNetwork
            case "local": return here
            case "ssh": return ssh
            default: return sameNetwork
            }
        }
        // words: draft
        static func thisDeviceName(isPad: Bool) -> String { isPad ? tr("Places.thisDeviceName", "This iPad") : tr("Places.thisDeviceName.2", "This iPhone") }
        // words: draft
        static var copyLink: String { tr("Places.copyLink", "Copy link") }
        // words: draft
        static var copied: String { tr("Places.copied", "Copied") }
        // words: draft
        static var guestLabelPlaceholder: String { tr("Places.guestLabelPlaceholder", "Name (optional)") }
        // words: draft
        static var revoking: String { tr("Places.revoking", "Revoking") }
        // words: draft
        static var revokeAction: String { tr("Places.revokeAction", "Revoke link") }
        // words: draft
        static var revokeConfirmTitle: String { tr("Places.revokeConfirmTitle", "Revoke this guest link?") }
        // words: draft
        static var revokeConfirmNote: String { tr("Places.revokeConfirmNote", "Anyone with this link loses access right away.") }
        // words: draft
        static var createdLinkTitle: String { tr("Places.createdLinkTitle", "Guest link created") }
        // words: draft
        static var createdLinkNote: String { tr("Places.createdLinkNote", "Shown once. Copy it now before closing.") }
        // words: draft
        static var creatingLink: String { tr("Places.creatingLink", "Creating link") }
        // words: draft
        static var sharedSessionFallback: String { tr("Places.sharedSessionFallback", "Shared session") }
        // words: draft
        static var moreActions: String { tr("Places.moreActions", "More") }
        // words: draft
        static var sessionActionsLabel: String { tr("Places.sessionActionsLabel", "Session actions") }
        // words: draft
        static var moveWorkingNote: String { tr("Places.moveWorkingNote", "Wait for the current run to finish before moving.") }
        // words: draft
        static var moveNoTargets: String { tr("Places.moveNoTargets", "No ready computers to move to") }
        // words: draft
        static var moveNoProjectMatch: String { tr("Places.moveNoProjectMatch", "No matching project on this computer yet") }
        // words: draft
        static var moveNoRemote: String { tr("Places.moveNoRemote", "No Git remote") }
        // words: draft
        static var moveOptionsHeading: String { tr("Places.moveOptionsHeading", "Destination") }
        // words: draft
        static var moving: String { tr("Places.moving", "Moving") }
        // words: draft
        static var forking: String { tr("Places.forking", "Forking") }
        // words: draft
        static var switchPlaceInMove: String { tr("Places.switchPlaceInMove", "Use Move to place to change where an existing session runs.") }
        // words: draft
        static var loadingPlaces: String { tr("Places.loadingPlaces", "Loading computers") }
        // words: draft
        static var loadingRights: String { tr("Places.loadingRights", "Checking device rights") }
        // words: draft
        static var rightsLoadFailed: String { tr("Places.rightsLoadFailed", "Couldn’t check rights for this device.") }
        // words: draft
        static var placesManageOnMac: String { tr("Places.placesManageOnMac", "Add SSH computers, install Hypergravity, or remove places on your computer.") }
        // words: draft
        static var cachedPlacesNote: String { tr("Places.cachedPlacesNote", "Showing last known computers while your computer is unreachable.") }
        // words: draft
        static var preflightHeading: String { tr("Places.preflightHeading", "System") }
        // words: draft
        static var modelsHeading: String { tr("Places.modelsHeading", "Models") }
        // words: draft
        static var agentsHeading: String { tr("Places.agentsHeading", "Agents") }
        // words: draft
        static var projectsHeading: String { tr("Places.projectsHeading", "Matching projects") }
        // words: draft
        static var noModelsReported: String { tr("Places.noModelsReported", "No models reported") }
        // words: draft
        static var modelLoaded: String { tr("Places.modelLoaded", "loaded") }
        // words: draft
        static var modelNotLoaded: String { tr("Places.modelNotLoaded", "not loaded") }
        // words: draft
        static var helperPrefix: String { tr("Places.helperPrefix", "Hypergravity") }
        // words: draft
        static var platformLabel: String { tr("Places.platformLabel", "Platform") }
        // words: draft
        static var hostLabel: String { tr("Places.hostLabel", "SSH host") }
        // words: draft
        static var helperLabel: String { tr("Places.helperLabel", "Hypergravity") }
        // words: draft
        static var pythonVersionLabel: String { tr("Places.pythonVersionLabel", "Python") }
        // words: draft
        static var gitVersionLabel: String { tr("Places.gitVersionLabel", "Git") }
        // words: draft
        static var diskFreeLabel: String { tr("Places.diskFreeLabel", "Free disk space") }
        // words: draft
        static var engineLabel: String { tr("Places.engineLabel", "Model runner") }
        // words: draft
        static var enginePresent: String { tr("Places.enginePresent", "Available") }
        // words: draft
        static var engineAbsent: String { tr("Places.engineAbsent", "Not installed") }
        // words: draft
        static var missingLabel: String { tr("Places.missingLabel", "Missing") }
        // words: draft
        static var acceptFailed: String { tr("Places.acceptFailed", "Couldn’t accept this suggestion. It’s still waiting for review.") }
        // words: draft
        static var dismissFailed: String { tr("Places.dismissFailed", "Couldn’t dismiss this suggestion. It’s still waiting for review.") }
        // words: draft
        static var revokeFailed: String { tr("Places.revokeFailed", "Couldn’t revoke this guest link. It still works.") }
        // words: draft
        static var moveFailed: String { tr("Places.moveFailed", "Couldn’t move this session. It stayed on this computer.") }
        // words: draft
        static var forkFailed: String { tr("Places.forkFailed", "Couldn’t fork this session. Nothing changed.") }
        // words: draft
        static var accepting: String { tr("Places.accepting", "Accepting") }
        // words: draft
        static var dismissing: String { tr("Places.dismissing", "Dismissing") }
        // words: draft
        static var readFullMessage: String { tr("Places.readFullMessage", "Read full message") }
        // words: draft
        static var suggestionTitle: String { tr("Places.suggestionTitle", "Suggested message") }
        // words: draft
        static var suggestionContinues: String { tr("Places.suggestionContinues", "Read the full message before accepting.") }
        // words: draft
        static var done: String { tr("Places.done", "Done") }
        // words: draft
        static var cancel: String { tr("Places.cancel", "Cancel") }
        // words: draft
        static var tryAgain: String { tr("Places.tryAgain", "Try again") }
        // words: draft
        static var close: String { tr("Places.close", "Close") }
    }

    // MARK: - Rules

    enum Rules {
        // words: draft
        static var title: String { tr("Rules.title", "Rules") }
        // words: draft
        static var back: String { tr("Rules.back", "Rules") }
        // words: draft
        static var newRule: String { tr("Rules.newRule", "New rule") }
        // words: draft
        static var editRule: String { tr("Rules.editRule", "Edit rule") }
        // words: draft
        static var previewRule: String { tr("Rules.previewRule", "Preview rule") }
        // words: draft
        static var allRules: String { tr("Rules.allRules", "All rules") }
        // words: draft
        static var stoppedBanner: String { tr("Rules.stoppedBanner", "All rules are stopped.") }
        // words: draft
        static func summary(_ on: Int, _ waiting: Int, pausedAll: Bool = false) -> String {
            if pausedAll { return tr("Rules.summary", "All stopped") }
            if on <= 0 && waiting <= 0 { return tr("Rules.summary.2", "None on") }
            var parts: [String] = []
            if on > 0 { parts.append(tr("Rules.summary.3", "{1} on", "\(CountWords.number(on))")) }
            if waiting > 0 { parts.append(tr("Rules.summary.4", "{1} waiting", "\(CountWords.number(waiting))")) }
            return parts.joined(separator: ", ")
        }
        // words: draft
        static var empty: String { tr("Rules.empty", "No rules yet. Describe a recurring task in one sentence.") }
        // words: draft
        static var loading: String { tr("Rules.loading", "Loading rules") }
        // words: draft
        static var readingSentence: String { tr("Rules.readingSentence", "Reading sentence") }
        // words: draft
        static var searchPlaceholder: String { tr("Rules.searchPlaceholder", "Search rules") }
        // words: draft
        static var noMatch: String { tr("Rules.noMatch", "No matching rules") }
        // words: draft
        static func showAll(_ count: Int) -> String { tr("Rules.showAll", "Show all {1}", "\(CountWords.number(count))") }
        // words: draft
        static var showFewer: String { tr("Rules.showFewer", "Show fewer") }
        // words: draft
        static var waitingSection: String { tr("Rules.waitingSection", "Needs you") }
        // words: draft
        static var suggestionsSection: String { tr("Rules.suggestionsSection", "Suggestions") }
        // words: draft
        static var activeSection: String { tr("Rules.activeSection", "On") }
        // words: draft
        static var pausedSection: String { tr("Rules.pausedSection", "Paused") }
        // words: draft
        static var editorPrompt: String { tr("Rules.editorPrompt", "Describe the rule in one sentence") }
        // words: draft
        static var partWhen: String { tr("Rules.partWhen", "When") }
        // words: draft
        static var partWhere: String { tr("Rules.partWhere", "Project") }
        // words: draft
        static var partWho: String { tr("Rules.partWho", "Agent") }
        // words: draft
        static var partMayDo: String { tr("Rules.partMayDo", "Permissions") }
        // words: draft
        static var partStopWhen: String { tr("Rules.partStopWhen", "Stop when") }
        // words: draft
        static func lastThree(_ text: String) -> String { tr("Rules.lastThree", "Would have run: {1}", "\(text)") }
        // words: draft
        static var dstGapNote: String { tr("Rules.dstGapNote", "Clocks skip this time in spring, so it runs at the next valid time.") }
        // words: draft
        static var dstFoldNote: String { tr("Rules.dstFoldNote", "Clocks repeat this time in fall, so it runs once on the first occurrence.") }
        // words: draft
        static var limitsNote: String { tr("Rules.limitsNote", "Works in its own copy. Asks before merging, publishing, or deleting outside it, and before every change after reading outside text. Auto mode also uses connected tools without asking, and some can send or post.") }
        // words: draft
        static var turnOn: String { tr("Rules.turnOn", "Turn on rule") }
        // words: draft
        static var saveChanges: String { tr("Rules.saveChanges", "Save changes") }
        // words: draft
        static var runNow: String { tr("Rules.runNow", "Run now") }
        // words: draft
        static var openFile: String { tr("Rules.openFile", "Open file") }
        // words: draft
        static var openProject: String { tr("Rules.openProject", "Open project") }
        // words: draft
        static var reviewChange: String { tr("Rules.reviewChange", "Review change") }
        // words: draft
        static var history: String { tr("Rules.history", "History") }
        // words: draft
        static var noHistory: String { tr("Rules.noHistory", "No runs yet") }
        // words: draft
        static var allow: String { tr("Rules.allow", "Allow") }
        // words: draft
        static var deny: String { tr("Rules.deny", "Deny") }
        // words: draft
        static var markDone: String { tr("Rules.markDone", "Mark done") }
        // words: draft
        static var cancelRun: String { tr("Rules.cancelRun", "Cancel run") }
        // words: draft
        static var cancel: String { tr("Rules.cancel", "Cancel") }
        // words: draft
        static var tryAgain: String { tr("Rules.tryAgain", "Try again") }
        // words: draft
        static var deleteRule: String { tr("Rules.deleteRule", "Delete rule") }
        // words: draft
        static var rotateSecret: String { tr("Rules.rotateSecret", "Rotate secret") }
        // words: draft
        static var review: String { tr("Rules.review", "Review") }
        // words: draft
        static var dismiss: String { tr("Rules.dismiss", "Dismiss") }
        // words: draft
        static var notNow: String { tr("Rules.notNow", "Not now") }
        // words: draft
        static var neverForThis: String { tr("Rules.neverForThis", "Never suggest this") }
        // words: draft
        static var addRule: String { tr("Rules.addRule", "Add rule") }
        // words: draft
        static var saveToAgents: String { tr("Rules.saveToAgents", "Save to AGENTS.md") }
        // words: draft
        static var quietNone: String { tr("Rules.quietNone", "Nothing to do") }
        // words: draft
        static var missedSkipped: String { tr("Rules.missedSkipped", "Skipped while the computer was asleep") }
        // words: draft
        static var missedOnce: String { tr("Rules.missedOnce", "Missed while computer slept, ran once") }
        // words: draft
        static var failedThree: String { tr("Rules.failedThree", "Failed 3 times, stopped.") }
        // words: draft
        static var fileChanged: String { tr("Rules.fileChanged", "Rule file changed. Review it before turning the rule back on.") }
        // words: draft
        static var diskLow: String { tr("Rules.diskLow", "Paused until more disk space is free.") }
        // words: draft
        static var uncertain: String { tr("Rules.uncertain", "Check whether this finished before running it again.") }
        // words: draft
        static var relayMissing: String { tr("Rules.relayMissing", "Update the relay to receive web messages.") }
        // words: draft
        static var macOnlyHook: String { tr("Rules.macOnlyHook", "Create or rotate web message secrets on your computer.") }
        // words: draft
        static var externalBudget: String { tr("Rules.externalBudget", "This agent reports usage after each turn, not mid-turn.") }
        // words: draft
        static var updateMac: String { tr("Rules.updateMac", "Update Hypergravity on your computer to manage rules.") }
        // words: draft
        static var finishOnMac: String { tr("Rules.finishOnMac", "Use Hypergravity on your computer for this.") }
        // words: draft
        static var fileNotFound: String { tr("Rules.fileNotFound", "Rule file not found.") }
        // words: draft
        static func heldFor(_ duration: String) -> String { tr("Rules.heldFor", "Held {1}", "\(duration)") }
        // words: draft
        static func sessionsCount(_ count: Int) -> String { trPlural("CountWords.session", count, "{1} session", "{1} sessions", CountWords.number(count)) }
        // words: draft
        static func moreEvents(_ count: Int) -> String { trPlural("Rules.moreEvents", count, "and {1} more event", "and {1} more events", "\(CountWords.number(count))") }
        // words: draft
        static func offerHeading(_ project: String) -> String { tr("Rules.offerHeading", "Suggested rule for {1}", "\(project)") }
        // words: draft
        static func addToFile(_ fileName: String) -> String { tr("Rules.addToFile", "Add to {1}:", "\(fileName)") }
        // words: draft
        static func fromSources(_ text: String) -> String { tr("Rules.fromSources", "From: {1}", "\(text)") }
        // words: draft
        static func deleteAsk(_ name: String) -> String { tr("Rules.deleteAsk", "Delete “{1}”?", "\(name)") }
        // words: draft
        static var deleteNote: String { tr("Rules.deleteNote", "Keeps the rule file unless you choose to remove it.") }
        // words: draft
        static var agentRefused: String { tr("Rules.agentRefused", "Agents can suggest rules, not create, change, or start them.") }
        // words: draft
        static var keyUnavailable: String { tr("Rules.keyUnavailable", "Couldn’t access your computer’s Keychain to save the web message secret.") }
        // words: draft
        static var budgetMinutesError: String { tr("Rules.budgetMinutesError", "Time limit must be between 1 and 1,440 minutes.") }
        // words: draft
        static var budgetWorkError: String { tr("Rules.budgetWorkError", "Work budget must be between 1,000 and 10,000,000.") }
        // words: draft
        static var budgetRunsError: String { tr("Rules.budgetRunsError", "Runs per day must be between 1 and 48.") }
        // words: draft
        static var budgetFailuresError: String { tr("Rules.budgetFailuresError", "Failure stop limit must be between 1 and 3.") }
        // words: draft
        static var nameRequiredError: String { tr("Rules.nameRequiredError", "Enter a rule name.") }
        // words: draft
        static var slugInvalidError: String { tr("Rules.slugInvalidError", "Use lowercase letters, digits, and hyphens.") }
        // words: draft
        static var zoneInvalidError: String { tr("Rules.zoneInvalidError", "Choose a valid time zone.") }
        // words: draft
        static var cronInvalidError: String { tr("Rules.cronInvalidError", "Enter valid schedule fields.") }
        // words: draft
        static var timeInvalidError: String { tr("Rules.timeInvalidError", "Use a 24-hour time such as 08:00.") }
        // words: draft
        static var timeRequiredError: String { tr("Rules.timeRequiredError", "Choose a run time.") }
        // words: draft
        static var daysRequiredError: String { tr("Rules.daysRequiredError", "Choose at least one day.") }
        // words: draft
        static var localEventInvalidError: String { tr("Rules.localEventInvalidError", "Choose a valid local event.") }
        // words: draft
        static var githubEventInvalidError: String { tr("Rules.githubEventInvalidError", "Choose at least one GitHub event.") }
        // words: draft
        static var intervalInvalidError: String { tr("Rules.intervalInvalidError", "Check interval must be between 60 and 3,600 seconds.") }
        // words: draft
        static var webhookFormatInvalidError: String { tr("Rules.webhookFormatInvalidError", "Choose a supported web message format.") }
        // words: draft
        static var filtersLimitError: String { tr("Rules.filtersLimitError", "Use at most 10 message filters.") }
        // words: draft
        static var filterInvalidError: String { tr("Rules.filterInvalidError", "Each message filter needs a key, match rule, and value.") }
        // words: draft
        static var triggerInvalidError: String { tr("Rules.triggerInvalidError", "Choose a supported trigger.") }
        // words: draft
        static var mayDoInvalidError: String { tr("Rules.mayDoInvalidError", "Choose Ask, Plan, or Confirm mode.") } // words: draft
        // words: draft
        static var stepsLimitError: String { tr("Rules.stepsLimitError", "Use at most 20 steps per rule.") }
        // words: draft
        static var stepsRequiredError: String { tr("Rules.stepsRequiredError", "Add at least one step.") }
        // words: draft
        static var stepIDError: String { tr("Rules.stepIDError", "Each step needs a unique ID.") }
        // words: draft
        static var stepKindError: String { tr("Rules.stepKindError", "Each step needs a supported type, effect, and run rule.") }
        // words: draft
        static var stepContentError: String { tr("Rules.stepContentError", "Fill in the required command, question, or approval action for each step.") }
        // words: draft
        static var stepTimingError: String { tr("Rules.stepTimingError", "Step retries and timeout must be valid.") }
        // words: draft
        static var edit: String { tr("Rules.edit", "Edit") }
        // words: draft
        static var delete: String { tr("Rules.delete", "Delete") }
        // words: draft
        static var removeRuleFile: String { tr("Rules.removeRuleFile", "Also remove rule file") }
        // words: draft
        static var loadMore: String { tr("Rules.loadMore", "Load more") }
        // words: draft
        static var hookAddress: String { tr("Rules.hookAddress", "Web message address") }
        // words: draft
        static var hookSecret: String { tr("Rules.hookSecret", "Signing secret") }
        // words: draft
        static var copyOnceNote: String { tr("Rules.copyOnceNote", "Shown once. Save it now.") }
        // words: draft
        static var copy: String { tr("Rules.copy", "Copy") }
        // words: draft
        static var copied: String { tr("Rules.copied", "Copied") }
        // words: draft
        static var nameLabel: String { tr("Rules.nameLabel", "Name") }
        // words: draft
        static var triggerLabel: String { tr("Rules.triggerLabel", "Trigger") }
        // words: draft
        static var triggerSchedule: String { tr("Rules.triggerSchedule", "Schedule") }
        // words: draft
        static var triggerLocal: String { tr("Rules.triggerLocal", "Local") }
        // words: draft
        static var triggerGitHub: String { tr("Rules.triggerGitHub", "GitHub") }
        // words: draft
        static var triggerWebhook: String { tr("Rules.triggerWebhook", "Web message") }
        // words: draft
        static var daysLabel: String { tr("Rules.daysLabel", "Days") }
        // words: draft
        static var timeLabel: String { tr("Rules.timeLabel", "Time") }
        // words: draft
        static var zoneLabel: String { tr("Rules.zoneLabel", "Time zone") }
        // words: draft
        static var missedPolicyLabel: String { tr("Rules.missedPolicyLabel", "If computer slept") }
        // words: draft
        static var missedPolicyHeading: String { tr("Rules.missedPolicyHeading", "A run missed while the computer was asleep") }
        // words: draft
        static var setUpByHand: String { tr("Rules.setUpByHand", "Set up manually") }
        // words: draft
        static var eventCheckFailed: String { tr("Rules.eventCheckFailed", "A check fails") }
        // words: draft
        static var eventBranchMerged: String { tr("Rules.eventBranchMerged", "A branch is merged") }
        // words: draft
        static var eventLimitReset: String { tr("Rules.eventLimitReset", "A usage limit resets") }
        // words: draft
        static var eventIssueOpened: String { tr("Rules.eventIssueOpened", "An issue is opened") }
        // words: draft
        static var eventIssueLabeled: String { tr("Rules.eventIssueLabeled", "An issue gets a label") }
        // words: draft
        static var eventIssueUpdated: String { tr("Rules.eventIssueUpdated", "An issue changes") }
        // words: draft
        static var eventPROpened: String { tr("Rules.eventPROpened", "A pull request is opened") }
        // words: draft
        static var eventPRUpdated: String { tr("Rules.eventPRUpdated", "A pull request changes") }
        // words: draft
        static var eventPRCheckFailed: String { tr("Rules.eventPRCheckFailed", "A pull request check fails") }
        // words: draft
        static var agentOnYourMac: String { tr("Rules.agentOnYourMac", "Model on your computer") }
        /// An event as the helper names it, in words. A newer one keeps its name.
        static func event(_ name: String) -> String {
            switch name {
            case "check_failed": return eventCheckFailed
            case "branch_merged": return eventBranchMerged
            case "limit_reset": return eventLimitReset
            case "issue_opened": return eventIssueOpened
            case "issue_labeled": return eventIssueLabeled
            case "issue_updated": return eventIssueUpdated
            case "pr_opened": return eventPROpened
            case "pr_updated": return eventPRUpdated
            case "pr_check_failed": return eventPRCheckFailed
            default: return name
            }
        }
        // words: draft
        static var missedOnceOption: String { tr("Rules.missedOnceOption", "Run once") }
        // words: draft
        static var missedSkipOption: String { tr("Rules.missedSkipOption", "Skip") }
        // words: draft
        static var eventLabel: String { tr("Rules.eventLabel", "Event") }
        // words: draft
        static var branchLabel: String { tr("Rules.branchLabel", "Branch") }
        // words: draft
        static var intervalLabel: String { tr("Rules.intervalLabel", "Check interval in seconds") }
        // words: draft
        static var labelsLabel: String { tr("Rules.labelsLabel", "Labels") }
        // words: draft
        static var authorLabel: String { tr("Rules.authorLabel", "Author filter") }
        // words: draft
        static var formatLabel: String { tr("Rules.formatLabel", "Format") }
        // words: draft
        static var acceptQueuedLabel: String { tr("Rules.acceptQueuedLabel", "Accept queued messages") }
        // words: draft
        static var filtersLabel: String { tr("Rules.filtersLabel", "Message filters") }
        // words: draft
        static var addFilter: String { tr("Rules.addFilter", "Add filter") }
        // words: draft
        static var removeFilter: String { tr("Rules.removeFilter", "Remove") }
        // words: draft
        static var projectRelLabel: String { tr("Rules.projectRelLabel", "Project subfolder") }
        // words: draft
        static var sessionLabel: String { tr("Rules.sessionLabel", "Session") }
        // words: draft
        static var sessionNew: String { tr("Rules.sessionNew", "New session") }
        // words: draft
        static var sessionSame: String { tr("Rules.sessionSame", "Same session") }
        // words: draft
        static var ownCopyLabel: String { tr("Rules.ownCopyLabel", "Own copy") }
        // words: draft
        static var modeLabel: String { tr("Rules.modeLabel", "Mode") }
        // words: draft
        static var modeAsk: String { tr("Rules.modeAsk", "Ask") }
        // words: draft
        static var modePlan: String { tr("Rules.modePlan", "Plan") }
        // words: draft
        static var modeAgent: String { tr("Rules.modeAgent", "Confirm") } // words: draft
        // words: draft
        static var commandsLabel: String { tr("Rules.commandsLabel", "Commands") }
        // words: draft
        static var pathsLabel: String { tr("Rules.pathsLabel", "Allowed paths") }
        // words: draft
        static var maxMinutesLabel: String { tr("Rules.maxMinutesLabel", "Max minutes") }
        // words: draft
        static var maxWorkLabel: String { tr("Rules.maxWorkLabel", "Max work budget") }
        // words: draft
        static var maxRunsLabel: String { tr("Rules.maxRunsLabel", "Max runs per day") }
        // words: draft
        static var maxFailuresLabel: String { tr("Rules.maxFailuresLabel", "Stop after failures") }
        // words: draft
        static var wideningNote: String { tr("Rules.wideningNote", "Widening permissions pauses this rule until you review it.") }
        // words: draft
        static var filesSafeNote: String { tr("Rules.filesSafeNote", "Rule files stayed safe.") }
        // words: draft
        static var stateChangedError: String { tr("Rules.stateChangedError", "Rule state changed elsewhere. Reload and review before trying again.") }
        // words: draft
        static var validationError: String { tr("Rules.validationError", "Check the rule fields and try again.") }
        // words: draft
        static var payloadHashLabel: String { tr("Rules.payloadHashLabel", "Approval hash") }
        // words: draft
        static var payloadMissingError: String { tr("Rules.payloadMissingError", "Approval hash is missing, so nothing was allowed.") }
        // words: draft
        static var macNotReachable: String { tr("Rules.macNotReachable", "Your computer isn’t reachable. Showing last known rules.") }
        // words: draft
        static var previewFallbackNote: String { tr("Rules.previewFallbackNote", "Couldn’t read that sentence automatically. Set the parts below.") }
        // words: draft
        static var emptyHistorySteps: String { tr("Rules.emptyHistorySteps", "No step details recorded") }
        // words: draft
        static var commaSeparatedHint: String { tr("Rules.commaSeparatedHint", "Separate entries with commas") }
        // words: draft
        static let filterKeyHint = "payload.action"
        // words: draft
        static var filterValueHint: String { tr("Rules.filterValueHint", "Value") }
        // words: draft
        static var clearSearch: String { tr("Rules.clearSearch", "Clear search") }
        // words: draft
        static var askModeStepError: String { tr("Rules.askModeStepError", "Ask mode allows only read-only steps.") }
        // words: draft
        static var stepsLabel: String { tr("Rules.stepsLabel", "Steps") }
        // words: draft
        static var stepPromptLabel: String { tr("Rules.stepPromptLabel", "Step prompt") }
        // words: draft
        static var noProjectYet: String { tr("Rules.noProjectYet", "Open a project on your computer before creating a rule.") }
        // words: draft
        static var selectProject: String { tr("Rules.selectProject", "Choose a project") }
        // words: draft
        static var projectLabel: String { tr("Rules.projectLabel", "Project") }
    }

    // MARK: - Standalone iPhone conversations

    enum PhoneLocal {
        // words: draft
        /// Where: outlined link on PairScreen and OfflineHome. Longest: 24.
        static var entry: String { tr("PhoneLocal.entry", "Talk on this iPhone") }
        // words: draft
        /// Where: screen heading for standalone conversations on iPhone. Longest: 20.
        static var screenTitle: String { tr("PhoneLocal.screenTitle", "On this iPhone") }
        // words: draft
        /// Where: empty state when no standalone conversations exist yet. Longest: 48.
        static var empty: String { tr("PhoneLocal.empty", "No conversations on this iPhone yet") }
        // words: draft
        /// Where: backend picker row and transcript label. Longest: 32.
        static var appleModelName: String { tr("PhoneLocal.appleModelName", "Apple’s model on this iPhone") }
        // words: draft
        /// Where: compact backend chip label. Longest: 16.
        static var appleModelShortName: String { tr("PhoneLocal.appleModelShortName", "Apple’s model") }
        // words: draft
        /// Where: honest scope note at top of standalone conversation. Longest: 96.
        static var appleModelLimitNote: String { tr("PhoneLocal.appleModelLimitNote", "Best for short questions and titles. Not suited for code edits, large files, or current news.") }
        // words: draft
        static var appleModelLimit: String { appleModelLimitNote }
        // words: draft
        /// Where: shown when Apple Intelligence is unavailable for any reason. Longest: 96.
        static var appleModelUnavailable: String { tr("PhoneLocal.appleModelUnavailable", "Apple’s model isn’t available on this iPhone. Add an address with your own key instead.") }
        // words: draft
        static var appleModelNotEligible: String { tr("PhoneLocal.appleModelNotEligible", "This iPhone doesn’t support Apple’s model. Add an address with your own key instead.") }
        // words: draft
        static var appleModelDisabled: String { tr("PhoneLocal.appleModelDisabled", "Turn on Apple Intelligence in Settings to use Apple’s model on this iPhone.") }
        // words: draft
        static var appleModelPreparing: String { tr("PhoneLocal.appleModelPreparing", "Apple’s model is still getting ready on this iPhone. Try again shortly.") }
        // words: draft
        static var appleModelEmptyReply: String { tr("PhoneLocal.appleModelEmptyReply", "Apple’s model returned no answer. Try rephrasing your question.") }
        // words: draft
        static var appleModelFailed: String { tr("PhoneLocal.appleModelFailed", "Apple’s model couldn’t answer right now. Your conversation stayed safe.") }
        // words: draft
        /// Where: note in the keyed address form on iPhone. Longest: 96.
        static var keyedAddressFormNote: String { tr("PhoneLocal.keyedAddressFormNote", "API keys stay in this iPhone’s Keychain and are never sent to your computer or the relay.") }
        // words: draft
        static var keyNote: String { keyedAddressFormNote }
        // words: draft
        static var keySaved: String { tr("PhoneLocal.keySaved", "Key saved") }
        // words: draft
        static var keyMissing: String { tr("PhoneLocal.keyMissing", "Key missing") }
        // words: draft
        /// Where: URL validation error in the keyed address form. Longest: 70.
        static var addressURLError: String { tr("PhoneLocal.addressURLError", "Enter an HTTPS address without a key or query.") }
        // words: draft
        static var urlError: String { addressURLError }
        // words: draft
        static var endpointKeyMissingError: String { tr("PhoneLocal.endpointKeyMissingError", "No API key is saved for this address. Add a key and try again.") }
        // words: draft
        static var endpointEmptyKeyError: String { tr("PhoneLocal.endpointEmptyKeyError", "Enter an API key before saving.") }
        // words: draft
        static func endpointKeychainError(_ status: Int32) -> String {
            tr("PhoneLocal.endpointKeychainError", "Couldn’t access this iPhone’s Keychain ({1}). Your conversations stayed safe.", "\(status)")
        }
        // words: draft
        static var endpointEmptyReply: String { tr("PhoneLocal.endpointEmptyReply", "This address returned no answer. Try again.") }
        // words: draft
        static var endpointBadResponse: String { tr("PhoneLocal.endpointBadResponse", "This address returned a reply Hypergravity doesn’t recognize.") }
        // words: draft
        static var endpointNetworkError: String { tr("PhoneLocal.endpointNetworkError", "Couldn’t reach this address. Check your connection and try again.") }
        // words: draft
        static var endpointRedirectBlocked: String { tr("PhoneLocal.endpointRedirectBlocked", "This address tried to redirect, so the key wasn’t forwarded.") }
        // words: draft
        static func endpointHTTPStatus(_ code: Int) -> String {
            switch code {
            case 401, 403:
                return tr("PhoneLocal.endpointHTTPStatus", "The saved key was rejected. Update the key and try again.")
            case 404:
                return tr("PhoneLocal.endpointHTTPStatus.2", "This address didn’t match an API route. Check the path and try again.")
            case 429:
                return tr("PhoneLocal.endpointHTTPStatus.3", "Too many requests to this address. Wait a moment and try again.")
            default:
                return tr("PhoneLocal.endpointHTTPStatus.4", "This address returned error {1}. Try again later.", "\(code)")
            }
        }
        // words: draft
        static var endpointUnavailable: String { tr("PhoneLocal.endpointUnavailable", "Add a valid https address and save its key before sending.") }
        // words: draft
        /// Where: reconnect banner and button to copy standalone conversations to Mac. Longest: 60.
        static var copyToMacButton: String { tr("PhoneLocal.copyToMacButton", "Copy to computer") }
        // words: draft
        static var copyButton: String { copyToMacButton }
        // words: draft
        static func copyBanner(_ count: Int) -> String { copyToMacBanner(count) }
        // words: draft
        static func copyToMacBanner(_ count: Int) -> String {
            count == 1
                ? tr("PhoneLocal.copyToMacBanner", "1 iPhone conversation ready to copy to your computer")
                : tr("PhoneLocal.copyToMacBanner.2", "{1} iPhone conversations ready to copy to your computer", "\(CountWords.number(count))")
        }
        // words: draft
        static func copying(_ count: Int) -> String {
            trPlural("PhoneLocal.copying", count, "Copying {1} conversation", "Copying {1} conversations", "\(CountWords.number(count))")
        }
        // words: draft
        /// Where: switch in iPhone keyed addresses settings, off by default. Longest: 40.
        static var autoCopySwitch: String { tr("PhoneLocal.autoCopySwitch", "Copy automatically when connected") }
        // words: draft
        static var autoCopy: String { autoCopySwitch }
        // words: draft
        /// Where: shown when POST /api/sessions/import-phone returns 404. Longest: 80.
        static var olderMacCopyError: String { tr("PhoneLocal.olderMacCopyError", "Update Hypergravity on your computer to copy iPhone conversations there.") }
        // words: draft
        static var waitingForUpdatedMac: String { tr("PhoneLocal.waitingForUpdatedMac", "Waiting for desktop app update") }
        // words: draft
        static var deletedOnMac: String { tr("PhoneLocal.deletedOnMac", "Deleted on your computer") }
        // words: draft
        static var syncedStatus: String { tr("PhoneLocal.syncedStatus", "Copied to computer") }
        // words: draft
        static var pendingSyncStatus: String { tr("PhoneLocal.pendingSyncStatus", "Ready to copy") }
        // words: draft
        static var localOnlyStatus: String { tr("PhoneLocal.localOnlyStatus", "On this iPhone") }
        // words: draft
        static var copyFailedNote: String { tr("PhoneLocal.copyFailedNote", "Couldn’t copy to your computer. Conversations stayed on this iPhone.") }
        // words: draft
        static func dailyUsage(_ count: Int) -> String {
            trPlural("PhoneLocal.dailyUsage", count, "{1} message today", "{1} messages today", "\(CountWords.number(count))")
        }
        // words: draft
        /// Where: note shown on sessions imported from iPhone. Longest: 70.
        static var importNote: String { tr("PhoneLocal.importNote", "Copied from your iPhone. Choose an agent to continue here.") }
    }

    // MARK: - Work in other apps

    enum Slingshot {
        static var selectSession: String { tr("Slingshot.selectSession", "Open the session in Hypergravity, then say “Steer the chat” again.") }
        static var checkSession: String { tr("Slingshot.checkSession", "Couldn’t send. Check the session in Hypergravity.") }
        static func askSession(_ title: String) -> String { tr("Slingshot.askSession", "What should I send to “{1}”?", title) }
        static func sendingSession(_ title: String) -> String { tr("Slingshot.sendingSession", "Sending to “{1}”…", title) }
        static func sentSession(_ title: String) -> String { tr("Slingshot.sentSession", "Sent to “{1}”.", title) }
        static var nameAppToClose: String { tr("Slingshot.nameAppToClose", "Which app do you want to close?") }
        // words: draft
        static var scroll: String { tr("Slingshot.scroll", "Scroll to review details") }
        // words: draft
        struct Spoken: Sendable {
            let stop: Set<String>
            let yes: String
            let no: String
            let unfinished: Set<String>

            init(_ stop: String, _ yes: String, _ no: String, _ unfinished: String) {
                self.stop = Set(stop.components(separatedBy: "|"))
                self.yes = yes
                self.no = no
                self.unfinished = Set(unfinished.components(separatedBy: " "))
            }
        }

        // words: draft
        static let spoken: [String: Spoken] = [
            "en": Spoken(tr("Slingshot.commands.en", "stop|wait|cancel"), "yes", "no", "and then or but if because with without in into on of for from to at by the a an my that um uh actually open launch show switch bring put click press search find hey"),
            "de": Spoken(tr("Slingshot.commands.de", "stopp|stop|warte|abbrechen"), "ja", "nein", "und dann oder aber wenn mit in auf von zu für der die das den dem eine einen"),
            "es": Spoken(tr("Slingshot.commands.es", "para|alto|espera|cancela|cancelar"), "sí", "no", "y luego o pero si con en por para a de el la los las un una"),
            "fr": Spoken(tr("Slingshot.commands.fr", "arrête|stop|attends|annule|annuler"), "oui", "non", "et puis ou mais si avec dans sur pour à de le la les un une"),
            "ja": Spoken(tr("Slingshot.commands.ja", "止めて|停止|ストップ|待って|キャンセル"), "はい", "いいえ", "そして それから でも または から を に の と で は が"),
            "ko": Spoken(tr("Slingshot.commands.ko", "멈춰|중지|기다려|취소"), "네", "아니요", "그리고 다음에 또는 하지만 에서 을 를 은 는"),
            "pl": Spoken(tr("Slingshot.commands.pl", "stop|zatrzymaj|czekaj|poczekaj|anuluj"), "tak", "nie", "i potem lub ale jeśli z w na do dla od"),
            "pt-BR": Spoken(tr("Slingshot.commands.pt-BR", "pare|parar|espere|aguarde|cancele|cancelar"), "sim", "não", "e depois ou mas se com em para de o a os as um uma"),
            "ru": Spoken(tr("Slingshot.commands.ru", "стоп|остановись|подожди|отмена|отмени"), "да", "нет", "и затем потом или но если с в на для к из от"),
            "sv": Spoken(tr("Slingshot.commands.sv", "stopp|vänta|avbryt"), "ja", "nej", "och sedan eller men om med i på till för från den det en ett"),
            "zh": Spoken(tr("Slingshot.commands.zh", "停|停止|停下|等等|等一下|取消"), "是", "否", "然后 然後 接着 和 或者 但是 把 在 的 到 给 給")
        ]


        // words: draft
        static var learned: String { tr("Slingshot.learned", "Learned Slingshot tasks") } // words: draft
        static var learnedNote: String { tr("Slingshot.learnedNote", "This computer can suggest steps for similar tasks. Each task needs fresh entries.") } // words: draft
        static var earlier: String { tr("Slingshot.earlier", "Earlier messages") } // words: draft
        static var listen: String { tr("Slingshot.listen", "Listen when Slingshot opens") } // words: draft
        static var listenNote: String { tr("Slingshot.listenNote", "Speech stays on this computer. A pause sends your words.") } // words: draft
        static var listening: String { tr("Slingshot.listening", "Listening") } // words: draft
        static var hearing: String { tr("Slingshot.hearing", "Hearing you") } // words: draft
        static var micOff: String { tr("Slingshot.micOff", "Microphone off") } // words: draft
        static var micOn: String { tr("Slingshot.micOn", "Turn microphone on") } // words: draft
        static var mute: String { tr("Slingshot.mute", "Turn microphone off") } // words: draft
        static var stop: String { tr("Slingshot.stop", "Stop Slingshot") } // words: draft
        static var waiting: String { tr("Slingshot.waiting", "Waiting for you") } // words: draft
        static var paused: String { tr("Slingshot.paused", "Paused") } // words: draft
        static var resumed: String { tr("Slingshot.resumed", "Work stopped while you were away. Tell me what to do next.") } // words: draft
        static var disconnected: String { tr("Slingshot.disconnected", "The helper is unavailable. Waiting to reconnect.") } // words: draft
        static var connected: String { tr("Slingshot.connected", "Reconnected. Repeat your last request.") } // words: draft
        static var needsUpdate: String { tr("Slingshot.needsUpdate", "Update the helper to use live Slingshot.") } // words: draft
        static var choose: String { tr("Slingshot.choose", "Choose on the card to continue.") } // words: draft
        static var type: String { tr("Slingshot.type", "Type a message") } // words: draft
        static var draft: String { tr("Slingshot.draft", "Draft only") } // words: draft
        static var you: String { tr("Slingshot.you", "You") } // words: draft
        static var working: String { tr("Slingshot.working", "Working") } // words: draft
        static var readAloud: String { tr("Slingshot.readAloud", "Read Slingshot answers aloud") } // words: draft
        static var readAloudNote: String { tr("Slingshot.readLiveNote", "Hear questions and answers as they arrive.") } // words: draft
        static var strict: String { tr("Slingshot.strict", "Strict") } // words: draft
        static var proactive: String { tr("Slingshot.proactive", "Auto") } // words: draft
        static var strictPermissions: String { tr("Slingshot.strictPermissions", "Strict permissions") } // words: draft
        static var strictPermissionsNote: String { tr("Slingshot.strictPermissionsNote", "Ask before sign-in, sending, deleting, or sensitive steps. Leave off for proactive mode.") } // words: draft
        static var strictHelpOn: String { tr("Slingshot.strictHelpOn", "Strict permissions on. Click to switch to proactive mode.") } // words: draft
        static var strictHelpOff: String { tr("Slingshot.strictHelpOff", "Proactive mode on. Click to turn on strict permissions.") } // words: draft
        static var muteVoice: String { tr("Slingshot.muteVoice", "Mute") } // words: draft
        static var unmuteVoice: String { tr("Slingshot.unmuteVoice", "Unmute") } // words: draft
        static var soundOn: String { tr("Slingshot.soundOn", "Sound") } // words: draft
        static var muted: String { tr("Slingshot.muted", "Muted") } // words: draft
        static var name: String { tr("Slingshot.name", "Slingshot") }
        static var title: String { tr("Slingshot.title", "Take over my computer") }
        static var note: String { tr("Slingshot.liveNote", "Say “Stop” or “End Slingshot” to close it. Say “Wait” to stop the task and keep listening.") } // words: draft
        static var open: String { tr("Slingshot.open", "Open") }
        static var example: String { tr("Slingshot.example", "Try “Open my calendar.”") } // words: draft
        static var askMore: String { tr("Slingshot.askMore", "What next?") }
        static var start: String { tr("Slingshot.start", "Start") }
        static var thinking: String { tr("Slingshot.thinking", "Thinking") }
        static var takeBack: String { tr("Slingshot.takeBack", "Move the mouse to take over. Esc stops.") }
    }

    enum Computer {
        // words: draft
        static var grants: String { tr("Computer.grants", "What agents can use") } // words: draft
        static var noneAllowed: String { tr("Computer.noneAllowed", "Nothing is allowed yet") } // words: draft
        static var before: String { tr("Computer.before", "The agent can list apps. In apps you allow, it can read and use windows. With Screen Recording, it can also see images of windows.") } // words: draft
        static var stopAll: String { tr("Computer.stopAll", "Stop all") } // words: draft
        static var switchName: String { tr("Computer.switchName", "Work in other apps") }
        // words: draft
        /// Where: below the switch for the whole Mac, on the settings page “Other apps”. When: it is on, as it is from the start.
        static var onHere: String { tr("Computer.onHere", "Agents can work in your apps in every session.") }
        // words: draft
        /// Where: above the three choices below the switch, on the same page. Longest: 30.
        static var asksHeading: String { tr("Computer.asksHeading", "When agents ask") }
        // words: draft
        /// Where: the three choices. Each has a line below it that says what it means.
        static var asksEach: String { tr("Computer.asksEach", "Each app and serious steps") }
        // words: draft
        static var asksEachNote: String { tr("Computer.asksEachNote", "They ask once for each app, and before they send, buy, publish or delete.") }
        // words: draft
        static var asksSerious: String { tr("Computer.asksSerious", "Only serious steps") }
        // words: draft
        static var asksSeriousNote: String { tr("Computer.asksSeriousNote", "They use any app, and ask before they send, buy, publish or delete.") }
        // words: draft
        static var asksNever: String { tr("Computer.asksNever", "Never") }
        // words: draft
        static var asksNeverNote: String { tr("Computer.asksNeverNote", "They do everything without asking. Rules still ask.") }
        // words: draft
        /// Where: on the iPhone's settings, below “Other apps”. What is chosen on that page. Longest: 40.
        static var nowOn: String { tr("Computer.nowOn", "On") }
        // words: draft
        static var nowOff: String { tr("Computer.nowOff", "Off") }
        // words: draft
        static var nowEach: String { tr("Computer.nowEach", "On, asks for each app") }
        // words: draft
        static var nowSerious: String { tr("Computer.nowSerious", "On, asks before serious steps") }
        // words: draft
        static var nowNever: String { tr("Computer.nowNever", "On, never asks") }
        // words: draft
        /// Where: below the three choices.
        static var alwaysClosed: String { tr("Computer.alwaysClosed", "Password, banking and terminal apps always stay closed to agents.") }
        // words: draft
        /// Where: above the two permissions of macOS on the same page. Longest: 30.
        static var fromMacOS: String { tr("Computer.fromMacOS", "What macOS allows") }
        // words: draft
        /// Where: the same place, while it is off.
        static var offHere: String { tr("Computer.offHere", "Agents can’t see or use your apps.") }
        // words: draft
        static var switchOff: String { tr("Computer.switchOff", "The agent can’t see or use your apps.") }
        // words: draft
        static var switchOn: String { tr("Computer.switchOn", "The agent can work in your apps.") }
        // words: draft
        static var site: String { tr("Computer.site", "Site") }
        // words: draft
        static var address: String { tr("Computer.address", "Address") }
        // words: draft
        static var file: String { tr("Computer.file", "File") }
        // words: draft
        static var writes: String { tr("Computer.writes", "Text to type") }
        // words: draft
        static var script: String { tr("Computer.script", "Script") }
        // words: draft
        static func goesOn(_ length: Int) -> String { tr("Computer.goesOn", "More not shown, {1} characters total.", String(length)) }
        // words: draft
        static var untilRun: String { tr("Computer.untilRun", "Until this task is done") }
        // words: draft
        static var untilSession: String { tr("Computer.untilSession", "In this session") }
        // words: draft
        static var untilProject: String { tr("Computer.untilProject", "In this project") }
        // words: draft
        static var lookAtIt: String { tr("Computer.lookAtIt", "Waiting for approval to use another app") }
        // words: draft
        static var changed: String { tr("Computer.changed", "This changed. Review it again.") }
        // words: draft
        static var lookAgain: String { tr("Computer.lookAgain", "Look again") }
        // words: draft
        static var atTheMac: String { tr("Computer.atTheMac", "You can only allow this on your computer.") }
        // words: draft
        static var pictureOfWindow: String { tr("Computer.pictureOfWindow", "Image of the window") }
        // words: draft
        static var pictureMarked: String { tr("Computer.pictureMarked", "Image of the window. The target is marked.") }
        // words: draft
        static var noPicture: String { tr("Computer.noPicture", "The image is no longer available.") }
        // words: draft
        static var larger: String { tr("Computer.larger", "Shows a larger image") }
        // words: draft
        static var readLabel: String { tr("Computer.readLabel", "What the agent read") }
        // words: draft
        static var close: String { tr("Computer.close", "Close") }
        // words: draft
        static var stop: String { tr("Computer.stop", "Stop") }
        // words: draft
        static var workList: String { tr("Computer.workList", "Work list") }
        // words: draft
        static var done: String { tr("Computer.done", "Done") }
        // words: draft
        static var now: String { tr("Computer.now", "Now") }
        // words: draft
        static var open: String { tr("Computer.open", "Open") }
        // words: draft
        static var loading: String { tr("Computer.loading", "Loading") } // words: draft
        static var pageName: String { tr("Computer.pageName", "Other apps") }
        // words: draft
        static var given: String { tr("Computer.given", "Allowed") }
        // words: draft
        static var notGiven: String { tr("Computer.notGiven", "Not allowed yet") }
        // words: draft
        static var allow: String { tr("Computer.allow", "Allow") }
        // words: draft
        static var openSettings: String { tr("Computer.openSettings", "Set up") }
        // words: draft
        /// Where: button on the Mac, below “To work in your apps, Hypergravity Hands needs a yes from macOS once.” Longest: 28.
        static var macSettings: String { tr("Computer.macSettings", "Open computer settings") }
        // words: draft
        static var always: String { tr("Computer.always", "Always allowed") }
        // words: draft
        static var nothingAlways: String { tr("Computer.nothingAlways", "Nothing is always allowed") }
        // words: draft
        static var takeBack: String { tr("Computer.takeBack", "Take back") }
        // words: draft
        static var olderHelper: String { tr("Computer.olderHelper", "Update Hypergravity on your computer to let agents work in other apps.") }
    }

    // MARK: - Decisions queue

    enum Decisions {
        // words: draft
        /// Where: Decisions heading. Longest: 16.
        static var title: String { tr("Decisions.title", "Decisions") }
        // words: draft
        static var heading: String { title }
        // words: draft
        /// Where: empty Decisions queue state. Longest: 30.
        static var empty: String { tr("Decisions.empty", "Nothing waiting for you") }
        // words: draft
        static var checking: String { tr("Decisions.checking", "Checking for decisions") }
        // words: draft
        /// Where: summary line with decision count and rough time. Longest: 40.
        static func summary(_ count: Int, seconds: Int) -> String {
            summary(count: count, estimatedSeconds: seconds)
        }
        // words: draft
        static func summary(count: Int, estimatedSeconds: Int) -> String {
            let items = trPlural("CountWords.decision", count, "{1} decision", "{1} decisions", CountWords.number(count))
            if estimatedSeconds < 45 {
                return tr("Decisions.summary", "{1}, under a minute", "\(items)")
            }
            if estimatedSeconds < 90 {
                return tr("Decisions.summary.2", "{1}, about a minute", "\(items)")
            }
            let minutes = max(2, Int((Double(estimatedSeconds) / 60.0).rounded()))
            return tr("Decisions.summary.3", "{1}, about {2} minutes", "\(items)", "\(CountWords.number(minutes))")
        }
        // words: draft
        /// Where: index label in Decisions header. Longest: 16.
        static func index(_ current: Int, of total: Int) -> String {
            tr("Decisions.index", "{1} of {2}", "\(CountWords.number(current))", "\(CountWords.number(total))")
        }
        // words: draft
        /// Where: heading above upcoming decisions. Longest: 12.
        static var upNext: String { tr("Decisions.upNext", "Up next") }
        // words: draft
        /// Where: overflow line under the capped Up next list. Longest: 20.
        static func more(_ count: Int) -> String { CountWords.more(count) }
        // words: draft
        static func andMore(_ count: Int) -> String {
            trPlural("Decisions.andMore", count, "and {1} more", "and {1} more", "\(CountWords.number(count))")
        }
        // words: draft
        /// Where: Decisions buttons. Longest: 16 each.
        static var review: String { tr("Decisions.review", "Review") }
        // words: draft
        static var later: String { tr("Decisions.later", "Later") }
        // words: draft
        static var putAside: String { tr("Decisions.putAside", "Put aside") }
        // words: draft
        static var openSession: String { tr("Decisions.openSession", "Open session") }
        // words: draft
        static var voiceAnswer: String { tr("Decisions.voiceAnswer", "Answer by voice") }
        // words: draft
        /// Where: must-read reason when approval is at stake. Longest: 60.
        static var mustReadAtStake: String { tr("Decisions.mustReadAtStake", "High-risk action. Open to review before allowing.") }
        // words: draft
        /// Where: must-read reason when approval includes file changes. Longest: 60.
        static var mustReadChanges: String { tr("Decisions.mustReadChanges", "Open to review file changes before allowing.") }
        // words: draft
        static var mustReadDiff: String { mustReadChanges }
        // words: draft
        /// Where: must-read reason when a command does not fit the banner. Longest: 60.
        static var mustReadFull: String { tr("Decisions.mustReadFull", "Open to read the full command before allowing.") }
        // words: draft
        /// Where: must-read reason when a secret value is requested. Longest: 60.
        static var mustReadSecret: String { tr("Decisions.mustReadSecret", "Enter secret values in the private .env prompt.") }
        // words: draft
        /// Where: must-read reason when lines are missing from the target branch. Longest: 60.
        static var mustReadLost: String { tr("Decisions.mustReadLost", "Review lines missing from main before deciding.") }
        // words: draft
        static func mustReadLost(branch: String = "main") -> String {
            tr("Decisions.mustReadLost.2", "Review lines missing from {1} before deciding.", "\(branch)")
        }
        // words: draft
        /// Where: must-read reason for a held rule step that needs review. Longest: 60.
        static var mustReadRule: String { tr("Decisions.mustReadRule", "Open this rule to review before allowing.") }
        // words: draft
        /// Where: must-read reason for an uncertain rule step after restart. Longest: 64.
        static var mustReadUncertain: String { tr("Decisions.mustReadUncertain", "Check whether this finished before running it again.") }
        // words: draft
        /// Where: voice fallback when speech could not be matched. Longest: 60.
        static var voiceFallback: String { tr("Decisions.voiceFallback", "Didn’t catch that. Say yes, no, later, or tap.") }
        // words: draft
        /// Where: voice refusal when an item must be opened first. Longest: 60.
        static var voiceMustReview: String { tr("Decisions.voiceMustReview", "Open this item to review before allowing.") }
        // words: draft
        static var voiceAtStake: String { voiceMustReview }
        // words: draft
        /// Where: voice fallback when a question offers only fixed choices. Longest: 60.
        static var voiceChooseOption: String { tr("Decisions.voiceChooseOption", "Say one of the listed options, or tap.") }
        // words: draft
        /// Where: spoken confirmation prompt before irreversible non-approval actions. Longest: 100.
        static func voiceConfirm(effect: String, verb: String) -> String {
            tr("Decisions.voiceConfirm", "{1}. Say yes again to {2}, or no to cancel.", "\(effect)", "\(verb)")
        }
        // words: draft
        static func voiceReadBack(action: String, title: String, effect: String) -> String {
            let tail = effect.isEmpty ? "" : tr("Decisions.voiceReadBack", " {1}", "\(effect)")
            return tr("Decisions.voiceReadBack.2", "{1} {2}{3}. Say yes again to confirm, or no to cancel.", "\(action)", "\(title)", "\(tail)")
        }
        // words: draft
        static var staleError: String { Copy.Row.changedMeanwhile }
        // words: draft
        /// Where: iPhone Decisions hint for headphone controls. Longest: 70.
        static var headphonesHint: String { tr("Decisions.headphonesHint", "Headphones: Play reads, Next puts aside, Previous goes back.") }
    }

    // MARK: - Several repositories in one project

    enum Multi {
        // words: draft
        static func repositories(_ count: Int) -> String {
            trPlural("CountWords.repository", count, "{1} repository", "{1} repositories", CountWords.number(count))
        }
        // words: draft
        static func inCopy(_ place: String, count: Int) -> String {
            tr("Multi.inCopy", "{1}, {2} in a copy", "\(place)", "\(repositories(count))")
        }
        // words: draft
        static func plainHeader(_ place: String, count: Int) -> String {
            tr("Multi.plainHeader", "{1}, {2}", "\(place)", "\(repositories(count))")
        }
        // words: draft
        static func changesSummary(changed: Int, unchanged: Int) -> String {
            if changed == 0 { return noChanges }
            if unchanged == 0 { return tr("Multi.changesSummary", "{1} changed", "\(repositories(changed))") }
            return tr("Multi.changesSummary.2", "{1} changed, {2} unchanged", "\(repositories(changed))", "\(CountWords.number(unchanged))")
        }
        // words: draft
        static func readyToMerge(ready: Int, total: Int, branch: String = "main") -> String {
            tr("Multi.readyToMerge", "{1} of {2} ready to merge into {3}", "\(CountWords.number(ready))", "\(CountWords.number(total))", "\(branch)")
        }
        // words: draft
        static func commitMessageFor(_ name: String) -> String { tr("Multi.commitMessageFor", "Commit message for {1}", "\(name)") }
        // words: draft
        static func cleanRow(_ name: String, branch: String?) -> String {
            branch.map { tr("Multi.cleanRow", "{1}, {2}, no changes", "\(name)", "\($0)") } ?? tr("Multi.cleanRow.2", "{1}, no changes", "\(name)")
        }
        // words: draft
        static var noRemote: String { tr("Multi.noRemote", "No remote, local only") }
        // words: draft
        static func plainRow(_ name: String, files: Int) -> String {
            tr("Multi.plainRow", "{1}, {2} changed", "\(name)", "\(CountWords.files(files))")
        }
        // words: draft
        static func readOnlyRow(_ name: String) -> String {
            tr("Multi.readOnlyRow", "{1}, read only, excluded from merges", "\(name)")
        }
        // words: draft
        static var readOnlyNote: String { tr("Multi.readOnlyNote", "Read only, excluded from merges") }
        // words: draft
        static var commitAll: String { tr("Multi.commitAll", "Commit all") }
        // words: draft
        static var pushAll: String { tr("Multi.pushAll", "Push all") }
        // words: draft
        static var openPullRequests: String { tr("Multi.openPullRequests", "Open pull requests") }
        // words: draft
        static var noChanges: String { tr("Multi.noChanges", "No changes") }
        // words: draft
        static func commitPartial(committed: [String], failedName: String, detail: String) -> String {
            let trimmed = detail.trimmingCharacters(in: .whitespacesAndNewlines)
            let suffix = trimmed.isEmpty ? "" : (trimmed.hasSuffix(".") || trimmed.hasSuffix("…") ? "" : ".")
            let reason = trimmed.isEmpty ? tr("Multi.commitPartial", "commit failed.") : tr("Multi.commitPartial.2", "{1}{2}", "\(trimmed)", "\(suffix)")
            if committed.isEmpty {
                return tr("Multi.commitPartial.3", "Nothing committed. Stopped at {1}: {2}", "\(failedName)", "\(reason)")
            }
            return tr("Multi.commitPartial.4", "Committed {1}. Stopped at {2}: {3}", "\(committed.joined(separator: ", "))", "\(failedName)", "\(reason)")
        }
        // words: draft
        static func notInCount(_ branch: String, count: Int) -> String {
            count >= 2 ? tr("Multi.notInCount", "{1} not in {2}", "\(CountWords.number(count))", "\(branch)") : tr("Multi.notInCount.2", "not in {1}", "\(branch)")
        }
        // words: draft
        static func allInMain(_ lines: Int, branch: String, repos: Int) -> String {
            guard repos >= 2 else { return Copy.Main.isIn(lines, branch) }
            return lines > 1
                ? tr("Multi.allInMain", "All {1} in {2} across {3}", "\(CountWords.lines(lines))", "\(branch)", "\(repositories(repos))")
                : tr("Multi.allInMain.2", "Merged into {1} across {2}", "\(branch)", "\(repositories(repos))")
        }
        // words: draft
        static func unclearIn(_ repo: String) -> String {
            tr("Multi.unclearIn", "Merged, couldn’t verify all lines in {1}", "\(repo)")
        }
        // words: draft
        static func lostIn(_ missing: Int, branch: String, repo: String) -> String {
            tr("Multi.lostIn", "{1} missing from {2} in {3}", "\(CountWords.lines(missing))", "\(branch)", "\(repo)")
        }
        // words: draft
        static var prepareMerges: String { tr("Multi.prepareMerges", "Prepare merges") }
        // words: draft
        static func confirmMergeTitle(_ count: Int, branch: String = "main") -> String {
            tr("Multi.confirmMergeTitle", "Merge {1} into {2}?", "\(repositories(count))", "\(branch)")
        }
        // words: draft
        static var confirmMergeNote: String { tr("Multi.confirmMergeNote", "Merges all or none, verifying every added line.") }
        // words: draft
        static func confirmMergeButton(_ count: Int) -> String { tr("Multi.confirmMergeButton", "Merge {1}", "\(CountWords.number(count))") }
        // words: draft
        static func confirmPushTitle(_ count: Int) -> String { tr("Multi.confirmPushTitle", "Push {1}?", "\(repositories(count))") }
        // words: draft
        static var confirmPushNote: String { tr("Multi.confirmPushNote", "Pushes each repository with a remote in order. Never force-pushes.") }
        // words: draft
        static func confirmPushButton(_ count: Int) -> String { tr("Multi.confirmPushButton", "Push {1}", "\(CountWords.number(count))") }
        // words: draft
        static var undoMerge: String { tr("Multi.undoMerge", "Undo merge") }
        // words: draft
        static var undoMergeTitle: String { tr("Multi.undoMergeTitle", "Undo merge across all repositories?") }
        // words: draft
        static var undoMergeSafeTitle: String { tr("Multi.undoMergeSafeTitle", "Revert merged repositories?") }
        // words: draft
        static var undoMergeNote: String { tr("Multi.undoMergeNote", "Restores every repository to its state before this merge if nothing moved.") }
        // words: draft
        static var undoMergeSafeNote: String { tr("Multi.undoMergeSafeNote", "Reverts only repositories that haven’t moved or changed since this merge.") }
        // words: draft
        static func undoBlockedPushed(repo: String, remote: String? = nil) -> String {
            remote.map { tr("Multi.undoBlockedPushed", "Can’t undo after pushing {1} to {2}.", "\(repo)", "\($0)") } ?? tr("Multi.undoBlockedPushed.2", "Can’t undo after pushing {1}.", "\(repo)")
        }
        // words: draft
        static var undoNothingMerged: String { tr("Multi.undoNothingMerged", "Nothing merged to undo.") }
        // words: draft
        static var undoWhileWorking: String { tr("Multi.undoWhileWorking", "Wait until the current step finishes.") }
        // words: draft
        static var undoWhileVerifying: String { tr("Multi.undoWhileVerifying", "Wait until line verification finishes.") }
        // words: draft
        static var undoNotMultiRepo: String { tr("Multi.undoNotMultiRepo", "This session uses a single repository.") }
        // words: draft
        static func undoRefusedMoved(repo: String, branch: String = "main") -> String {
            tr("Multi.undoRefusedMoved", "Couldn’t undo merge because {1} moved in {2}. Nothing changed.", "\(branch)", "\(repo)")
        }
        // words: draft
        static var relatedPullRequests: String { tr("Multi.relatedPullRequests", "Related pull requests") }
        // words: draft
        static var repositoriesHeading: String { tr("Multi.repositoriesHeading", "Repositories") }
        // words: draft
        static var saveRepositories: String { tr("Multi.saveRepositories", "Save repositories") }
        // words: draft
        static func discoveryNote(_ count: Int) -> String {
            tr("Multi.discoveryNote", "{1} found in this folder. Choose which ones sessions copy.", "\(repositories(count))")
        }
        // words: draft
        static var readOnlySwitch: String { tr("Multi.readOnlySwitch", "Read only, never copy or merge") }
        // words: draft
        static var changeOnMac: String { tr("Multi.changeOnMac", "Change on your computer.") }
        // words: draft
        static func unchangedShowAll(_ count: Int) -> String {
            tr("Multi.unchangedShowAll", "{1} unchanged, show all", "\(CountWords.number(count))")
        }
        // words: draft
        static func showAll(_ count: Int) -> String { tr("Multi.showAll", "Show all {1}", "\(CountWords.number(count))") }
        // words: draft
        static var showFewer: String { tr("Multi.showFewer", "Show fewer") }
        // words: draft
        static var commit: String { tr("Multi.commit", "Commit") }
        // words: draft
        static var committing: String { tr("Multi.committing", "Committing") }
        // words: draft
        static var pushing: String { tr("Multi.pushing", "Pushing") }
        // words: draft
        static var merging: String { tr("Multi.merging", "Merging") }
        // words: draft
        static var openingPullRequests: String { tr("Multi.openingPullRequests", "Opening") }
        // words: draft
        static var undoing: String { tr("Multi.undoing", "Undoing") }
        // words: draft
        static var saving: String { tr("Multi.saving", "Saving") }
        // words: draft
        static var savedRepositories: String { tr("Multi.savedRepositories", "Repositories saved") }
        // words: draft
        static func mergeInto(_ branch: String) -> String { tr("Multi.mergeInto", "Merge into {1}", "\(branch)") }
        // words: draft
        static var pushed: String { tr("Multi.pushed", "Pushed") }
        // words: draft
        static func pushRefused(_ detail: String?) -> String {
            let trimmed = detail?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return trimmed.isEmpty ? tr("Multi.pushRefused", "Push refused") : tr("Multi.pushRefused.2", "Push refused: {1}", "\(trimmed)")
        }
        // words: draft
        static func pushPartial(pushed: [String], refusedName: String, detail: String) -> String {
            let trimmed = detail.trimmingCharacters(in: .whitespacesAndNewlines)
            let suffix = trimmed.isEmpty ? "" : (trimmed.hasSuffix(".") || trimmed.hasSuffix("…") ? "" : ".")
            let reason = trimmed.isEmpty ? tr("Multi.pushPartial", "push refused.") : tr("Multi.pushPartial.2", "{1}{2}", "\(trimmed)", "\(suffix)")
            if pushed.isEmpty {
                return tr("Multi.pushPartial.3", "Nothing pushed. Stopped at {1}: {2}", "\(refusedName)", "\(reason)")
            }
            return tr("Multi.pushPartial.4", "Pushed {1}. Stopped at {2}: {3}", "\(pushed.joined(separator: ", "))", "\(refusedName)", "\(reason)")
        }
        // words: draft
        static func pullRequestsPartial(opened: [String], failedName: String, detail: String) -> String {
            let trimmed = detail.trimmingCharacters(in: .whitespacesAndNewlines)
            let suffix = trimmed.isEmpty ? "" : (trimmed.hasSuffix(".") || trimmed.hasSuffix("…") ? "" : ".")
            let reason = trimmed.isEmpty ? tr("Multi.pullRequestsPartial", "couldn’t open pull request.") : tr("Multi.pullRequestsPartial.2", "{1}{2}", "\(trimmed)", "\(suffix)")
            if opened.isEmpty {
                return tr("Multi.pullRequestsPartial.3", "No pull requests opened. Stopped at {1}: {2}", "\(failedName)", "\(reason)")
            }
            return tr("Multi.pullRequestsPartial.4", "Opened for {1}. Stopped at {2}: {3}", "\(opened.joined(separator: ", "))", "\(failedName)", "\(reason)")
        }
        // words: draft
        static func pullRequestTitle(_ name: String) -> String { tr("Multi.pullRequestTitle", "Pull request title for {1}", "\(name)") }
        // words: draft
        static var pullRequestBody: String { tr("Multi.pullRequestBody", "Description") }
        // words: draft
        static var openAsDraft: String { tr("Multi.openAsDraft", "Open as draft") }
        // words: draft
        static func openPullRequestsTitle(_ count: Int) -> String {
            trPlural("Multi.openPullRequestsTitle", count, "Open {1} pull request?", "Open {1} pull requests?", "\(CountWords.number(count))")
        }
        // words: draft
        static var openPullRequestsNote: String { tr("Multi.openPullRequestsNote", "Opens one pull request per eligible repository and links them together.") }
        // words: draft
        static func openPullRequestsButton(_ count: Int) -> String { tr("Multi.openPullRequestsButton", "Open {1}", "\(CountWords.number(count))") }
        // words: draft
        static func openPullRequestLink(_ number: Int) -> String { tr("Multi.openPullRequestLink", "Open pull request #{1}", "\(number)") }
        // words: draft
        static var targetBranch: String { tr("Multi.targetBranch", "Target branch") }
        // words: draft
        static var includeSwitch: String { tr("Multi.includeSwitch", "Include in sessions") }
        // words: draft
        static var submoduleKind: String { tr("Multi.submoduleKind", "Submodule") }
        // words: draft
        static var plainKind: String { tr("Multi.plainKind", "Plain folder") }
        // words: draft
        static var readOnlyKind: String { tr("Multi.readOnlyKind", "Read only") }
        // words: draft
        static func submoduleNeedsTarget(_ name: String) -> String {
            tr("Multi.submoduleNeedsTarget", "{1} needs a target branch.", "\(name)")
        }
        // words: draft
        static func submoduleNeedsParent(_ name: String, parent: String) -> String {
            tr("Multi.submoduleNeedsParent", "{1} can’t be included without {2}.", "\(name)", "\(parent)")
        }
        // words: draft
        static func blankPullRequestTitle(_ name: String) -> String {
            tr("Multi.blankPullRequestTitle", "Enter a title for {1}.", "\(name)")
        }
        // words: draft
        static func mergeMissingMessages(_ names: [String]) -> String {
            tr("Multi.mergeMissingMessages", "Enter a commit message for {1} before merging.", "\(names.joined(separator: ", "))")
        }
        // words: draft
        static func stateInMain(_ branch: String) -> String { tr("Multi.stateInMain", "In {1}", "\(branch)") }
        // words: draft
        static func stateNotMerged(_ branch: String) -> String { tr("Multi.stateNotMerged", "Not merged into {1}", "\(branch)") }
        // words: draft
        static func stateVerifying(_ branch: String) -> String { tr("Multi.stateVerifying", "Verifying in {1}", "\(branch)") }
        // words: draft
        static func stateUnclear(_ branch: String) -> String { tr("Multi.stateUnclear", "Couldn’t verify in {1}", "\(branch)") }
        // words: draft
        static func stateMissing(_ missing: Int, branch: String) -> String {
            tr("Multi.stateMissing", "{1} missing from {2}", "\(CountWords.lines(missing))", "\(branch)")
        }
        // words: draft
        static func undoSkipped(reverted: [String], skippedName: String, detail: String) -> String {
            let trimmed = detail.trimmingCharacters(in: .whitespacesAndNewlines)
            let suffix = trimmed.isEmpty ? "" : (trimmed.hasSuffix(".") || trimmed.hasSuffix("…") ? "" : ".")
            let reason = trimmed.isEmpty ? tr("Multi.undoSkipped", "couldn’t revert.") : tr("Multi.undoSkipped.2", "{1}{2}", "\(trimmed)", "\(suffix)")
            if reverted.isEmpty {
                return tr("Multi.undoSkipped.3", "Nothing reverted. Stopped at {1}: {2}", "\(skippedName)", "\(reason)")
            }
            return tr("Multi.undoSkipped.4", "Reverted {1}. Stopped at {2}: {3}", "\(reverted.joined(separator: ", "))", "\(skippedName)", "\(reason)")
        }
        // words: draft
        static var undoDone: String { tr("Multi.undoDone", "Merge undone") }
        // words: draft
        static var noRemoteShort: String { tr("Multi.noRemoteShort", "No remote") }
        // words: draft
        static var askAboutChanges: String { tr("Multi.askAboutChanges", "Ask about changes") }
        // words: draft
        static var restore: String { tr("Multi.restore", "Restore") }
        // words: draft
        static var singleColumn: String { tr("Multi.singleColumn", "Single column") }
        // words: draft
        static var sideBySide: String { tr("Multi.sideBySide", "Side by side") }
        // words: draft
        static func pushedAll(_ count: Int) -> String { tr("Multi.pushedAll", "Pushed {1}", "\(repositories(count))") }
        // words: draft
        static var undoMissingLandingID: String { tr("Multi.undoMissingLandingID", "Couldn’t find the merge to undo.") }
        // words: draft
        static var changesNotLoaded: String { tr("Multi.changesNotLoaded", "Couldn’t load changes. Try again before merging.") }
        // words: draft
        static var openPullRequest: String { tr("Multi.openPullRequest", "Open pull request") }
        // words: draft
        static func pushRefusedNote(_ pushed: [String]) -> String {
            tr("Multi.pushRefusedNote", "Remote {1} wasn’t changed.", "\(pushed.joined(separator: ", "))")
        }
        // words: draft
        static func retryRepo(_ name: String) -> String { tr("Multi.retryRepo", "Retry {1}", "\(name)") }
        // words: draft
        static var confirmMergeTargetsNote: String { tr("Multi.confirmMergeTargetsNote", "Review each repository, target branch, and message before merging.") }
        // words: draft
        static var confirmPushTargetsNote: String { tr("Multi.confirmPushTargetsNote", "Repositories with a remote are pushed in order.") }
        // words: draft
        static func confirmPRButton(_ count: Int) -> String { tr("Multi.confirmPRButton", "Open {1}", "\(CountWords.number(count))") }
        // words: draft
        static var undoChanges: String { tr("Multi.undoChanges", "Undo changes") }
        // words: draft
        static var revertMerged: String { tr("Multi.revertMerged", "Revert merged") }
        // words: draft
        static var retryRemaining: String { tr("Multi.retryRemaining", "Retry remaining") }
        // words: draft
        static var confirmUndoTargetsNote: String { tr("Multi.confirmUndoTargetsNote", "Each repository returns to its state before this merge.") }
        // words: draft
        static var missingLandingID: String { tr("Multi.missingLandingID", "Merge details aren’t available yet. Refresh and try again.") }
        // words: draft
        static var missingExpectedTip: String { tr("Multi.missingExpectedTip", "Refresh before continuing to check the latest branch state.") }
        // words: draft
        static var missingMessage: String { tr("Multi.missingMessage", "Enter a commit message for each changed repository.") }
        // words: draft
        static var missingPRTitle: String { tr("Multi.missingPRTitle", "Enter a title for each pull request.") }
        // words: draft
        static var submoduleLabel: String { tr("Multi.submoduleLabel", "Submodule") }
        // words: draft
        static var plainFolderLabel: String { tr("Multi.plainFolderLabel", "Plain folder") }
        // words: draft
        static var localOnlyLabel: String { tr("Multi.localOnlyLabel", "Local only") }
        // words: draft
        static var includedLabel: String { tr("Multi.includedLabel", "Included") }
        // words: draft
        static var notIncludedLabel: String { tr("Multi.notIncludedLabel", "Not included") }
        // words: draft
        static var showDetails: String { tr("Multi.showDetails", "Show details") }
        // words: draft
        static var hideDetails: String { tr("Multi.hideDetails", "Hide details") }
        // words: draft
        static var cachedOffline: String { tr("Multi.cachedOffline", "Showing last known status") }
        // words: draft
        static var checkingRepos: String { tr("Multi.checkingRepos", "Checking repositories") }
        // words: draft
        static var clashSameLines: String { tr("Multi.clashSameLines", "The target branch changed the same lines") }
        // words: draft
        static var showMissingLines: String { tr("Multi.showMissingLines", "Show missing lines") }
        // words: draft
        static var hideMissingLines: String { tr("Multi.hideMissingLines", "Hide missing lines") }
    }

    // MARK: - Documents, media, formulas, and sandboxed previews

    enum Docs {
        static var inPlace: String { tr("Docs.inPlace", "Use on the computer without copying") } // words: draft
        // words: draft
        static func rowsRange(start: Int, end: Int, total: Int) -> String {
            tr("Docs.rowsRange", "Rows {1} to {2} of {3}", "\(CountWords.number(start))", "\(CountWords.number(end))", "\(CountWords.number(total))")
        }
        // words: draft
        static var emptySheet: String { tr("Docs.emptySheet", "This sheet is empty") }
        // words: draft
        static var editAsText: String { tr("Docs.editAsText", "Edit as text") }
        // words: draft
        static var tooLargeToEditAsText: String { tr("Docs.tooLargeToEditAsText", "Too large to edit as text.") }
        // words: draft
        static func archiveItems(shown: Int, total: Int) -> String {
            trPlural("Docs.archiveItems", total, "{1} of {2} item", "{1} of {2} items",
                     CountWords.number(shown), CountWords.number(total))
        }
        // words: draft
        static var emptyArchive: String { tr("Docs.emptyArchive", "This archive is empty") }
        // words: draft
        static var unsafeEntry: String { tr("Docs.unsafeEntry", "Skipped, unsafe path") }
        // words: draft
        static var entryTooLarge: String { tr("Docs.entryTooLarge", "This item is too large to preview safely.") }
        // words: draft
        static var unsupportedArchive: String { tr("Docs.unsupportedArchive", "Can’t read this archive format. Open it on your computer.") }
        // words: draft
        static var openingDocument: String { tr("Docs.openingDocument", "Opening document") }
        // words: draft
        static var readingRows: String { tr("Docs.readingRows", "Reading rows") }
        // words: draft
        static var loadingPreview: String { tr("Docs.loadingPreview", "Loading preview") }
        // words: draft
        static var openingEntry: String { tr("Docs.openingEntry", "Opening entry") }
        // words: draft
        static func download(_ size: String) -> String { tr("Docs.download", "Download {1}", "\(size)") }
        // words: draft
        static var showMore: String { tr("Docs.showMore", "Show more") }
        // words: draft
        static var showFewer: String { tr("Docs.showFewer", "Show fewer") }
        // words: draft
        static func pageOf(current: Int, total: Int) -> String {
            tr("Docs.pageOf", "Page {1} of {2}", "\(CountWords.number(current))", "\(CountWords.number(total))")
        }
        // words: draft
        static var blankPDFPage: String { tr("Docs.blankPDFPage", "No readable text on this page.") }
        // words: draft
        static var passwordProtectedPDF: String { tr("Docs.passwordProtectedPDF", "This PDF is password-protected.") }
        // words: draft
        static var couldNotOpenFile: String { tr("Docs.couldNotOpenFile", "Couldn’t open this file. It wasn’t changed on disk.") }
        // words: draft
        static var lostConnection: String { tr("Docs.lostConnection", "Lost connection to computer") }
        // words: draft
        static var tryAgain: String { tr("Docs.tryAgain", "Try again") }
        // words: draft
        static var cancel: String { tr("Docs.cancel", "Cancel") }
        // words: draft
        static var pressPlay: String { tr("Docs.pressPlay", "Press play to start") }
        // words: draft
        static var openInDefaultApp: String { tr("Docs.openInDefaultApp", "Open in default app") }
        // words: draft
        static var showInFinder: String { tr("Docs.showInFinder", "Show in Finder") }
        // words: draft
        static var changedUncompared: String { tr("Docs.changedUncompared", "Changed, couldn’t compare contents") }
        // words: draft
        static func moreDiffLines(_ count: Int) -> String { CountWords.more(count) }
        // words: draft
        static var remoteImageNotLoaded: String { tr("Docs.remoteImageNotLoaded", "Remote image not loaded") }
        // words: draft
        static var openImageInBrowser: String { tr("Docs.openImageInBrowser", "Open image in browser") }
        // words: draft
        static var copyLaTeX: String { tr("Docs.copyLaTeX", "Copy LaTeX") }
        // words: draft
        static var mathRenderFallback: String { tr("Docs.mathRenderFallback", "Couldn’t draw formula, showing source.") }
        // words: draft
        static var interactivePreview: String { tr("Docs.interactivePreview", "Interactive preview") }
        // words: draft
        static var sandboxCaption: String { tr("Docs.sandboxCaption", "No network, no file access") }
        // words: draft
        static var expand: String { tr("Docs.expand", "Expand") }
        // words: draft
        static var collapse: String { tr("Docs.collapse", "Collapse") }
        // words: draft
        static func openLinkTitle(_ host: String) -> String { tr("Docs.openLinkTitle", "Open {1} in your browser?", "\(host)") }
        // words: draft
        static var openLink: String { tr("Docs.openLink", "Open link") }
        // words: draft
        static var replaceDraft: String { tr("Docs.replaceDraft", "Replace draft") }
        // words: draft
        static var appendDraft: String { tr("Docs.appendDraft", "Append") }
        // words: draft
        static func toolConfirm(app: String, tool: String) -> String { tr("Docs.toolConfirm", "{1} is waiting to run {2}", "\(app)", "\(tool)") }
        // words: draft
        static var waitingForApproval: String { tr("Docs.waitingForApproval", "Waiting for approval") }
        // words: draft
        static var allow: String { tr("Docs.allow", "Allow") }
        // words: draft
        static var deny: String { tr("Docs.deny", "Deny") }
        // words: draft
        static var captureWindow: String { tr("Docs.captureWindow", "Capture window") }
        // words: draft
        static var captureHint: String { tr("Docs.captureHint", "Click a window, or press Esc.") }
        // words: draft
        static var capturePermissionTitle: String { tr("Docs.capturePermissionTitle", "Allow window capture?") }
        // words: draft
        static var capturePermissionNote: String { tr("Docs.capturePermissionNote", "Hypergravity needs Screen Recording to capture the window you click, and Accessibility to read its text. Nothing leaves your computer until you send.") }
        // words: draft
        static var captureBlockedApp: String { tr("Docs.captureBlockedApp", "This app can’t be captured for your privacy.") }
        // words: draft
        static var captureSecureField: String { tr("Docs.captureSecureField", "This window has a password field, so it can’t be captured.") }
        // words: draft
        static var capturePermissionNeeded: String { tr("Docs.capturePermissionNeeded", "Allow Screen Recording in System Settings, then try again.") }
        // words: draft
        static var captureAccessibilityNeeded: String { tr("Docs.captureAccessibilityNeeded", "Allow Accessibility in System Settings, then try again.") }
        // words: draft
        static var captureUnverified: String { tr("Docs.captureUnverified", "Couldn’t check this window for password fields, so it wasn’t captured.") }
        // words: draft
        static var captureFailed: String { tr("Docs.captureFailed", "Couldn’t capture that window.") }
        // words: draft
        static var captureLimitReached: String { tr("Docs.captureLimitReached", "A message can include at most 4 window captures.") }
        // words: draft
        static var captureTextUnavailable: String { tr("Docs.captureTextUnavailable", "No readable text found.") }
        // words: draft
        static var captureShortcutHint: String { tr("Docs.captureShortcutHint", "⌘⇧-click in capture mode, Esc cancels") }
        // words: draft
        static func windowChip(app: String, size: String) -> String { tr("Docs.windowChip", "Window: {1}, text {2}", "\(app)", "\(size)") }
        // words: draft
        static var updateMacForPreviews: String { tr("Docs.updateMacForPreviews", "Update Hypergravity on your computer to see previews.") }
        // words: draft
        static var updateMacForFiles: String { tr("Docs.updateMacForFiles", "Update Hypergravity on your computer to see files here.") }
        // words: draft
        static var updateMacForEnv: String { tr("Docs.updateMacForEnv", "Update Hypergravity on your computer to see keys here.") }
        // words: draft
        static func readingDoc(_ name: String) -> String { tr("Docs.readingDoc", "Reading {1}", "\(name)") }
        // words: draft
        static func writingDoc(_ name: String) -> String { tr("Docs.writingDoc", "Writing {1}", "\(name)") }
        // words: draft
        static func ocrPage(_ page: Int, of name: String) -> String {
            tr("Docs.ocrPage", "Reading text from page {1} of {2}", "\(CountWords.number(page))", "\(name)")
        }
        // words: draft
        static var previewTooLarge: String { tr("Docs.previewTooLarge", "This file is over 250 MB, too large to preview here.") }
        // words: draft
        static var previewChanged: String { tr("Docs.previewChanged", "This file changed while downloading. Try again.") }
        // words: draft
        static func downloaded(_ done: String, of total: String?) -> String {
            guard let total else { return done }
            return tr("Docs.downloaded", "{1} of {2}", "\(done)", "\(total)")
        }
        // words: draft
        static var play: String { tr("Docs.play", "Play") }
        // words: draft
        static var closeEntry: String { tr("Docs.closeEntry", "Back to archive") }
        // words: draft
        static var secretMaskedNote: String { tr("Docs.secretMaskedNote", "Sensitive values are hidden in this preview.") }
        // words: draft
        static var entryTruncated: String { tr("Docs.entryTruncated", "Showing the first part of this entry.") }
        // words: draft
        static var sheets: String { tr("Docs.sheets", "Sheets") }
        // words: draft
        static var rowColumn: String { tr("Docs.rowColumn", "Row") }
        // words: draft
        static var replaceDraftTitle: String { tr("Docs.replaceDraftTitle", "Replace your unsent draft?") }
        // words: draft
        static var replaceDraftNote: String { tr("Docs.replaceDraftNote", "Your draft won’t change unless you replace it or append to it.") }
        // words: draft
        static func morePreviews(_ count: Int) -> String {
            trPlural("CountWords.more_preview_not_shown", count, "{1} more preview not shown", "{1} more previews not shown", CountWords.number(count))
        }
        // words: draft
        static func queuedWindows(_ count: Int) -> String {
            trPlural("CountWords.window", count, "{1} window", "{1} windows", CountWords.number(count))
        }
        // words: draft
        static var showPreview: String { tr("Docs.showPreview", "Show preview") }
        // words: draft
        static var previewNotShown: String { tr("Docs.previewNotShown", "Preview not shown") }
    }

    // MARK: - Moving in: imports, keyboard, and trackers

    enum MovingIn {
        // words: draft
        /// Where: quiet entry link and import sheet heading. Longest: 32.
        static var importLink: String { tr("MovingIn.importLink", "Continue from another tool") }
        // words: draft
        static var importHeading: String { tr("MovingIn.importHeading", "Continue from another tool") }
        // words: draft
        /// Where: search box prompt on the import sheet. Longest: 36.
        static var importSearchPlaceholder: String { tr("MovingIn.importSearchPlaceholder", "Search conversations") }
        // words: draft
        static func importSearchPlaceholder(_ count: Int) -> String {
            trPlural("MovingIn.importSearchPlaceholder.2", count, "Search {1} conversation", "Search {1} conversations", "\(CountWords.number(count))")
        }
        // words: draft
        /// Where: source filter option showing all external tools. Longest: 16.
        static var importAllSources: String { tr("MovingIn.importAllSources", "All sources") }
        // words: draft
        /// Where: source display names in rows and filter menus. Longest: 16.
        static var importSourceClaude: String { tr("MovingIn.importSourceClaude", "Claude Code") }
        // words: draft
        static var importSourceCodex: String { tr("MovingIn.importSourceCodex", "Codex") }
        // words: draft
        static var importSourcePi: String { tr("MovingIn.importSourcePi", "Pi") }
        // words: draft
        static var importSourceT3Code: String { tr("MovingIn.importSourceT3Code", "T3 Code") }
        // words: draft
        static var importSourceOther: String { tr("MovingIn.importSourceOther", "Other") }
        // words: draft
        /// Where: privacy note under the import search bar. Longest: 140.
        static var importNote: String { tr("MovingIn.importNote", "External passwords, keys, and settings aren’t opened. Project .env values are read only in memory to hide matching secrets.") }
        // words: draft
        static var importNotePhone: String { tr("MovingIn.importNotePhone", "Scanned on your computer. External passwords, keys, and settings aren’t opened.") }
        // words: draft
        /// Where: empty and search-miss lines on the import sheet. Longest: 80.
        static var importEmpty: String { tr("MovingIn.importEmpty", "Nothing scanned yet. Hypergravity only looks in other tools when you ask.") }
        // words: draft
        static var importNoMatch: String { tr("MovingIn.importNoMatch", "No matching conversations") }
        // words: draft
        /// Where: scan and clear controls on Mac. Longest: 20.
        static var importScan: String { tr("MovingIn.importScan", "Scan this computer") }
        // words: draft
        static var importScanAgain: String { tr("MovingIn.importScanAgain", "Scan again") }
        // words: draft
        static var importScanning: String { tr("MovingIn.importScanning", "Scanning this computer") }
        // words: draft
        static var importCancel: String { tr("MovingIn.importCancel", "Cancel") }
        // words: draft
        static var importShowMore: String { tr("MovingIn.importShowMore", "Show more") }
        // words: draft
        /// Where: resume-mode labels in import rows. Longest: 40.
        static var importNativeResume: String { tr("MovingIn.importNativeResume", "Resumes directly") }
        // words: draft
        static var importSummaryResume: String { tr("MovingIn.importSummaryResume", "Starts with summary and file link") }
        // words: draft
        static var importAlreadyImported: String { tr("MovingIn.importAlreadyImported", "Already in Hypergravity") }
        // words: draft
        static var importSummaryOnly: String { tr("MovingIn.importSummaryOnly", "Summary only") }
        // words: draft
        /// Where: group and row counts. Longest: 20.
        static func importItemCount(_ count: Int) -> String { trPlural("CountWords.item", count, "{1} item", "{1} items", CountWords.number(count)) }
        // words: draft
        static func importMessageCount(_ count: Int) -> String { trPlural("CountWords.message", count, "{1} message", "{1} messages", CountWords.number(count)) }
        // words: draft
        /// Where: footer summary for the selected conversation. Longest: 120.
        static func importSelected(title: String, messages: Int, source: String) -> String {
            tr("MovingIn.importSelected", "Selected: {1}, {2}, {3}", "\(title)", "\(importMessageCount(messages))", "\(source)")
        }
        // words: draft
        /// Where: footer resume explanation lines. Longest: 120.
        static func importFooterNative(folder: String, command: String) -> String {
            tr("MovingIn.importFooterNative", "Opens in {1} using {2}.", "\(folder)", "\(command)")
        }
        // words: draft
        static var importFooterCopy: String { tr("MovingIn.importFooterCopy", "Opens a copy with a redacted summary and file link.") }
        // words: draft
        static var importFooterSummary: String { tr("MovingIn.importFooterSummary", "Starts a new session with a redacted summary and a link to the original file.") }
        // words: draft
        static var importFooterCodexNote: String { tr("MovingIn.importFooterCodexNote", "Earlier turns stay in Codex until your next reply.") }
        // words: draft
        /// Where: footer action buttons. Longest: 24.
        static var importContinue: String { tr("MovingIn.importContinue", "Continue session") }
        // words: draft
        static var importOpenSession: String { tr("MovingIn.importOpenSession", "Open session") }
        // words: draft
        static var importStartWithSummary: String { tr("MovingIn.importStartWithSummary", "Start with summary") }
        // words: draft
        static var importClearIndex: String { tr("MovingIn.importClearIndex", "Clear list") }
        // words: draft
        /// Where: confirmation before clearing the cached import index. Longest: 120.
        static var importClearTitle: String { tr("MovingIn.importClearTitle", "Clear scanned conversation list?") }
        // words: draft
        static var importClearNote: String { tr("MovingIn.importClearNote", "Removes the scanned list from Hypergravity only. Files in other tools and existing sessions aren’t changed.") }
        // words: draft
        /// Where: source and availability error lines. Longest: 110.
        static var importT3CodeError: String { tr("MovingIn.importT3CodeError", "Couldn’t read T3 Code’s data on this computer. Other tools were still scanned.") }
        // words: draft
        static func importSourceError(_ source: String) -> String {
            tr("MovingIn.importSourceError", "Couldn’t read {1} on this computer. Other tools were still scanned.", "\(source)")
        }
        // words: draft
        static var importFileMissing: String { tr("MovingIn.importFileMissing", "The original conversation file is no longer on this computer. Start with the saved summary instead.") }
        // words: draft
        static var importUpdateMac: String { tr("MovingIn.importUpdateMac", "Update Hypergravity on your computer to import past conversations.") }
        // words: draft
        static var macOnly: String { tr("MovingIn.macOnly", "Do this on your computer.") }
        // words: draft
        static var tryAgain: String { tr("MovingIn.tryAgain", "Try again") }
        // words: draft
        static var dismiss: String { tr("MovingIn.dismiss", "Dismiss") }

        // words: draft
        /// Where: Keyboard settings heading and controls. Longest: 24.
        static var keyboardTitle: String { tr("MovingIn.keyboardTitle", "Keyboard") }
        // words: draft
        static var keyboardFilter: String { tr("MovingIn.keyboardFilter", "Filter commands") }
        // words: draft
        static var keyboardResetAll: String { tr("MovingIn.keyboardResetAll", "Reset all shortcuts") }
        // words: draft
        static var keyboardExport: String { tr("MovingIn.keyboardExport", "Export") }
        // words: draft
        static var keyboardImport: String { tr("MovingIn.keyboardImport", "Import") }
        // words: draft
        static var keyboardChange: String { tr("MovingIn.keyboardChange", "Change") }
        // words: draft
        static var keyboardReset: String { tr("MovingIn.keyboardReset", "Reset") }
        // words: draft
        static var keyboardReplace: String { tr("MovingIn.keyboardReplace", "Replace") }
        // words: draft
        static var keyboardFileLabel: String { "~/.hypergravity/keybindings.json" }
        // words: draft
        /// Where: confirmation before resetting all key bindings. Longest: 100.
        static var keyboardResetTitle: String { tr("MovingIn.keyboardResetTitle", "Reset all shortcuts to defaults?") }
        // words: draft
        static var keyboardResetNote: String { tr("MovingIn.keyboardResetNote", "Clears custom shortcuts in keybindings.json. You can export a backup first.") }
        // words: draft
        /// Where: shortcut scope labels. Longest: 20.
        static var keyboardScopeEverywhere: String { tr("MovingIn.keyboardScopeEverywhere", "Everywhere") }
        // words: draft
        static var keyboardScopeComposer: String { tr("MovingIn.keyboardScopeComposer", "In the message box") }
        // words: draft
        static var keyboardScopeChanges: String { tr("MovingIn.keyboardScopeChanges", "In Changes") }
        // words: draft
        static var keyboardScopeFiles: String { tr("MovingIn.keyboardScopeFiles", "In Files") }
        // words: draft
        static var keyboardScopeChecks: String { tr("MovingIn.keyboardScopeChecks", "In Checks") }
        // words: draft
        static var keyboardScopeList: String { tr("MovingIn.keyboardScopeList", "In the session list") }
        // words: draft
        /// Where: shortcut validation and file error lines. Longest: 90.
        static func keyboardReservedError(_ keys: String) -> String {
            tr("MovingIn.keyboardReservedError", "{1} belongs to macOS and can’t be changed.", "\(keys)")
        }
        // words: draft
        static func keyboardEditingError(_ keys: String) -> String {
            tr("MovingIn.keyboardEditingError", "{1} is used for editing text in this view.", "\(keys)")
        }
        // words: draft
        static func keyboardClashError(command: String, scope: String) -> String {
            tr("MovingIn.keyboardClashError", "Already used by {1} ({2}).", "\(command)", "\(scope)")
        }
        // words: draft
        static var keyboardModifierError: String { tr("MovingIn.keyboardModifierError", "Add Command, Option, or Control so this doesn’t block typing.") }
        // words: draft
        static var keyboardLoadError: String { tr("MovingIn.keyboardLoadError", "Couldn’t load keybindings.json. Previous shortcuts still work.") }
        // words: draft
        static var keyboardUpdateMac: String { tr("MovingIn.keyboardUpdateMac", "Update Hypergravity on your computer to manage shortcuts.") }

        // words: draft
        /// Where: Trackers settings heading, empty state, and actions. Longest: 32.
        static var trackersTitle: String { tr("MovingIn.trackersTitle", "Task tools") }
        // words: draft
        static var trackersEmpty: String { tr("MovingIn.trackersEmpty", "No task tools connected") }
        // words: draft
        static var trackersChecking: String { tr("MovingIn.trackersChecking", "Checking sign-in status") }
        // words: draft
        static var trackersLinkPR: String { tr("MovingIn.trackersLinkPR", "Link pull request to issue") }
        // words: draft
        static var trackersSignIn: String { tr("MovingIn.trackersSignIn", "Sign in") }
        // words: draft
        static var trackersSignOut: String { tr("MovingIn.trackersSignOut", "Sign out") }
        // words: draft
        static var trackersCopyCommand: String { tr("MovingIn.trackersCopyCommand", "Copy command") }
        // words: draft
        static var trackersSaveKey: String { tr("MovingIn.trackersSaveKey", "Save key") }
        // words: draft
        static var trackersRemoveKey: String { tr("MovingIn.trackersRemoveKey", "Remove key") }
        // words: draft
        /// Where: tracker capability lines. Longest: 64.
        static var trackersCapIssuesAndPRs: String { tr("MovingIn.trackersCapIssuesAndPRs", "Issues and pull requests") }
        // words: draft
        static var trackersCapIssuesOnly: String { tr("MovingIn.trackersCapIssuesOnly", "Issues only, pull requests use your Git host") }
        // words: draft
        static var trackersCapPRsOnly: String { tr("MovingIn.trackersCapPRsOnly", "Pull requests only") }
        // words: draft
        static var trackersBitbucketNoIssues: String { tr("MovingIn.trackersBitbucketNoIssues", "Issues aren’t enabled on this Bitbucket repository.") }
        // words: draft
        /// Where: tracker authentication note and states. Longest: 120.
        static var trackersAuthNote: String { tr("MovingIn.trackersAuthNote", "Uses the tool’s own sign-in, or a scoped key saved in Keychain. Hypergravity never sees your password.") }
        // words: draft
        static var trackersKeySaved: String { tr("MovingIn.trackersKeySaved", "Key saved in Keychain") }
        // words: draft
        static var trackersKeyMissing: String { tr("MovingIn.trackersKeyMissing", "Not signed in") }
        // words: draft
        static var trackersSignedIn: String { tr("MovingIn.trackersSignedIn", "Signed in") }
        // words: draft
        static func trackersSignedInAs(_ account: String) -> String { tr("MovingIn.trackersSignedInAs", "Signed in as {1}", "\(account)") }
        // words: draft
        static var trackersWaitingSignIn: String { tr("MovingIn.trackersWaitingSignIn", "Waiting for sign-in") }
        // words: draft
        static var trackersError: String { tr("MovingIn.trackersError", "Sign-in failed") }
        // words: draft
        static var trackersUnavailable: String { tr("MovingIn.trackersUnavailable", "Unavailable") }
        // words: draft
        static var trackersUpdateMac: String { tr("MovingIn.trackersUpdateMac", "Update Hypergravity on your computer to manage task tools.") }
        // words: draft
        static var trackersOriginChangeWarning: String { tr("MovingIn.trackersOriginChangeWarning", "Changing this address removes the saved key and sign-in.") }
        // words: draft
        static var trackersIssuesUnavailable: String { tr("MovingIn.trackersIssuesUnavailable", "Issues aren’t available for this project.") }
        // words: draft
        static var trackersConnectedHeading: String { tr("MovingIn.trackersConnectedHeading", "Connected") }
        // words: draft
        static var trackersAvailableHeading: String { tr("MovingIn.trackersAvailableHeading", "Available") }
        // words: draft
        static var trackersKeyField: String { tr("MovingIn.trackersKeyField", "Scoped key") }
        // words: draft
        static var trackersKeyPlaceholder: String { tr("MovingIn.trackersKeyPlaceholder", "Paste scoped key") }
        // words: draft
        static var trackersAccountField: String { tr("MovingIn.trackersAccountField", "Account (optional)") }
        // words: draft
        static var trackersServerURLField: String { tr("MovingIn.trackersServerURLField", "Server address (optional)") }
        // words: draft
        static let trackersServerURLPlaceholder = "https://tracker.example.com"
        // words: draft
        static var trackersURLError: String { tr("MovingIn.trackersURLError", "Enter an HTTPS address without a key or query.") }
        // words: draft
        static var trackersKeyRequired: String { tr("MovingIn.trackersKeyRequired", "Enter a key to save.") }
        // words: draft
        static func trackersRemoveKeyTitle(_ name: String) -> String { tr("MovingIn.trackersRemoveKeyTitle", "Remove saved key for {1}?", "\(name)") }
        // words: draft
        static var trackersRemoveKeyNote: String { tr("MovingIn.trackersRemoveKeyNote", "Deletes the key stored in Keychain for this tool.") }
        // words: draft
        static func trackersSignOutTitle(_ name: String) -> String { tr("MovingIn.trackersSignOutTitle", "Sign out of {1}?", "\(name)") }
        // words: draft
        static var trackersSignOutNote: String { tr("MovingIn.trackersSignOutNote", "Clears this tracker sign-in from Hypergravity.") }
        // words: draft
        static var trackersOpenSignInPage: String { tr("MovingIn.trackersOpenSignInPage", "Open sign-in page") }
        // words: draft
        static var trackersProjectBindingHeading: String { tr("MovingIn.trackersProjectBindingHeading", "Task tool for each project") }
        // words: draft
        static var trackersNoProjects: String { tr("MovingIn.trackersNoProjects", "No projects yet. Open a folder in Hypergravity to choose its task tool.") }
        // words: draft
        static var trackersGitHostLabel: String { tr("MovingIn.trackersGitHostLabel", "Git host") }
        // words: draft
        static var trackersGitHostNone: String { tr("MovingIn.trackersGitHostNone", "Not detected") }
        // words: draft
        static var trackersIssueTrackerLabel: String { tr("MovingIn.trackersIssueTrackerLabel", "Issue tracker") }
        // words: draft
        static var trackersSameAsGitHost: String { tr("MovingIn.trackersSameAsGitHost", "Same as Git host") }
        // words: draft
        static var trackersProjectKeyField: String { tr("MovingIn.trackersProjectKeyField", "Tracker project or team") }
        // words: draft
        static var trackersProjectKeyPlaceholder: String { tr("MovingIn.trackersProjectKeyPlaceholder", "LIN, PAY, or org/project") }
        // words: draft
        static var trackersBindingSaved: String { tr("MovingIn.trackersBindingSaved", "Project tracker saved") }
        // words: draft
        static var trackersBindingCleared: String { tr("MovingIn.trackersBindingCleared", "Project tracker cleared") }
        // words: draft
        static var trackersChangeOriginTitle: String { tr("MovingIn.trackersChangeOriginTitle", "Change tracker address?") }
        // words: draft
        static var trackersChangeOriginConfirm: String { tr("MovingIn.trackersChangeOriginConfirm", "Change address") }
        // words: draft
        static var trackersPRURLField: String { tr("MovingIn.trackersPRURLField", "Pull request address") }
        // words: draft
        static let trackersPRURLPlaceholder = "https://github.com/org/project/pull/42"
        // words: draft
        static var trackersPRURLError: String { tr("MovingIn.trackersPRURLError", "Enter an HTTPS pull request address without a password.") }
        // words: draft
        static var trackersChooseIssueError: String { tr("MovingIn.trackersChooseIssueError", "Choose an issue to link.") }
        // words: draft
        static func trackersLinkPRConfirmTitle(_ issueKey: String, tracker: String) -> String {
            tr("MovingIn.trackersLinkPRConfirmTitle", "Link pull request to {1} on {2}?", "\(issueKey)", "\(tracker)")
        }
        // words: draft
        static var trackersLinkPRConfirmButton: String { tr("MovingIn.trackersLinkPRConfirmButton", "Link pull request") }
        // words: draft
        static func trackersLinkPRDone(_ issueKey: String) -> String {
            tr("MovingIn.trackersLinkPRDone", "Linked pull request to {1}", "\(issueKey)")
        }
        // words: draft
        static var trackersLinkPRFailed: String { tr("MovingIn.trackersLinkPRFailed", "Couldn’t link pull request to this issue.") }
        // words: draft
        /// Where: ConnectionScreen row title leading to ImportScreen. Longest: 24.
        static var importPhoneRowTitle: String { tr("MovingIn.importPhoneRowTitle", "Past conversations") }
        // words: draft
        /// Where: ConnectionScreen and HomeScreen subtitle once scanned. Longest: 36.
        static func importRowCount(_ count: Int) -> String {
            tr("MovingIn.importRowCount", "{1} found on your computer", "\(CountWords.number(count))")
        }
        // words: draft
        /// Where: ConnectionScreen subtitle when supported but not scanned yet. Longest: 24.
        static var importRowNotScanned: String { tr("MovingIn.importRowNotScanned", "Not scanned yet") }
        // words: draft
        /// Where: ImportScreen loading line before cached items arrive. Longest: 32.
        static var importLoading: String { tr("MovingIn.importLoading", "Loading conversations") }
        // words: draft
        /// Where: ImportScreen error when loading fails. Longest: 80.
        static var importLoadFailed: String { tr("MovingIn.importLoadFailed", "Couldn’t load past conversations. Original files stayed unchanged. Try again.") }
        // words: draft
        /// Where: ImportScreen error when continuing fails. Longest: 60.
        static var importContinueFailed: String { tr("MovingIn.importContinueFailed", "Couldn’t continue this conversation. Try again.") }
        // words: draft
        /// Where: ImportScreen error when original file is gone and no summary exists. Longest: 90.
        static var importMissingFileNoSummary: String { tr("MovingIn.importMissingFileNoSummary", "Original file is missing and there’s no saved summary. Other files stayed unchanged.") }
        // words: draft
        /// Where: ImportScreen note when Mac is unreachable and cached rows are shown. Longest: 80.
        static var importOfflineCached: String { tr("MovingIn.importOfflineCached", "Showing cached conversations while your computer is unreachable.") }
        // words: draft
        /// Where: ImportScreen Mac-only row title for scan and clear actions. Longest: 32.
        static var importScanClearTitle: String { tr("MovingIn.importScanClearTitle", "Scan again or clear list") }
        // words: draft
        /// Where: TrackersScreen error when loading fails. Longest: 80.
        static var trackersLoadFailed: String { tr("MovingIn.trackersLoadFailed", "Couldn’t load trackers. Try again when your computer is reachable.") }
        // words: draft
        /// Where: TrackersScreen when a filter excludes existing adapters. Longest: 32.
        static var trackersNoMatch: String { tr("MovingIn.trackersNoMatch", "No matching trackers") }
        // words: draft
        /// Where: TrackersScreen note when Mac is unreachable and cached rows are shown. Longest: 80.
        static var trackersOfflineCached: String { tr("MovingIn.trackersOfflineCached", "Showing cached tracker status while your computer is unreachable.") }
        // words: draft
        /// Where: TrackersScreen filter segment labels. Longest: 14.
        static var trackersFilterAll: String { tr("MovingIn.trackersFilterAll", "All") }
        // words: draft
        static var trackersFilterConnected: String { tr("MovingIn.trackersFilterConnected", "Connected") }
        // words: draft
        static var trackersFilterIssues: String { tr("MovingIn.trackersFilterIssues", "Issues") }
        // words: draft
        static var trackersFilterPRs: String { tr("MovingIn.trackersFilterPRs", "PRs") }
        // words: draft
        /// Where: ConnectionScreen Trackers row summary parts. Longest: 36.
        static var trackersNoneConnected: String { tr("MovingIn.trackersNoneConnected", "No trackers connected") }
        // words: draft
        static func trackersRowReady(_ name: String) -> String { tr("MovingIn.trackersRowReady", "{1} ready", "\(name)") }
        // words: draft
        static func trackersRowNotSignedIn(_ name: String) -> String { tr("MovingIn.trackersRowNotSignedIn", "{1} not signed in", "\(name)") }
        // words: draft
        static func trackersRowProblem(_ name: String) -> String { tr("MovingIn.trackersRowProblem", "{1} needs sign-in", "\(name)") }
        // words: draft
        /// Where: ConnectionScreen heading above Colors, Trackers, Past conversations, and Support. Longest: 20.
        static var preferencesHeading: String { tr("MovingIn.preferencesHeading", "Settings") }

        // words: draft
        static var filterCommands: String { tr("MovingIn.filterCommands", "Filter commands") }
        // words: draft
        static var resetAllShortcuts: String { tr("MovingIn.resetAllShortcuts", "Reset all shortcuts") }
        // words: draft
        static var exportShortcuts: String { tr("MovingIn.exportShortcuts", "Export") }
        // words: draft
        static var importShortcuts: String { tr("MovingIn.importShortcuts", "Import") }
        // words: draft
        static var changeShortcut: String { tr("MovingIn.changeShortcut", "Change") }
        // words: draft
        static var resetShortcut: String { tr("MovingIn.resetShortcut", "Reset") }
        // words: draft
        static var clearShortcut: String { tr("MovingIn.clearShortcut", "Clear") }
        // words: draft
        static var unbound: String { tr("MovingIn.unbound", "Not set") }
        // words: draft
        static var pressShortcut: String { tr("MovingIn.pressShortcut", "Press shortcut") }
        // words: draft
        static var cancel: String { tr("MovingIn.cancel", "Cancel") }
        // words: draft
        static var save: String { tr("MovingIn.save", "Save") }
        // words: draft
        static var replace: String { tr("MovingIn.replace", "Replace") }
        // words: draft
        static var resetConfirmTitle: String { tr("MovingIn.resetConfirmTitle", "Reset all shortcuts to defaults?") }
        // words: draft
        static var resetConfirmNote: String { tr("MovingIn.resetConfirmNote", "Clears custom bindings in keybindings.json. You can export a copy first.") }
        // words: draft
        static var contextLabel: String { tr("MovingIn.contextLabel", "When") }
        // words: draft
        static var commandsHeading: String { tr("MovingIn.commandsHeading", "Commands") }
        // words: draft
        static var noMatchingCommands: String { tr("MovingIn.noMatchingCommands", "No matching commands") }
        // words: draft
        static func portableFile(_ path: String) -> String { tr("MovingIn.portableFile", "File: {1}", path) }
        // words: draft
        static func keyReserved(_ keys: String) -> String { tr("MovingIn.keyReserved", "{1} belongs to macOS and can’t be changed.", keys) }
        // words: draft
        static func keyEditing(_ keys: String) -> String { tr("MovingIn.keyEditing", "{1} is used for editing text in this view.", keys) }
        // words: draft
        static func keyClash(command: String, context: String) -> String {
            tr("MovingIn.keyClash", "Already used by {1} ({2}).", command, context)
        }
        // words: draft
        static func keyClashes(_ targets: [String]) -> String {
            guard let first = targets.first else { return "" }
            if targets.count == 1 { return tr("MovingIn.keyClashes", "Already used by {1}.", first) }
            if targets.count == 2 { return tr("MovingIn.keyClashes.2", "Already used by {1} and {2}.", first, targets[1]) }
            let prefix = targets.dropLast().joined(separator: ", ")
            return tr("MovingIn.keyClashes.3", "Already used by {1}, and {2}.", prefix, targets[targets.count - 1])
        }
        // words: draft
        static var keyModifierRequired: String { tr("MovingIn.keyModifierRequired", "Add Command, Option, or Control so this doesn’t block typing.") }
        // words: draft
        static var keybindingsLoadFailed: String { tr("MovingIn.keybindingsLoadFailed", "Couldn’t load keybindings.json. Previous shortcuts stay active.") }
        // words: draft
        static var keybindingsSaveFailed: String { tr("MovingIn.keybindingsSaveFailed", "Couldn’t save keybindings.json. Your previous shortcuts are still in use.") }
        // words: draft
        static var keybindingsImportInvalid: String { tr("MovingIn.keybindingsImportInvalid", "Couldn’t import that file. Your current shortcuts are unchanged.") }
        // words: draft
        static var fixedHeading: String { tr("MovingIn.fixedHeading", "Fixed") }
        // words: draft
        static func keyListedTwice(_ command: String) -> String { tr("MovingIn.keyListedTwice", "Shortcut for {1} is listed more than once.", command) }
    }

    // MARK: - Preview and proof

    enum Preview {
        // words: draft
        static var lostMac: String { tr("Preview.lostMac", "Lost connection to computer") }
        // words: draft
        static var blockedPage: String { tr("Preview.blockedPage", "That page is outside this project, so it wasn’t opened.") }
        // words: draft
        static var noBootedSimulator: String { tr("Preview.noBootedSimulator", "No simulator is running. Start one on your computer.") }
        // words: draft
        static var tryAgain: String { tr("Preview.tryAgain", "Try again") }
        // words: draft
        static var findOnPage: String { tr("Preview.findOnPage", "Find on page") }
        // words: draft
        static var size: String { tr("Preview.size", "Size") }
        // words: draft
        static var zoom: String { tr("Preview.zoom", "Zoom") }
        // words: draft
        static var next: String { tr("Preview.next", "Next") }
        // words: draft
        static var title: String { tr("Preview.title", "Preview") }
        // words: draft
        static var app: String { tr("Preview.app", "App") }
        // words: draft
        static var simulator: String { tr("Preview.simulator", "Simulator") }
        // words: draft
        static var window: String { tr("Preview.window", "Window") }
        // words: draft
        static var tablet: String { tr("Preview.tablet", "Tablet") }
        // words: draft
        static var phone: String { tr("Preview.phone", "Phone") }
        // words: draft
        static var fit: String { tr("Preview.fit", "Fit") }
        // words: draft
        static var desktop: String { tr("Preview.desktop", "Desktop") }
        // words: draft
        static var aim: String { tr("Preview.aim", "Choose a position") }
        // words: draft
        static var across: String { tr("Preview.across", "From left") }
        // words: draft
        static var down: String { tr("Preview.down", "From top") }
        // words: draft
        static var tapHere: String { tr("Preview.tapHere", "Tap here") }
        // words: draft
        static var point: String { tr("Preview.point", "Point") }
        // words: draft
        static var record: String { tr("Preview.record", "Record") }
        // words: draft
        static var stopRecording: String { tr("Preview.stopRecording", "Stop recording") }
        // words: draft
        static var signIn: String { tr("Preview.signIn", "Sign-in") }
        // words: draft
        static var proof: String { tr("Preview.proof", "Proof") }
        // words: draft
        static var reload: String { tr("Preview.reload", "Reload") }
        // words: draft
        static var autoReload: String { tr("Preview.autoReload", "Auto-reload") }
        // words: draft
        static var find: String { tr("Preview.find", "Find") }
        // words: draft
        static var noMatches: String { tr("Preview.noMatches", "No matches") }
        // words: draft
        static var empty: String { tr("Preview.empty", "No running app found for this project") }
        // words: draft
        static var looking: String { tr("Preview.looking", "Looking for a running app") }
        // words: draft
        static var enterAddress: String { tr("Preview.enterAddress", "Enter address") }
        // words: draft
        static func runningOn(_ port: Int) -> String { tr("Preview.runningOn", "App running on port {1}", "\(port)") }
        // words: draft
        static func overRelay(_ port: Int) -> String { tr("Preview.overRelay", "127.0.0.1:{1} over relay", "\(port)") }
        // words: draft
        static func console(_ errs: Int, _ fails: Int) -> String {
            let errors = trPlural("Preview.errors", errs, "{1} error", "{1} errors", "\(errs)")
            let loads = trPlural("Preview.loads", fails, "{1} failed load", "{1} failed loads", "\(fails)")
            return tr("Preview.console", "Console: {1}, {2}", errors, loads)
        }
        // words: draft
        static func pinFallback(_ role: String, _ text: String, _ w: Int, _ h: Int) -> String {
            tr("Preview.pinFallback", "The {1} “{2}”, {3} by {4}", "\(role)", "\(text)", "\(w)", "\(h)")
        }
        // words: draft
        static var pinLimit: String { tr("Preview.pinLimit", "A message can include at most 8 pointed items.") }
        // words: draft
        static var signInNote: String { tr("Preview.signInNote", "Sign-ins stay inside Preview for this project only. Models never see them directly.") }
        // words: draft
        static var clearSignIn: String { tr("Preview.clearSignIn", "Clear sign-in") }
        // words: draft
        static var signInMacOnly: String { tr("Preview.signInMacOnly", "Sign in inside Preview on your computer.") }
        // words: draft
        static var noSimulator: String { tr("Preview.noSimulator", "No iOS simulator is available on this computer.") }
        // words: draft
        static var askScreen: String { tr("Preview.askScreen", "macOS may ask for Screen Recording to show the simulator.") }
        // words: draft
        static var askAccessibility: String { tr("Preview.askAccessibility", "macOS may ask for Accessibility to tap inside the simulator.") }
        // words: draft
        static var portRefused: String { tr("Preview.portRefused", "Only apps started by this project can open here.") }
        // words: draft
        static var openMacView: String { tr("Preview.openMacView", "Open Preview on your computer to use the browser.") }
        // words: draft
        static var updateMac: String { tr("Preview.updateMac", "Update Hypergravity on your computer to use Preview and Proof.") }
        // words: draft
        static var reloadFailed: String { tr("Preview.reloadFailed", "Reload failed") }
        // words: draft
        static var showOlder: String { tr("Preview.showOlder", "Show older") }
        // words: draft
        static var showAll200: String { tr("Preview.showAll200", "Show all 200") }
        // words: draft
        static var clear: String { tr("Preview.clear", "Clear") }
        // words: draft
        static var back: String { tr("Preview.back", "Back") }
        // words: draft
        static var forward: String { tr("Preview.forward", "Forward") }
        // words: draft
        static var cancel: String { tr("Preview.cancel", "Cancel") }
        // words: draft
        static var confirmSignIn: String { tr("Preview.confirmSignIn", "Sign in") }
        // words: draft
        static var signInOriginLabel: String { tr("Preview.signInOriginLabel", "Site address") }
        // words: draft
        static var signInActiveHeading: String { tr("Preview.signInActiveHeading", "Signed-in sites") }
        // words: draft
        static var signInNoActive: String { tr("Preview.signInNoActive", "No signed-in sites for this project") }
        // words: draft
        static var signInInvalidOrigin: String { tr("Preview.signInInvalidOrigin", "Enter an exact https:// address or a running port on this computer.") }
        // words: draft
        static var signInMacAppMissing: String { tr("Preview.signInMacAppMissing", "Restart Hypergravity to connect Preview sign-in and proof controls.") }
        // words: draft
        static var signInBlocked: String { tr("Preview.signInBlocked", "Couldn’t clear sign-in because Preview data is still stored. Try again.") }
        // words: draft
        static var recording: String { tr("Preview.recording", "Recording") }
        // words: draft
        static var recordingLimit: String { tr("Preview.recordingLimit", "Recording stopped at the 60-second limit.") }
        // words: draft
        static var recordingTooLarge: String { tr("Preview.recordingTooLarge", "Recording stopped at the 20 MB limit.") }
        // words: draft
        static var recordingFailed: String { tr("Preview.recordingFailed", "Couldn’t record the preview. Try again.") }
        // words: draft
        static var captureFailed: String { tr("Preview.captureFailed", "Couldn’t capture the preview. Try again.") }
        // words: draft
        static var findPlaceholder: String { tr("Preview.findPlaceholder", "Find on page") }
        // words: draft
        static var previousMatch: String { tr("Preview.previousMatch", "Previous match") }
        // words: draft
        static var nextMatch: String { tr("Preview.nextMatch", "Next match") }
        // words: draft
        static var closeFind: String { tr("Preview.closeFind", "Close find") }
        // words: draft
        static var consoleTitle: String { tr("Preview.consoleTitle", "Console") }
        // words: draft
        static var networkTitle: String { tr("Preview.networkTitle", "Network") }
        // words: draft
        static var helperUnavailable: String { tr("Preview.helperUnavailable", "Hypergravity on your computer isn’t reachable. Showing last frame.") }
        // words: draft
        static var connectionRefused: String { tr("Preview.connectionRefused", "Couldn’t reach this address. Check that the app is running.") }
        // words: draft
        static var openPreviewForProof: String { tr("Preview.openPreviewForProof", "Open a running app in Preview to capture proof.") }
        // words: draft
        static var sizeLabel: String { tr("Preview.sizeLabel", "Preview size") }
        // words: draft
        static var zoomLabel: String { tr("Preview.zoomLabel", "Zoom") }
        // words: draft
        static var modeLabel: String { tr("Preview.modeLabel", "Preview mode") }
        // words: draft
        static var pinHint: String { tr("Preview.pinHint", "Hold Option and click an element to point at it.") }
        // words: draft
        static func afterReading(_ host: String) -> String { tr("Preview.afterReading", "After reading {1}", "\(host)") }

        // words: draft
        static var removePin: String { tr("Preview.removePin", "Remove pointed item") }
    }

    enum Proof {
        // words: draft
        static var title: String { tr("Proof.title", "Proof") }
        // words: draft
        static var before: String { tr("Proof.before", "Before") }
        // words: draft
        static var after: String { tr("Proof.after", "After") }
        // words: draft
        static var capture: String { tr("Proof.capture", "Capture proof") }
        // words: draft
        static var saveBefore: String { tr("Proof.saveBefore", "Save before") }
        // words: draft
        static var stale: String { tr("Proof.stale", "Out of date after edits") }
        // words: draft
        static var captureAgain: String { tr("Proof.captureAgain", "Capture again") }
        // words: draft
        static var signInWarn: String { tr("Proof.signInWarn", "Captured while signed in. Keep private.") }
        // words: draft
        static var macOnly: String { tr("Proof.macOnly", "Captured while signed in. View it on your computer.") }
        // words: draft
        static var sliderLabel: String { tr("Proof.sliderLabel", "Compare before and after") }
        // words: draft
        static var empty: String { tr("Proof.empty", "No proof captured yet") }
        // words: draft
        static var emptyNote: String { tr("Proof.emptyNote", "Save a before image, then capture after your changes to compare them here.") }
        // words: draft
        static var loading: String { tr("Proof.loading", "Loading proof") }
        // words: draft
        static var loadFailed: String { tr("Proof.loadFailed", "Couldn’t load this proof. Try again.") }
        // words: draft
        static var recording: String { tr("Proof.recording", "Recording") }
        // words: draft
        static func sliderValue(before: Int, after: Int) -> String {
            tr("Proof.sliderValue", "{1}% {2}, {3}% {4}", "\(before)", "\(Self.before)", "\(after)", "\(Self.after)")
        }
    }
}

// MARK: - Agent management and external MCP

struct AddAccountRequest: Encodable, Equatable, Sendable {
    let kind: String
    let label: String

    static func make(kind: String, label: String) -> Result<AddAccountRequest, EndpointValidationError> {
        let trimmedKind = kind.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedLabel = label.trimmingCharacters(in: .whitespacesAndNewlines)
        guard AgentManagementSupport.supportsAccounts(trimmedKind) else {
            return .failure(.accountUnsupported)
        }
        guard !trimmedLabel.isEmpty else {
            return .failure(.accountLabelRequired)
        }
        return .success(AddAccountRequest(kind: trimmedKind, label: trimmedLabel))
    }
}

struct DeleteAgentResponse: Decodable, Equatable, Sendable {
    let deleted: Bool
    let envDir: String?

    enum CodingKeys: String, CodingKey {
        case deleted
        case envDir = "env_dir"
    }

    init(deleted: Bool = true, envDir: String? = nil) {
        self.deleted = deleted
        self.envDir = envDir
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        deleted = c.kindly(.deleted) ?? true
        envDir = c.kindly(.envDir)
    }
}

struct AddACPRequest: Encodable, Equatable, Sendable {
    let name: String
    let command: String
    let args: [String]

    static func make(
        name: String,
        command: String,
        argsText: String
    ) -> Result<AddACPRequest, EndpointValidationError> {
        let trimmedName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedCommand = command.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedName.isEmpty else {
            return .failure(.acpNameRequired)
        }
        guard !trimmedCommand.isEmpty else {
            return .failure(.acpCommandRequired)
        }
        return .success(AddACPRequest(
            name: trimmedName,
            command: trimmedCommand,
            args: AgentArgsParser.parse(argsText)
        ))
    }
}

enum EndpointValidationError: Error, Equatable, Sendable {
    case accountUnsupported
    case accountLabelRequired
    case acpNameRequired
    case acpCommandRequired
    case nameRequired
    case invalidURL
    case modelRequired
    case keyRequired
    case emptyKey

    var message: String {
        switch self {
        case .accountUnsupported: return Copy.Agents.accountUnsupported
        case .accountLabelRequired: return Copy.Agents.accountLabelRequired
        case .acpNameRequired: return Copy.Agents.acpNameRequired
        case .acpCommandRequired: return Copy.Agents.acpCommandRequired
        case .nameRequired: return Copy.Agents.endpointNameRequired
        case .invalidURL: return Copy.Agents.endpointURLError
        case .modelRequired: return Copy.Agents.endpointModelRequired
        case .keyRequired: return Copy.Agents.endpointKeyRequired
        case .emptyKey: return Copy.Agents.emptyEndpointKey
        }
    }
}

struct AddEndpointRequest: Encodable, Equatable, Sendable, CustomStringConvertible, CustomDebugStringConvertible {
    let name: String
    let endpointProtocol: AgentInfo.EndpointProtocol
    let baseURL: String
    let defaultModel: String
    let extraModels: [String]
    let apiKey: String

    enum CodingKeys: String, CodingKey {
        case name
        case endpointProtocol = "protocol"
        case baseURL = "base_url"
        case defaultModel = "default_model"
        case extraModels = "extra_models"
        case apiKey = "api_key"
    }

    var description: String {
        "AddEndpointRequest(name: \(name), protocol: \(endpointProtocol.rawValue), baseURL: \(baseURL), defaultModel: \(defaultModel), apiKey: [redacted])"
    }

    var debugDescription: String { description }

    static func make(
        name: String,
        endpointProtocol: AgentInfo.EndpointProtocol,
        baseURL: String,
        defaultModel: String,
        extraModelsText: String,
        apiKey: String
    ) -> Result<AddEndpointRequest, EndpointValidationError> {
        let trimmedName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedName.isEmpty else { return .failure(.nameRequired) }
        let normalizedURL: String
        switch EndpointURLValidator.validate(baseURL) {
        case let .success(url): normalizedURL = url
        case let .failure(error): return .failure(error)
        }
        let trimmedModel = defaultModel.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedModel.isEmpty else { return .failure(.modelRequired) }
        let trimmedKey = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedKey.isEmpty else { return .failure(.keyRequired) }
        let extras = ExtraModelsParser.parse(extraModelsText, excluding: trimmedModel)
        return .success(AddEndpointRequest(
            name: trimmedName,
            endpointProtocol: endpointProtocol,
            baseURL: normalizedURL,
            defaultModel: trimmedModel,
            extraModels: extras,
            apiKey: trimmedKey
        ))
    }
}

/// Partial update for `PATCH /api/agents/endpoints/{id}`.
/// Omitting `api_key` keeps the saved key, and `clear_key: true` drops `api_key` so both are never sent.
struct UpdateEndpointRequest: Encodable, Equatable, Sendable, CustomStringConvertible, CustomDebugStringConvertible {
    let name: String?
    let endpointProtocol: AgentInfo.EndpointProtocol?
    let baseURL: String?
    let defaultModel: String?
    let extraModels: [String]?
    let apiKey: String?
    let clearKey: Bool

    enum CodingKeys: String, CodingKey {
        case name
        case endpointProtocol = "protocol"
        case baseURL = "base_url"
        case defaultModel = "default_model"
        case extraModels = "extra_models"
        case apiKey = "api_key"
        case clearKey = "clear_key"
    }

    init(
        name: String? = nil,
        endpointProtocol: AgentInfo.EndpointProtocol? = nil,
        baseURL: String? = nil,
        defaultModel: String? = nil,
        extraModels: [String]? = nil,
        apiKey: String? = nil,
        clearKey: Bool = false
    ) {
        self.name = name
        self.endpointProtocol = endpointProtocol
        self.baseURL = baseURL
        self.defaultModel = defaultModel
        self.extraModels = extraModels
        self.clearKey = clearKey
        if clearKey {
            self.apiKey = nil
        } else {
            let trimmed = apiKey?.trimmingCharacters(in: .whitespacesAndNewlines)
            self.apiKey = (trimmed?.isEmpty == false) ? trimmed : nil
        }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(name, forKey: .name)
        try c.encodeIfPresent(endpointProtocol, forKey: .endpointProtocol)
        try c.encodeIfPresent(baseURL, forKey: .baseURL)
        try c.encodeIfPresent(defaultModel, forKey: .defaultModel)
        try c.encodeIfPresent(extraModels, forKey: .extraModels)
        if clearKey {
            try c.encode(true, forKey: .clearKey)
        } else if let apiKey, !apiKey.isEmpty {
            try c.encode(apiKey, forKey: .apiKey)
        }
    }

    var description: String {
        let keyState = clearKey ? "clearing" : (apiKey == nil ? "unchanged" : "[redacted]")
        return "UpdateEndpointRequest(name: \(name ?? "-"), protocol: \(endpointProtocol?.rawValue ?? "-"), baseURL: \(baseURL ?? "-"), defaultModel: \(defaultModel ?? "-"), apiKey: \(keyState))"
    }

    var debugDescription: String { description }

    static func make(
        name: String,
        endpointProtocol: AgentInfo.EndpointProtocol,
        baseURL: String,
        defaultModel: String,
        extraModelsText: String,
        apiKey: String,
        clearKey: Bool
    ) -> Result<UpdateEndpointRequest, EndpointValidationError> {
        let trimmedName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedName.isEmpty else { return .failure(.nameRequired) }
        let normalizedURL: String
        switch EndpointURLValidator.validate(baseURL) {
        case let .success(url): normalizedURL = url
        case let .failure(error): return .failure(error)
        }
        let trimmedModel = defaultModel.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedModel.isEmpty else { return .failure(.modelRequired) }
        let extras = ExtraModelsParser.parse(extraModelsText, excluding: trimmedModel)
        let trimmedKey = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        // Leaving the field blank keeps the saved key; never send `api_key: ""`.
        return .success(UpdateEndpointRequest(
            name: trimmedName,
            endpointProtocol: endpointProtocol,
            baseURL: normalizedURL,
            defaultModel: trimmedModel,
            extraModels: extras,
            apiKey: clearKey || trimmedKey.isEmpty ? nil : trimmedKey,
            clearKey: clearKey
        ))
    }
}

struct EndpointTestResponse: Decodable, Equatable, Sendable {
    let ok: Bool
    let models: [String]
    let detail: String?
    /// Client or helper error text that must be shown verbatim instead of wrapped as an endpoint failure.
    let rawMessage: String?

    enum CodingKeys: String, CodingKey {
        case ok, models, detail
    }

    init(ok: Bool, models: [String] = [], detail: String? = nil, rawMessage: String? = nil) {
        self.ok = ok
        self.models = models
        self.detail = detail
        let trimmedRaw = rawMessage?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.rawMessage = (trimmedRaw?.isEmpty == false) ? trimmedRaw : nil
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = c.kindly(.ok) ?? false
        struct Model: Decodable { let id: String }
        let ids = (c.kindly(.models) as [String]?) ?? (c.kindly(all: .models) as [Model]).map(\.id)
        models = ids
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        let rawDetail: String? = c.kindly(.detail)
        let trimmed = rawDetail?.trimmingCharacters(in: .whitespacesAndNewlines)
        detail = (trimmed?.isEmpty == false) ? trimmed : nil
        rawMessage = nil
    }

    var statusMessage: String { statusMessage(hasKey: true) }

    func statusMessage(hasKey: Bool) -> String {
        if let rawMessage, !rawMessage.isEmpty {
            return rawMessage
        }
        if ok {
            return models.isEmpty ? Copy.Agents.endpointTestOK : Copy.Agents.endpointTestOKModels(models.count)
        }
        return hasKey
            ? Copy.Agents.endpointTestFailed(detail ?? "")
            : Copy.Agents.endpointTestFailedNoKey(detail ?? "")
    }
}

/// Decodes `POST /api/agents/mcp/rotate`, which may return either a full `ExternalMCPState`
/// or a short acknowledgement such as `{"rotated": true}`.
struct ExternalMCPRotateResponse: Decodable, Equatable, Sendable {
    let state: ExternalMCPState?

    init(state: ExternalMCPState? = nil) {
        self.state = state
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: ExternalMCPState.CodingKeys.self)
        // Treat missing or JSON null `enabled` as an acknowledgement rather than Off.
        let enabled = (try? c.decodeIfPresent(Bool.self, forKey: .enabled)) ?? nil
        guard enabled != nil else {
            state = nil
            return
        }
        state = try ExternalMCPState(from: decoder)
    }
}

struct ExternalMCPState: Decodable, Equatable, Sendable {
    let enabled: Bool
    let port: Int?
    let connectedClients: Int
    let tools: [String]
    let configSnippet: String?

    enum CodingKeys: String, CodingKey {
        case enabled, port, tools
        case connectedClients = "connected_clients"
        case configSnippet = "config_snippet"
    }

    init(
        enabled: Bool = false,
        port: Int? = nil,
        connectedClients: Int = 0,
        tools: [String] = [],
        configSnippet: String? = nil
    ) {
        self.enabled = enabled
        self.port = port
        self.connectedClients = max(0, connectedClients)
        self.tools = tools
        let trimmed = configSnippet?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.configSnippet = (trimmed?.isEmpty == false) ? trimmed : nil
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        enabled = c.kindly(.enabled) ?? false
        port = c.kindly(.port)
        connectedClients = max(0, c.kindly(.connectedClients) ?? 0)
        tools = (c.kindly(all: .tools) as [String]).filter { !$0.isEmpty }
        let rawSnippet: String? = c.kindly(.configSnippet)
        let trimmed = rawSnippet?.trimmingCharacters(in: .whitespacesAndNewlines)
        configSnippet = (trimmed?.isEmpty == false) ? trimmed : nil
    }

    var standingText: String {
        guard enabled else { return Copy.Agents.externalAgentsOffState }
        return Copy.Agents.externalAgentsOnState(tools.count)
    }

    var noteText: String {
        enabled ? Copy.Agents.externalAgentsOn : Copy.Agents.externalAgentsOff
    }

    var canCopySetup: Bool {
        enabled && configSnippet != nil
    }
}

struct ExternalMCPUpdateRequest: Encodable, Equatable, Sendable {
    let enabled: Bool
}

/// Validates custom endpoint URLs client-side without ever echoing the raw input.
enum EndpointURLValidator {
    private static let maxLength = 2048

    static func validate(_ raw: String) -> Result<String, EndpointValidationError> {
        let stripped = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !stripped.isEmpty, stripped.count <= maxLength else {
            return .failure(.invalidURL)
        }
        guard !stripped.hasPrefix("//"),
              !stripped.contains("\\"),
              !stripped.contains("?"),
              !stripped.contains("#"),
              stripped.unicodeScalars.allSatisfy({ $0.value > 0x20 && $0.value != 0x7F }) else {
            return .failure(.invalidURL)
        }

        let candidate = stripped.contains("://") ? stripped : "https://\(stripped)"
        guard let schemeRange = candidate.range(of: "://") else {
            return .failure(.invalidURL)
        }
        let authorityStart = schemeRange.upperBound
        let pathStart = candidate[authorityStart...].firstIndex(of: "/") ?? candidate.endIndex
        let netloc = String(candidate[authorityStart..<pathStart])
        guard !netloc.isEmpty, !netloc.contains("@") else {
            return .failure(.invalidURL)
        }
        guard let decodedNetloc = netloc.removingPercentEncoding,
              decodedNetloc.unicodeScalars.allSatisfy({ $0.value > 0x20 && $0.value != 0x7F }),
              !decodedNetloc.contains("\\"),
              !decodedNetloc.contains("/"),
              !decodedNetloc.contains("?"),
              !decodedNetloc.contains("#"),
              !decodedNetloc.contains("@") else {
            return .failure(.invalidURL)
        }

        if netloc.hasPrefix("[") {
            guard let closeIndex = netloc.firstIndex(of: "]") else {
                return .failure(.invalidURL)
            }
            let portPart = netloc[netloc.index(after: closeIndex)...]
            if !portPart.isEmpty {
                guard portPart.hasPrefix(":"),
                      let port = Int(portPart.dropFirst()),
                      (1...65535).contains(port) else {
                    return .failure(.invalidURL)
                }
            }
        } else if let colon = netloc.firstIndex(of: ":") {
            let portPart = netloc[netloc.index(after: colon)...]
            guard !portPart.contains(":"),
                  let port = Int(portPart),
                  (1...65535).contains(port) else {
                return .failure(.invalidURL)
            }
        }

        guard var components = URLComponents(string: candidate),
              let scheme = components.scheme?.lowercased(),
              scheme == "https" || scheme == "http",
              components.user == nil,
              components.password == nil,
              components.query == nil,
              components.fragment == nil,
              let host = components.host, !host.isEmpty else {
            return .failure(.invalidURL)
        }

        if netloc.hasPrefix("[") {
            let unbracketed = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            guard !unbracketed.contains("%"), isValidIPv6(unbracketed) else {
                return .failure(.invalidURL)
            }
        }

        if scheme == "http", !isLoopbackHost(host) {
            return .failure(.invalidURL)
        }

        if let decodedPath = components.path.removingPercentEncoding {
            guard decodedPath.unicodeScalars.allSatisfy({ $0.value >= 0x20 && $0.value != 0x7F }),
                  !decodedPath.contains("\\"),
                  !decodedPath.contains("?"),
                  !decodedPath.contains("#"),
                  !decodedPath.split(separator: "/").contains(where: { $0 == "." || $0 == ".." }) else {
                return .failure(.invalidURL)
            }
        } else {
            return .failure(.invalidURL)
        }

        while components.path.count > 1 && components.path.hasSuffix("/") {
            components.path.removeLast()
        }
        if components.path == "/" {
            components.path = ""
        }
        components.scheme = scheme
        guard let normalized = components.url?.absoluteString, !normalized.isEmpty else {
            return .failure(.invalidURL)
        }
        return .success(normalized)
    }

    private static func isValidIPv6(_ host: String) -> Bool {
        var addr = in6_addr()
        return host.withCString { inet_pton(AF_INET6, $0, &addr) } == 1
    }

    private static func isLoopbackHost(_ rawHost: String) -> Bool {
        let host = rawHost.trimmingCharacters(in: CharacterSet(charactersIn: "[]")).lowercased()
        if host == "localhost" { return true }
        var v4 = in_addr()
        if host.withCString({ inet_pton(AF_INET, $0, &v4) }) == 1 {
            let firstByte = withUnsafeBytes(of: v4.s_addr) { $0[0] }
            return firstByte == 127
        }
        var v6 = in6_addr()
        if host.withCString({ inet_pton(AF_INET6, $0, &v6) }) == 1 {
            let bytes = withUnsafeBytes(of: v6) { Array($0) }
            guard bytes.count == 16 else { return false }
            if bytes[0..<15].allSatisfy({ $0 == 0 }) && bytes[15] == 1 { return true }
            let isV4Mapped = bytes[0..<10].allSatisfy({ $0 == 0 }) && bytes[10] == 0xff && bytes[11] == 0xff
            return isV4Mapped && bytes[12] == 127
        }
        return false
    }
}

enum AgentArgsParser {
    static func parse(_ raw: String) -> [String] {
        var result: [String] = []
        var current = ""
        var quote: Character?
        var escaping = false
        var hasToken = false

        for ch in raw {
            if escaping {
                current.append(ch)
                escaping = false
                hasToken = true
                continue
            }
            if ch == "\\", quote != "'" {
                escaping = true
                hasToken = true
                continue
            }
            if let open = quote {
                if ch == open {
                    quote = nil
                } else {
                    current.append(ch)
                }
                continue
            }
            if ch == "\"" || ch == "'" {
                quote = ch
                hasToken = true
            } else if ch.isWhitespace {
                if hasToken {
                    result.append(current)
                    current = ""
                    hasToken = false
                }
            } else {
                current.append(ch)
                hasToken = true
            }
        }
        if hasToken {
            result.append(current)
        }
        return result
    }
}

enum ExtraModelsParser {
    static func parse(_ raw: String, excluding defaultModel: String? = nil) -> [String] {
        var seen: Set<String> = []
        if let excluded = defaultModel?.trimmingCharacters(in: .whitespacesAndNewlines), !excluded.isEmpty {
            seen.insert(excluded)
        }
        let separators = CharacterSet.newlines.union(CharacterSet(charactersIn: ","))
        var result: [String] = []
        for piece in raw.components(separatedBy: separators) {
            let trimmed = piece.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { continue }
            result.append(trimmed)
        }
        return result
    }
}

/// Grouping, eligibility, and older-helper route guards for agent management and external MCP.
enum AgentManagementSupport {
    static let accountCapableIDs: Set<String> = ["claude", "codex", "opencode", "kiro", "copilot"]

    private static let pathSegmentAllowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "-_:"))

    static func pathSegment(_ id: String) -> String {
        id.addingPercentEncoding(withAllowedCharacters: pathSegmentAllowed) ?? id
    }

    static func supportsAccounts(_ agentID: String) -> Bool {
        accountCapableIDs.contains(agentID)
    }

    static func installedAgents(in agents: [AgentInfo]) -> [AgentInfo] {
        agents.filter { $0.kind == .builtin }
    }

    static func accounts(for parentID: String, in agents: [AgentInfo]) -> [AgentInfo] {
        agents.filter { $0.kind == .account && $0.parentID == parentID }
    }

    static func orphanedAccounts(in agents: [AgentInfo]) -> [AgentInfo] {
        let parentIDs = Set(installedAgents(in: agents).map(\.id))
        return agents.filter { agent in
            guard agent.kind == .account else { return false }
            guard let parentID = agent.parentID else { return true }
            return !parentIDs.contains(parentID)
        }
    }

    static func customACPAgents(in agents: [AgentInfo]) -> [AgentInfo] {
        agents.filter { $0.kind == .acp }
    }

    static func customEndpoints(in agents: [AgentInfo]) -> [AgentInfo] {
        agents.filter { $0.kind == .api }
    }

    /// True only for unregistered management or MCP routes (404 "Not Found" or 405),
    /// never for entity-specific 404 details or 409 conflicts.
    static func isRouteMissing(_ error: Error) -> Bool {
        (error as? APIError)?.isOlderHelperRoute == true
    }

    static func errorMessage(for error: Error, fallback: String? = nil) -> String {
        if isRouteMissing(error) {
            return Copy.Agents.olderHelper
        }
        if let apiError = error as? APIError {
            switch apiError {
            case let .serverError(_, message):
                let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty { return trimmed }
            case let .forbidden(message), let .refused(message, _), let .sourceFileMissing(message):
                let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty { return trimmed }
                if let description = apiError.errorDescription?.trimmingCharacters(in: .whitespacesAndNewlines),
                   !description.isEmpty {
                    return description
                }
            case .networkError, .unauthorized, .relay, .decodingError,
                 .notConfigured, .invalidURL, .untrustedServer:
                if let description = apiError.errorDescription?.trimmingCharacters(in: .whitespacesAndNewlines),
                   !description.isEmpty {
                    return description
                }
            }
        }
        if let fallback, !fallback.isEmpty {
            return fallback
        }
        return error.localizedDescription
    }
}

/// Shared row display decisions for MacOverview, AgentsPage, and WorkerChoice.
struct AgentRowSummary: Equatable, Sendable {
    let title: String
    let standing: String?
    let endpointMeta: String?
    let endpointDetail: String?
    let outOfDateNote: String?
    let showsSetup: Bool
    let showsUsage: Bool
    let showsUpdateCopy: Bool

    init(_ agent: AgentInfo) {
        title = agent.displayName
        let detail = agent.detail?.trimmingCharacters(in: .whitespacesAndNewlines)
        let nonEmptyDetail = (detail?.isEmpty == false) ? detail : nil

        if agent.kind == .api {
            standing = agent.hasKey ? Copy.Agents.endpointKeySaved : Copy.Agents.endpointKeyMissing
            let parts = [agent.endpointProtocol?.displayName, agent.baseURLHost].compactMap { $0 }
            endpointMeta = parts.isEmpty ? nil : parts.joined(separator: ", ")
            endpointDetail = agent.state == .ready ? nil : (nonEmptyDetail ?? Self.fallbackProblem(for: agent))
            outOfDateNote = nil
            showsSetup = false
            showsUsage = agent.state == .ready && (!agent.usage.isEmpty || !agent.notes.isEmpty)
            showsUpdateCopy = false
        } else {
            standing = agent.standing
            endpointMeta = nil
            endpointDetail = nil
            let hasCommand = agent.command?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false
            let updateCmd = agent.updateCommand?.trimmingCharacters(in: .whitespacesAndNewlines)
            let version = agent.version?.trimmingCharacters(in: .whitespacesAndNewlines)
            if agent.state == .tooOld,
               let updateCmd, !updateCmd.isEmpty {
                showsUpdateCopy = !hasCommand
                if nonEmptyDetail == nil, let version, !version.isEmpty {
                    outOfDateNote = Copy.Agents.outOfDate(name: agent.displayName, version: version, command: updateCmd)
                } else {
                    outOfDateNote = nil
                }
            } else {
                showsUpdateCopy = false
                outOfDateNote = nil
            }
            showsSetup = (agent.state != .ready && agent.state != .checking) || agent.signIn != nil
            showsUsage = agent.state == .ready && (!agent.usage.isEmpty || !agent.notes.isEmpty)
        }
    }

    /// Mirrors `AgentInfo.problem`, guarding against whitespace-only `detail` values that `AgentInfo.problem` returns unchanged.
    private static func fallbackProblem(for agent: AgentInfo) -> String? {
        if let problem = agent.problem?.trimmingCharacters(in: .whitespacesAndNewlines), !problem.isEmpty {
            return problem
        }
        switch agent.state {
        case .ready: return nil
        case .checking: return tr("AgentDetailViewState.checking", "Checking {1}", agent.displayName)
        case .missing: return tr("AgentDetailViewState.missing", "{1} isn’t installed on your computer.", agent.displayName)
        case .signedOut: return tr("AgentDetailViewState.signedOut", "{1} isn’t signed in on your computer.", agent.displayName)
        case .tooOld: return Copy.Validation.isTooOldForHypergravityUpdate("\(agent.displayName)")
        case .problem: return tr("AgentDetailViewState.problem", "{1} isn’t responding.", agent.displayName)
        }
    }
}

// MARK: - Temporary piece 4b decisions (move to shared/Models/ToolsWork.swift when writable)

/// Tracks request ordering so stale polls never overwrite newer mutations or refreshes.
struct ToolsRequestGate: Equatable, Sendable {
    private(set) var generation: UInt64 = 0

    mutating func begin() -> UInt64 {
        generation &+= 1
        return generation
    }

    mutating func invalidate() {
        generation &+= 1
    }

    func isCurrent(_ token: UInt64) -> Bool {
        token == generation
    }
}

/// Pure matcher for `/` picker items, shared by `Composer.swift` and unit tests.
enum ToolsSlashMatch {
    enum Item: Equatable, Sendable {
        case command(String)
        case skill(ToolSkill)

        var word: String {
            switch self {
            case let .command(word): return word
            case let .skill(skill): return "/\(skill.name)"
            }
        }
    }

    /// Trims only leading whitespace so a trailing space after choosing a skill closes the picker.
    static func matching(_ draft: String, commandWords: [String], skills: [ToolSkill]) -> [Item] {
        let trimmed = draft.drop(while: \.isWhitespace)
        guard trimmed.hasPrefix("/") else { return [] }
        guard !trimmed.contains(where: \.isWhitespace) else { return [] }
        let word = trimmed.lowercased()
        let commands = commandWords.filter { $0.lowercased().hasPrefix(word) }.map(Item.command)
        let needle = word.dropFirst()
        var seenNames: Set<String> = []
        let activeSkills = ToolsList.sortSkills(skills.filter(\.isActive)).filter { skill in
            let lowered = skill.name.lowercased()
            guard seenNames.insert(lowered).inserted else { return false }
            return needle.isEmpty || lowered.hasPrefix(needle)
        }.map(Item.skill)
        return commands + activeSkills
    }
}

/// View-free edit diff and validation for `ToolServerDetailScreen`.
struct ToolServerEdit: Equatable, Sendable {
    let url: String
    let scope: ToolScope
    let projects: [String]
    let pendingProject: String
    let timeoutSeconds: Int

    var normalizedProjects: [String] {
        var result: [String] = []
        var seen: Set<String> = []
        for path in projects + [pendingProject] {
            let trimmed = path.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { continue }
            result.append(trimmed)
        }
        return result
    }

    func urlChanged(from server: ToolServer) -> Bool {
        guard server.transport == .http else { return false }
        let oldURL = (server.url ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return url.trimmingCharacters(in: .whitespacesAndNewlines) != oldURL
    }

    func scopeChanged(from server: ToolServer) -> Bool {
        server.scope != .unknown && scope != server.scope
    }

    func projectsChanged(from server: ToolServer) -> Bool {
        guard server.scope != .unknown, scope == .project else { return false }
        return normalizedProjects != server.projects
    }

    func timeoutChanged(from server: ToolServer) -> Bool {
        timeoutSeconds != server.timeoutSeconds
    }

    func hasEdits(from server: ToolServer, capabilities: ToolsCapabilities) -> Bool {
        guard capabilities.canEdit(server) else { return false }
        return urlChanged(from: server)
            || scopeChanged(from: server)
            || projectsChanged(from: server)
            || timeoutChanged(from: server)
    }

    func showsOriginWarning(from server: ToolServer) -> Bool {
        server.hasSecret && urlChanged(from: server) && ToolsWeb.originChanged(from: server.url, to: url)
    }

    enum ValidationError: Equatable, Sendable {
        case invalidURL
        case missingProject

        var message: String {
            switch self {
            case .invalidURL: return Copy.Validation.enterARemoteHttpsServerAddress // words: draft
            case .missingProject: return Copy.Validation.enterAProjectPath // words: draft
            }
        }
    }

    func validate(from server: ToolServer, on device: AgentInfo.Device) -> ValidationError? {
        if urlChanged(from: server) {
            let trimmedURL = url.trimmingCharacters(in: .whitespacesAndNewlines)
            if !ToolsCapabilities.isAllowedServerURL(trimmedURL, on: device) {
                return .invalidURL
            }
        }
        if (scopeChanged(from: server) || projectsChanged(from: server)),
           scope == .project,
           normalizedProjects.isEmpty {
            return .missingProject
        }
        return nil
    }

    /// Builds a minimal PATCH payload so untouched URLs, scopes, and extra projects are preserved.
    func makeUpdate(from server: ToolServer) -> ToolServerUpdate {
        let sendURL = urlChanged(from: server) ? url.trimmingCharacters(in: .whitespacesAndNewlines) : nil
        let sendScope = scopeChanged(from: server) ? scope : nil
        let sendProjects: [String]?
        if scopeChanged(from: server) || projectsChanged(from: server) {
            sendProjects = scope == .project ? normalizedProjects : []
        } else {
            sendProjects = nil
        }
        let sendTimeout = timeoutChanged(from: server) ? timeoutSeconds : nil
        return ToolServerUpdate(
            url: sendURL,
            scope: sendScope,
            projects: sendProjects,
            timeoutSeconds: sendTimeout
        )
    }
}

/// View-free edit diff and validation for `ToolsWebSheet`.
struct ToolsWebEdit: Equatable, Sendable {
    let provider: ToolsWeb.Provider
    let customURL: String
    let allowedDomains: [String]
    let blockedDomains: [String]

    private var cleanCustomURL: String { customURL.trimmingCharacters(in: .whitespacesAndNewlines) }

    func customURLChanged(from web: ToolsWeb) -> Bool {
        guard provider == .custom else { return false }
        let oldURL = (web.customURL ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return cleanCustomURL != oldURL
    }

    func clearsURL(from web: ToolsWeb) -> Bool {
        let oldURL = (web.customURL ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return customURLChanged(from: web) && cleanCustomURL.isEmpty && !oldURL.isEmpty
    }

    func showsOriginWarning(from web: ToolsWeb, hasSecret: Bool) -> Bool {
        hasSecret && customURLChanged(from: web) && ToolsWeb.originChanged(from: web.customURL, to: cleanCustomURL)
    }

    func isCustomURLValid(from web: ToolsWeb, on device: AgentInfo.Device) -> Bool {
        !customURLChanged(from: web)
            || cleanCustomURL.isEmpty
            || ToolsCapabilities.isAllowedServerURL(cleanCustomURL, on: device)
    }

    /// Preserves `custom_url` and any saved key when switching to DuckDuckGo or leaving the URL unchanged.
    func makeUpdate(from web: ToolsWeb) -> ToolsWebUpdate {
        let changed = customURLChanged(from: web)
        let clears = clearsURL(from: web)
        return ToolsWebUpdate(
            provider: provider,
            customURL: (changed && !clears) ? cleanCustomURL : nil,
            clearCustomURL: clears,
            allowedDomains: allowedDomains,
            blockedDomains: blockedDomains
        )
    }
}

extension Copy {}

// MARK: - Places, device rights, and guest link view decisions

/// Route availability for `/api/places`, `/api/sessions/{id}/move`, and `/api/guests`.
enum PlacesFeatureSupport: Equatable, Sendable {
    case unknown
    case supported
    case unsupported
    case unavailable

    /// Treats 404 route-missing ("", "Not Found") and 405 as an older helper, never entity 404s.
    static func isUnsupportedRoute(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        if apiError.statusCode == 405 { return true }
        return apiError.isMissingRoute
    }
}

/// View-free decisions shared by iPhone Places, `ChatScreen`, and unit tests.
enum PlacesScreenState {
    static func effectiveRights(_ identity: DeviceIdentity?) -> DeviceRights {
        identity?.rights ?? .unknown
    }

    static func remotePlaces(from places: [PlaceInfo]) -> [PlaceInfo] {
        places.filter { !$0.isLocal }
    }

    /// Always keeps `This Mac` first, synthesizing a summary row when `/api/places` omits it or is unavailable.
    static func orderedPlaces(
        _ places: [PlaceInfo],
        localName: String = Copy.Places.thisMac,
        localModelName: String? = nil
    ) -> [PlaceInfo] {
        let remotes = remotePlaces(from: places)
        if let local = places.first(where: \.isLocal) {
            return [local] + remotes
        }
        let cleanModel = localModelName?.trimmingCharacters(in: .whitespacesAndNewlines)
        let models: [PlaceModel]
        if let cleanModel, !cleanModel.isEmpty {
            models = [PlaceModel(id: cleanModel, name: cleanModel, loaded: true, placeID: PlaceInfo.localID, placeName: localName)]
        } else {
            models = []
        }
        let fallbackLocal = PlaceInfo(
            id: PlaceInfo.localID,
            name: localName,
            kind: .local,
            state: .ready,
            route: "local",
            models: models
        )
        return [fallbackLocal] + remotes
    }

    static func showsEmptyComputers(support: PlacesFeatureSupport, places: [PlaceInfo]) -> Bool {
        support == .supported && remotePlaces(from: places).isEmpty
    }

    static func showsOlderHelperNote(
        placesSupport: PlacesFeatureSupport,
        guestsSupport: PlacesFeatureSupport,
        deviceIdentityUnsupported: Bool
    ) -> Bool {
        placesSupport == .unsupported || guestsSupport == .unsupported || deviceIdentityUnsupported
    }

    static func showsOfflinePlaces(hasIssue: Bool, isConnected: Bool, cachedPlaces: [PlaceInfo]) -> Bool {
        hasIssue && !isConnected && !cachedPlaces.isEmpty
    }

    static func computerTrailing(for place: PlaceInfo, localModelName: String? = nil) -> String {
        if place.isLocal {
            let clean = localModelName?.trimmingCharacters(in: .whitespacesAndNewlines)
                ?? place.models.first(where: \.isLoaded)?.name
            if let clean, !clean.isEmpty {
                return "\(Copy.Places.here), \(clean)"
            }
            return Copy.Places.here
        }
        return place.routeSummary
    }

    static func computerSubtitle(for place: PlaceInfo) -> String? {
        guard !place.isLocal else { return nil }
        if !place.isReady, place.state != .helperMissing, let label = place.state.label {
            return label == place.routeSummary ? nil : label
        }
        var parts: [String] = []
        if place.kind == .ssh, let version = place.helperVersion, !version.isEmpty {
            parts.append("\(Copy.Places.helperPrefix) \(version)")
        } else if place.state == .helperMissing {
            parts.append(Copy.Places.helperMissing)
        }

        let loadedModels = place.models.filter { place.isReady && $0.isLoaded }.map { "\($0.name) \(Copy.Places.modelLoaded)" }
        let readyAgents = place.agents.filter { place.isReady && $0.state == .ready }.map { "\($0.displayName) ready" } // words: draft
        let missingItems = place.missing.filter { !$0.isEmpty }

        if place.kind == .ssh {
            if !missingItems.isEmpty {
                parts.append(missingItems.map { "\($0) missing" }.joined(separator: ", ")) // words: draft
            }
            parts.append(contentsOf: loadedModels)
        } else {
            parts.append(contentsOf: loadedModels)
            parts.append(contentsOf: readyAgents)
            if !missingItems.isEmpty {
                parts.append(missingItems.map { "\($0) missing" }.joined(separator: ", ")) // words: draft
            }
        }

        if parts.isEmpty {
            if let detail = place.detail?.trimmingCharacters(in: .whitespacesAndNewlines), !detail.isEmpty {
                return detail
            }
            return place.state.label
        }
        return parts.joined(separator: ", ")
    }

    static func visibleGuestLinks(_ links: [GuestLink], support: PlacesFeatureSupport) -> [GuestLink] {
        guard support == .supported else { return [] }
        return links.filter { !$0.isRevoked }
    }

    static func guestLinks(for sessionID: String, from links: [GuestLink], support: PlacesFeatureSupport) -> [GuestLink] {
        visibleGuestLinks(links, support: support).filter { $0.sessionID == sessionID }
    }

    static func showsGuestLinksSection(links: [GuestLink], support: PlacesFeatureSupport) -> Bool {
        !visibleGuestLinks(links, support: support).isEmpty
    }

    static func canRevokeGuestLink(_ link: GuestLink, rights: DeviceRights, support: PlacesFeatureSupport) -> Bool {
        support == .supported && !link.isRevoked && RightsPolicy.canManageGuests(rights)
    }

    static func showsShareAction(guestsSupport: PlacesFeatureSupport, rights: DeviceRights) -> Bool {
        guestsSupport == .supported && RightsPolicy.canManageGuests(rights)
    }

    static func showsMoveAction(
        placesSupport: PlacesFeatureSupport,
        places: [PlaceInfo],
        rights: DeviceRights,
        isWritableHere: Bool = true
    ) -> Bool {
        isWritableHere
            && placesSupport == .supported
            && remotePlaces(from: places).contains { !$0.isWindows }
            && RightsPolicy.canMoveSession(rights)
    }

    static func showsForkAction(move: SessionMove?, rights: DeviceRights) -> Bool {
        move?.canForkHere == true && RightsPolicy.canMoveSession(rights)
    }

    /// Prevents silent cross-place session edits until `UpdateSessionRequest` carries `place_id`.
    static func matchesSessionPlace(currentPlaceID: String?, requestedPlaceID: String?) -> Bool {
        normalizedPlaceID(currentPlaceID) == normalizedPlaceID(requestedPlaceID)
    }

    /// Blocks cross-place edits when the session's current place is known; skips the local guess when absent.
    static func allowsSessionWorkerUpdate(
        explicitPlaceID: String?,
        knownSession: SessionSummary?,
        requestedPlaceID: String?
    ) -> Bool {
        if let explicitPlaceID {
            return matchesSessionPlace(currentPlaceID: explicitPlaceID, requestedPlaceID: requestedPlaceID)
        }
        guard let knownSession else { return true }
        return matchesSessionPlace(currentPlaceID: knownSession.placeID, requestedPlaceID: requestedPlaceID)
    }

    static func availableMoveTargets(
        from places: [PlaceInfo],
        currentPlaceID: String?,
        heldBy: String? = nil
    ) -> [PlaceInfo] {
        let current = normalizedPlaceID(heldBy ?? currentPlaceID)
        return places.filter { !$0.isWindows && normalizedPlaceID($0.id) != current }
    }

    static func matchingProject(
        workspacePath: String,
        remote: String?,
        on place: PlaceInfo
    ) -> PlaceProjectMatch? {
        if let remote, let match = place.projects.first(where: { CanonicalRemote.matches(remote, $0.remote) }) {
            return match
        }
        return place.projects.first(where: { $0.path == workspacePath })
    }

    static func sessionRemote(from snapshot: ProjectReposSnapshot, workspacePath: String) -> String? {
        let target = normalizedPath(workspacePath)
        for list in [snapshot.repos, snapshot.discoveredRepos] {
            if let exact = list.first(where: {
                normalizedPath($0.path) == target && nonEmptyTrimmed($0.remote) != nil
            }) {
                return nonEmptyTrimmed(exact.remote)
            }
            if list.count == 1, let single = nonEmptyTrimmed(list[0].remote) {
                return single
            }
        }
        return nil
    }

    static func moveTargetNote(
        workspacePath: String,
        remote: String?,
        on place: PlaceInfo
    ) -> String {
        if let match = matchingProject(workspacePath: workspacePath, remote: remote, on: place) {
            return match.localPath ?? match.path
        }
        if nonEmptyTrimmed(remote) != nil {
            return Copy.Places.moveNoProjectMatch
        }
        return Copy.Places.moveNoRemote
    }

    static func shouldKeepMoveSheetOpen(for reply: MoveSessionResponse) -> Bool {
        reply.isBlockedBySecrets || !reply.missingEnvKeys.isEmpty
    }

    static func moveFromResponse(
        _ reply: MoveSessionResponse,
        fallbackSessionID: String,
        fallbackTargetID: String?
    ) -> SessionMove {
        SessionMove(
            sessionID: reply.sessionID ?? fallbackSessionID,
            heldBy: reply.heldBy,
            targetID: fallbackTargetID,
            targetName: reply.targetName,
            epoch: reply.epoch,
            moveID: reply.moveID,
            moveState: reply.moveState,
            missingEnvKeys: reply.missingEnvKeys,
            blockedSecretFiles: reply.blockedSecretFiles,
            detail: reply.detail
        )
    }

    /// Keeps `missing_env_keys` from the POST reply when the follow-up GET omits them for the same move.
    static func mergedMove(detailMove: SessionMove?, lastMoveResponse: SessionMove?) -> SessionMove? {
        guard let detailMove else { return nil }
        guard let lastMoveResponse,
              detailMove.missingEnvKeys.isEmpty,
              !lastMoveResponse.missingEnvKeys.isEmpty,
              detailMove.moveState == lastMoveResponse.moveState else {
            return detailMove
        }
        let sameMove: Bool
        if let detailID = detailMove.moveID, !detailID.isEmpty,
           let replyID = lastMoveResponse.moveID, !replyID.isEmpty {
            sameMove = detailID == replyID
        } else {
            sameMove = detailMove.epoch == lastMoveResponse.epoch
        }
        guard sameMove else { return detailMove }
        return SessionMove(
            sessionID: detailMove.sessionID ?? lastMoveResponse.sessionID,
            heldBy: detailMove.heldBy ?? lastMoveResponse.heldBy,
            targetID: detailMove.targetID ?? lastMoveResponse.targetID,
            targetName: detailMove.targetName ?? lastMoveResponse.targetName,
            epoch: detailMove.epoch,
            moveID: detailMove.moveID ?? lastMoveResponse.moveID,
            moveState: detailMove.moveState,
            missingEnvKeys: lastMoveResponse.missingEnvKeys,
            blockedSecretFiles: detailMove.blockedSecretFiles.isEmpty
                ? lastMoveResponse.blockedSecretFiles
                : detailMove.blockedSecretFiles,
            detail: detailMove.detail ?? lastMoveResponse.detail
        )
    }

    static func remoteAgentName(
        worker: Worker,
        agents: [AgentInfo],
        place: PlaceInfo?,
        placeName: String? = nil
    ) -> String {
        let pool = place.map { $0.agents + agents } ?? agents
        let base: String
        if worker.isLocal {
            base = place?.models.first(where: { $0.id == worker.modelID })?.name ?? worker.modelID
        } else {
            base = AgentInfo.name(of: worker.agentID, in: pool)
        }
        if !worker.isOnThisMac,
           let resolvedPlace = nonEmptyTrimmed(place?.name) ?? nonEmptyTrimmed(placeName) {
            return Copy.Places.remoteModelLabel(model: base, place: resolvedPlace)
        }
        return base
    }

    static func normalizedPlaceID(_ raw: String?) -> String {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty else {
            return PlaceInfo.localID
        }
        return trimmed
    }

    fileprivate static func nonEmptyTrimmed(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }

    private static func normalizedPath(_ raw: String) -> String {
        var trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        while trimmed.count > 1 && trimmed.hasSuffix("/") {
            trimmed.removeLast()
        }
        return trimmed
    }
}

/// Headline, progress indicator, and fork control state for `MoveStatusBanner`.
struct MoveBannerState: Equatable, Sendable {
    let headline: String?
    let showsSpinner: Bool
    let isDropped: Bool
    let showsFork: Bool
    let targetLabel: String

    private static let dropCues = [
        "drop",
        "disconnect",
        "unreachable",
        "offline",
        "timed out",
        "timeout",
        "lost connection",
        "interrupt",
        "stall",
        "cannot reach",
        "can't reach",
        "can’t reach",
        "couldn't reach",
        "couldn’t reach",
    ]

    static func isInterrupted(_ move: SessionMove) -> Bool {
        guard move.canForkHere,
              let detail = PlacesScreenState.nonEmptyTrimmed(move.detail)?.lowercased() else {
            return false
        }
        return dropCues.contains { detail.contains($0) }
    }

    static func from(
        move: SessionMove,
        rights: DeviceRights,
        places: [PlaceInfo] = []
    ) -> MoveBannerState {
        let holderName = resolvePlaceName(
            id: move.heldBy,
            preferredName: (move.heldBy == move.targetID) ? move.targetName : nil,
            places: places
        )
        let targetName = resolvePlaceName(
            id: move.targetID,
            preferredName: move.targetName,
            places: places
        ) ?? holderName
        let targetLabel = targetName ?? Copy.Places.computer
        let dropped = isInterrupted(move)
        let showsFork = PlacesScreenState.showsForkAction(move: move, rights: rights)

        switch move.moveState {
        case .idle, .rolledBack:
            return MoveBannerState(
                headline: nil,
                showsSpinner: false,
                isDropped: false,
                showsFork: showsFork,
                targetLabel: targetLabel
            )
        case .preparing, .transferring, .verifying, .unknown:
            return MoveBannerState(
                headline: Copy.Places.movingTo(targetLabel),
                showsSpinner: true,
                isDropped: false,
                showsFork: showsFork,
                targetLabel: targetLabel
            )
        case .awaitingFinalize:
            if dropped {
                return MoveBannerState(
                    headline: Copy.Places.moveDropped,
                    showsSpinner: false,
                    isDropped: true,
                    showsFork: showsFork,
                    targetLabel: targetLabel
                )
            }
            return MoveBannerState(
                headline: Copy.Places.movingTo(targetLabel),
                showsSpinner: true,
                isDropped: false,
                showsFork: showsFork,
                targetLabel: targetLabel
            )
        case .committed, .moved:
            if dropped {
                return MoveBannerState(
                    headline: Copy.Places.moveDropped,
                    showsSpinner: false,
                    isDropped: true,
                    showsFork: showsFork,
                    targetLabel: holderName ?? targetLabel
                )
            }
            let movedHeadline = (holderName ?? targetName).map { Copy.Places.movedTo($0) } ?? Copy.Places.moved
            return MoveBannerState(
                headline: movedHeadline,
                showsSpinner: false,
                isDropped: false,
                showsFork: showsFork,
                targetLabel: holderName ?? targetLabel
            )
        }
    }

    private static func resolvePlaceName(
        id: String?,
        preferredName: String?,
        places: [PlaceInfo]
    ) -> String? {
        if let preferred = PlacesScreenState.nonEmptyTrimmed(preferredName) {
            return preferred
        }
        guard let cleanID = PlacesScreenState.nonEmptyTrimmed(id) else {
            return nil
        }
        if cleanID == PlaceInfo.localID {
            return Copy.Places.thisMac
        }
        if let match = places.first(where: { $0.id == cleanID }) {
            return match.name
        }
        return cleanID
    }
}

/// Rights and route gating for guest suggestions inside a session.
enum GuestSuggestionState {
    static let defaultOverflowLineLimit = 4
    static let defaultOverflowCharacterLimit = 180

    static func needsFullView(
        _ text: String,
        lineLimit: Int = defaultOverflowLineLimit,
        characterLimit: Int = defaultOverflowCharacterLimit
    ) -> Bool {
        if text.count > characterLimit { return true }
        let lineCount = text.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline).count
        return lineCount > lineLimit
    }
    static func pending(from suggestions: [GuestSuggestion], support: PlacesFeatureSupport) -> [GuestSuggestion] {
        guard support != .unsupported else { return [] }
        return suggestions.filter(\.isPending)
    }

    static func canAccept(
        _ suggestion: GuestSuggestion,
        rights: DeviceRights,
        isWritableHere: Bool,
        support: PlacesFeatureSupport
    ) -> Bool {
        support != .unsupported && isWritableHere && suggestion.canAccept(rights: rights)
    }

    static func canDismiss(
        _ suggestion: GuestSuggestion,
        rights: DeviceRights,
        support: PlacesFeatureSupport
    ) -> Bool {
        support != .unsupported && suggestion.canDismiss(rights: rights)
    }

    static func showsRightsHint(
        _ suggestion: GuestSuggestion,
        rights: DeviceRights,
        support: PlacesFeatureSupport
    ) -> Bool {
        support != .unsupported && suggestion.isPending && !suggestion.canDismiss(rights: rights)
    }
}

/// Fact rows displayed in `PlaceDetailSheet` without view logic.
struct PlaceDetailFacts: Equatable, Identifiable, Sendable {
    var id: String { title }
    let title: String
    let value: String
    var isMono = false

    static func rows(for place: PlaceInfo) -> [PlaceDetailFacts] {
        var result: [PlaceDetailFacts] = []
        let platform = [place.isWindows ? Copy.Places.windowsPC : place.os ?? place.preflight?.os, place.arch ?? place.preflight?.arch]
            .compactMap { $0?.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
            .joined(separator: " ")
        if !platform.isEmpty {
            result.append(PlaceDetailFacts(title: Copy.Places.platformLabel, value: platform))
        }
        if let host = place.host, !host.isEmpty {
            result.append(PlaceDetailFacts(title: Copy.Places.hostLabel, value: host, isMono: true))
        }
        if let version = place.helperVersion, !version.isEmpty {
            result.append(PlaceDetailFacts(title: Copy.Places.helperLabel, value: version, isMono: true))
        }
        if let python = place.preflight?.pythonVersion, !python.isEmpty {
            result.append(PlaceDetailFacts(title: Copy.Places.pythonVersionLabel, value: python, isMono: true))
        }
        if let git = place.preflight?.gitVersion, !git.isEmpty {
            result.append(PlaceDetailFacts(title: Copy.Places.gitVersionLabel, value: git, isMono: true))
        }
        if let free = place.freeDiskGB ?? place.preflight?.freeDiskGB {
            result.append(PlaceDetailFacts(title: Copy.Places.diskFreeLabel, value: MemoryWords.gigabytes(free), isMono: true))
        }
        if let hasEngine = place.preflight?.hasEngine {
            result.append(PlaceDetailFacts(
                title: Copy.Places.engineLabel,
                value: hasEngine ? Copy.Places.enginePresent : Copy.Places.engineAbsent
            ))
        }
        if !place.missing.isEmpty {
            result.append(PlaceDetailFacts(title: Copy.Places.missingLabel, value: place.missing.joined(separator: ", ")))
        }
        return result
    }
}

// MARK: - Night shift and Week

extension Copy {
    enum Night {
        private static func formatGB(_ value: Double, floor floorValue: Double? = nil) -> String {
            let clamped = max(0, value)
            let flooredTenths = floor((clamped + 1e-12) * 10.0) / 10.0
            if clamped >= 99.95 {
                if let floorValue, clamped < floorValue && flooredTenths < floorValue && clamped < 100.0 {
                    return String(format: "%.1f", locale: CountWords.english, flooredTenths)
                }
                let flooredWhole = floor(clamped + 1e-12)
                return flooredWhole.formatted(.number.precision(.fractionLength(0)).locale(CountWords.english))
            }
            return String(format: "%.1f", locale: CountWords.english, flooredTenths)
        }

        private static func formatFloorGB(_ value: Double) -> String {
            let clamped = max(0, value)
            if clamped >= 99.95 {
                if abs(clamped - clamped.rounded()) < 1e-9 {
                    return clamped.formatted(.number.precision(.fractionLength(0)).locale(CountWords.english))
                }
                return trimmedDecimal(clamped)
            }
            let oneDecimal = String(format: "%.1f", locale: CountWords.english, clamped)
            if let parsed = Double(oneDecimal), abs(clamped - parsed) < 1e-9 {
                return oneDecimal
            }
            return trimmedDecimal(clamped)
        }

        private static func trimmedDecimal(_ value: Double) -> String {
            var text = String(format: "%.6f", locale: CountWords.english, value)
            while text.hasSuffix("0") { text.removeLast() }
            if text.hasSuffix(".") { text.removeLast() }
            return text
        }

        // words: draft
        static var title: String { tr("Night.title", "Night shift") }
        // words: draft
        static var lastNight: String { tr("Night.lastNight", "Last night") }
        // words: draft
        static var queueForTonight: String {
            NightLimits.nightHours.contains(NightLimits.chosenHour) ? tr("Night.queueForTonight", "Queue for tonight") : tr("Night.queueForTonight.2", "Queue for later")
        }
        // words: draft
        static let slashCommand = "/tonight"
        // words: draft
        static var addFromIssues: String { tr("Night.addFromIssues", "Add from issues") }
        // words: draft
        static var editMorningTime: String {
            NightLimits.nightHours.contains(NightLimits.chosenHour) ? tr("Night.editMorningTime", "Edit morning time") : tr("Night.editMorningTime.2", "Edit end time")
        }
        // words: draft
        static var emptyQueue: String {
            NightLimits.nightHours.contains(NightLimits.chosenHour) ? tr("Night.emptyQueue", "No tasks queued for tonight.") : tr("Night.emptyQueue.2", "No tasks queued.")
        }
        // words: draft
        static var buildingPlan: String {
            NightLimits.nightHours.contains(NightLimits.chosenHour) ? tr("Night.buildingPlan", "Building tonight’s plan") : tr("Night.buildingPlan.2", "Building the plan")
        }
        // words: draft
        static var canRun: String { tr("Night.canRun", "Night shift can run.") }
        // words: draft
        static var planHeading: String { tr("Night.planHeading", "Plan before starting") }
        // words: draft
        static var notTouchedNote: String { tr("Night.notTouchedNote", "Won’t merge into main, push, comment on PRs, or touch .env or non-Git folders.") }
        // words: draft
        static var addedToTonight: String {
            NightLimits.nightHours.contains(NightLimits.chosenHour) ? tr("Night.addedToTonight", "Added to tonight’s queue") : tr("Night.addedToTonight.2", "Added to the queue")
        }
        // words: draft
        static var nonGitRefusal: String { tr("Night.nonGitRefusal", "Night shift requires a Git project so each task runs in its own copy.") }
        // words: draft
        static var changeOnMac: String { tr("Night.changeOnMac", "Change on your computer.") }
        // words: draft
        static var olderHelper: String { tr("Night.olderHelper", "Update Hypergravity on your computer to use Night shift and Week.") }
        // words: draft
        static var resumedAfterRestart: String { tr("Night.resumedAfterRestart", "Resumed after restart, kept saved changes in a copy.") }
        // words: draft
        static var couldNotSave: String { tr("Night.couldNotSave", "Couldn’t update Night shift. Your queue stayed unchanged. Try again.") }
        // words: draft
        static var morningTimeInvalid: String { tr("Night.morningTimeInvalid", "Choose an hour of the day.") }
        // words: draft
        static var diskFloorInvalid: String { tr("Night.diskFloorInvalid", "Choose a minimum free disk space between 1 GB and 100 GB.") }
        // words: draft
        static var planStale: String {
            NightLimits.nightHours.contains(NightLimits.chosenHour) ? tr("Night.planStale", "Tonight’s plan changed before starting. Review the updated plan.") : tr("Night.planStale.2", "The plan changed before starting. Review the updated plan.")
        }
        // words: draft
        static var fitsFree: String { tr("Night.fitsFree", "Fits, free") }
        // words: draft
        static func fitsLeft(_ percent: Int) -> String { tr("Night.fitsLeft", "Fits, {1}", PlanReading.words(PlanReading.amount(1 - Double(percent) / 100, resetsAt: nil, now: 0))) } // words: draft
        // words: draft
        static var waitsLimitTight: String { tr("Night.waitsLimitTight", "Waiting, near limit") }
        // words: draft
        static var startNight: String { tr("Night.startNight", "Start night") }
        // words: draft
        static var starting: String { tr("Night.starting", "Starting") }
        // words: draft
        static var pause: String { tr("Night.pause", "Pause") }
        // words: draft
        static var pausing: String { tr("Night.pausing", "Pausing") }
        // words: draft
        static var resume: String { tr("Night.resume", "Resume") }
        // words: draft
        static var stop: String { tr("Night.stop", "Stop") }
        // words: draft
        static var stopping: String { tr("Night.stopping", "Stopping") }
        // words: draft
        static var skip: String { tr("Night.skip", "Skip") }
        // words: draft
        static var save: String { tr("Night.save", "Save") }
        // words: draft
        static var tryAgain: String { tr("Night.tryAgain", "Try again") }
        // words: draft
        static var dismiss: String { tr("Night.dismiss", "Dismiss") }
        // words: draft
        static var openReport: String { tr("Night.openReport", "Open report") }
        // words: draft
        static func reviewDecisions(_ count: Int) -> String {
            trPlural("Night.reviewDecisions", count, "Review {1} decision", "Review {1} decisions", "\(CountWords.number(count))")
        }
        // words: draft
        static func reviewShort(_ count: Int) -> String { tr("Night.reviewShort", "Review {1}", "\(CountWords.number(count))") }
        // words: draft
        static func showAll(_ count: Int) -> String { tr("Night.showAll", "Show all {1}", "\(CountWords.number(count))") }
        // words: draft
        static var showFewer: String { tr("Night.showFewer", "Show fewer") }
        // words: draft
        static func startConfirmTitle(_ count: Int) -> String {
            trPlural("Night.startConfirmTitle", count, "Start {1} task tonight?", "Start {1} tasks tonight?", "\(CountWords.number(count))")
        }
        // words: draft
        static var startConfirmNote: String { tr("Night.startConfirmNote", "Each task runs in its own copy. Never merges, pushes, or sends.") }
        // words: draft
        static func tonightSummary(tasks: Int, target: String?, hour: Int = NightLimits.chosenHour) -> String {
            let isNight = NightLimits.nightHours.contains(hour)
            guard tasks > 0 else { return isNight ? tr("Night.emptyQueue", "No tasks queued for tonight.") : tr("Night.emptyQueue.2", "No tasks queued.") }
            let countText = trPlural("CountWords.task", tasks, "{1} task", "{1} tasks", CountWords.number(tasks))
            if !isNight, let target, !target.isEmpty {
                return tr("Night.tonightSummary.3", "{1} queued, done by {2}", "\(countText)", "\(target)")
            }
            if let target, !target.isEmpty {
                return tr("Night.tonightSummary", "Tonight, {1} queued, morning target {2}", "\(countText)", "\(target)")
            }
            return tr("Night.tonightSummary.2", "Tonight, {1} queued", "\(countText)")
        }
        // words: draft
        static func lastNightSummary(ready: Int, needsYou: Int, notDone: Int, usd: String? = nil) -> String {
            var parts: [String] = []
            if ready > 0 || (needsYou == 0 && notDone == 0) {
                parts.append(tr("Night.lastNightSummary", "{1} ready", "\(CountWords.number(ready))"))
            }
            if needsYou > 0 {
                parts.append(trPlural("Night.lastNightSummary.2", needsYou, "{1} needs you", "{1} need you", "\(CountWords.number(needsYou))"))
            }
            if notDone > 0 {
                parts.append(tr("Night.lastNightSummary.3", "{1} not done", "\(CountWords.number(notDone))"))
            }
            if let usd, !usd.isEmpty {
                parts.append(usd == "$0" ? "$0" : tr("Night.lastNightSummary.4", "about {1}", "\(usd)"))
            }
            return tr("Night.lastNightSummary.5", "Last night, {1}", parts.joined(separator: ", "))
        }
        // words: draft
        static func homeUnreadStrip(ready: Int, needsYou: Int) -> String {
            var parts: [String] = []
            if ready > 0 { parts.append(tr("Night.homeUnreadStrip", "{1} ready", "\(CountWords.number(ready))")) }
            if needsYou > 0 { parts.append(trPlural("Night.homeUnreadStrip.2", needsYou, "{1} needs you", "{1} need you", "\(CountWords.number(needsYou))")) }
            parts.append(openReport)
            return tr("Night.homeUnreadStrip.3", "Last night: {1}", parts.joined(separator: ", "))
        }
        // words: draft
        static func reportCountsLine(ready: Int, needsYou: Int, notDone: Int) -> String {
            var parts: [String] = []
            if ready > 0 || (needsYou == 0 && notDone == 0) {
                parts.append(tr("Night.reportCountsLine", "{1} ready", "\(CountWords.number(ready))"))
            }
            if needsYou > 0 {
                parts.append(trPlural("Night.reportCountsLine.2", needsYou, "{1} needs you", "{1} need you", "\(CountWords.number(needsYou))"))
            }
            if notDone > 0 {
                parts.append(tr("Night.reportCountsLine.3", "{1} not done", "\(CountWords.number(notDone))"))
            }
            return parts.joined(separator: ", ")
        }
        // words: draft
        static var readyHeading: String { tr("Night.readyHeading", "Ready") }
        // words: draft
        static var needsYouHeading: String { tr("Night.needsYouHeading", "Needs you") }
        // words: draft
        static var notDoneHeading: String { tr("Night.notDoneHeading", "Not done") }
        // words: draft
        static var costHeading: String { tr("Night.costHeading", "What it cost") }
        // words: draft
        static func localCost(tasks: Int) -> String {
            trPlural("Night.localCost", tasks, "Model on this computer, {1} task, $0", "Model on this computer, {1} tasks, $0", "\(CountWords.number(tasks))")
        }
        // words: draft
        static func agentCost(name: String, tasks: Int, usd: String) -> String {
            trPlural("Night.agentCost", tasks, "{1}, {2} task, about {3}", "{1}, {2} tasks, about {3}", "\(name)", "\(CountWords.number(tasks))", "\(usd)")
        }
        // words: draft
        static func totalTime(_ duration: String) -> String { tr("Night.totalTime", "Total time {1}", "\(duration)") }
        // words: draft
        static func asOf(_ time: String) -> String { tr("Night.asOf", "As of {1}", "\(time)") }
        // words: draft
        static func stoppedAt(_ time: String) -> String { tr("Night.stoppedAt", "Stopped at {1}", "\(time)") }
        // words: draft
        static func pluggedInStoppedAt(_ time: String) -> String { tr("Night.pluggedInStoppedAt", "Plugged in, stopped at {1}", "\(time)") }
        // words: draft
        static func diskLow(free: Double, floor: Double) -> String {
            tr("Night.diskLow", "Free disk space fell to {1} GB, minimum is {2} GB.", "\(formatGB(free, floor: floor))", "\(formatFloorGB(floor))")
        }
        // words: draft
        static func onBattery(percent: Int?) -> String {
            guard let percent else { return tr("Night.onBattery", "Computer unplugged, running on battery.") }
            return tr("Night.onBattery.2", "Computer unplugged, battery at {1}%.", "\(CountWords.number(percent))")
        }
        // words: draft
        static var tooWarm: String { tr("Night.tooWarm", "Computer too warm, waiting to cool down.") }
        // words: draft
        static var lowMemory: String { tr("Night.lowMemory", "Low memory, waiting to start the next task.") }
    }

    enum Week {
        // words: draft
        static var title: String { tr("Week.title", "Week") }
        // words: draft
        static var rowNote: String { tr("Week.rowNote", "What merged into main, what’s waiting, and what checks caught") }
        // words: draft
        static var empty: String { tr("Week.empty", "No finished work in the last 7 days.") }
        // words: draft
        static var counting: String { tr("Week.counting", "Counting this week") }
        // words: draft
        static var noneThisWeek: String { tr("Week.noneThisWeek", "None this week") }
        // words: draft
        static var noSessions: String { tr("Week.noSessions", "No sessions for this count") }
        // words: draft
        static var inMainHeading: String { tr("Week.inMainHeading", "In main") }
        // words: draft
        static var waitingHeading: String { tr("Week.waitingHeading", "Waiting") }
        // words: draft
        static var caughtHeading: String { tr("Week.caughtHeading", "Caught by checks") }
        // words: draft
        static var reworkHeading: String { tr("Week.reworkHeading", "Rework by agent") }
        // words: draft
        static var spentHeading: String { tr("Week.spentHeading", "Spent") }
        // words: draft
        static var alwaysHere: String { tr("Week.alwaysHere", "Always here") }
        // words: draft
        static var loadingSessions: String { tr("Week.loadingSessions", "Loading sessions") }
        // words: draft
        static var tryAgain: String { tr("Week.tryAgain", "Try again") }
        // words: draft
        static var dismiss: String { tr("Week.dismiss", "Dismiss") }
        // words: draft
        static func showAll(_ count: Int) -> String { tr("Week.showAll", "Show all {1}", "\(CountWords.number(count))") }
        // words: draft
        static var showFewer: String { tr("Week.showFewer", "Show fewer") }
        // words: draft
        static var olderHelper: String { tr("Week.olderHelper", "Update Hypergravity on your computer to use Night shift and Week.") }
        // words: draft
        static func inMainLine(sessions: Int, lines: Int, branch: String = "main") -> String {
            let sessionText = trPlural("CountWords.session", sessions, "{1} session", "{1} sessions", CountWords.number(sessions))
            let base = tr("Week.inMainLine", "{1} reached {2}", "\(sessionText)", "\(branch)")
            guard lines > 0 else { return base }
            return tr("Week.inMainLine.2", "{1}, {2} verified", "\(base)", "\(CountWords.lines(lines))")
        }
        // words: draft
        static func waitForYou(duration: String, command: String?, project: String?) -> String {
            let cleanCommand = command?.trimmingCharacters(in: .whitespacesAndNewlines)
            let cleanProject = project?.trimmingCharacters(in: .whitespacesAndNewlines)
            guard let cleanCommand, !cleanCommand.isEmpty else {
                return tr("Week.waitForYou", "Sessions waited {1} for you.", "\(duration)")
            }
            let first = tr("Week.waitForYou.2", "Sessions waited {1} for you, mostly for `{2}`.", "\(duration)", "\(cleanCommand)")
            guard let cleanProject, !cleanProject.isEmpty else { return first }
            return tr("Week.waitForYou.3", "{1} Always allow it in {2}?", "\(first)", "\(cleanProject)")
        }
        // words: draft
        static func youWaited(duration: String, median: String?) -> String {
            guard let median, !median.isEmpty else { return tr("Week.youWaited", "You waited {1} for agents", "\(duration)") }
            return tr("Week.youWaited.2", "You waited {1} for agents, {2} median", "\(duration)", "\(median)")
        }
        // words: draft
        static func caughtLine(check: String, failures: Int, sessions: Int, removedTests: Int) -> String {
            var parts: [String] = []
            if failures > 0 {
                let failText = trPlural("CountWords.failure", failures, "{1} failure", "{1} failures", CountWords.number(failures))
                let sessionText = trPlural("CountWords.session", sessions, "{1} session", "{1} sessions", CountWords.number(sessions))
                parts.append(tr("Week.caughtLine", "{1} caught {2} in {3}", "\(check)", "\(failText)", "\(sessionText)"))
            } else {
                parts.append(check)
            }
            if removedTests > 0 {
                parts.append(trPlural("Week.caughtLine.2", removedTests, "{1} test removal stopped", "{1} test removals stopped", "\(CountWords.number(removedTests))"))
            }
            return parts.joined(separator: ", ")
        }
        // words: draft
        static func reworkLine(agent: String, inMain: Int, followUps: Int, undone: Int) -> String {
            var parts = [tr("Week.reworkLine", "{1} in main", "\(CountWords.number(inMain))")]
            if followUps > 0 {
                let fixText = trPlural("Week.reworkLine.2", followUps, "{1} needed a fix", "{1} needed fixes", "\(CountWords.number(followUps))")
                parts.append(fixText)
            }
            if undone > 0 {
                parts.append(tr("Week.reworkLine.3", "{1} undone", "\(CountWords.number(undone))"))
            }
            return tr("Week.reworkLine.4", "{1}: {2}", agent, parts.joined(separator: ", "))
        }
        // words: draft
        static func spentLine(agent: String, read: String, cachePercent: Int?, usd: String?) -> String {
            var parts = [tr("Week.spentLine", "{1} read", "\(read)")]
            if let cachePercent, cachePercent > 0 {
                parts.append(tr("Week.spentLine.2", "{1}% cached", "\(CountWords.number(cachePercent))"))
            }
            if let usd, !usd.isEmpty {
                parts.append(usd == "$0" ? "$0" : tr("Week.spentLine.3", "about {1}", "\(usd)"))
            }
            return tr("Week.spentLine.4", "{1}: {2}", agent, parts.joined(separator: ", "))
        }
        // words: draft
        static func localSpentLine(agent: String, read: String) -> String {
            tr("Week.localSpentLine", "{1}: {2} read, $0", "\(agent)", "\(read)")
        }
    }
}

// MARK: - View-free iPhone limits, hand-over, race, and group decisions

enum WorkersScreenState {
    enum DisplayMode: Equatable, Sendable {
        case checking
        case agentsOnly
        case limits
    }

    enum CostSectionState: Equatable, Sendable {
        case loading
        case empty
        case rows
    }

    static func displayMode(isSupported: Bool?, hasAgents: Bool) -> DisplayMode {
        if isSupported == true { return .limits }
        if isSupported == false || hasAgents { return .agentsOnly }
        return .checking
    }

    static func showsUsageSection(support: Bool?, isLoading: Bool) -> Bool {
        support == true || (support == nil && isLoading)
    }

    static func hasRecordedUsage(_ agent: WorkerEntry) -> Bool {
        guard let cost = agent.cost else { return false }
        return cost.tokensIn > 0 || cost.tokensOut > 0 || cost.estimatedUSD != nil
    }

    static func costSectionState(isLoading: Bool, agents: [WorkerEntry]) -> CostSectionState {
        if isLoading && agents.isEmpty { return .loading }
        if agents.contains(where: { hasRecordedUsage($0) || ($0.record?.sessions ?? 0) > 0 }) {
            return .rows
        }
        return .empty
    }

    static func adviceLine(
        for entry: WorkerEntry,
        advice: WorkerAdvice?,
        suggestLocalWhenLow: Bool
    ) -> String? {
        guard suggestLocalWhenLow,
              let line = advice?.line?.trimmingCharacters(in: .whitespacesAndNewlines),
              !line.isEmpty else {
            return nil
        }
        if let plan = advice?.plan, !plan.isEmpty {
            return plan == entry.id ? line : nil
        }
        return entry.isLocal ? line : nil
    }

    static func shouldRefreshWorkers(
        previousAgents: [AgentInfo],
        updatedAgents: [AgentInfo],
        workersAgents: [WorkerEntry] = []
    ) -> Bool {
        let previousByID = Dictionary(previousAgents.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        let workerStateByID = Dictionary(workersAgents.map { ($0.id, $0.state) }, uniquingKeysWith: { first, _ in first })
        for agent in updatedAgents {
            if let workerState = workerStateByID[agent.id], workerState == .checking && agent.state != .checking {
                return true
            }
            guard let previous = previousByID[agent.id] else {
                if !previousAgents.isEmpty { return true }
                continue
            }
            if previous.state != agent.state || previous.usage != agent.usage {
                return true
            }
        }
        return !previousAgents.isEmpty && previousAgents.count != updatedAgents.count
    }
}

enum HandOverTranscriptLine {
    static func latestHandOverMessageID(in messages: [ChatMessage]) -> String? {
        messages.last(where: { $0.wasAsked?.isHandOver == true })?.id
    }

    static func line(
        for message: ChatMessage,
        handover: Work.Handover?,
        isLatestHandOver: Bool,
        agents: [AgentInfo],
        device: AgentInfo.Device = .this
    ) -> String {
        guard let asked = message.wasAsked, asked.isHandOver else { return Copy.Asked.handOver }
        guard isLatestHandOver, let handover, handover.clean == asked.clean,
              handover.auto == asked.auto else { return asked.line }
        return bannerLine(handover: handover, agents: agents, device: device)
    }

    static func bannerLine(
        handover: Work.Handover,
        agents: [AgentInfo],
        device: AgentInfo.Device = .this
    ) -> String {
        let rawTarget = handover.toAgent.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawTarget.isEmpty else {
            return Asked(step: Asked.handOver, auto: handover.auto, clean: handover.clean).line
        }
        let targetName = rawTarget == Worker.local
            ? Copy.Places.local(on: device)
            : AgentInfo.name(of: rawTarget, in: agents)
        if handover.clean {
            return Copy.Asked.handOverClean(to: targetName)
        }
        let line = Copy.Asked.handOver(to: targetName, step: handover.step, keptAttempts: handover.keptAttempts)
        guard handover.auto else { return line }
        let source = handover.fromAgent.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !source.isEmpty else { return Copy.Validation.limitReached("\(line)") } // words: draft
        let name = source == Worker.local ? Copy.Agents.pickerLocal(on: device) : AgentInfo.name(of: source, in: agents)
        return "\(name) limit reached. \(line)" // words: draft
    }

    static func shouldShowStandaloneBanner(messages: [ChatMessage], handover: Work.Handover?) -> Bool {
        handover != nil && latestHandOverMessageID(in: messages) == nil
    }

    static func activeTargetAgentID(running: Work.Action?, work: Work?) -> String {
        let preferred: Work.Action = running == .cleanSwitch ? .cleanSwitch : .switch
        let fallback: Work.Action = preferred == .cleanSwitch ? .switch : .cleanSwitch
        return work?.offers(preferred)?.agentID
            ?? work?.offers(fallback)?.agentID
            ?? work?.next?.agentID
            ?? work?.handover?.toAgent
            ?? ""
    }

    /// `work.handover` carries no handover ID or timestamp, so its step may belong to an earlier switch.
    static func activeStep(running _: Work.Action?, work _: Work?) -> String? {
        nil
    }
}

enum WorkersGroupEntries {
    /// Returns folded entries for `group`, lifting `SessionGroups`'s `.done` cap when `showsAll` is true.
    static func entries(
        in group: SessionGroups.Group,
        from groups: SessionGroups,
        showsAll: Bool
    ) -> [SessionGroups.Entry] {
        guard showsAll else { return groups.entries(in: group) }
        var result: [SessionGroups.Entry] = []
        var emittedPlans: Set<String> = []
        for session in group.sessions {
            guard let groupID = session.work?.group?.id, let roof = groups.planRoof(id: groupID) else {
                result.append(.session(session))
                continue
            }
            guard shouldShow(roof, in: group.kind) else { continue }
            if emittedPlans.insert(groupID).inserted {
                result.append(.plan(roof))
            }
        }
        return result
    }

    static func planRowSubtitle(roof: SessionGroups.PlanRoof, liveGroup: GroupSummary?) -> String {
        if let liveGroup, liveGroup.id == roof.id {
            let trimmed = liveGroup.line.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { return trimmed }
        }
        return roof.summary
    }

    static func expandedEntryCount(in group: SessionGroups.Group, from groups: SessionGroups) -> Int {
        entries(in: group, from: groups, showsAll: true).count
    }

    private static func shouldShow(_ roof: SessionGroups.PlanRoof, in kind: SessionGroups.Group.Kind) -> Bool {
        switch kind {
        case .project:
            return true
        case .pinned:
            return roof.state != .needsYou && roof.sessions.contains(where: \.pinned)
        case let .state(bucket):
            let belongsInPinned = roof.state != .needsYou && roof.sessions.contains(where: \.pinned)
            return !belongsInPinned && roof.state == bucket
        }
    }
}

enum RaceViewState {
    static func primaryKeepEntry(in race: RaceComparison) -> RaceComparison.Entry? {
        guard !race.isDecided else { return nil }
        return race.recommendedEntry ?? race.entries.first
    }

    static func secondaryKeepEntries(in race: RaceComparison) -> [RaceComparison.Entry] {
        guard let primary = primaryKeepEntry(in: race) else { return [] }
        return race.entries.filter { $0.sessionID != primary.sessionID }
    }

    static func removableLoser(in race: RaceComparison) -> RaceComparison.Entry? {
        guard race.isDecided else { return nil }
        return race.entries.first { $0.sessionID != race.keptSessionID && !$0.copyRemoved }
    }

    static func shouldStackColumns(entryCount: Int, isAccessibilitySize: Bool) -> Bool {
        entryCount != 2 || isAccessibilitySize
    }

    static func displayName(
        for agentID: String,
        in agents: [AgentInfo],
        device: AgentInfo.Device = .this
    ) -> String {
        if agentID == Worker.local {
            return Copy.Places.local(on: device)
        }
        return AgentInfo.name(of: agentID, in: agents)
    }

    struct SocketUpdateResult: Equatable, Sendable {
        let race: RaceComparison?
        let shouldReload: Bool
        let cancelsInFlightLoad: Bool
    }

    static func applySocketUpdate(
        _ update: RaceComparison,
        current: RaceComparison?,
        isLoading: Bool,
        isBusy: Bool,
        isUnsupported: Bool,
        hasProblem: Bool
    ) -> SocketUpdateResult {
        let isPartial = update.entries.isEmpty
        if let current {
            let merged = current.merging(update)
            let changed = merged != current
            let shouldReload = isPartial && changed && !isLoading && !isBusy && !isUnsupported
            return SocketUpdateResult(
                race: changed ? merged : current,
                shouldReload: shouldReload,
                cancelsInFlightLoad: !isPartial && changed && !isBusy
            )
        }
        guard !isPartial else {
            let shouldReload = !isLoading && !isUnsupported && !hasProblem
            return SocketUpdateResult(race: nil, shouldReload: shouldReload, cancelsInFlightLoad: false)
        }
        return SocketUpdateResult(race: update, shouldReload: false, cancelsInFlightLoad: !isBusy)
    }

    struct ReplyResult: Equatable, Sendable {
        let race: RaceComparison
        let shouldReload: Bool
    }

    static func resolveReply(_ reply: RaceComparison, live: RaceComparison?) -> ReplyResult {
        guard let live else { return ReplyResult(race: reply, shouldReload: false) }
        let merged = reply.merging(live)
        let keptChanged = live.keptSessionID.map { $0 != reply.keptSessionID } ?? false
        let recommendedChanged = live.recommendedSessionID.map { $0 != reply.recommendedSessionID } ?? false
        let shouldReload = live.entries.isEmpty && (keptChanged || recommendedChanged)
        return ReplyResult(race: merged, shouldReload: shouldReload)
    }
}

enum GroupViewState {
    static func isDraft(_ group: GroupSummary) -> Bool {
        group.state == "draft"
    }

    static func canStart(_ group: GroupSummary, isConnected: Bool) -> Bool {
        isDraft(group) && isConnected && !group.parts.isEmpty
    }

    static func canMerge(_ group: GroupSummary, isConnected: Bool) -> Bool {
        guard isConnected, !isDraft(group), group.state != "landed", group.state != "done" else {
            return false
        }
        let allMerged = !group.parts.isEmpty && group.parts.allSatisfy { $0.stage == "merged" }
        return group.workState == .ready || (group.state == "failed" && allMerged)
    }

    static func shouldApplySocketState(_ socketState: String, over currentState: String) -> Bool {
        if socketState.isEmpty { return false }
        if currentState == "landed" && socketState != "landed" { return false }
        if currentState != "draft" && socketState == "draft" { return false }
        return true
    }

    static func merge(_ base: GroupSummary, with update: GroupSummary) -> GroupSummary {
        if !update.state.isEmpty && !shouldApplySocketState(update.state, over: base.state) {
            return base
        }
        return base.merging(update)
    }

    struct SocketUpdateResult: Equatable, Sendable {
        let group: GroupSummary?
        let shouldReload: Bool
        let cancelsInFlightLoad: Bool
    }

    static func applySocketUpdate(
        _ update: GroupSummary,
        current: GroupSummary?,
        isLoading: Bool,
        isBusy: Bool,
        isUnsupported: Bool,
        hasProblem: Bool
    ) -> SocketUpdateResult {
        let isPartial = update.parts.isEmpty
        if let current {
            let merged = merge(current, with: update)
            let changed = merged != current
            let shouldReload = isPartial && changed && !isLoading && !isBusy && !isUnsupported
            return SocketUpdateResult(
                group: changed ? merged : current,
                shouldReload: shouldReload,
                cancelsInFlightLoad: !isPartial && changed && !isBusy
            )
        }
        guard !isPartial else {
            let shouldReload = !isLoading && !isUnsupported && !hasProblem
            return SocketUpdateResult(group: nil, shouldReload: shouldReload, cancelsInFlightLoad: false)
        }
        return SocketUpdateResult(group: update, shouldReload: false, cancelsInFlightLoad: !isBusy)
    }

    struct ReplyResult: Equatable, Sendable {
        let group: GroupSummary
        let shouldReload: Bool
    }

    static func resolveReply(_ reply: GroupSummary, live: GroupSummary?) -> ReplyResult {
        guard let live else { return ReplyResult(group: reply, shouldReload: false) }
        let merged = merge(reply, with: live)
        let appliedLiveState = shouldApplySocketState(live.state, over: reply.state)
        let shouldReload = live.parts.isEmpty && appliedLiveState && (
            live.state != reply.state || (!live.line.isEmpty && live.line != reply.line)
        )
        return ReplyResult(group: merged, shouldReload: shouldReload)
    }

    static func canSplitPlan(
        isWorkersSupported: Bool,
        hasGroup: Bool,
        planStepCount: Int,
        isGitRepo: Bool?
    ) -> Bool {
        isWorkersSupported && !hasGroup && planStepCount >= 2 && isGitRepo == true
    }

    static func inferredIsGitRepo(changesIsGitRepo: Bool?, isInCopy: Bool, hasMain: Bool) -> Bool? {
        if let changesIsGitRepo { return changesIsGitRepo }
        if isInCopy || hasMain { return true }
        return nil
    }

    static func dependencyTitles(for part: GroupSummary.Part, in parts: [GroupSummary.Part]) -> [String] {
        let byID = Dictionary(parts.map { ($0.id, $0.title) }, uniquingKeysWith: { first, _ in first })
        return part.after.map { id in
            if let title = byID[id], !title.isEmpty { return title }
            return id
        }
    }
}

enum WorkersNavAction: Equatable, Sendable {
    enum TakePlan: Equatable, Sendable {
        case open(WorkersNavAction)
        case blocked
        case passthrough
    }

    case race(String)
    case group(String)
    case splitPlan

    static func takePlan(for action: Work.Action?, work: Work?) -> TakePlan {
        switch action {
        case .keepRace?, .removeLoser?:
            guard let id = work?.race?.id, !id.isEmpty else { return .blocked }
            return .open(.race(id))
        case .startGroup?, .landGroup?:
            guard let id = work?.group?.id, !id.isEmpty else { return .blocked }
            return .open(.group(id))
        case .splitPlan?:
            return .open(.splitPlan)
        default:
            return .passthrough
        }
    }

    static func route(for action: Work.Action?, work: Work?) -> WorkersNavAction? {
        if case let .open(navAction) = takePlan(for: action, work: work) {
            return navAction
        }
        return nil
    }
}

// MARK: - Temporary piece 6c decisions (move to shared/Models/RulesWork.swift when writable)

/// View-independent iPhone Rules entry, routing, file-path, and fallback decisions.
enum RulesPhoneEntry {
    struct SupportState: Equatable, Sendable {
        var overview: RulesOverviewResponse?
        var isSupported = false
        var hasChecked = false

        var shouldPoll: Bool { isSupported || !hasChecked }

        var summary: String? {
            RulesPhoneEntry.homeSummary(isSupported: isSupported, overview: overview)
        }

        mutating func apply(_ result: RulesOverviewResult) {
            hasChecked = true
            if result.isSupported, let overview = result.overview {
                self.overview = overview
                isSupported = true
            } else {
                overview = nil
                isSupported = false
            }
        }

        mutating func takeOverview(_ overview: RulesOverviewResponse) {
            self.overview = overview
            isSupported = true
            hasChecked = true
        }

        mutating func markUnsupported() {
            overview = nil
            isSupported = false
            hasChecked = true
        }

        mutating func markDisconnectedForReconnect() {
            // Reset so the next poll retries even if an earlier transient error occurred before check finished.
            hasChecked = false
        }

        mutating func reset() {
            overview = nil
            isSupported = false
            hasChecked = false
        }
    }

    static var approvalFaceReason: String { NotificationCopy.faceReason }
    static var approvalNoPasscode: String { NotificationCopy.noPasscode }
    static let approvalCachesResult = false

    /// Builds the non-cached Face ID gate used for `external_once`, `unknown`, and `uncertain` rule approvals.
    @MainActor
    static func makeApprovalAuthGate(
        canEvaluate: @escaping () -> Bool,
        evaluate: @escaping (String) async -> Bool
    ) -> FaceCheckGate {
        FaceCheckGate(
            reason: approvalFaceReason,
            noPasscodeMessage: approvalNoPasscode,
            cachesResult: approvalCachesResult,
            canEvaluate: canEvaluate,
            evaluate: evaluate
        )
    }

    static func shouldReloadDetail(wasInBackground: Bool, isOnTop: Bool, isBusy: Bool) -> Bool {
        wasInBackground && isOnTop && !isBusy
    }

    static func isOfflineReadOnly(isConnected: Bool, hasConnectionIssue: Bool) -> Bool {
        !isConnected && hasConnectionIssue
    }

    static func canCreateRule(projectPath: String) -> Bool {
        !projectPath.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    static func hasItems(in overview: RulesOverviewResponse?) -> Bool {
        guard let overview else { return false }
        return !overview.rules.isEmpty || !overview.waiting.isEmpty || !overview.suggestions.isEmpty
    }

    static func showsInEmptyHome(isSupported: Bool, overview: RulesOverviewResponse?) -> Bool {
        isSupported && hasItems(in: overview)
    }

    static func showsInOfflineHome(overview: RulesOverviewResponse?) -> Bool {
        hasItems(in: overview)
    }

    /// Resolves a project path only when matching rules all belong to one project; never guesses across slugs.
    static func uniqueProjectPath(forFilePath rawFilePath: String, in rules: [RuleSummary]) -> String? {
        let raw = rawFilePath.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else { return nil }
        let projects = Set(
            rules
                .filter { $0.filePath.trimmingCharacters(in: .whitespacesAndNewlines) == raw }
                .map { $0.projectPath.trimmingCharacters(in: .whitespacesAndNewlines) }
                .filter { !$0.isEmpty }
        )
        guard projects.count == 1 else { return nil }
        return projects.first
    }

    enum SuggestionTap: Equatable, Sendable {
        case openDraft(sentence: String, projectPath: String)
        case showMacOnlySheet
    }

    enum WaitingCancelAction: Equatable, Sendable {
        case cancelStep(
            ruleID: String,
            stepRunID: String,
            effect: RuleStepEffect,
            isUncertain: Bool,
            payloadSHA256: String?
        )
        case openDetail(ruleID: String)
    }

    /// Returns `nil` when rules are unsupported (404/405) or not yet loaded so `HomeScreen` hides the row.
    static func homeSummary(isSupported: Bool, overview: RulesOverviewResponse?) -> String? {
        guard isSupported, let overview else { return nil }
        return RulesOverview.make(response: overview, device: .phone).summaryLine
    }

    /// Converts a helper-returned rule file path into a safe project-relative path for `/api/files/open`.
    static func relativeFilePath(_ rawFilePath: String, projectPath: String) -> String? {
        let raw = rawFilePath.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else { return nil }
        var base = projectPath.trimmingCharacters(in: .whitespacesAndNewlines)
        while base.count > 1 && base.hasSuffix("/") {
            base.removeLast()
        }
        let candidate: String
        if !base.isEmpty && base != "/" && raw.hasPrefix(base + "/") {
            candidate = String(raw.dropFirst(base.count + 1))
        } else if base == "/" && raw.hasPrefix("/") {
            candidate = String(raw.dropFirst())
        } else {
            candidate = raw
        }
        guard !candidate.isEmpty,
              !candidate.hasPrefix("/"),
              !candidate.contains("\\"),
              !candidate.split(separator: "/", omittingEmptySubsequences: false).contains(where: {
                  $0.isEmpty || $0 == "." || $0 == ".."
              }) else {
            return nil
        }
        return candidate
    }

    static func initialProjectPath(
        explicit: String?,
        projectPaths: [String],
        fallbackSessionProjectPaths: [String]
    ) -> String? {
        let candidates = [explicit ?? ""] + projectPaths + fallbackSessionProjectPaths
        for candidate in candidates {
            let trimmed = candidate.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { return trimmed }
        }
        return nil
    }

    /// Rule suggestions prefill the draft editor; `AGENTS.md`/`CLAUDE.md` stay Mac-only on iPhone.
    static func suggestionTap(for suggestion: RuleSuggestion) -> SuggestionTap {
        if suggestion.target == .rule {
            return .openDraft(sentence: suggestion.sentence, projectPath: suggestion.projectPath)
        }
        return .showMacOnlySheet
    }

    static func waitingCancelAction(for item: RuleWaitingItem) -> WaitingCancelAction {
        let ruleID = item.ruleID.trimmingCharacters(in: .whitespacesAndNewlines)
        if let stepRunID = item.stepRunID?.trimmingCharacters(in: .whitespacesAndNewlines),
           !ruleID.isEmpty,
           !stepRunID.isEmpty {
            return .cancelStep(
                ruleID: ruleID,
                stepRunID: stepRunID,
                effect: item.effect,
                isUncertain: item.kind == .uncertain,
                payloadSHA256: item.payloadSHA256
            )
        }
        return .openDetail(ruleID: ruleID)
    }
}

// MARK: - iPhone terminal, actions, setup, and space decisions

/// Availability of `/api/terminals` discovered from the paired Mac helper.
enum TerminalRouteSupport: Equatable, Sendable {
    case unknown
    case supported
    case phoneNotAllowed(String)
    case unsupported
    case unavailable

    /// True only once the helper confirms terminal routes exist (allowed or gated by `allow_terminal`).
    var showsEntry: Bool {
        switch self {
        case .supported, .phoneNotAllowed:
            return true
        case .unknown, .unsupported, .unavailable:
            return false
        }
    }

    var isUnsupported: Bool {
        self == .unsupported
    }

    var phoneNotAllowedMessage: String? {
        guard case let .phoneNotAllowed(reason) = self else { return nil }
        return reason.isEmpty ? Copy.Terminal.phoneOff : reason
    }

    /// Maps an error from terminal HTTP or socket calls without turning resource 404s or 403s into older-helper 404s.
    static func classify(_ error: Error) -> TerminalRouteSupport {
        if let apiError = error as? APIError {
            if apiError.isMissingRoute { return .unsupported }
            if case let .forbidden(reason) = apiError {
                return .phoneNotAllowed(reason.isEmpty ? Copy.Terminal.phoneOff : reason)
            }
        }
        return .unavailable
    }

    enum SlashTermOutcome: Equatable, Sendable {
        case open
        case showUpdateMac
        case probeFirst
    }

    var slashTermOutcome: SlashTermOutcome {
        switch self {
        case .supported, .phoneNotAllowed:
            return .open
        case .unsupported:
            return .showUpdateMac
        case .unknown, .unavailable:
            return .probeFirst
        }
    }
}

/// View-independent screen mode for `TerminalScreen`.
enum TerminalScreenPhase: Equatable, Sendable {
    case loading
    case unsupported
    case phoneNotAllowed(String)
    case offlineUncached
    case empty
    case ready
}

/// View-independent state rules for `TerminalScreen`.
struct TerminalScreenState: Equatable, Sendable {
    var support: TerminalRouteSupport = .unknown
    var tabs = TerminalTabs()
    var hasLoadedList = false
    var isCreatingTab = false
    var isLoadingSavedLog = false
    var closingTabID: String?
    var isPreparingExcerpt = false
    var isDisconnected = false
    var problem: String?
    var selection: String?

    var phase: TerminalScreenPhase {
        switch support {
        case .unsupported:
            return .unsupported
        case let .phoneNotAllowed(reason):
            return .phoneNotAllowed(reason.isEmpty ? Copy.Terminal.phoneOff : reason)
        case .unknown, .supported, .unavailable:
            break
        }
        if !hasLoadedList {
            return isDisconnected ? .offlineUncached : .loading
        }
        if tabs.tabs.isEmpty {
            return isDisconnected ? .offlineUncached : .empty
        }
        return .ready
    }

    var selectedTab: TerminalTab? {
        tabs.selectedTab
    }

    var showsKeyBar: Bool {
        phase == .ready && selectedTab != nil
    }

    var isInputEnabled: Bool {
        guard phase == .ready, !isDisconnected, let tab = selectedTab else { return false }
        return tab.isLive
    }

    var canAskAbout: Bool {
        phase == .ready && selectedTab != nil && !isPreparingExcerpt && !isDisconnected
    }

    var canCreateTab: Bool {
        guard phase == .ready || phase == .empty else { return false }
        return !isDisconnected && !isCreatingTab && tabs.canOpenNewTab
    }

    var showsEndedBanner: Bool {
        phase == .ready && !isDisconnected && selectedTab?.isEnded == true
    }

    var showsDisconnectedBanner: Bool {
        phase == .ready && isDisconnected
    }

    var disconnectedBannerMessage: String? {
        guard showsDisconnectedBanner else { return nil }
        let trimmed = problem?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return trimmed.isEmpty ? Copy.Terminal.disconnected : trimmed
    }

    var showsProblemBanner: Bool {
        phase == .ready && !isDisconnected && (problem?.isEmpty == false)
    }

    func shouldKeepLiveConnection(
        for tabID: String,
        connectedTabID: String?,
        hasActiveSocket: Bool
    ) -> Bool {
        !isDisconnected && hasActiveSocket && connectedTabID == tabID
    }

    static func disconnectsOnSocketState(_ socketState: TerminalSocket.State) -> Bool {
        switch socketState {
        case .exited, .phoneNotAllowed, .unavailable, .failed, .disconnected:
            return true
        case .connecting, .connected:
            return false
        }
    }

    mutating func applyList(_ newTabs: [TerminalTab], preferredTabID: String? = nil) {
        support = .supported
        hasLoadedList = true
        isDisconnected = false
        problem = nil
        tabs.replace(with: newTabs)
        if let preferredTabID, newTabs.contains(where: { $0.id == preferredTabID }) {
            tabs.select(id: preferredTabID)
        }
    }

    mutating func applyUnsupported() {
        support = .unsupported
        problem = nil
        selection = nil
    }

    mutating func applyPhoneNotAllowed(_ reason: String) {
        let message = reason.isEmpty ? Copy.Terminal.phoneOff : reason
        support = .phoneNotAllowed(message)
        problem = nil
        selection = nil
    }

    mutating func applyDisconnected(message: String? = nil) {
        isDisconnected = true
        if let message, !message.isEmpty {
            problem = message
        }
    }

    /// Selects the right outcome when closing a tab chip. Live tabs require confirmation.
    func needsCloseConfirmation(tabID: String) -> Bool {
        !isDisconnected && tabs.needsCloseConfirmation(id: tabID)
    }
}

/// Keeps bounded per-tab scrollback bytes trimmed on UTF-8 lead-byte boundaries.
struct TerminalOutputBuffer: Equatable, Sendable {
    let maxBytes: Int
    private(set) var offsets: [String: Int] = [:]
    private(set) var byTabID: [String: Data] = [:]

    init(maxBytes: Int = TerminalANSI.maxDisplayBytes) {
        self.maxBytes = max(1, maxBytes)
    }

    func data(for id: String) -> Data {
        byTabID[id] ?? Data()
    }

    mutating func set(_ data: Data, for id: String) {
        let kept = Self.trimmed(data, maxBytes: maxBytes)
        offsets[id] = data.count - kept.count
        byTabID[id] = kept
    }

    mutating func append(_ chunk: Data, for id: String) {
        guard !chunk.isEmpty else { return }
        var combined = byTabID[id] ?? Data()
        combined.append(chunk)
        let kept = Self.trimmed(combined, maxBytes: maxBytes)
        offsets[id, default: 0] += combined.count - kept.count
        byTabID[id] = kept
    }

    mutating func remove(id: String) {
        offsets.removeValue(forKey: id)
        byTabID.removeValue(forKey: id)
    }

    mutating func clear() {
        offsets = [:]
        byTabID = [:]
    }

    static func trimmed(_ data: Data, maxBytes: Int) -> Data {
        guard maxBytes > 0 else { return Data() }
        guard data.count > maxBytes else { return data }
        var start = data.endIndex - maxBytes
        while start < data.endIndex, (data[start] & 0xc0) == 0x80 {
            start += 1
        }
        return Data(data[start..<data.endIndex])
    }
}

/// Applies sticky `Ctrl`/`Alt` modifiers from `TerminalKeyBarModel` to software keyboard input.
enum TerminalInputBridge {
    static func encode(_ raw: Data, keyBar: inout TerminalKeyBarModel) -> Data {
        guard !raw.isEmpty else { return Data() }
        guard keyBar.ctrlArmed || keyBar.altArmed else { return raw }
        guard let text = String(data: raw, encoding: .utf8), !text.isEmpty else {
            keyBar.resetModifiers()
            return raw
        }
        return keyBar.applyModifiers(to: text)
    }
}

/// View-free matching and slug resolution for built-in commands, `/term`, project actions, and skills.
enum ComposerSlashModel {
    struct CommandEntry: Equatable, Sendable {
        let word: String
        let note: String
    }

    struct ActionEntry: Equatable, Identifiable, Sendable {
        let word: String
        let note: String
        let action: ProjectAction

        var id: String { action.id }
    }

    enum Item: Equatable, Identifiable, Sendable {
        case command(word: String, note: String)
        case action(ActionEntry)
        case skill(ToolSkill)

        var id: String {
            switch self {
            case let .command(word, _): return "cmd:\(word)"
            case let .action(entry): return "action:\(entry.id)"
            case let .skill(skill): return "skill:\(skill.id)"
            }
        }

        var word: String {
            switch self {
            case let .command(word, _): return word
            case let .action(entry): return entry.word
            case let .skill(skill): return "/\(skill.name)"
            }
        }

        var note: String {
            switch self {
            case let .command(_, note): return note
            case let .action(entry): return entry.note
            case let .skill(skill):
                let trimmed = skill.description.trimmingCharacters(in: .whitespacesAndNewlines)
                return trimmed.isEmpty ? skill.source.label : trimmed
            }
        }
    }

    static func slug(from raw: String, fallback: String = "action") -> String {
        let lowered = raw.lowercased()
        var out = ""
        var lastWasDash = false
        for scalar in lowered.unicodeScalars {
            let isAlnum = (scalar.value >= 0x30 && scalar.value <= 0x39)
                || (scalar.value >= 0x61 && scalar.value <= 0x7a)
            if isAlnum {
                out.unicodeScalars.append(scalar)
                lastWasDash = false
            } else if !out.isEmpty, !lastWasDash {
                out.append("-")
                lastWasDash = true
            }
        }
        while out.hasSuffix("-") {
            out.removeLast()
        }
        if !out.isEmpty { return out }
        if raw != fallback { return slug(from: fallback, fallback: "action") }
        return "action"
    }

    static func actionNote(for action: ProjectAction) -> String {
        var parts = [action.name]
        if let url = action.safePreviewURL {
            parts.append(url.absoluteString)
        } else if !action.command.isEmpty && !action.requiresTrustConfirmation() {
            parts.append(action.command)
        }
        if action.requiresTrustConfirmation() {
            parts.append(Copy.Actions.needsApproval)
        }
        return parts.joined(separator: ", ")
    }

    static func activeSkillWords(from skills: [ToolSkill]) -> Set<String> {
        Set(skills.filter(\.isActive).map { "/\($0.name.lowercased())" })
    }

    static func actionEntries(
        from actions: [ProjectAction],
        reservedWords: Set<String>,
        skills: [ToolSkill] = []
    ) -> [ActionEntry] {
        var used = Set(reservedWords.map { $0.lowercased() }).union(activeSkillWords(from: skills))
        var entries: [ActionEntry] = []
        for action in actions {
            let base = slug(from: action.name, fallback: action.id)
            var candidate = "/\(base)"
            var suffix = 2
            while used.contains(candidate) {
                candidate = "/\(base)-\(suffix)"
                suffix += 1
            }
            used.insert(candidate)
            entries.append(ActionEntry(word: candidate, note: actionNote(for: action), action: action))
        }
        return entries
    }

    /// Matches commands, actions, and active skills while typing the first `/` token.
    /// Trailing whitespace closes the picker.
    static func matching(
        _ draft: String,
        commands: [CommandEntry],
        reservedCommandWords: Set<String>,
        actions: [ProjectAction],
        skills: [ToolSkill]
    ) -> [Item] {
        let trimmed = draft.drop(while: \.isWhitespace)
        guard trimmed.hasPrefix("/") else { return [] }
        guard !trimmed.contains(where: \.isWhitespace) else { return [] }
        let word = trimmed.lowercased()
        let needle = word.dropFirst()

        let matchedCommands = commands
            .filter { $0.word.lowercased().hasPrefix(word) }
            .map { Item.command(word: $0.word, note: $0.note) }

        let allActions = actionEntries(from: actions, reservedWords: reservedCommandWords, skills: skills)
        let matchedActions = allActions
            .filter { $0.word.hasPrefix(word) }
            .map(Item.action)

        var seenSkills: Set<String> = []
        let matchedSkills = ToolsList.sortSkills(skills.filter(\.isActive)).filter { skill in
            let lowered = skill.name.lowercased()
            guard seenSkills.insert(lowered).inserted else { return false }
            return needle.isEmpty || lowered.hasPrefix(needle)
        }.map(Item.skill)

        return matchedCommands + matchedActions + matchedSkills
    }

    static func submittedAction(
        for typed: String,
        actions: [ProjectAction],
        reservedCommandWords: Set<String>,
        skills: [ToolSkill] = []
    ) -> ProjectAction? {
        let parts = typed.split(whereSeparator: \.isWhitespace)
        guard parts.count == 1 else { return nil }
        let first = parts[0].lowercased()
        guard first.hasPrefix("/") else { return nil }
        let blocked = Set(reservedCommandWords.map { $0.lowercased() }).union(activeSkillWords(from: skills))
        guard !blocked.contains(first) else { return nil }
        return actionEntries(from: actions, reservedWords: reservedCommandWords, skills: skills)
            .first(where: { $0.word == first })?
            .action
    }
}

/// Trust check performed before running a project action from `Composer` or `ProjectScreen`.
enum ActionRunDecision: Equatable, Sendable {
    case runDirectly
    case confirm(trustHash: String)
    case blockedMissingHash

    static func evaluate(_ action: ProjectAction, approvedHash: String? = nil) -> ActionRunDecision {
        switch action.trustGate(approvedHash: approvedHash) {
        case .runDirectly:
            return .runDirectly
        case let .confirm(trustHash):
            return .confirm(trustHash: trustHash)
        case .missingHash:
            return .blockedMissingHash
        }
    }
}

/// Interprets `POST /api/project/actions/{id}/run` results for `/` runs in `Composer`.
enum ActionRunOutcome: Equatable, Sendable {
    case succeeded(notice: String?)
    case failed(message: String)

    static func evaluate(_ response: ProjectActionRunResponse) -> ActionRunOutcome {
        let line = response.line.trimmingCharacters(in: .whitespacesAndNewlines)
        if let exitCode = response.exitCode, exitCode != 0 {
            return .failed(message: line.isEmpty ? Copy.Actions.exited(code: exitCode) : line)
        }
        return .succeeded(notice: line.isEmpty ? nil : line)
    }
}

/// Tabs offered inside `ProjectScreen` when actions or disk-space routes exist on the helper.
enum ProjectScreenTab: String, Equatable, Hashable, CaseIterable, Sendable {
    case overview
    case actions
    case space

    static func available(actionsSupported: Bool, spaceSupported: Bool) -> [ProjectScreenTab] {
        var tabs: [ProjectScreenTab] = [.overview]
        if actionsSupported { tabs.append(.actions) }
        if spaceSupported { tabs.append(.space) }
        return tabs
    }

    static func resolved(
        current: ProjectScreenTab,
        actionsSupported: Bool,
        spaceSupported: Bool
    ) -> ProjectScreenTab {
        let tabs = available(actionsSupported: actionsSupported, spaceSupported: spaceSupported)
        return tabs.contains(current) ? current : .overview
    }

    var title: String {
        switch self {
        case .overview: return Copy.Project.overviewTab
        case .actions: return Copy.Actions.title
        case .space: return Copy.Space.title
        }
    }
}

/// View-independent state rules for project actions and disk space on iPhone.
struct ProjectActionsSpaceState: Equatable, Sendable {
    var actionsResponse: ProjectActionsResponse?
    var actionsSupported = false
    var hasCheckedActions = false
    var isLoadingActions = false
    var actionsProblem: String?
    var startingIDs: Set<String> = []
    var stoppingIDs: Set<String> = []
    var forceStopIDs: Set<String> = []
    var actionNotices: [String: String] = [:]

    var space: ProjectSpace?
    var spaceSupported = false
    var hasCheckedSpace = false
    var isMeasuringSpace = false
    var isClearingSpace = false
    var spaceProblem: String?

    var showsActionsTab: Bool {
        actionsSupported || actionsProblem != nil
    }

    var showsSpaceTab: Bool {
        spaceSupported || spaceProblem != nil
    }

    var availableTabs: [ProjectScreenTab] {
        ProjectScreenTab.available(actionsSupported: showsActionsTab, spaceSupported: showsSpaceTab)
    }

    var showsTabBar: Bool {
        availableTabs.count > 1
    }

    var needsRetryOnRefresh: Bool {
        actionsProblem != nil || spaceProblem != nil
    }

    var shouldKeepAcrossReconnect: Bool {
        actionsSupported
            || spaceSupported
            || !hasCheckedActions
            || !hasCheckedSpace
            || actionsProblem != nil
            || spaceProblem != nil
            || isLoadingActions
            || isMeasuringSpace
            || isClearingSpace
            || !startingIDs.isEmpty
            || !stoppingIDs.isEmpty
            || !forceStopIDs.isEmpty
    }

    mutating func applyActionsResult(_ result: ProjectActionsResult) {
        hasCheckedActions = true
        if result.isSupported {
            actionsSupported = true
            actionsResponse = result.response
            actionsProblem = nil
            let runningIDs = Set((result.response?.actions ?? []).filter(\.isRunning).map(\.id))
            forceStopIDs = forceStopIDs.intersection(runningIDs)
        } else {
            actionsSupported = false
            actionsResponse = nil
            actionsProblem = nil
            forceStopIDs = []
        }
    }

    mutating func applyActionsError(message: String) {
        hasCheckedActions = true
        actionsProblem = message
    }

    mutating func applySpaceResult(_ result: ProjectSpaceResult) {
        hasCheckedSpace = true
        if result.isSupported {
            spaceSupported = true
            space = result.space
            spaceProblem = nil
        } else {
            spaceSupported = false
            space = nil
            spaceProblem = nil
        }
    }

    mutating func applySpaceError(message: String) {
        hasCheckedSpace = true
        spaceProblem = message
    }

    mutating func applyStopResult(actionID: String, stopped: StoppedProgram) {
        actionNotices[actionID] = stopped.line
        actionsProblem = nil
        if stopped.hasEnded {
            forceStopIDs.remove(actionID)
        } else {
            forceStopIDs.insert(actionID)
        }
    }

    mutating func resetUnsupportedFlags() {
        if actionsResponse == nil { actionsSupported = false }
        if space == nil { spaceSupported = false }
    }
}

/// Pure helper keeping setup retries from auto-approving untrusted hashes.
enum SetupRetryDecision {
    static func requestBody() -> SetupRetryRequest {
        SetupRetryRequest(trustHashes: nil)
    }
}

// MARK: - View-free iPhone imports and trackers decisions

/// Route availability, offline fallbacks, and row copy for iPhone imports and read-only trackers.
enum MovingInPhoneEntry {
    struct ImportsSupportState: Equatable, Sendable {
        var snapshot: ImportsSnapshot?
        var isSupported = false
        var hasChecked = false

        var hasCachedItems: Bool {
            guard let snapshot else { return false }
            return !snapshot.items.isEmpty
        }

        mutating func apply(_ result: ImportsSnapshotResult) {
            hasChecked = true
            if result.isSupported {
                isSupported = true
                if let snapshot = result.snapshot {
                    self.snapshot = snapshot
                }
            } else {
                snapshot = nil
                isSupported = false
            }
        }

        mutating func takeSnapshot(_ snapshot: ImportsSnapshot) {
            self.snapshot = snapshot
            isSupported = true
            hasChecked = true
        }

        mutating func markUnsupported() {
            snapshot = nil
            isSupported = false
            hasChecked = true
        }

        mutating func markDisconnectedForReconnect() {
            hasChecked = false
        }

        mutating func reset() {
            snapshot = nil
            isSupported = false
            hasChecked = false
        }
    }

    struct TrackersSupportState: Equatable, Sendable {
        var snapshot: HostsSnapshot?
        var isSupported = false
        var hasChecked = false

        var hasCachedAdapters: Bool {
            guard let snapshot else { return false }
            return !snapshot.hosts.isEmpty
        }

        mutating func apply(_ result: HostsSnapshotResult) {
            hasChecked = true
            if result.isSupported {
                isSupported = true
                if let snapshot = result.snapshot {
                    self.snapshot = snapshot
                }
            } else {
                snapshot = nil
                isSupported = false
            }
        }

        mutating func takeSnapshot(_ snapshot: HostsSnapshot) {
            self.snapshot = snapshot
            isSupported = true
            hasChecked = true
        }

        mutating func markUnsupported() {
            snapshot = nil
            isSupported = false
            hasChecked = true
        }

        mutating func markDisconnectedForReconnect() {
            hasChecked = false
        }

        mutating func reset() {
            snapshot = nil
            isSupported = false
            hasChecked = false
        }
    }

    enum ImportScreenMode: Equatable, Sendable {
        case unsupported
        case outOfReach
        case loading
        case failed
        case scanning
        case empty
        case noMatch
        case ready
    }

    enum TrackersScreenMode: Equatable, Sendable {
        case unsupported
        case outOfReach
        case loading
        case failed
        case empty
        case noMatch
        case ready
    }

    static func isOfflineReadOnly(isConnected: Bool, hasConnectionIssue: Bool) -> Bool {
        !isConnected && hasConnectionIssue
    }

    static func showsImportsEntry(support: ImportsSupportState, isOffline: Bool) -> Bool {
        if isOffline { return support.hasCachedItems }
        return support.isSupported
    }

    static func showsImportsInHome(support: ImportsSupportState, isOffline: Bool) -> Bool {
        if isOffline { return support.hasCachedItems }
        return support.isSupported && (support.hasCachedItems || (support.snapshot?.total ?? 0) > 0)
    }

    static func showsTrackersEntry(support: TrackersSupportState, isOffline: Bool) -> Bool {
        if isOffline { return support.hasCachedAdapters }
        return support.isSupported
    }

    static func importsRowNote(snapshot: ImportsSnapshot?) -> String? {
        guard let snapshot else { return nil }
        let count = max(snapshot.total, snapshot.items.count)
        return count > 0 ? Copy.MovingIn.importRowCount(count) : Copy.MovingIn.importRowNotScanned
    }

    static func trackersRowNote(snapshot: HostsSnapshot?) -> String? {
        guard let snapshot else { return nil }
        let ranked = TrackerListModel(adapters: snapshot.hosts).filteredAdapters
        guard !ranked.isEmpty else { return Copy.MovingIn.trackersNoneConnected }
        let parts = ranked.prefix(2).map { adapter -> String in
            switch adapter.authState {
            case .error:
                return Copy.MovingIn.trackersRowProblem(adapter.name)
            case .waiting:
                return "\(adapter.name) \(Copy.MovingIn.trackersWaitingSignIn.lowercased())"
            case .signedIn:
                return Copy.MovingIn.trackersRowReady(adapter.name)
            case .signedOut, .unavailable:
                return Copy.MovingIn.trackersRowNotSignedIn(adapter.name)
            case .unknown:
                return adapter.isConnected
                    ? Copy.MovingIn.trackersRowReady(adapter.name)
                    : Copy.MovingIn.trackersRowNotSignedIn(adapter.name)
            }
        }
        if ranked.count > 2 {
            return (parts + [CountWords.more(ranked.count - 2)]).joined(separator: ", ")
        }
        return parts.joined(separator: ", ")
    }

    static func importScreenMode(
        isSupported: Bool,
        hasChecked: Bool,
        isOffline: Bool,
        hasLoaded: Bool,
        isLoading: Bool,
        loadFailed: Bool,
        list: ImportListModel,
        isFiltering: Bool? = nil
    ) -> ImportScreenMode {
        if hasChecked && !isSupported { return .unsupported }
        if isOffline && list.items.isEmpty { return .outOfReach }
        if !hasLoaded && !loadFailed && list.items.isEmpty { return .loading }
        if !hasLoaded && loadFailed && list.items.isEmpty { return .failed }
        if list.items.isEmpty && (isFiltering ?? list.isFiltering) { return .noMatch }
        switch list.state(isReachable: !isOffline) {
        case .unreachable: return .outOfReach
        case .scanning: return .scanning
        case .empty: return .empty
        case .noMatch: return .noMatch
        case .ready: return .ready
        }
    }

    static func importRowSubtitle(_ item: ImportedConversation, now: Date = Date()) -> String {
        if item.isAlreadyImported { return Copy.MovingIn.importAlreadyImported }
        var parts = [item.sourceDisplayName]
        if let rawDate = item.updatedAt {
            let short = TimestampFormatter.short(rawDate, now: now)
            if !short.isEmpty { parts.append(short) }
        }
        if item.messageCount > 0 {
            parts.append(Copy.MovingIn.importMessageCount(item.messageCount))
        }
        if !item.canNativeResume {
            parts.append(Copy.MovingIn.importSummaryOnly.lowercased())
        }
        return parts.joined(separator: ", ")
    }

    static func canStartWithSummary(item: ImportedConversation?, fileMissingID: String?) -> Bool {
        guard let item, fileMissingID == item.id else { return false }
        return !item.summary.isEmpty
    }

    static func importFooterActionTitle(for item: ImportedConversation?, fileMissingID: String?) -> String {
        guard let item else { return Copy.MovingIn.importContinue }
        if canStartWithSummary(item: item, fileMissingID: fileMissingID) {
            return Copy.MovingIn.importStartWithSummary
        }
        return item.actionTitle
    }

    static func importFooterNote(for item: ImportedConversation?, fileMissingID: String?) -> String? {
        guard let item else { return nil }
        if fileMissingID == item.id {
            return item.summary.isEmpty
                ? Copy.MovingIn.importMissingFileNoSummary
                : Copy.MovingIn.importFooterSummary
        }
        return item.footerNote()
    }

    /// Returns a top banner only when the footer switches to summary fallback; otherwise the footer carries the error alone.
    static func importFileMissingBanner(for item: ImportedConversation, fileMissingID: String?) -> String? {
        guard fileMissingID == item.id, !item.summary.isEmpty else { return nil }
        return Copy.MovingIn.importFileMissing
    }

    /// View-free paging, server-search, and load-flag state for `ImportScreen`.
    struct ImportPageState: Equatable, Sendable {
        let pageSize: Int
        var list: ImportListModel
        var searchText = ""
        var sourceFilter: ImportSource?
        var serverQuery = ""
        var serverSource: ImportSource?
        var serverTotal = 0
        var serverHasMore = false
        var hasLoaded = false
        var isLoading = false
        var isLoadingMore = false
        var loadFailed = false
        private(set) var loadGeneration: UInt64 = 0

        init(pageSize: Int = 50) {
            let clamped = max(1, pageSize)
            self.pageSize = clamped
            self.list = ImportListModel(snapshot: ImportsSnapshot(), pageSize: clamped)
        }

        var trimmedSearch: String {
            searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        }

        var isFiltering: Bool {
            !trimmedSearch.isEmpty || sourceFilter != nil || !serverQuery.isEmpty || serverSource != nil
        }

        var displayTotal: Int {
            max(serverTotal, list.total, list.items.count)
        }

        var needsServerSearch: Bool {
            trimmedSearch != serverQuery || sourceFilter != serverSource || !hasLoaded
        }

        func showsShowMore(isOffline: Bool) -> Bool {
            if list.hasMoreLocal { return true }
            return !isOffline && serverHasMore && trimmedSearch == serverQuery && sourceFilter == serverSource
        }

        func mode(isSupported: Bool, hasChecked: Bool, isOffline: Bool) -> ImportScreenMode {
            MovingInPhoneEntry.importScreenMode(
                isSupported: isSupported,
                hasChecked: hasChecked,
                isOffline: isOffline,
                hasLoaded: hasLoaded,
                isLoading: isLoading,
                loadFailed: loadFailed,
                list: list,
                isFiltering: isFiltering
            )
        }

        mutating func seed(_ snapshot: ImportsSnapshot) {
            list = ImportListModel(snapshot: snapshot, query: "", sourceFilter: nil, pageSize: pageSize)
            serverQuery = ""
            serverSource = nil
            serverTotal = max(snapshot.total, list.items.count)
            serverHasMore = Self.nextHasMore(
                snapshot: snapshot,
                offset: 0,
                pageSize: pageSize,
                addedCount: list.items.count
            )
            hasLoaded = true
            loadFailed = false
        }

        /// Returns whether the selected item changed so the caller can clear per-row error state.
        @discardableResult
        mutating func updateSearch(_ value: String) -> Bool {
            let previousID = list.selectedID
            searchText = value
            list.setQuery(value)
            return list.selectedID != previousID
        }

        @discardableResult
        mutating func updateSource(_ filter: ImportSource?) -> Bool {
            let previousID = list.selectedID
            sourceFilter = filter
            list.setSourceFilter(filter)
            return list.selectedID != previousID
        }

        mutating func beginLoad(replacing: Bool) -> UInt64 {
            loadGeneration &+= 1
            isLoading = replacing
            isLoadingMore = !replacing
            if replacing {
                loadFailed = false
            }
            return loadGeneration
        }

        mutating func finishLoad(token: UInt64) {
            guard loadGeneration == token else { return }
            isLoading = false
            isLoadingMore = false
        }

        /// Applies a server page with empty local filters so FTS5 `excerpt`-only hits stay visible.
        mutating func applyPage(
            _ snapshot: ImportsSnapshot,
            replacing: Bool,
            query: String,
            source: ImportSource?,
            offset: Int
        ) {
            hasLoaded = true
            loadFailed = false
            let previousSelected = list.selectedID
            if replacing {
                list = ImportListModel(
                    snapshot: snapshot,
                    query: "",
                    sourceFilter: nil,
                    selectedID: previousSelected,
                    pageSize: pageSize
                )
                serverQuery = query
                serverSource = source
                serverTotal = max(snapshot.total, list.items.count)
                serverHasMore = Self.nextHasMore(
                    snapshot: snapshot,
                    offset: offset,
                    pageSize: pageSize,
                    addedCount: list.items.count
                )
            } else {
                let countBefore = list.items.count
                list.mergePage(snapshot, replacing: false, query: "", sourceFilter: .some(nil))
                let added = list.items.count - countBefore
                if !snapshot.items.isEmpty && added > 0 {
                    list.showMore()
                }
                serverTotal = max(snapshot.total, list.items.count)
                serverHasMore = Self.nextHasMore(
                    snapshot: snapshot,
                    offset: offset,
                    pageSize: pageSize,
                    addedCount: added
                )
            }
        }

        mutating func recordLoadFailure(replacing: Bool) {
            if replacing && list.items.isEmpty {
                loadFailed = true
            }
        }

        mutating func markContinued(importID: String, sessionID: String) {
            list.markContinued(importID: importID, sessionID: sessionID)
        }

        mutating func reset() {
            loadGeneration &+= 1
            list = ImportListModel(snapshot: ImportsSnapshot(), pageSize: pageSize)
            searchText = ""
            sourceFilter = nil
            serverQuery = ""
            serverSource = nil
            serverTotal = 0
            serverHasMore = false
            hasLoaded = false
            isLoading = false
            isLoadingMore = false
            loadFailed = false
        }

        private static func nextHasMore(
            snapshot: ImportsSnapshot,
            offset: Int,
            pageSize: Int,
            addedCount: Int
        ) -> Bool {
            if snapshot.items.isEmpty || addedCount <= 0 { return false }
            if let explicit = snapshot.explicitHasMore { return explicit }
            return snapshot.items.count >= pageSize && (offset + snapshot.items.count < snapshot.total)
        }
    }

    static func trackersScreenMode(
        isSupported: Bool,
        hasChecked: Bool,
        isOffline: Bool,
        hasLoaded: Bool,
        isLoading: Bool,
        loadFailed: Bool,
        adapters: [TrackerAdapter],
        filtered: [TrackerAdapter]
    ) -> TrackersScreenMode {
        if hasChecked && !isSupported { return .unsupported }
        if isOffline && adapters.isEmpty { return .outOfReach }
        if !hasLoaded && !loadFailed && adapters.isEmpty { return .loading }
        if !hasLoaded && loadFailed && adapters.isEmpty { return .failed }
        if adapters.isEmpty { return .empty }
        if filtered.isEmpty { return .noMatch }
        return .ready
    }

    static func trackerFilterTitle(_ filter: TrackerListModel.Filter) -> String {
        switch filter {
        case .all: return Copy.MovingIn.trackersFilterAll
        case .connected: return Copy.MovingIn.trackersFilterConnected
        case .issues: return Copy.MovingIn.trackersFilterIssues
        case .pullRequests: return Copy.MovingIn.trackersFilterPRs
        }
    }

    static func isSourceFileMissing(_ message: String) -> Bool {
        APIError.serverError(statusCode: 404, message: message).isImportFileMissing
    }
}

extension Copy {
    enum Language {
        static var title: String { tr("Language.title", "Language") } // words: draft
        static var system: String { tr("Language.system", "System default") } // words: draft
        static var note: String { tr("Language.note", "Changes apply right away on this computer. Replies from this computer use each device’s language.") } // words: draft
        static func automatic(_ name: String) -> String { tr("Language.automatic", "System default ({1})", "\(name)") } // words: draft
    }

    enum Screen {
        static var tabKey: String { tr("Screen.tabKey", "tab") } // words: draft
        static var nextPrompt: String { tr("Screen.nextPrompt", "Suggest the next message") } // words: draft
        static var nextPromptNote: String { tr("Screen.nextPromptNote", "Shows a suggestion above the message box. Nothing is sent automatically.") } // words: draft
        static var fixFailedPrompt: String { tr("Screen.fixFailedPrompt", "Fix the failed check") } // words: draft
        static var planPrompt: String { tr("Screen.planPrompt", "Continue with") } // words: draft
        static var questionPrompt: String { tr("Screen.questionPrompt", "Clarify this question") } // words: draft
        static func suggestedMessage(_ text: String) -> String { tr("Screen.suggestedMessage", "Suggestion: {1}. Puts it in the message box.", "\(text)") } // words: draft
        static var snippet: String { tr("Screen.snippet", "Snippet") } // words: draft
        static var saveSnippet: String { tr("Screen.saveSnippet", "Save as snippet") } // words: draft
        static var snippetName: String { tr("Screen.snippetName", "Name without spaces") } // words: draft
        static var removeSnippet: String { tr("Screen.removeSnippet", "Remove snippet?") } // words: draft
        static var widgetHold: String { tr("Screen.widgetHold", "1. Touch and hold an empty spot on your Home Screen.") } // words: draft
        static var widgetChoose: String { tr("Screen.widgetChoose", "2. Tap Edit, then Add Widget. Search for Hypergravity.") } // words: draft
        static var widgetAdd: String { tr("Screen.widgetAdd", "3. Choose a widget and size, then tap Add Widget.") } // words: draft
        static var showQuietSteps: String { tr("Screen.showQuietSteps", "Show steps") } // words: draft
        /// Where: below “No folder”. Longest: 70.
        static var ownFolder: String { tr("Screen.ownFolder", "Files go to a new folder inside Hypergravity in your home folder.") } // words: draft
        static var emptyFolder: String { tr("Screen.emptyFolder", "Uses Ask mode in a new empty folder on your computer.") } // words: draft
        static var withoutProject: String { tr("Screen.withoutProject", "No folder") } // words: draft
        static var retitle: String { tr("Screen.retitle", "Generate title again") } // words: draft
        static var quietSteps: String { tr("Screen.quietSteps", "Hide steps") } // words: draft
        static var sideHint: String { tr("Screen.sideHint", "Uses recent messages. The answer isn’t added to the conversation.") } // words: draft
        static var sideQuestion: String { tr("Screen.sideQuestion", "Side question") } // words: draft
        static var forkAfter: String { tr("Screen.forkAfter", "New session after this message") } // words: draft
        static var rewindBefore: String { tr("Screen.rewindBefore", "Go back before this message") } // words: draft
        static var rewindFiles: String { tr("Screen.rewindFiles", "Go back and restore files…") } // words: draft
        static func messageNumber(_ count: Int) -> String { tr("Screen.messageNumber", "Message {1}", CountWords.number(count)) } // words: draft
        static var extrasOnline: String { tr("Screen.extrasOnline", "Send recordings, pins, or interruptions once connected.") } // words: draft
        static var outboxUpdate: String { tr("Screen.outboxUpdate", "Update Hypergravity on your computer and connect before sending offline.") } // words: draft
        static var outboxRefused: String { tr("Screen.outboxRefused", "Couldn’t save this message. Check for secrets and free disk space.") } // words: draft
        static func outboxCount(_ count: Int) -> String { tr("Screen.outboxCount", "{1} waiting for your computer", CountWords.number(count)) } // words: draft
        static var outboxWaiting: String { tr("Screen.outboxWaiting", "Waiting for your computer") } // words: draft
        static var outboxChecking: String { tr("Screen.outboxChecking", "Checking whether your computer received this") } // words: draft
        static var outboxOld: String { tr("Screen.outboxOld", "Over an hour has passed. Review before sending.") } // words: draft
        static var outboxChanged: String { tr("Screen.outboxChanged", "This conversation changed. Review before sending.") } // words: draft
        static var outboxGone: String { tr("Screen.outboxGone", "This session is no longer available. You can still copy your message.") } // words: draft
        static var outboxBlocked: String { tr("Screen.outboxBlocked", "Couldn’t send. Check the message and try again.") } // words: draft
        static var outboxKeys: String { tr("Screen.outboxKeys", "Remove any secrets before saving.") } // words: draft
        static var outboxStorage: String { tr("Screen.outboxStorage", "Couldn’t save this change. Check free disk space.") } // words: draft
        static var extraFolders: String { tr("Screen.extraFolders", "Extra folders for new copies") } // words: draft
        static var extraFolderHint: String { tr("Screen.extraFolderHint", "One ignored folder per line. Include only dependencies or build results.") } // words: draft
        static var ignoredFolders: String { tr("Screen.ignoredFolders", "Ignored folders") } // words: draft
        static var oneMessage: String { tr("Screen.oneMessage", "Only this message") } // words: draft
        static var workerGone: String { tr("Screen.workerGone", "This agent or model is unavailable. Check Hypergravity on your computer and try again.") } // words: draft
        static func unresolvedNotes(_ count: Int) -> String {
            trPlural("Screen.unresolvedNotes", count, "{1} unresolved comment", "{1} unresolved comments", CountWords.number(count))
        }

        static var labelRetrying: String { tr("Screen.labelRetrying", " Retrying.") }
        static var labelYouCanLeaveWhileItLoads: String { tr("Screen.labelYouCanLeaveWhileItLoads", " You can leave while it loads.") }
        static func labelOn(_ value1: String) -> String { tr("Screen.labelOn", " on {1}", value1) }
        static func labelWillBeUnloadedFirstToMakeRoom(_ value1: String) -> String { tr("Screen.labelWillBeUnloadedFirstToMakeRoom", " {1} will be unloaded first to make room.", value1) }
        static var labelAnd2: String { tr("Screen.labelAnd2", ", and ") }
        static var labelCopy2: String { tr("Screen.labelCopy2", ", copy") }
        static func labelOfTheModelMovedToDisk(_ value1: String) -> String { tr("Screen.labelOfTheModelMovedToDisk", ", {1} of the model moved to disk", value1) }
        static func labelUsedByAppsFree(_ value1: String, _ value2: String) -> String { tr("Screen.labelUsedByAppsFree", ", {1} used by apps, {2} free", value1, value2) }
        static var labelGb2: String { tr("Screen.labelGb2", "0 GB") }
        static var labelImage: String { tr("Screen.labelImage", "1 image") }
        static var labelMb2: String { tr("Screen.labelMb2", "< 1 MB") }
        static func labelAMessageCanIncludeAtMostImages(_ value1: String) -> String { tr("Screen.labelAMessageCanIncludeAtMostImages", "A message can include at most {1} images.", value1) }
        static var labelApiKey: String { tr("Screen.labelApiKey", "API key") }
        static var labelAa: String { tr("Screen.labelAa", "Aa") }
        static var labelAbliterated: String { tr("Screen.labelAbliterated", "Abliterated") }
        static var labelAbliteratedModels: String { tr("Screen.labelAbliteratedModels", "Abliterated models") }
        static var labelAboutHypergravity: String { tr("Screen.labelAboutHypergravity", "About Hypergravity") }
        static var labelAccent: String { tr("Screen.labelAccent", "Accent") }
        static var labelAccentBlackHoleChangedLines: String { tr("Screen.labelAccentBlackHoleChangedLines", "Accent, black hole, changed lines") }
        static var labelAdd: String { tr("Screen.labelAdd", "Add") }
        static var labelAddCommandOptionOrControlSoThis: String { tr("Screen.labelAddCommandOptionOrControlSoThis", "Add Command, Option, or Control so this doesn’t block typing.") }
        static var labelAddAtLeastOnePartBeforeStarting: String { tr("Screen.labelAddAtLeastOnePartBeforeStarting", "Add at least 1 part before starting.") }
        static var labelAddProjectPath: String { tr("Screen.labelAddProjectPath", "Add project path") }
        static var labelAddedFolder: String { tr("Screen.labelAddedFolder", "Added folder") }
        static var labelAddedLines: String { tr("Screen.labelAddedLines", "Added lines") }
        static var labelAddress: String { tr("Screen.labelAddress", "Address") }
        static var labelAddressAndKeys: String { tr("Screen.labelAddressAndKeys", "Address and keys") }
        static var labelAfterReading: String { tr("Screen.labelAfterReading", "After reading ") }
        static func labelAfter(_ value1: String) -> String { tr("Screen.labelAfter", "After {1}", value1) }
        static var labelAgent: String { tr("Screen.labelAgent", "Agent") }
        static var labelAgentMode2: String { tr("Screen.labelAgentMode2", "Mode") } // words: draft
        static func labelAgentMode(_ value1: String) -> String { tr("Screen.labelAgentMode", "Mode, {1}", value1) } // words: draft
        static var labelAgents: String { tr("Screen.labelAgents", "Agents") }
        static var labelAll: String { tr("Screen.labelAll", "All") }
        static func labelAllChangesAreCommittedTo(_ value: String) -> String { tr("Screen.labelAllChangesAreCommittedTo", "All changes are committed to {1}.", value) }
        static var labelAllChangesAreCommitted: String { tr("Screen.labelAllChangesAreCommitted", "All changes are committed.") }
        static var labelAllChangesCommitted: String { tr("Screen.labelAllChangesCommitted", "All changes committed") }
        static var labelAllChangesInThisFolderAreIncluded: String { tr("Screen.labelAllChangesInThisFolderAreIncluded", "All changes in this folder are included.") }
        static func labelAllChangesAreCommitted2(_ value1: String) -> String { tr("Screen.labelAllChangesAreCommitted2", "All changes{1} are committed.", value1) }
        static var labelAllProjects: String { tr("Screen.labelAllProjects", "All projects") }
        static var labelAllow: String { tr("Screen.labelAllow", "Allow") }
        static var labelAllowThisStep: String { tr("Screen.labelAllowThisStep", "Allow this step?") }
        static var labelAllowedTools: String { tr("Screen.labelAllowedTools", "Allowed tools") }
        static var labelAlreadyAnswered: String { tr("Screen.labelAlreadyAnswered", "Already answered") }
        static var labelAlreadyAnsweredNothingChanged: String { tr("Screen.labelAlreadyAnsweredNothingChanged", "Already answered. Nothing changed.") }
        static var labelAlreadyAnsweredNothingLeftToApprove: String { tr("Screen.labelAlreadyAnsweredNothingLeftToApprove", "Already answered. Nothing left to approve.") }
        static func labelAlreadyLoadedReloadingSetsConversationLengthTo(_ value1: String) -> String { tr("Screen.labelAlreadyLoadedReloadingSetsConversationLengthTo", "Already loaded. Reloading sets conversation length to {1}.", value1) }
        static var labelAlreadyLoadedThisSessionWillUseIt: String { tr("Screen.labelAlreadyLoadedThisSessionWillUseIt", "Already loaded. This session will use it.") }
        static func labelAlreadyPairedWithTheNewMacIs(_ value1: String, _ value2: String) -> String { tr("Screen.labelAlreadyPairedWithTheNewMacIs", "Already paired with {1}. The new computer is at {2}.", value1, value2) }
        static func labelAlreadyUsedBy(_ value1: String, _ value2: String) -> String { tr("Screen.labelAlreadyUsedBy", "Already used by {1} ({2}).", value1, value2) }
        static var labelAlt: String { tr("Screen.labelAlt", "Alt") }
        static func labelAnotherAppUsesChooseAnotherShortcutFor(_ value1: String) -> String { tr("Screen.labelAnotherAppUsesChooseAnotherShortcutFor", "Another app uses {1}. Choose another shortcut for Quick question.", value1) }
        static func labelAnotherProgramAlreadyUsesHygAt(_ value1: String) -> String { tr("Screen.labelAnotherProgramAlreadyUsesHygAt", "Another program already uses `hyg` at {1}.", value1) }
        static var labelAnswer: String { tr("Screen.labelAnswer", "Answer") }
        static var labelAnswerCutOffTooLong: String { tr("Screen.labelAnswerCutOffTooLong", "Answer cut off, too long") }
        static var labelAnthropic: String { tr("Screen.labelAnthropic", "Anthropic") }
        static var labelAntigravity: String { tr("Screen.labelAntigravity", "Antigravity") }
        static var labelApproval: String { tr("Screen.labelApproval", "Approval") }
        static var labelApps: String { tr("Screen.labelApps", "Apps") }
        static var labelArchiveOrUnarchiveSession: String { tr("Screen.labelArchiveOrUnarchiveSession", "Archive or unarchive session") }
        static var labelArchivedSessionsArenTLoadedOffline: String { tr("Screen.labelArchivedSessionsArenTLoadedOffline", "Archived sessions load when your computer is reachable.") }
        static func labelAsOf(_ value1: String) -> String { tr("Screen.labelAsOf", "As of {1}", value1) }
        static var labelAsk: String { tr("Screen.labelAsk", "Ask") }
        static var labelAskAQuestion: String { tr("Screen.labelAskAQuestion", "Ask a question") }
        static var labelAskFromAnyApp: String { tr("Screen.labelAskFromAnyApp", "Ask from any app") }
        static var labelAsksBeforeEditingFilesOrRunningCommands: String { tr("Screen.labelAsksBeforeEditingFilesOrRunningCommands", "Asks before editing files or running commands.") }
        static var labelAtHome: String { tr("Screen.labelAtHome", "At home") }
        static var labelAttachedImage: String { tr("Screen.labelAttachedImage", "Attached image") }
        // words: draft
        /// Read aloud after a small picture. Longest: 60.
        static var opensLarge: String { tr("Screen.opensLarge", "Opens it large") }
        static var labelAuthentication: String { tr("Screen.labelAuthentication", "Sign-in") }
        static var labelAuto: String { tr("Screen.labelAuto", "Auto") }
        static var labelAutoTrashIntervalMustBeAtLeast: String { tr("Screen.labelAutoTrashIntervalMustBeAtLeast", "Auto-trash interval must be at least 1 hour.") }
        static var labelAwayFromHome: String { tr("Screen.labelAwayFromHome", "Away from home") }
        static var labelBack: String { tr("Screen.labelBack", "Back") }
        static var labelBackToBeforeAnEarlierMessage: String { tr("Screen.labelBackToBeforeAnEarlierMessage", "Back to before an earlier message") }
        static var labelBackToConversation: String { tr("Screen.labelBackToConversation", "Back to conversation") }
        static var labelBackground: String { tr("Screen.labelBackground", "Background") }
        static var labelBlackHole: String { tr("Screen.labelBlackHole", "Black hole") }
        static var labelBlackHoleColor: String { tr("Screen.labelBlackHoleColor", "Black hole color") }
        static var labelBlueAndOrange: String { tr("Screen.labelBlueAndOrange", "Blue and orange") }
        static var labelBootSimulator: String { tr("Screen.labelBootSimulator", "Start simulator?") }
        static var labelBranch: String { tr("Screen.labelBranch", "Branch") }
        static var labelBringAllToFront: String { tr("Screen.labelBringAllToFront", "Bring all to front") }
        static var labelCameraAccessIsOffForHypergravity: String { tr("Screen.labelCameraAccessIsOffForHypergravity", "Camera access is off for Hypergravity.") }
        static var labelCancel: String { tr("Screen.labelCancel", "Cancel") }
        static var labelCancelCode: String { tr("Screen.labelCancelCode", "Cancel QR code") }
        static var labelCanceledBeforeLinking: String { tr("Screen.labelCanceledBeforeLinking", "Canceled before linking.") }
        static var labelCanceledBeforeSaving: String { tr("Screen.labelCanceledBeforeSaving", "Canceled before saving.") }
        static var labelCanTReadSettingsFile: String { tr("Screen.labelCanTReadSettingsFile", "Can’t read settings file") }
        static var labelChangeFolder: String { tr("Screen.labelChangeFolder", "Change folder") }
        static var labelChangeModeAndAccess: String { tr("Screen.labelChangeModeAndAccess", "Change mode and access") }
        static var labelChangeModel: String { tr("Screen.labelChangeModel", "Change model") }
        static var labelChanged2: String { tr("Screen.labelChanged2", "Changed") }
        static func labelChangedInPlaces(_ value1: String) -> String { tr("Screen.labelChangedInPlaces", "Changed in {1} places", value1) }
        static var labelChangedLines: String { tr("Screen.labelChangedLines", "Changed lines") }
        static var labelChanges: String { tr("Screen.labelChanges", "Changes") }
        static var labelChangesRequested: String { tr("Screen.labelChangesRequested", "Changes requested") }
        static var labelCheck: String { tr("Screen.labelCheck", "Check") }
        static var labelCheckAgain: String { tr("Screen.labelCheckAgain", "Check again") }
        static var labelCheckGuardLimitsAndTryAgain: String { tr("Screen.labelCheckGuardLimitsAndTryAgain", "Invalid guard limits. Check the values and try again.") }
        static var labelChecking2: String { tr("Screen.labelChecking2", "Checking") }
        static var labelCheckingGit: String { tr("Screen.labelCheckingGit", "Checking Git") }
        static var labelCheckingRace: String { tr("Screen.labelCheckingRace", "Loading race") }
        static var labelCheckingServersAndSkills: String { tr("Screen.labelCheckingServersAndSkills", "Checking MCP servers and skills") }
        static var labelCheckingYourMac: String { tr("Screen.labelCheckingYourMac", "Checking your computer") }
        static func labelChecking(_ value1: String) -> String { tr("Screen.labelChecking", "Checking {1}", value1) }
        static var labelChecksRunning: String { tr("Screen.labelChecksRunning", "Checks running") }
        static var labelChoose: String { tr("Screen.labelChoose", "Choose") }
        static var labelChooseAFolderFirst: String { tr("Screen.labelChooseAFolderFirst", "Choose a folder first.") }
        static var labelChooseAFolderToWorkIn: String { tr("Screen.labelChooseAFolderToWorkIn", "Choose a folder to work in.") }
        static var labelChooseAKeyForThisShortcut: String { tr("Screen.labelChooseAKeyForThisShortcut", "Choose a key for this shortcut.") }
        static var labelChooseAMessageToPreviewRestoringFiles: String { tr("Screen.labelChooseAMessageToPreviewRestoringFiles", "Choose a message to preview restoring files to how they were before it. Newest first.") }
        static var labelChooseATrackerOrGitHostTo: String { tr("Screen.labelChooseATrackerOrGitHostTo", "Choose a tracker or Git host to load issues.") }
        static var labelChooseAnotherFolder: String { tr("Screen.labelChooseAnotherFolder", "Choose another folder") }
        static var labelChooseFolder: String { tr("Screen.labelChooseFolder", "Choose folder") }
        static var labelChooseModel: String { tr("Screen.labelChooseModel", "Choose model") }
        static var labelClaudeCode: String { tr("Screen.labelClaudeCode", "Claude Code") }
        static var labelClearKey: String { tr("Screen.labelClearKey", "Clear key") }
        static var labelClearSearch: String { tr("Screen.labelClearSearch", "Clear search") }
        static var labelClose: String { tr("Screen.labelClose", "Close") }
        static var labelClosePanel: String { tr("Screen.labelClosePanel", "Close panel") }
        static var labelCloseSearch: String { tr("Screen.labelCloseSearch", "Close search") }
        static var labelCloseWindow: String { tr("Screen.labelCloseWindow", "Close window") }
        static var labelClosed: String { tr("Screen.labelClosed", "Closed") }
        static func labelClosedOn(_ value1: String) -> String { tr("Screen.labelClosedOn", "Closed on {1}", value1) }
        static var labelClosesTheFolder: String { tr("Screen.labelClosesTheFolder", "Closes the folder") }
        static var labelCode: String { tr("Screen.labelCode", "Code") }
        static var labelCodeOmitted: String { tr("Screen.labelCodeOmitted", "Code omitted.") }
        static var labelCodex: String { tr("Screen.labelCodex", "Codex") }
        static var labelColorPreview: String { tr("Screen.labelColorPreview", "Color preview") }
        static var labelColors: String { tr("Screen.labelColors", "Colors") }
        static func labelColumn(_ value1: String) -> String { tr("Screen.labelColumn", "Column {1}", value1) }
        static func labelCommand(_ value1: String) -> String { tr("Screen.labelCommand", "Command: {1}", value1) }
        static var labelCommandsAlreadyStartedByThisAgentMay: String { tr("Screen.labelCommandsAlreadyStartedByThisAgentMay", "Commands already started by this agent may finish.") }
        static var labelCommandsCanOnlyWriteInYourProject: String { tr("Screen.labelCommandsCanOnlyWriteInYourProject", "Commands can only write in your project and build caches.") }
        static var labelCommandsCanWriteAnywhereXcodeDockerHomebrew: String { tr("Screen.labelCommandsCanWriteAnywhereXcodeDockerHomebrew", "Commands can write anywhere (Xcode, Docker, Homebrew).") }
        static var labelCommandsCanTWriteFilesAnywhere: String { tr("Screen.labelCommandsCanTWriteFilesAnywhere", "Commands can’t write files anywhere.") }
        static var labelCommit: String { tr("Screen.labelCommit", "Commit") }
        static var labelCommitAndPush: String { tr("Screen.labelCommitAndPush", "Commit and push") }
        static var labelCommitChanges: String { tr("Screen.labelCommitChanges", "Commit changes") }
        static var labelCommitMessage: String { tr("Screen.labelCommitMessage", "Commit message") }
        static func labelCommit2(_ value1: String) -> String { tr("Screen.labelCommit2", "Commit {1}", value1) }
        static func labelCommitsAllChangesInThisFolder(_ value1: String) -> String { tr("Screen.labelCommitsAllChangesInThisFolder", "Commits all changes in this folder{1}.", value1) }
        static var labelCommitsAndConversationStayUnchangedYouCan: String { tr("Screen.labelCommitsAndConversationStayUnchangedYouCan", "Commits and conversation won’t change. You can undo this right afterward.") }
        static var labelCommittedChangesMergeIntoTheOriginalProject: String { tr("Screen.labelCommittedChangesMergeIntoTheOriginalProject", "Committed changes merge into the original project folder.") }
        static var labelCommitting: String { tr("Screen.labelCommitting", "Committing") }
        static var labelConnect: String { tr("Screen.labelConnect", "Connect") }
        static var labelConnecting: String { tr("Screen.labelConnecting", "Connecting") }
        static var labelConnectingToYourMac: String { tr("Screen.labelConnectingToYourMac", "Connecting to your computer") }
        static var labelConnection: String { tr("Screen.labelConnection", "Connection") }
        static func labelConnection2(_ value1: String) -> String { tr("Screen.labelConnection2", "Connection, {1}", value1) }
        static var labelControl: String { tr("Screen.labelControl", "Control") }
        static var labelControlC: String { tr("Screen.labelControlC", "Control C") }
        static var labelControlD: String { tr("Screen.labelControlD", "Control D") }
        static var labelControlZ: String { tr("Screen.labelControlZ", "Control Z") }
        static var labelCopied: String { tr("Screen.labelCopied", "Copied") }
        static var labelCopy: String { tr("Screen.labelCopy", "Copy") }
        static var labelCopyAllChanges: String { tr("Screen.labelCopyAllChanges", "Copy all changes") }
        static var referenceSession: String { tr("Screen.referenceSession", "Session") } // words: draft
        static var referenceSkill: String { tr("Screen.referenceSkill", "Skill") } // words: draft
        static var referenceDocument: String { tr("Screen.referenceDocument", "Document") } // words: draft
        static var referenceProject: String { tr("Screen.referenceProject", "Project") } // words: draft
        static var referenceIssue: String { tr("Screen.referenceIssue", "Issue") } // words: draft
        static var referenceRequest: String { tr("Screen.referenceRequest", "Pull request") } // words: draft
        static var referenceCommand: String { tr("Screen.referenceCommand", "Command") } // words: draft
        static var quote: String { tr("Screen.quote", "Quote") } // words: draft
        static var labelCopyAnswer: String { tr("Screen.labelCopyAnswer", "Copy answer") }
        static var labelCopyChanges: String { tr("Screen.labelCopyChanges", "Copy changes") }
        static var labelCopyCommand: String { tr("Screen.labelCopyCommand", "Copy command") }
        static var labelCopyLink: String { tr("Screen.labelCopyLink", "Copy link") }
        static var labelCopyMessage: String { tr("Screen.labelCopyMessage", "Copy message") }
        static var labelCopyPairingLink: String { tr("Screen.labelCopyPairingLink", "Copy pairing link") }
        static var labelCopyThisLinkIntoPlacesOnThe: String { tr("Screen.labelCopyThisLinkIntoPlacesOnThe", "Paste this private link in Places on the other computer. Choose Everything to lend your models.") } // words: draft
        static var labelCouldnTClearTheImportedConversationList: String { tr("Screen.labelCouldnTClearTheImportedConversationList", "Couldn’t clear the scanned conversation list. Your original files are unchanged.") }
        static func labelCouldnTCompleteTheTip(_ value1: String) -> String { tr("Screen.labelCouldnTCompleteTheTip", "Couldn’t complete the tip. {1}", value1) }
        static var labelCouldnTContinueThisConversationTryAgain: String { tr("Screen.labelCouldnTContinueThisConversationTryAgain", "Couldn’t continue this conversation. Try again.") }
        static var labelCouldnTFinishScanningExternalToolsOriginal: String { tr("Screen.labelCouldnTFinishScanningExternalToolsOriginal", "Couldn’t finish scanning for conversations. Your original files are unchanged.") }
        static var labelCouldnTLoadChanges: String { tr("Screen.labelCouldnTLoadChanges", "Couldn’t load changes") }
        static var labelCouldnTLoadImportedConversationsOriginalTool: String { tr("Screen.labelCouldnTLoadImportedConversationsOriginalTool", "Couldn’t load the scanned conversation list. Your original files are unchanged.") }
        static var labelCouldnTMatchThisKeyToA: String { tr("Screen.labelCouldnTMatchThisKeyToA", "Couldn’t match this key to a saved address.") }
        static var labelCouldnTOpenASeparateCopyOn: String { tr("Screen.labelCouldnTOpenASeparateCopyOn", "Couldn’t open a separate copy on this computer. Update Hypergravity and try again.") }
        static var labelCouldnTOpenPullRequestSessionTry: String { tr("Screen.labelCouldnTOpenPullRequestSessionTry", "Couldn’t open the pull request session. Try again.") }
        static var labelCouldnTPreparePairingDetails: String { tr("Screen.labelCouldnTPreparePairingDetails", "Couldn’t prepare pairing details.") }
        static var labelCouldnTReachHypergravityOnThisMac: String { tr("Screen.labelCouldnTReachHypergravityOnThisMac", "Couldn’t reach Hypergravity on this computer. Your original files are unchanged.") }
        static var labelCouldnTReadImage: String { tr("Screen.labelCouldnTReadImage", "Couldn’t read 1 image.") }
        static var labelCouldnTReadConversationsOnThisIphone: String { tr("Screen.labelCouldnTReadConversationsOnThisIphone", "Couldn’t read conversations on this iPhone. The existing file is unchanged.") }
        static var labelCouldnTReadThisImage: String { tr("Screen.labelCouldnTReadThisImage", "Couldn’t read this image.") }
        static func labelCouldnTReadImages(_ value1: String) -> String { tr("Screen.labelCouldnTReadImages", "Couldn’t read {1} images.", value1) }
        static var labelCouldnTRemoveServer: String { tr("Screen.labelCouldnTRemoveServer", "Couldn’t remove this MCP server.") }
        static var labelCouldnTRemoveThisServer: String { tr("Screen.labelCouldnTRemoveThisServer", "Couldn’t remove this MCP server.") }
        static var labelCouldnTRunThatStepTryAgain: String { tr("Screen.labelCouldnTRunThatStepTryAgain", "Couldn’t run that step. Try again.") }
        static var labelCouldnTSaveConversationsOnThisIphone: String { tr("Screen.labelCouldnTSaveConversationsOnThisIphone", "Couldn’t save conversations on this iPhone.") }
        static func labelCouldnTSaveTheKeyOnThis(_ value1: String) -> String { tr("Screen.labelCouldnTSaveTheKeyOnThis", "Couldn’t save the key on this device (Keychain error {1}).", value1) }
        static var labelCouldnTSaveThisAddressBecauseIts: String { tr("Screen.labelCouldnTSaveThisAddressBecauseIts", "Couldn’t save this address because its identifier isn’t valid.") }
        static var labelCouldnTSendAnswerTryAgain: String { tr("Screen.labelCouldnTSendAnswerTryAgain", "Couldn’t send your answer. Try again.") }
        static var labelCouldnTSendDecisionTryAgain: String { tr("Screen.labelCouldnTSendDecisionTryAgain", "Couldn’t send your decision. Try again.") }
        static var labelCouldnTSendYourDecisionTryAgain: String { tr("Screen.labelCouldnTSendYourDecisionTryAgain", "Couldn’t send your decision. Try again.") }
        static var labelCouldnTStopSessionTryAgain: String { tr("Screen.labelCouldnTStopSessionTryAgain", "Couldn’t stop the session. Try again.") }
        static var labelCouldnTUpdateNotificationSettings: String { tr("Screen.labelCouldnTUpdateNotificationSettings", "Couldn’t update notification settings.") }
        static var labelCouldnTVerifyYourMacDuringPairing: String { tr("Screen.labelCouldnTVerifyYourMacDuringPairing", "Couldn’t verify your computer during pairing, so nothing was saved. Scan a new QR code.") }
        static var labelCouldnTVerifyYourMacSoYour: String { tr("Screen.labelCouldnTVerifyYourMacSoYour", "Couldn’t verify your computer, so your pairing key wasn’t sent. Scan a new QR code.") }
        static func labelCouldnT(_ value1: String) -> String { tr("Screen.labelCouldnT", "Couldn’t {1}", value1) }
        static var labelCreateANewBranch: String { tr("Screen.labelCreateANewBranch", "Create branch") }
        static var labelCreateBranch: String { tr("Screen.labelCreateBranch", "Create branch") }
        static var labelCreateCode: String { tr("Screen.labelCreateCode", "Create QR code") }
        static var labelCreating: String { tr("Screen.labelCreating", "Creating") }
        static var labelCtrl: String { tr("Screen.labelCtrl", "Ctrl") }
        static var labelCues: String { tr("Screen.labelCues", "Cues") }
        static var labelCustom: String { tr("Screen.labelCustom", "Custom") }
        static var labelCustomUrl: String { tr("Screen.labelCustomUrl", "Search address") }
        // words: draft
        static var previousChange: String { tr("Screen.previousChange", "Previous change") }
        // words: draft
        static var nextChange: String { tr("Screen.nextChange", "Next change") }
        // words: draft
        static var contrastNote: String { tr("Screen.contrastNote", "Low contrast. Text uses a more readable shade. Your chosen colors are saved.") }
        static var labelCustomAccent: String { tr("Screen.labelCustomAccent", "Custom accent") }
        static var labelCut: String { tr("Screen.labelCut", "Cut") }
        static var labelDash: String { tr("Screen.labelDash", "Dash") }
        static var labelDecline: String { tr("Screen.labelDecline", "Decline") }
        static var labelDefaultFolder: String { tr("Screen.labelDefaultFolder", "Default folder") }
        static var labelDelete2: String { tr("Screen.labelDelete2", "Delete") }
        static var labelDeleteSession: String { tr("Screen.labelDeleteSession", "Delete session") }
        static func labelDelete(_ value1: String) -> String { tr("Screen.labelDelete", "Delete “{1}”?", value1) }
        static var labelDeleted: String { tr("Screen.labelDeleted", "Deleted") }
        static var labelDelete3: String { tr("Screen.labelDelete3", "Delete…") }
        static var labelDenied: String { tr("Screen.labelDenied", "Denied") }
        static var labelDeny: String { tr("Screen.labelDeny", "Deny") }
        static var labelDependenciesLoopBackOnThemselves: String { tr("Screen.labelDependenciesLoopBackOnThemselves", "Dependencies loop back on themselves.") }
        static var labelDescription: String { tr("Screen.labelDescription", "Description") }
        static var labelDev: String { tr("Screen.labelDev", "Dev") }
        static func labelDidnT(_ value1: String) -> String { tr("Screen.labelDidnT", "Didn’t {1}", value1) }
        static var labelDirectConnectionOnYourWiFi: String { tr("Screen.labelDirectConnectionOnYourWiFi", "Direct connection on your Wi-Fi") }
        static var labelDirectConnectionOnYourPrivateNetwork: String { tr("Screen.labelDirectConnectionOnYourPrivateNetwork", "Direct connection on your private network") }
        static var labelDisconnectAll: String { tr("Screen.labelDisconnectAll", "Disconnect all") }
        static var labelDisconnectAllDevices: String { tr("Screen.labelDisconnectAllDevices", "Disconnect all devices") }
        static var labelDisconnectAllDevices2: String { tr("Screen.labelDisconnectAllDevices2", "Disconnect all devices?") }
        static var labelDismiss: String { tr("Screen.labelDismiss", "Dismiss") }
        static var labelDone: String { tr("Screen.labelDone", "Done") }
        static var labelDone2: String { tr("Screen.labelDone2", "Done.") }
        static var labelDown: String { tr("Screen.labelDown", "Down") }
        static var labelDownArrow: String { tr("Screen.labelDownArrow", "Down arrow") }
        static var labelDraft: String { tr("Screen.labelDraft", "Draft") }
        static var labelDraftingParts: String { tr("Screen.labelDraftingParts", "Drafting parts") }
        static var labelEarlier: String { tr("Screen.labelEarlier", "Earlier") }
        static var labelEdit: String { tr("Screen.labelEdit", "Edit") }
        static var labelEditsFilesAndRunsCommandsWithoutAsking: String { tr("Screen.labelEditsFilesAndRunsCommandsWithoutAsking", "Edits files and runs commands without asking.") }
        static var labelEmptiedFileMinBytesTo: String { tr("Screen.labelEmptiedFileMinBytesTo", "Emptied file, minimum bytes (512 to 1,048,576)") }
        static var labelEmptiedFileMinLinesTo: String { tr("Screen.labelEmptiedFileMinLinesTo", "Emptied file, minimum lines (20 to 5,000)") }
        static var labelEnableTaps: String { tr("Screen.labelEnableTaps", "Allow taps") }
        static var labelEndToEndEncryptedThroughTheRelay: String { tr("Screen.labelEndToEndEncryptedThroughTheRelay", "End-to-end encrypted through the relay") }
        static var labelEnterTo7: String { tr("Screen.labelEnterTo7", "Enter 0.5 to 50.") }
        static var labelEnterTo: String { tr("Screen.labelEnterTo", "Enter 2 to 20.") }
        static var labelEnterTo5: String { tr("Screen.labelEnterTo5", "Enter 20 to 5,000.") }
        static var labelEnterTo6: String { tr("Screen.labelEnterTo6", "Enter 512 to 1,048,576.") }
        static var labelEnterAWiFiAddressOrThe: String { tr("Screen.labelEnterAWiFiAddressOrThe", "Enter a Wi-Fi address, or a relay and relay room.") }
        static var labelEnterANameForThisAddressBefore: String { tr("Screen.labelEnterANameForThisAddressBefore", "Enter a name for this address before saving.") }
        static var labelEnterATextTaskWithoutAttachments: String { tr("Screen.labelEnterATextTaskWithoutAttachments", "Enter a task without attachments.") }
        static var labelEnterAValidIssueKeyWithoutSlashes: String { tr("Screen.labelEnterAValidIssueKeyWithoutSlashes", "Enter a valid issue key without slashes.") }
        static var labelEnterAValidModelNameBeforeSaving: String { tr("Screen.labelEnterAValidModelNameBeforeSaving", "Enter a valid model name before saving.") }
        static var labelEnterFullScreen: String { tr("Screen.labelEnterFullScreen", "Enter full screen") }
        static var labelEnterNewKeyToReplace: String { tr("Screen.labelEnterNewKeyToReplace", "Enter a new key to replace the saved one") }
        static func labelError(_ value1: String) -> String { tr("Screen.labelError", "Error: {1}", value1) }
        static var labelEsc: String { tr("Screen.labelEsc", "Esc") }
        static var labelEscape: String { tr("Screen.labelEscape", "Escape") }
        static var labelEveryPairedDeviceWillBeDisconnectedAt: String { tr("Screen.labelEveryPairedDeviceWillBeDisconnectedAt", "All paired devices will be disconnected and must pair again. Sessions and settings won’t change.") }
        static var labelEverywhere: String { tr("Screen.labelEverywhere", "Everywhere") }
        static func labelExternalAgentRequests(_ value1: String) -> String { tr("Screen.labelExternalAgentRequests", "External agent requests ({1})", value1) }
        static var labelExternalAgents: String { tr("Screen.labelExternalAgents", "External agents") }
        static var labelFailed: String { tr("Screen.labelFailed", "Failed") }
        static var labelFile: String { tr("Screen.labelFile", "File") }
        static var labelFiles: String { tr("Screen.labelFiles", "Files") }
        static var labelFilesAlreadyMatchThatPointNothingTo: String { tr("Screen.labelFilesAlreadyMatchThatPointNothingTo", "Files already match that point. Nothing to restore.") }
        static var labelFilterModels: String { tr("Screen.labelFilterModels", "Filter models") }
        static var labelFind: String { tr("Screen.labelFind", "Find") }
        static var labelFindAndReplace: String { tr("Screen.labelFindAndReplace", "Find and replace…") }
        static var labelFindNext: String { tr("Screen.labelFindNext", "Find next") }
        static var labelFindPrevious: String { tr("Screen.labelFindPrevious", "Find previous") }
        static var labelFind2: String { tr("Screen.labelFind2", "Find…") }
        static var labelFinishOnYourMac: String { tr("Screen.labelFinishOnYourMac", "Use Hypergravity on your computer for this.") }
        static var labelFolder: String { tr("Screen.labelFolder", "Folder") }
        static var labelFolderOnThisMac: String { tr("Screen.labelFolderOnThisMac", "Folder on this computer") }
        static var labelFollowUp: String { tr("Screen.labelFollowUp", "Follow up") }
        static var labelFree: String { tr("Screen.labelFree", "Free") }
        static var labelFri: String { tr("Screen.labelFri", "Fri") }
        static var labelGeneral: String { tr("Screen.labelGeneral", "General") }
        static var labelGenerousTip: String { tr("Screen.labelGenerousTip", "Generous tip") }
        static var labelGetLmStudio: String { tr("Screen.labelGetLmStudio", "Get LM Studio") }
        static var labelGhosttyLicense: String { tr("Screen.labelGhosttyLicense", "Ghostty license") }
        static var labelGithub: String { tr("Screen.labelGithub", "GitHub") }
        static var labelGithubCopilot: String { tr("Screen.labelGithubCopilot", "GitHub Copilot") }
        static var labelGlobal: String { tr("Screen.labelGlobal", "Global") }
        static var labelGo: String { tr("Screen.labelGo", "Go") }
        static var labelGoToEnd: String { tr("Screen.labelGoToEnd", "Go to end") }
        static var labelGoToSession: String { tr("Screen.labelGoToSession", "Go to session…") }
        static var labelGreenAndRed: String { tr("Screen.labelGreenAndRed", "Green and red") }
        static var labelGrokBuild: String { tr("Screen.labelGrokBuild", "Grok Build") }
        static var labelHandOverOrder: String { tr("Screen.labelHandOverOrder", "Handover order") }
        static var labelHasClash: String { tr("Screen.labelHasClash", "Has a clash") }
        static var labelHeaderKey: String { tr("Screen.labelHeaderKey", "Header key") }
        static var labelHeaderName: String { tr("Screen.labelHeaderName", "Header name") }
        static var labelHelp: String { tr("Screen.labelHelp", "Help") }
        static func labelHide(_ value: String) -> String { tr("Screen.labelHide", "Hide {1}", value) }
        static var labelHideHypergravity: String { tr("Screen.labelHideHypergravity", "Hide Hypergravity") }
        static var labelHideOtherAgentSteps: String { tr("Screen.labelHideOtherAgentSteps", "Hide other agent steps") }
        static var labelHideOthers: String { tr("Screen.labelHideOthers", "Hide others") }
        static var labelHideSidebar: String { tr("Screen.labelHideSidebar", "Hide sidebar") }
        static var labelHidesCapturedText: String { tr("Screen.labelHidesCapturedText", "Hides captured text") }
        static var labelHidesChanges: String { tr("Screen.labelHidesChanges", "Hides changes") }
        static var labelHidesDetails: String { tr("Screen.labelHidesDetails", "Hides details") }
        static var labelHidesOtherAgentSteps: String { tr("Screen.labelHidesOtherAgentSteps", "Hides other agent steps") }
        static var labelHidesParts: String { tr("Screen.labelHidesParts", "Hides parts") }
        static var labelHidesSessions: String { tr("Screen.labelHidesSessions", "Hides sessions") }
        static var labelHidesSteps: String { tr("Screen.labelHidesSteps", "Hides steps") }
        static var labelHidesThePlan: String { tr("Screen.labelHidesThePlan", "Hides the plan") }
        static var labelHypergravity: String { tr("Screen.labelHypergravity", "Hypergravity") }
        static var labelHypergravityAndTheRelayAreFreeA: String { tr("Screen.labelHypergravityAndTheRelayAreFreeA", "Hypergravity and the relay are free. A one-time tip helps keep them running, and the app won’t ask again.") }
        static var labelHypergravityDidnTStart: String { tr("Screen.labelHypergravityDidnTStart", "Hypergravity didn’t start") }
        static var labelHypergravityInTerminal: String { tr("Screen.labelHypergravityInTerminal", "Hypergravity in Terminal") }
        static var labelHypergravityIsStillStartingTryAgainIn: String { tr("Screen.labelHypergravityIsStillStartingTryAgainIn", "Hypergravity is still starting. Try again in a moment.") }
        static var labelHypergravityKeepsStopping: String { tr("Screen.labelHypergravityKeepsStopping", "Hypergravity keeps stopping") }
        static var labelHypergravityOnYourMacIsAnOlder2: String { tr("Screen.labelHypergravityOnYourMacIsAnOlder2", "Hypergravity on your computer is an older version started in Terminal. Create a new QR code there.") }
        static var labelHypergravityOnYourMacIsAnOlder: String { tr("Screen.labelHypergravityOnYourMacIsAnOlder", "Update Hypergravity on your computer to change these settings, or change them in Terminal.") }
        static func labelHypergravityShowsChangesWithGit(_ value: String) -> String { tr("Screen.labelHypergravityShowsChangesWithGit", "Hypergravity shows changes with Git. {1} isn’t a Git project.", value) }
        static var labelHypergravityStaysInTheMenuBar: String { tr("Screen.labelHypergravityStaysInTheMenuBar", "Hypergravity stays in the menu bar") }
        static func labelHypergravityWasAlreadyRunningOnPortPossibly(_ value1: String, _ value2: String) -> String { tr("Screen.labelHypergravityWasAlreadyRunningOnPortPossibly", "Hypergravity {1} was already running on port {2}, possibly from Terminal. This app uses it and leaves it running when you quit.", value1, value2) }
        static var labelHypergravitySessionWaitingForYou: String { tr("Screen.labelHypergravitySessionWaitingForYou", "Hypergravity, session waiting for you") }
        static var labelImage2: String { tr("Screen.labelImage2", "Image") }
        static var labelImageInput: String { tr("Screen.labelImageInput", "Image input") }
        static var labelInChanges: String { tr("Screen.labelInChanges", "In Changes") }
        static var labelInChecks: String { tr("Screen.labelInChecks", "In Checks") }
        static var labelInFiles: String { tr("Screen.labelInFiles", "In Files") }
        static var labelInMessageBox: String { tr("Screen.labelInMessageBox", "In the message box") }
        static var labelInSessionList: String { tr("Screen.labelInSessionList", "In the session list") }
        static var labelInUse: String { tr("Screen.labelInUse", "In use") }
        static func labelInMakesNoChanges(_ value1: String) -> String { tr("Screen.labelInMakesNoChanges", "In {1}. Makes no changes.", value1) }
        static var labelInstallHyg: String { tr("Screen.labelInstallHyg", "Install hyg") }
        static var labelInterruptedBeforeFinishing: String { tr("Screen.labelInterruptedBeforeFinishing", "Interrupted before finishing.") }
        static var labelInterruptsTheAgent: String { tr("Screen.labelInterruptsTheAgent", "Interrupts the agent") }
        static var labelIntoTheOriginalProjectFolder: String { tr("Screen.labelIntoTheOriginalProjectFolder", "Into the original project folder") }
        static func labelInto(_ value1: String) -> String { tr("Screen.labelInto", "Into {1}", value1) }
        static var labelInvalidAddressUseAFormatLike: String { tr("Screen.labelInvalidAddressUseAFormatLike", "Invalid address. Use a format like 192.168.1.24:8765.") }
        static var labelInvalidRelayAddressItMustStartWith: String { tr("Screen.labelInvalidRelayAddressItMustStartWith", "Invalid relay address. Use an HTTPS address.") }
        static var labelInvalidRelayRoomItHasToLetters: String { tr("Screen.labelInvalidRelayRoomItHasToLetters", "Invalid relay room. Use 16 to 64 letters and digits.") }
        static var labelKb2: String { tr("Screen.labelKb2", "Kb") }
        static var labelKeepMacAwakeWhileWorking: String { tr("Screen.labelKeepMacAwakeWhileWorking", "Keep computer awake while working") }
        static func labelKeepGbFree(_ value1: String) -> String { tr("Screen.labelKeepGbFree", "Keep {1} GB of disk space free", value1) }
        static var labelKept: String { tr("Screen.labelKept", "Kept") }
        static var labelKeySaved: String { tr("Screen.labelKeySaved", "Key saved") }
        static var labelKeyboard: String { tr("Screen.labelKeyboard", "Keyboard") }
        static var labelKeyboardShortcuts: String { tr("Screen.labelKeyboardShortcuts", "Keyboard shortcuts") }
        static var labelKiro: String { tr("Screen.labelKiro", "Kiro") }
        static var labelLan: String { tr("Screen.labelLan", "LAN") }
        static var labelLmStudioIsnTInstalledHypergravityUses: String { tr("Screen.labelLmStudioIsnTInstalledHypergravityUses", "LM Studio isn’t installed. Hypergravity uses it to run models on this computer.") }
        static var labelLmStudioIsnTOpen: String { tr("Screen.labelLmStudioIsnTOpen", "LM Studio isn’t open") }
        static var labelLmStudioIsnTRunningHypergravityUses: String { tr("Screen.labelLmStudioIsnTRunningHypergravityUses", "LM Studio isn’t running. Hypergravity uses it to run models on this computer.") }
        static func labelLmStudioOnIsnTRespondingCheck(_ value1: String) -> String { tr("Screen.labelLmStudioOnIsnTRespondingCheck", "LM Studio on {1} isn’t responding. Check its address in Settings.", value1) }
        static var labelLargeTip: String { tr("Screen.labelLargeTip", "Large tip") }
        static func labelLastConnected(_ value1: String) -> String { tr("Screen.labelLastConnected", "Last connected: {1}.", value1) }
        static var labelLastKnown: String { tr("Screen.labelLastKnown", "Last known") }
        static var labelLater: String { tr("Screen.labelLater", "Later") }
        static var labelLeaveATip: String { tr("Screen.labelLeaveATip", "Leave a tip") }
        static var labelLeaveAnotherTip: String { tr("Screen.labelLeaveAnotherTip", "Leave another tip") }
        static var labelLeftArrow: String { tr("Screen.labelLeftArrow", "Left arrow") }
        static var labelLicenses: String { tr("Screen.labelLicenses", "Licenses") }
        static var labelLightOff: String { tr("Screen.labelLightOff", "Turn light off") }
        static var labelLightOn: String { tr("Screen.labelLightOn", "Turn light on") }
        static func labelLine(_ value1: String, _ value2: String) -> String { tr("Screen.labelLine", "Line {1}: {2}", value1, value2) }
        static var labelLinear: String { tr("Screen.labelLinear", "Linear") }
        static var labelLoad2: String { tr("Screen.labelLoad2", "Load") }
        static var labelLoadAndUse: String { tr("Screen.labelLoadAndUse", "Load and use") }
        static var labelLoadAnyway: String { tr("Screen.labelLoadAnyway", "Load anyway") }
        static var labelLoadIssues: String { tr("Screen.labelLoadIssues", "Load issues") }
        static func labelLoad(_ value1: String) -> String { tr("Screen.labelLoad", "Load {1}?", value1) }
        static var labelLoaded: String { tr("Screen.labelLoaded", "Loaded") }
        static var labelLoadedModels: String { tr("Screen.labelLoadedModels", "Loaded models") }
        static var labelLoadedFirstReplyTakesLonger: String { tr("Screen.labelLoadedFirstReplyTakesLonger", "Loaded, first reply takes longer") }
        static var labelLoadedMostlyMovedToDisk: String { tr("Screen.labelLoadedMostlyMovedToDisk", "Loaded, mostly moved to disk") }
        static var labelLoading2: String { tr("Screen.labelLoading2", "Loading") }
        static var labelLoadingApproval: String { tr("Screen.labelLoadingApproval", "Loading approval") }
        static var labelLoadingArchivedSessions: String { tr("Screen.labelLoadingArchivedSessions", "Loading archived sessions") }
        static var labelLoadingFolders: String { tr("Screen.labelLoadingFolders", "Loading folders") }
        static var labelLoadingModel: String { tr("Screen.labelLoadingModel", "Loading model") }
        static var labelLoadingParts: String { tr("Screen.labelLoadingParts", "Loading parts") }
        static var labelLoadingQuestion: String { tr("Screen.labelLoadingQuestion", "Loading question") }
        static var labelLoadingSessions: String { tr("Screen.labelLoadingSessions", "Loading sessions") }
        static func labelLoading(_ value1: String) -> String { tr("Screen.labelLoading", "Loading {1}", value1) }
        static var labelLookAgain: String { tr("Screen.labelLookAgain", "Refresh") }
        static func labelLookedInAnd(_ value1: String, _ value2: String) -> String { tr("Screen.labelLookedInAnd", "Checked {1} and {2}.", value1, value2) }
        static func labelLookedInAndMore(_ value1: String, _ value2: String, _ value3: String) -> String { tr("Screen.labelLookedInAndMore", "Checked {1}, {2}, and {3} more.", value1, value2, value3) }
        static func labelLookedIn(_ value1: String) -> String { tr("Screen.labelLookedIn", "Checked {1}.", value1) }
        static var labelMacIsnTConnectedToTheRelay: String { tr("Screen.labelMacIsnTConnectedToTheRelay", "Your computer isn’t connected to the relay") }
        static var labelMain: String { tr("Screen.labelMain", "Main") }
        static var labelMainWindow: String { tr("Screen.labelMainWindow", "Main window") }
        static var labelMakesNoChanges: String { tr("Screen.labelMakesNoChanges", "Makes no changes.") }
        static var labelMediumTip: String { tr("Screen.labelMediumTip", "Medium tip") }
        static var labelMemory: String { tr("Screen.labelMemory", "Memory") }
        static var labelMentionsCommands: String { tr("Screen.labelMentionsCommands", "Mentions commands") }
        static var labelMentionsNetwork: String { tr("Screen.labelMentionsNetwork", "Mentions network access") }
        static var labelMentionsOutsideFiles: String { tr("Screen.labelMentionsOutsideFiles", "Mentions outside files") }
        static var labelMerge2: String { tr("Screen.labelMerge2", "Merge") }
        static var labelMergeCommits: String { tr("Screen.labelMergeCommits", "Merge commits") }
        static func labelMergeInto(_ value1: String) -> String { tr("Screen.labelMergeInto", "Merge into {1}", value1) }
        static var labelMergeThisWork: String { tr("Screen.labelMergeThisWork", "Merge these changes?") }
        static var labelMerged: String { tr("Screen.labelMerged", "Merged") }
        static func labelMergedOn(_ value1: String) -> String { tr("Screen.labelMergedOn", "Merged on {1}", value1) }
        static var labelMergesCommitsFromThisCopyIntoThe: String { tr("Screen.labelMergesCommitsFromThisCopyIntoThe", "Merges commits from this copy into the original project folder") }
        static var labelMerge: String { tr("Screen.labelMerge", "Merge…") }
        static var labelMerging: String { tr("Screen.labelMerging", "Merging") }
        static var labelMessage: String { tr("Screen.labelMessage", "Message") }
        static var labelMinimize: String { tr("Screen.labelMinimize", "Minimize") }
        static var labelMinimumFreeDiskGbTo: String { tr("Screen.labelMinimumFreeDiskGbTo", "Minimum free disk space, GB (0.5 to 50)") }
        static var labelModeAndAccess: String { tr("Screen.labelModeAndAccess", "Mode and access") }
        static var labelModel: String { tr("Screen.labelModel", "Model") }
        static var labelModelFailedToLoad: String { tr("Screen.labelModelFailedToLoad", "Model failed to load.") }
        static var labelModelFolders: String { tr("Screen.labelModelFolders", "Model folders") }
        static func labelModelShareOfUnknown(_ value1: String) -> String { tr("Screen.labelModelShareOfUnknown", "Model share of {1} unknown", value1) }
        static var labelModelsAndMemory: String { tr("Screen.labelModelsAndMemory", "Models and memory") }
        static var labelModelsWithImageInput: String { tr("Screen.labelModelsWithImageInput", "Models with image input") }
        static var labelMon: String { tr("Screen.labelMon", "Mon") }
        static var labelMoreMatchesAvailableTypeMoreToNarrow: String { tr("Screen.labelMoreMatchesAvailableTypeMoreToNarrow", "Not all matches are shown. Keep typing to narrow results.") }
        static var labelMoveDown: String { tr("Screen.labelMoveDown", "Move down") }
        static var labelMoveUp: String { tr("Screen.labelMoveUp", "Move up") }
        static var labelMovesTheLosingCopyOutOfDisk: String { tr("Screen.labelMovesTheLosingCopyOutOfDisk", "Removes the other copy from disk and sets its session aside. The race results won’t be deleted.") }
        static var labelName: String { tr("Screen.labelName", "Name") }
        static var labelNameSizeOrType: String { tr("Screen.labelNameSizeOrType", "Name, size, or type") }
        static var labelNeedsApproval: String { tr("Screen.labelNeedsApproval", "Needs approval") }
        static var labelNeedsReview: String { tr("Screen.labelNeedsReview", "Needs review") }
        static var labelNeedsYou: String { tr("Screen.labelNeedsYou", "Needs you") }
        static var labelNew: String { tr("Screen.labelNew", "New") }
        static var labelNewBranch: String { tr("Screen.labelNewBranch", "New branch") }
        static var labelNewBranchName: String { tr("Screen.labelNewBranchName", "New branch name") }
        static var labelNewLine: String { tr("Screen.labelNewLine", "New line") }
        static var labelNewSession: String { tr("Screen.labelNewSession", "New session") }
        static var labelNewSessionInAChosenFolder: String { tr("Screen.labelNewSessionInAChosenFolder", "New session in a chosen folder") }
        static var labelNewSessionInFolder: String { tr("Screen.labelNewSessionInFolder", "New session in folder…") }
        // words: draft
        static var labelPausedMessage: String { tr("Screen.labelPausedMessage", "Paused, not sent") }
        static var labelNextInQueue: String { tr("Screen.labelNextInQueue", "Next in queue") }
        static var labelNextSession: String { tr("Screen.labelNextSession", "Next session") }
        static var labelNextSessionInList: String { tr("Screen.labelNextSessionInList", "Next session in list") }
        static var labelNextSessionWaitingForYou: String { tr("Screen.labelNextSessionWaitingForYou", "Next session waiting for you") }
        static var labelNextWaitingSession: String { tr("Screen.labelNextWaitingSession", "Next waiting session") }
        static var labelNoGitHere: String { tr("Screen.labelNoGitHere", "Not a Git repository") }
        static var labelNoMcpServersAddedYet: String { tr("Screen.labelNoMcpServersAddedYet", "No MCP servers added yet") }
        static var labelNoActiveRaceForThisSession: String { tr("Screen.labelNoActiveRaceForThisSession", "No race for this session") }
        static var labelNoBranch: String { tr("Screen.labelNoBranch", "No branch") }
        static var labelNoCameraAvailableOnThisDevice: String { tr("Screen.labelNoCameraAvailableOnThisDevice", "No camera available on this device.") }
        static var labelNoChanges: String { tr("Screen.labelNoChanges", "No changes") }
        static var labelNoChanges2: String { tr("Screen.labelNoChanges2", "No changes.") }
        static var labelNoConnection: String { tr("Screen.labelNoConnection", "No connection") }
        /// Where: in place of the project, where work has none. Longest: 24.
        static var labelNoFolder: String { tr("Screen.labelNoFolder", "No folder") } // words: draft
        static var labelNoFoldersHere: String { tr("Screen.labelNoFoldersHere", "No folders here") }
        static var labelNoKeySaved: String { tr("Screen.labelNoKeySaved", "No key saved") }
        static var labelNoLineChangesToShowForThis: String { tr("Screen.labelNoLineChangesToShowForThis", "No line changes to show for this file") }
        static var labelNoMessagesYetSoThereIsNothing: String { tr("Screen.labelNoMessagesYetSoThereIsNothing", "No messages yet. Nothing to restore.") }
        static var labelNoModel: String { tr("Screen.labelNoModel", "No model") }
        static func labelNoModelOnThisMacIsReady(_ value1: String) -> String { tr("Screen.labelNoModelOnThisMacIsReady", "No model on this computer is ready for “{1}”.", value1) }
        static var labelNoModelsOnThisMacYetDownload: String { tr("Screen.labelNoModelsOnThisMacYetDownload", "No models on this computer yet. Download one in LM Studio.") }
        static var labelNoOpenIssues: String { tr("Screen.labelNoOpenIssues", "No open issues.") }
        static var labelNoPhoneConnected: String { tr("Screen.labelNoPhoneConnected", "No phone connected") }
        static var labelNoPlanYet: String { tr("Screen.labelNoPlanYet", "No plan yet") }
        static var labelNoProjectsYet: String { tr("Screen.labelNoProjectsYet", "No projects yet") }
        // words: draft
        static var howAProjectGetsHere: String { tr("Screen.howAProjectGetsHere", "A folder shows up here once you start a session in it.") }
        static var labelNoSessionsWorking: String { tr("Screen.labelNoSessionsWorking", "No sessions working") }
        static var labelNoSkillsFoundAddAFolderOr: String { tr("Screen.labelNoSkillsFoundAddAFolderOr", "No skills found. Add a folder or place a SKILL.md in a project.") }
        static var labelNoToolsListedYet: String { tr("Screen.labelNoToolsListedYet", "No tools listed yet") }
        static var labelNone: String { tr("Screen.labelNone", "None") }
        static var labelNoneYet: String { tr("Screen.labelNoneYet", "None yet") }
        static var labelNotAHypergravityPairingCodeOrLink: String { tr("Screen.labelNotAHypergravityPairingCodeOrLink", "Not a Hypergravity QR code or pairing link. Open Hypergravity on your computer and choose Pair a device.") }
        static var labelNotConnected: String { tr("Screen.labelNotConnected", "Not connected") }
        static var labelNotDone: String { tr("Screen.labelNotDone", "Not done") }
        static var labelNotInOrder: String { tr("Screen.labelNotInOrder", "Not in handover order") }
        static var labelNotNow: String { tr("Screen.labelNotNow", "Not now") }
        static var labelNotReady: String { tr("Screen.labelNotReady", "Not ready") }
        static var labelNotSetUp: String { tr("Screen.labelNotSetUp", "Not set up") }
        static var labelNothingIsSentUntilYouConfirm: String { tr("Screen.labelNothingIsSentUntilYouConfirm", "Nothing is sent until you confirm.") }
        static var labelNothingToShow: String { tr("Screen.labelNothingToShow", "Nothing to show") }
        static func labelNumberInQueue(_ value1: String) -> String { tr("Screen.labelNumberInQueue", "Number {1} in queue", value1) }
        static var labelOauth: String { tr("Screen.labelOauth", "OAuth") }
        static var labelOff: String { tr("Screen.labelOff", "Off") }
        static var labelOnTheSameWiFi: String { tr("Screen.labelOnTheSameWiFi", "On the same Wi-Fi") }
        static var labelOnTheSameWiFiOrVia: String { tr("Screen.labelOnTheSameWiFiOrVia", "On the same Wi-Fi, or via relay") }
        static var labelOneMoment: String { tr("Screen.labelOneMoment", "One moment") }
        static var labelOneTimeTip: String { tr("Screen.labelOneTimeTip", "One-time tip") }
        static var labelOnlyRemoteHttpsAddressesCanBeAdded: String { tr("Screen.labelOnlyRemoteHttpsAddressesCanBeAdded", "Only remote HTTPS addresses can be added from your iPhone.") }
        static var labelOnlyRemoteHttpsAddressesCanBeSet: String { tr("Screen.labelOnlyRemoteHttpsAddressesCanBeSet", "Only remote HTTPS addresses can be set from your iPhone.") }
        static var labelOnlyTheFirstPartOfThisFile: String { tr("Screen.labelOnlyTheFirstPartOfThisFile", "Only the first part of this file is shown.") }
        static var labelOnlyWhenIdle: String { tr("Screen.labelOnlyWhenIdle", "Only when idle") }
        static var labelOnlyWhileASessionIsWorkingA: String { tr("Screen.labelOnlyWhileASessionIsWorkingA", "Your phone can reach this computer while work is running. The screen may go dark. When nothing is running, this computer sleeps as usual and can’t be reached.") }
        static var labelOpen: String { tr("Screen.labelOpen", "Open") }
        static var labelOpenLmStudio: String { tr("Screen.labelOpenLmStudio", "Open LM Studio") }
        static var labelOpenLoginItems: String { tr("Screen.labelOpenLoginItems", "Open Login Items") }
        static var labelOpenSettings: String { tr("Screen.labelOpenSettings", "Open Settings") }
        static var labelOpenTerminalHere: String { tr("Screen.labelOpenTerminalHere", "Open Terminal here") }
        static var labelOpenTerminalInFolder: String { tr("Screen.labelOpenTerminalInFolder", "Open Terminal in folder") }
        static var labelOpenAddress: String { tr("Screen.labelOpenAddress", "Open address?") }
        static var labelOpenAsDraft: String { tr("Screen.labelOpenAsDraft", "Open as draft") }
        static var labelOpenGuestLinkInYourBrowser: String { tr("Screen.labelOpenGuestLinkInYourBrowser", "Open guest link in your browser?") }
        static var labelOpenInSeparateWindow: String { tr("Screen.labelOpenInSeparateWindow", "Open in separate window") }
        static var labelOpenInWindow: String { tr("Screen.labelOpenInWindow", "Open in window") }
        static func labelOpenOn(_ value1: String, _ value2: String) -> String { tr("Screen.labelOpenOn", "Open on {1}, {2}", value1, value2) }
        static var labelOpenPullRequest: String { tr("Screen.labelOpenPullRequest", "Open pull request") }
        static var labelOpenSession: String { tr("Screen.labelOpenSession", "Open session") }
        static var labelOpenSessionInASeparateWindow: String { tr("Screen.labelOpenSessionInASeparateWindow", "Open session in a separate window") }
        static var labelOpenSessionsTo: String { tr("Screen.labelOpenSessionsTo", "Open sessions 1 to 9") }
        static var labelOpenTheWindowToSeeWhatWent: String { tr("Screen.labelOpenTheWindowToSeeWhatWent", "Open the window to see what went wrong.") }
        static var labelOpenWindow: String { tr("Screen.labelOpenWindow", "Open window") }
        static var labelOpening: String { tr("Screen.labelOpening", "Opening") }
        static var labelOpeningSession: String { tr("Screen.labelOpeningSession", "Opening session") }
        static var labelOpensASmallWindowForOneQuestion: String { tr("Screen.labelOpensASmallWindowForOneQuestion", "Opens a small window for one question. Reads files and answers. Makes no changes.") }
        static var labelOpensReadOnlyPreview: String { tr("Screen.labelOpensReadOnlyPreview", "Opens read-only preview") }
        static var labelOpensTheFile: String { tr("Screen.labelOpensTheFile", "Opens the file") }
        static var labelOpensTheFolder: String { tr("Screen.labelOpensTheFolder", "Opens the folder") }
        static var labelOpensThePlan: String { tr("Screen.labelOpensThePlan", "Opens the plan") }
        static var labelOpensTheSession: String { tr("Screen.labelOpensTheSession", "Opens the session") }
        static var labelOption: String { tr("Screen.labelOption", "Option") }
        static var labelOrTypeAnAnswer: String { tr("Screen.labelOrTypeAnAnswer", "Or type an answer") }
        static var labelOriginalFileIsMissingAndThereS: String { tr("Screen.labelOriginalFileIsMissingAndThereS", "Original file is missing and there’s no saved summary. Other files stayed unchanged.") }
        static var labelOther: String { tr("Screen.labelOther", "Other") }
        static var labelOtherAgent: String { tr("Screen.labelOtherAgent", "Other agent") }
        static var labelOtherFolders: String { tr("Screen.labelOtherFolders", "Other folders") }
        static var labelOtherOptions: String { tr("Screen.labelOtherOptions", "Other options") }
        static var labelOthersCanViewItButItCan: String { tr("Screen.labelOthersCanViewItButItCan", "Others can view it, but it can’t be merged yet.") }
        static var labelOutput: String { tr("Screen.labelOutput", "Output") }
        static var labelOutputSoFar: String { tr("Screen.labelOutputSoFar", "Output so far") }
        static var labelPid: String { tr("Screen.labelPid", "PID") }
        static func labelPid2(_ value1: String) -> String { tr("Screen.labelPid2", "PID {1}", value1) }
        static var labelPr: String { tr("Screen.labelPr", "PR") }
        static var labelPair: String { tr("Screen.labelPair", "Pair") }
        static var labelPairAPhone: String { tr("Screen.labelPairAPhone", "Pair a device") }
        static var labelPairAPhone2: String { tr("Screen.labelPairAPhone2", "Pair a device…") }
        static var labelPairAgainWithANewCode: String { tr("Screen.labelPairAgainWithANewCode", "Pair again with a new QR code") }
        static var labelPairAnother: String { tr("Screen.labelPairAnother", "Pair another") }
        static var labelPairAnotherPhone: String { tr("Screen.labelPairAnotherPhone", "Pair another phone") }
        static var labelPairManually: String { tr("Screen.labelPairManually", "Pair manually") }
        static func labelPairWithInstead(_ value1: String) -> String { tr("Screen.labelPairWithInstead", "Pair with {1} instead?", value1) }
        static var labelPairYourPhone: String { tr("Screen.labelPairYourPhone", "Pair your phone") }
        static func labelPairedOn(_ value1: String) -> String { tr("Screen.labelPairedOn", "Paired on {1}", value1) }
        static func labelPairedWith(_ value1: String) -> String { tr("Screen.labelPairedWith", "Paired with {1}", value1) }
        static var labelPairingCode: String { tr("Screen.labelPairingCode", "Pairing code") }
        static var labelPairingLinkFromAnotherMac: String { tr("Screen.labelPairingLinkFromAnotherMac", "Pairing link from another computer") } // words: draft
        static var labelPaste: String { tr("Screen.labelPaste", "Paste") }
        static var labelPasteLink: String { tr("Screen.labelPasteLink", "Paste link") }
        static var labelPastePairingLink: String { tr("Screen.labelPastePairingLink", "Paste pairing link") }
        static var labelPasteThePairingLinkFromYourMac2: String { tr("Screen.labelPasteThePairingLinkFromYourMac2", "Paste the pairing link from your computer to fill in the fields.") }
        static var labelPasteThePairingLinkFromYourMac: String { tr("Screen.labelPasteThePairingLinkFromYourMac", "Paste the pairing link from your computer.") }
        static var labelPath: String { tr("Screen.labelPath", "Path") }
        static var labelPhoneConnected: String { tr("Screen.labelPhoneConnected", "Phone connected") }
        static var labelPhones: String { tr("Screen.labelPhones", "Phones") }
        static var labelPinOrUnpinSession: String { tr("Screen.labelPinOrUnpinSession", "Pin or unpin session") }
        static var labelPipe: String { tr("Screen.labelPipe", "Pipe") }
        static var labelPlan: String { tr("Screen.labelPlan", "Plan") }
        static var labelPointYourCameraAtThePairingCode: String { tr("Screen.labelPointYourCameraAtThePairingCode", "Point your camera at the QR code.") }
        static func labelPortStopsWhenYouQuit(_ value1: String) -> String { tr("Screen.labelPortStopsWhenYouQuit", "Port {1}. Stops when you quit.", value1) }
        static var labelPressNewShortcut: String { tr("Screen.labelPressNewShortcut", "Press new shortcut") }
        static var labelPreviousSession: String { tr("Screen.labelPreviousSession", "Previous session") }
        static var labelPreviousSessionInList: String { tr("Screen.labelPreviousSessionInList", "Previous session in list") }
        static var labelProcess: String { tr("Screen.labelProcess", "Process") }
        static var labelProject: String { tr("Screen.labelProject", "Project") }
        static var labelProjectPath: String { tr("Screen.labelProjectPath", "Project path") }
        static var labelPullRequest2: String { tr("Screen.labelPullRequest2", "Pull request") }
        static var labelPullRequestTitle: String { tr("Screen.labelPullRequestTitle", "Pull request title") }
        static func labelPullRequest(_ value1: String) -> String { tr("Screen.labelPullRequest", "Pull request {1}", value1) }
        static var labelPush: String { tr("Screen.labelPush", "Push") }
        static var labelPushAfterCommit: String { tr("Screen.labelPushAfterCommit", "Push after commit") }
        static var labelPushAndOpen: String { tr("Screen.labelPushAndOpen", "Push and open") }
        static var labelPushCommits: String { tr("Screen.labelPushCommits", "Push commits") }
        static var labelPushOnly: String { tr("Screen.labelPushOnly", "Push only") }
        static var labelPushed: String { tr("Screen.labelPushed", "Pushed") }
        static var labelPushing: String { tr("Screen.labelPushing", "Pushing") }
        static var labelPutSessionAside: String { tr("Screen.labelPutSessionAside", "Set session aside") }
        static var labelQuarantine: String { tr("Screen.labelQuarantine", "Quarantine") }
        static var labelQueue: String { tr("Screen.labelQueue", "Queue") }
        static var labelQuickQuestion: String { tr("Screen.labelQuickQuestion", "Quick question") }
        static var labelQuickQuestionShortcut: String { tr("Screen.labelQuickQuestionShortcut", "Quick question shortcut") }
        static var labelQuit: String { tr("Screen.labelQuit", "Quit") }
        static var labelQuitHypergravity: String { tr("Screen.labelQuitHypergravity", "Quit Hypergravity") }
        static var labelQuittingStopsOngoingWorkAndYourPhone: String { tr("Screen.labelQuittingStopsOngoingWorkAndYourPhone", "Quitting stops ongoing work, and your phone can’t reach this computer until you reopen Hypergravity. Messages and file changes so far are kept.") }
        static var labelRace: String { tr("Screen.labelRace", "Race") }
        static var labelReachThisMacFromAnywhere: String { tr("Screen.labelReachThisMacFromAnywhere", "Reach this computer from anywhere") }
        static var labelReadThisWebPage: String { tr("Screen.labelReadThisWebPage", "Read this web page?") }
        static var labelReadOnly: String { tr("Screen.labelReadOnly", "Read-only") }
        static var labelReadsAndAnswersMakesNoChanges: String { tr("Screen.labelReadsAndAnswersMakesNoChanges", "Reads and answers. Makes no changes.") }
        static var labelReadsAndPlansFirstMakesNoChanges: String { tr("Screen.labelReadsAndPlansFirstMakesNoChanges", "Reads and plans first. Makes no changes.") }
        static var labelReady: String { tr("Screen.labelReady", "Ready") }
        static var labelReadyToMerge: String { tr("Screen.labelReadyToMerge", "Ready to merge") }
        static var labelRecommended: String { tr("Screen.labelRecommended", "Recommended") }
        static var labelReconnectingToHypergravityYourConversationIsSafe: String { tr("Screen.labelReconnectingToHypergravityYourConversationIsSafe", "Reconnecting to Hypergravity. Your conversation is safe.") }
        static var labelRedo: String { tr("Screen.labelRedo", "Redo") }
        static var labelRelay: String { tr("Screen.labelRelay", "Relay") }
        static var labelRelayOnly: String { tr("Screen.labelRelayOnly", "Relay only") }
        static var labelRelayRoom: String { tr("Screen.labelRelayRoom", "Relay room") }
        static var labelReload: String { tr("Screen.labelReload", "Reload") }
        static var labelRemove: String { tr("Screen.labelRemove", "Remove") }
        static var labelRemoveImage: String { tr("Screen.labelRemoveImage", "Remove image") }
        static func labelRemoveImage2(_ value1: String) -> String { tr("Screen.labelRemoveImage2", "Remove image {1}", value1) }
        static var labelRemoveLosingCopy: String { tr("Screen.labelRemoveLosingCopy", "Remove the other copy?") }
        static func labelRemoveWindowCapture(_ value1: String) -> String { tr("Screen.labelRemoveWindowCapture", "Remove window capture {1}", value1) }
        static func labelRemove2(_ value1: String) -> String { tr("Screen.labelRemove2", "Remove {1}", value1) }
        static func labelRemoveSessionsStay(_ value1: String) -> String { tr("Screen.labelRemoveSessionsStay", "Remove {1}? Your sessions won’t be deleted.", value1) }
        static var labelRemovedLines: String { tr("Screen.labelRemovedLines", "Removed lines") }
        static func labelRemovesThatCreatedLater(_ count: Int, _ value1: String) -> String { trPlural("Screen.labelRemovesThatCreatedLater", count, "Removes {1} that was created later.", "Removes {1} that were created later.", value1) }
        static var labelRemovingCopy: String { tr("Screen.labelRemovingCopy", "Removing copy") }
        static var labelRename2: String { tr("Screen.labelRename2", "Rename") }
        static var labelRenameSession: String { tr("Screen.labelRenameSession", "Rename session") }
        static var labelRenamed: String { tr("Screen.labelRenamed", "Renamed") }
        static var labelRename: String { tr("Screen.labelRename", "Rename…") }
        static var labelResetColors: String { tr("Screen.labelResetColors", "Reset colors") }
        static func labelResetTo(_ value1: String) -> String { tr("Screen.labelResetTo", "Reset to {1}", value1) }
        static var labelRestore: String { tr("Screen.labelRestore", "Restore") }
        static var labelRestoreFilesToBeforeThis: String { tr("Screen.labelRestoreFilesToBeforeThis", "Restore files to before this") }
        static var labelRestoreFilesToBeforeThis2: String { tr("Screen.labelRestoreFilesToBeforeThis2", "Restore files to before this…") }
        static var labelRestoreFilesToHowTheyWereBefore: String { tr("Screen.labelRestoreFilesToHowTheyWereBefore", "Restore files to how they were before a message") }
        static func labelRestore2(_ value1: String) -> String { tr("Screen.labelRestore2", "Restore {1}", value1) }
        static func labelRestoreRemove(_ value1: String, _ value2: String) -> String { tr("Screen.labelRestoreRemove", "Restore {1}, remove {2}", value1, value2) }
        static func labelRestoresAndRemovesThatCreatedLater(_ count: Int, _ value1: String, _ value2: String) -> String { trPlural("Screen.labelRestoresAndRemovesThatCreatedLater", count, "Restores {1} and removes {2} that was created later.", "Restores {1} and removes {2} that were created later.", value1, value2) }
        static func labelRestores(_ value1: String) -> String { tr("Screen.labelRestores", "Restores {1}.", value1) }
        static var labelRetrying2: String { tr("Screen.labelRetrying2", "Retrying") }
        static var labelReturn: String { tr("Screen.labelReturn", "Return") }
        static var labelReturnQueuesThisSteerNowInterruptsThe: String { tr("Screen.labelReturnQueuesThisSteerNowInterruptsThe", "Return queues this. “Steer now” interrupts the agent.") }
        static var labelReviewTheChangesInThisFolderAnd: String { tr("Screen.labelReviewTheChangesInThisFolderAnd", "Review the changes in this folder and explain each one. Do not edit files.") }
        static var labelRightArrow: String { tr("Screen.labelRightArrow", "Right arrow") }
        static var labelRights: String { tr("Screen.labelRights", "Rights") }
        static var labelRunAgentsAndModelsOnYourMac: String { tr("Screen.labelRunAgentsAndModelsOnYourMac", "Run agents and models on your computer. Follow their work here.") }
        static var labelRunHygFromAnyFolderToStart: String { tr("Screen.labelRunHygFromAnyFolderToStart", "Run `hyg` from any folder to start sessions, follow progress, and get answers.") }
        static func labelRunHygFromAnyFolderInstalledAt(_ value1: String) -> String { tr("Screen.labelRunHygFromAnyFolderInstalledAt", "Run `hyg` from any folder. Installed at {1}.", value1) }
        static var labelRunThisCommand: String { tr("Screen.labelRunThisCommand", "Run this command?") }
        static var labelRunning: String { tr("Screen.labelRunning", "Running") }
        static var labelRunningATool: String { tr("Screen.labelRunningATool", "Running a tool") }
        static var labelRunningInThisApp: String { tr("Screen.labelRunningInThisApp", "Running in this app") }
        static var labelRunningOutsideThisApp: String { tr("Screen.labelRunningOutsideThisApp", "Running outside this app") }
        static var labelRunsAgentsAndModelsOnYourMac: String { tr("Screen.labelRunsAgentsAndModelsOnYourMac", "Runs agents and models on your computer. Hypergravity has no account and stores nothing online.") }
        static var labelSkillMd: String { tr("Screen.labelSkillMd", "SKILL.md") }
        static var labelSkillMdPreview: String { tr("Screen.labelSkillMdPreview", "SKILL.md preview") }
        static var labelSshAlias: String { tr("Screen.labelSshAlias", "SSH alias") }
        static var labelSameErrorLimitTo: String { tr("Screen.labelSameErrorLimitTo", "Same error count before telling the model (2 to 20)") } // words: draft
        static var labelSameNetwork: String { tr("Screen.labelSameNetwork", "Same network") }
        static var labelSat: String { tr("Screen.labelSat", "Sat") }
        static var labelSave: String { tr("Screen.labelSave", "Save") }
        static var labelSaveKey: String { tr("Screen.labelSaveKey", "Save key") }
        static var labelSaved: String { tr("Screen.labelSaved", "Saved") }
        static var labelSavedKeyCouldnTBeReadEnter: String { tr("Screen.labelSavedKeyCouldnTBeReadEnter", "Couldn’t read the saved key. Enter it again.") }
        static var labelSavedOnYourMac: String { tr("Screen.labelSavedOnYourMac", "Saved on your computer") }
        static var labelSaved2: String { tr("Screen.labelSaved2", "Saved") }
        static var labelSaving: String { tr("Screen.labelSaving", "Saving") }
        static var labelScanCode: String { tr("Screen.labelScanCode", "Scan code") }
        static var labelScanPairingCode: String { tr("Screen.labelScanPairingCode", "Scan pairing code") }
        static var labelScope: String { tr("Screen.labelScope", "Scope") }
        static var labelScripts: String { tr("Screen.labelScripts", "Scripts") }
        static var labelSearchAndOpenASession: String { tr("Screen.labelSearchAndOpenASession", "Search and open a session") }
        static var labelSearchModels: String { tr("Screen.labelSearchModels", "Search models") }
        static var labelSearchSessions: String { tr("Screen.labelSearchSessions", "Search sessions") }
        static var labelSearchTheWeb: String { tr("Screen.labelSearchTheWeb", "Search the web?") }
        static var labelSearching: String { tr("Screen.labelSearching", "Loading") }
        static var labelSecretKey: String { tr("Screen.labelSecretKey", "Secret key") }
        static var labelSecretValue: String { tr("Screen.labelSecretValue", "Secret value") }
        static var labelSelectAll: String { tr("Screen.labelSelectAll", "Select all") }
        static func labelSelectedAgentIsnTReadyFor(_ value1: String) -> String { tr("Screen.labelSelectedAgentIsnTReadyFor", "The selected agent isn’t ready for “{1}”.", value1) }
        static var labelSend: String { tr("Screen.labelSend", "Send") }
        static var labelSendAnswer: String { tr("Screen.labelSendAnswer", "Send answer") }
        static var labelSendMessage: String { tr("Screen.labelSendMessage", "Send message") }
        static var labelSendNow: String { tr("Screen.labelSendNow", "Send now") }
        static var labelSendsAfterTheCurrentRunFinishes: String { tr("Screen.labelSendsAfterTheCurrentRunFinishes", "Sends after the current run finishes") }
        static var labelSentWhileWorking2: String { tr("Screen.labelSentWhileWorking2", "Sent while working") }
        static func labelSentWhileWorking(_ value1: String) -> String { tr("Screen.labelSentWhileWorking", "Sent while working, {1}", value1) }
        static var labelServerUrl: String { tr("Screen.labelServerUrl", "Server address") }
        static var labelServices: String { tr("Screen.labelServices", "Services") }
        static var labelSession: String { tr("Screen.labelSession", "Session") }
        static var labelSessionCopyOnThisMac: String { tr("Screen.labelSessionCopyOnThisMac", "Session copy on this computer") }
        static var labelSessionDeleted: String { tr("Screen.labelSessionDeleted", "Session deleted") }
        static var labelSessionName: String { tr("Screen.labelSessionName", "Session name") }
        static var labelSessionOrder: String { tr("Screen.labelSessionOrder", "Session order") }
        static var labelSessions: String { tr("Screen.labelSessions", "Sessions") }
        static var labelSessionsList: String { tr("Screen.labelSessionsList", "Sessions list") }
        static var labelSessionsThatWereWorkingContinueOnYour: String { tr("Screen.labelSessionsThatWereWorkingContinueOnYour", "Sessions that were working continue on your computer. Updates appear once reconnected.") }
        static var labelSettings: String { tr("Screen.labelSettings", "Settings") }
        static var labelSettings2: String { tr("Screen.labelSettings2", "Settings…") }
        static var labelShortcut: String { tr("Screen.labelShortcut", "Shortcut") }
        static func labelShortcutForIsListedMoreThanOnce(_ value1: String) -> String { tr("Screen.labelShortcutForIsListedMoreThanOnce", "More than one shortcut is listed for {1}.", value1) }
        static var labelShow: String { tr("Screen.labelShow", "Show") }
        static func labelShow2(_ value: String) -> String { tr("Screen.labelShow2", "Show {1}", value) }
        static var labelShowAll: String { tr("Screen.labelShowAll", "Show all") }
        static func labelShowAll2(_ value1: String) -> String { tr("Screen.labelShowAll2", "Show all {1}", value1) }
        static func labelShowAllLines(_ value1: String) -> String { tr("Screen.labelShowAllLines", "Show all {1} lines", value1) }
        static var labelShowChanges: String { tr("Screen.labelShowChanges", "Show changes") }
        static var labelShowDetails: String { tr("Screen.labelShowDetails", "Show details") }
        static func labelShowEarlierMore(_ value1: String) -> String { tr("Screen.labelShowEarlierMore", "Show earlier, {1} more", value1) }
        static var labelShowFewer: String { tr("Screen.labelShowFewer", "Show fewer") }
        static var labelShowFolderInFinder: String { tr("Screen.labelShowFolderInFinder", "Show folder in Finder") }
        static var labelShowFullFile: String { tr("Screen.labelShowFullFile", "Show full file") }
        static var labelShowInFinder: String { tr("Screen.labelShowInFinder", "Show in Finder") }
        static var labelShowLess: String { tr("Screen.labelShowLess", "Show less") }
        static var labelShowLog: String { tr("Screen.labelShowLog", "Show log") }
        static var labelShowMore: String { tr("Screen.labelShowMore", "Show more") }
        static var labelShowMoreArchivedSessions: String { tr("Screen.labelShowMoreArchivedSessions", "Load more archived") }
        static var labelShowOrHideChanges: String { tr("Screen.labelShowOrHideChanges", "Show or hide changes") }
        static var labelShowOrHideFiles: String { tr("Screen.labelShowOrHideFiles", "Show or hide files") }
        static var labelShowOrHidePlan: String { tr("Screen.labelShowOrHidePlan", "Show or hide plan") }
        static var labelShowOrHideSessions: String { tr("Screen.labelShowOrHideSessions", "Show or hide sessions") }
        static var labelShowOtherAgentSteps: String { tr("Screen.labelShowOtherAgentSteps", "Show other agent steps") }
        static var labelShowSessions: String { tr("Screen.labelShowSessions", "Show sessions") }
        static var labelShowSidebar: String { tr("Screen.labelShowSidebar", "Show sidebar") }
        static func labelShowEarlier(_ value1: String) -> String { tr("Screen.labelShowEarlier", "Show {1} earlier", value1) }
        static func labelShowMoreLines(_ value1: String) -> String { tr("Screen.labelShowMoreLines", "Show {1} more lines", value1) }
        static var labelShowsCapturedText: String { tr("Screen.labelShowsCapturedText", "Shows captured text") }
        static var labelShowsChanges: String { tr("Screen.labelShowsChanges", "Shows changes") }
        static var labelShowsDetails: String { tr("Screen.labelShowsDetails", "Shows details") }
        static var labelShowsFullThought: String { tr("Screen.labelShowsFullThought", "Shows full thought") }
        static var labelShowsModelsAndMemory: String { tr("Screen.labelShowsModelsAndMemory", "Shows models and memory") }
        static var labelShowsNextChange: String { tr("Screen.labelShowsNextChange", "Shows next change") }
        static var labelShowsOtherAgentSteps: String { tr("Screen.labelShowsOtherAgentSteps", "Shows other agent steps") }
        static var labelShowsParts: String { tr("Screen.labelShowsParts", "Shows parts") }
        static var labelShowsSessions: String { tr("Screen.labelShowsSessions", "Shows sessions") }
        static var labelShowsSteps: String { tr("Screen.labelShowsSteps", "Shows steps") }
        static var labelShowsThePlan: String { tr("Screen.labelShowsThePlan", "Shows the plan") }
        static var labelShowsWhatChanged: String { tr("Screen.labelShowsWhatChanged", "Shows what changed") }
        static var labelSideBySide: String { tr("Screen.labelSideBySide", "Side by side") }
        static var labelSidePanel: String { tr("Screen.labelSidePanel", "Side panel") }
        static var labelSignInNeeded: String { tr("Screen.labelSignInNeeded", "Sign-in needed") }
        static var labelSingleColumn: String { tr("Screen.labelSingleColumn", "Single column") }
        static var labelSkipped: String { tr("Screen.labelSkipped", "Skipped") }
        static var labelSlash: String { tr("Screen.labelSlash", "Slash") }
        static var labelSmallTip: String { tr("Screen.labelSmallTip", "Small tip") }
        static var labelSource: String { tr("Screen.labelSource", "Source") }
        static var labelSpace: String { tr("Screen.labelSpace", "Space") }
        static var labelStart: String { tr("Screen.labelStart", "Start") }
        static var labelStartLmStudio: String { tr("Screen.labelStartLmStudio", "Start LM Studio") }
        static var labelStarted: String { tr("Screen.labelStarted", "Started") }
        static var labelStarting: String { tr("Screen.labelStarting", "Starting") }
        static var labelStartingCopies: String { tr("Screen.labelStartingCopies", "Starting 2 copies") }
        static var labelSteerAgentWhileWorking: String { tr("Screen.labelSteerAgentWhileWorking", "Steer agent while working") }
        static var labelSteerNow: String { tr("Screen.labelSteerNow", "Steer now") }
        static var labelSteerNowInterruptsTheAgent: String { tr("Screen.labelSteerNowInterruptsTheAgent", "“Steer now” interrupts the agent.") }
        static func labelStep2(_ value1: String) -> String { tr("Screen.labelStep2", "Step {1}", value1) }
        static var labelStop: String { tr("Screen.labelStop", "Stop") }
        static var labelStopRun: String { tr("Screen.labelStopRun", "Stop run") }
        static var labelStopped: String { tr("Screen.labelStopped", "Stopped") }
        static func labelStoppedBecause(_ value1: String) -> String { tr("Screen.labelStoppedBecause", "Stopped because {1}.", value1) }
        static var labelStoppedWithAnError: String { tr("Screen.labelStoppedWithAnError", "Stopped with an error") }
        static var labelStopping: String { tr("Screen.labelStopping", "Stopping") }
        static var labelSun: String { tr("Screen.labelSun", "Sun") }
        static var labelSupportHypergravity: String { tr("Screen.labelSupportHypergravity", "Support Hypergravity") }
        static var labelSwiftmathLicense: String { tr("Screen.labelSwiftmathLicense", "SwiftMath license") }
        static var labelSwitchAgentOrModel: String { tr("Screen.labelSwitchAgentOrModel", "Switch agent or model") }
        static var labelSwitchBetweenByStateAndByProject: String { tr("Screen.labelSwitchBetweenByStateAndByProject", "Switch between “By state” and “By project”") }
        static var labelSwitchListOrder: String { tr("Screen.labelSwitchListOrder", "Switch list order") }
        static var labelTab: String { tr("Screen.labelTab", "Tab") }
        static var labelTableOmitted: String { tr("Screen.labelTableOmitted", "Table omitted.") }
        static var labelTask: String { tr("Screen.labelTask", "Task") }
        static var labelTerminal: String { tr("Screen.labelTerminal", "Terminal") }
        static func labelText(_ value1: String) -> String { tr("Screen.labelText", "Text {1}", value1) }
        static var labelThankYou: String { tr("Screen.labelThankYou", "Thank you") }
        static var labelThatConversationIsnTOnThisIphone: String { tr("Screen.labelThatConversationIsnTOnThisIphone", "That conversation isn’t on this iPhone anymore.") }
        static func labelTheAppStoreCouldnTVerifyThe(_ value1: String) -> String { tr("Screen.labelTheAppStoreCouldnTVerifyThe", "The App Store couldn’t verify the tip. {1}", value1) }
        static var labelTheAgentWritesAPlanForLonger: String { tr("Screen.labelTheAgentWritesAPlanForLonger", "The agent writes a plan for longer work, or when you choose Plan.") }
        static func labelTheBackgroundServiceStoppedTimesAndRestarts(_ value1: String) -> String { tr("Screen.labelTheBackgroundServiceStoppedTimesAndRestarts", "The background service stopped {1} times and restarted each time. Check the log for details.", value1) }
        static var labelTheConnectionToYourMacIsEncrypted2: String { tr("Screen.labelTheConnectionToYourMacIsEncrypted2", "The connection to your computer is now encrypted. Scan the QR code on your computer to pair again.") }
        static var labelTheConnectionToYourMacIsEncrypted: String { tr("Screen.labelTheConnectionToYourMacIsEncrypted", "The connection to your computer is now encrypted. Update Hypergravity on your computer, then scan the new QR code.") }
        static var labelTheConnectionToYourIphoneIsEncrypted: String { tr("Screen.labelTheConnectionToYourIphoneIsEncrypted", "The connection to your iPhone is encrypted now. Update Hypergravity on your iPhone, then scan this QR code to pair again. Anyone with this QR code can access this computer’s sessions, so keep it private.") }
        static var labelTheFileWasnTChangedRestoreA: String { tr("Screen.labelTheFileWasnTChangedRestoreA", "The file wasn’t changed. Restore a backup, or move the file aside to start fresh. If you start fresh, paired devices will need to pair again.") }
        static var labelTheFolderYouChoose: String { tr("Screen.labelTheFolderYouChoose", "The folder you choose") }
        static var labelTheReplyDidNotMatchThisRequest: String { tr("Screen.labelTheReplyDidNotMatchThisRequest", "The response didn’t match this request.") }
        static var labelThinking: String { tr("Screen.labelThinking", "Thinking") }
        static var labelThisMac: String { tr("Screen.labelThisMac", "Model on this computer") }
        static var labelThisMacRunsTheSessionsFromYour: String { tr("Screen.labelThisMacRunsTheSessionsFromYour", "This computer runs the sessions. From your phone, start work, follow progress, and approve changes. Your phone can connect only while Hypergravity is open on this computer.") }
        static var labelThisCanTakeAMinute: String { tr("Screen.labelThisCanTakeAMinute", "This can take a minute.") }
        static var labelThisDeviceForgetsYourMacAndIts: String { tr("Screen.labelThisDeviceForgetsYourMacAndIts", "Removes the pairing keys, drafts, and waiting messages for your computer from this iPhone. Sessions on your computer won’t be deleted.") }
        static var labelThisFolderIsnTTrackedByGit: String { tr("Screen.labelThisFolderIsnTTrackedByGit", "This folder isn’t tracked by Git, so changes can’t be compared here. Every change is in the conversation.") }
        static var labelThisIsnTAPairingLinkCopy: String { tr("Screen.labelThisIsnTAPairingLinkCopy", "This isn’t a pairing link. Copy it again from Hypergravity on your computer.") }
        static var labelThisModelDoesnTSupportImagesChoose: String { tr("Screen.labelThisModelDoesnTSupportImagesChoose", "This model doesn’t support images. Choose another model.") }
        static func labelThisModelNeedsOfMemoryMoreThan(_ value1: String, _ value2: String, _ value3: String) -> String { tr("Screen.labelThisModelNeedsOfMemoryMoreThan", "This model needs {1} of memory, more than your {2} gives models. Loading it may slow down your {3} or fail.", value1, value2, value3) }
        static func labelThisModelUses(_ value1: String) -> String { tr("Screen.labelThisModelUses", "This model uses {1} of memory.", value1) }
        static var labelThisPage: String { tr("Screen.labelThisPage", "This page") }
        static var labelThisPairing: String { tr("Screen.labelThisPairing", "This pairing") }
        static var labelThisSessionWillUseItOnceLoaded: String { tr("Screen.labelThisSessionWillUseItOnceLoaded", "This session will use it once loaded.") }
        static var labelThisTakesAMoment: String { tr("Screen.labelThisTakesAMoment", "This takes a moment.") }
        static var labelThought: String { tr("Screen.labelThought", "Thought") }
        static func labelThoughtFor(_ value1: String) -> String { tr("Screen.labelThoughtFor", "Thought for {1}", value1) }
        static var labelThu: String { tr("Screen.labelThu", "Thu") }
        static var labelTilde: String { tr("Screen.labelTilde", "Tilde") }
        static func labelTimeoutS(_ value1: String) -> String { tr("Screen.labelTimeoutS", "Timeout: {1} s", value1) }
        static var labelTip: String { tr("Screen.labelTip", "Tip") }
        static func labelTip2(_ value1: String) -> String { tr("Screen.labelTip2", "Tip {1}", value1) }
        static var labelTitlesHiddenOnLockScreen: String { tr("Screen.labelTitlesHiddenOnLockScreen", "Titles hidden on Lock Screen") }
        static var labelTitlesShownOnLockScreen: String { tr("Screen.labelTitlesShownOnLockScreen", "Titles shown on Lock Screen") }
        static var labelToConnectAwayFromHomePairAgain: String { tr("Screen.labelToConnectAwayFromHomePairAgain", "To connect away from home, pair again while Hypergravity on your computer is connected to the relay.") }
        static var labelToDo: String { tr("Screen.labelToDo", "To do") }
        static func labelToday(_ value1: String) -> String { tr("Screen.labelToday", "Today {1}", value1) }
        static var labelTooManyTools: String { tr("Screen.labelTooManyTools", "Too many tools") }
        static var labelTools: String { tr("Screen.labelTools", "Tools") }
        static var labelTryAgain: String { tr("Screen.labelTryAgain", "Try again") }
        static var labelTryNow: String { tr("Screen.labelTryNow", "Try now") }
        static var labelTue: String { tr("Screen.labelTue", "Tue") }
        static var labelTurnOnAuto2: String { tr("Screen.labelTurnOnAuto2", "Turn on Auto") }
        static var labelTurnOnAuto: String { tr("Screen.labelTurnOnAuto", "Turn on Auto?") }
        static var labelTurnsTheCameraLightOff: String { tr("Screen.labelTurnsTheCameraLightOff", "Turns the camera light off") }
        static var labelTurnsTheCameraLightOn: String { tr("Screen.labelTurnsTheCameraLightOn", "Turns the camera light on") }
        static var labelTypeAtTheLastTap: String { tr("Screen.labelTypeAtTheLastTap", "Type where you last tapped") }
        static func labelUncommittedChangesOn(_ value: String, _ summary: String) -> String { tr("Screen.labelUncommittedChangesOn", "Uncommitted changes on {1}. {2}.", value, summary) }
        static func labelUncommittedChanges(_ value1: String) -> String { tr("Screen.labelUncommittedChanges", "Uncommitted changes. {1}.", value1) }
        static func labelUncommittedChanges2(_ value1: String, _ value2: String) -> String { tr("Screen.labelUncommittedChanges2", "Uncommitted changes{1}. {2}.", value1, value2) }
        static var labelUndo: String { tr("Screen.labelUndo", "Undo") }
        static var labelUndoLastListChange: String { tr("Screen.labelUndoLastListChange", "Undo last list change") }
        static var labelUnknown: String { tr("Screen.labelUnknown", "Unknown") }
        static func labelUnknownCommand(_ value1: String) -> String { tr("Screen.labelUnknownCommand", "Unknown command: {1}.", value1) }
        static func labelUnknownModeUseAskPlanAgentOr(_ value1: String) -> String { tr("Screen.labelUnknownModeUseAskPlanAgentOr", "Unknown mode “{1}”. Use Ask, Plan, Confirm, or Auto.", value1) } // words: draft
        static var labelUnpair2: String { tr("Screen.labelUnpair2", "Unpair") }
        static var labelUnpairYourMac: String { tr("Screen.labelUnpairYourMac", "Unpair your computer") }
        static func labelUnpair(_ value1: String) -> String { tr("Screen.labelUnpair", "Unpair {1}?", value1) }
        static func labelUnrecognizedKey(_ value1: String) -> String { tr("Screen.labelUnrecognizedKey", "Unrecognized key: {1}.", value1) }
        static var labelUnrestricted: String { tr("Screen.labelUnrestricted", "Unrestricted") }
        static var labelUp: String { tr("Screen.labelUp", "Up") }
        static var labelUpArrow: String { tr("Screen.labelUpArrow", "Up arrow") }
        static var labelUpToDate: String { tr("Screen.labelUpToDate", "Up to date") }
        static func labelUpTo(_ value1: String) -> String { tr("Screen.labelUpTo", "Up to {1}", value1) }
        static var labelUpdateHypergravityOnYourMacThenScan: String { tr("Screen.labelUpdateHypergravityOnYourMacThenScan", "Update Hypergravity on your computer, then scan the new QR code.") }
        static var labelUse2: String { tr("Screen.labelUse2", "Use") }
        static var labelUseAnyway: String { tr("Screen.labelUseAnyway", "Use anyway") }
        static var labelUseSelectionForFind: String { tr("Screen.labelUseSelectionForFind", "Use selection for Find") }
        static var labelUseThisFolder: String { tr("Screen.labelUseThisFolder", "Use this folder") }
        static var labelUseWithYourPhone: String { tr("Screen.labelUseWithYourPhone", "Use with your phone") }
        static func labelUse3(_ value1: String) -> String { tr("Screen.labelUse3", "Use {1}", value1) }
        static func labelUse(_ value1: String) -> String { tr("Screen.labelUse", "Use {1}?", value1) }
        static var labelUseLoadLater: String { tr("Screen.labelUseLoadLater", "Use, load later") }
        static func labelUsedByOfAgents(_ value1: String, _ value2: String) -> String { tr("Screen.labelUsedByOfAgents", "Used by {1} of {2} agents", value1, value2) }
        static var labelUsesAnEndToEndEncryptedRelay: String { tr("Screen.labelUsesAnEndToEndEncryptedRelay", "Uses an end-to-end encrypted relay that only forwards sealed messages and can’t read them. When off, paired devices connect only on the same network.") }
        static func labelVersion(_ value1: String) -> String { tr("Screen.labelVersion", "Version {1}", value1) }
        static var labelViaTailscale: String { tr("Screen.labelViaTailscale", "Via Tailscale") }
        static var labelViaRelay: String { tr("Screen.labelViaRelay", "Via relay") }
        static var labelView: String { tr("Screen.labelView", "View") }
        static var labelViewProgress: String { tr("Screen.labelViewProgress", "View progress") }
        static var labelWaitForTheCurrentChangeToFinish: String { tr("Screen.labelWaitForTheCurrentChangeToFinish", "Wait for the current change to finish.") }
        static var labelWaiting: String { tr("Screen.labelWaiting", "Waiting") }
        static var labelWaitingForAPhone: String { tr("Screen.labelWaitingForAPhone", "Waiting for a phone") }
        static var labelWaitingForApproval: String { tr("Screen.labelWaitingForApproval", "Waiting for approval") }
        static var labelWaitingForApprovalThankYou: String { tr("Screen.labelWaitingForApprovalThankYou", "Waiting for approval. Thank you.") }
        static var labelWaitingForSignIn: String { tr("Screen.labelWaitingForSignIn", "Waiting for sign-in") }
        static var labelWaitingForYou: String { tr("Screen.labelWaitingForYou", "Waiting for you") }
        static var labelWaitingForYourMacToRespond: String { tr("Screen.labelWaitingForYourMacToRespond", "Waiting for your computer to respond") }
        static var labelWaitingForYourAnswer: String { tr("Screen.labelWaitingForYourAnswer", "Waiting for your answer") }
        static var labelWasLoadingAModel: String { tr("Screen.labelWasLoadingAModel", "Was loading a model") }
        static var labelWasThinking: String { tr("Screen.labelWasThinking", "Was thinking") }
        static var labelWasWaitingForYou: String { tr("Screen.labelWasWaitingForYou", "Was waiting for you") }
        static func labelWasWorkingIn(_ value1: String) -> String { tr("Screen.labelWasWorkingIn", "Was working in {1}", value1) }
        static var labelWasWriting: String { tr("Screen.labelWasWriting", "Was writing") }
        static var labelWebOff: String { tr("Screen.labelWebOff", "Web access off") }
        static var labelWebOn: String { tr("Screen.labelWebOn", "Web access on") }
        static var labelWed: String { tr("Screen.labelWed", "Wed") }
        static var labelWelcome: String { tr("Screen.labelWelcome", "Welcome") }
        static var labelWhereCommandsCanWrite: String { tr("Screen.labelWhereCommandsCanWrite", "Where commands can write") }
        static var labelWiFi: String { tr("Screen.labelWiFi", "Wi-Fi") }
        static var labelWiFiAddress: String { tr("Screen.labelWiFiAddress", "Wi-Fi address") }
        static var labelWillBeRemoved: String { tr("Screen.labelWillBeRemoved", "Will be removed") }
        static var labelWillBeRestored: String { tr("Screen.labelWillBeRestored", "Will be restored") }
        static var labelWindow: String { tr("Screen.labelWindow", "Window") }
        // words: draft
        static func whereTheLinkIs(_ button: String) -> String { tr("Screen.whereTheLinkIs", "Open Hypergravity on your computer and choose “{1}”.", "\(button)") }
        static var labelWorkFromYourPhone: String { tr("Screen.labelWorkFromYourPhone", "Work from your phone") }
        static var labelWorking: String { tr("Screen.labelWorking", "Working") }
        static var labelWorkspaceEditsAreAllowedUnapprovedCommandsWait: String { tr("Screen.labelWorkspaceEditsAreAllowedUnapprovedCommandsWait", "Project file edits are allowed. Unapproved commands wait for you.") }
        static var labelWriting: String { tr("Screen.labelWriting", "Writing") }
        static func labelYesterday(_ value1: String) -> String { tr("Screen.labelYesterday", "Yesterday {1}", value1) }
        static var labelYouCanChangeBothInSettings: String { tr("Screen.labelYouCanChangeBothInSettings", "You can change both in Settings.") }
        static var labelYouCanSwitchAgentsAfterThisWork: String { tr("Screen.labelYouCanSwitchAgentsAfterThisWork", "You can switch agents after this work finishes.") }
        static var labelYourMac: String { tr("Screen.labelYourMac", "Your computer") }
        static var labelYourMacIsnTResponding: String {
            #if os(macOS)
            tr("Screen.labelYourMacIsnTResponding.mac", "Couldn’t reach Hypergravity on this computer.")
            #else
            tr("Screen.labelYourMacIsnTResponding", "Couldn’t reach your computer.")
            #endif
        }
        static var labelYourMacRejectedTheKeyScanA: String { tr("Screen.labelYourMacRejectedTheKeyScanA", "Your computer rejected the pairing key. Scan a new QR code.") }
        static var labelYourMacSIdentityChangedUnexpectedly: String { tr("Screen.labelYourMacSIdentityChangedUnexpectedly", "Your computer’s identity changed unexpectedly.") }
        static var labelYourAnswer: String { tr("Screen.labelYourAnswer", "Your answer") }
        static var labelYourPhone: String { tr("Screen.labelYourPhone", "Your phone") }
        static var labelYourPhoneCanReachThisMacOnly: String { tr("Screen.labelYourPhoneCanReachThisMacOnly", "Your phone can reach this computer only while Hypergravity is open.") }
        static var labelYourPhoneCanStillConnectUseQuit: String { tr("Screen.labelYourPhoneCanStillConnectUseQuit", "Your phone can still connect. Use Quit to stop.") }
        static var labelYourTipHelpsKeepHypergravityAndThe: String { tr("Screen.labelYourTipHelpsKeepHypergravityAndThe", "Your tip helps keep Hypergravity and the relay running. The app won’t ask again.") }
        static func labelYour(_ value1: String) -> String { tr("Screen.labelYour", "Your {1}", value1) }
        static func labelYourDidnTReportTheSize(_ value1: String) -> String { tr("Screen.labelYourDidnTReportTheSize", "Your {1} didn’t report how much memory this model uses.", value1) }
        static var labelYouVeAlreadySupportedHypergravityTheApp: String { tr("Screen.labelYouVeAlreadySupportedHypergravityTheApp", "You’ve already supported Hypergravity. The app won’t ask again.") }
        static var labelZoom: String { tr("Screen.labelZoom", "Zoom") }
        static func labelIn2(_ value1: String, _ value2: String) -> String { tr("Screen.labelIn2", "\"{1}\" in {2}", value1, value2) }
        static var labelAnotherAgent: String { tr("Screen.labelAnotherAgent", "another agent") }
        static func labelAt(_ date: String) -> String { tr("Screen.labelAt", "at {1}", date) }
        static var labelEnvironmentFile: String { tr("Screen.labelEnvironmentFile", "environment file") }
        static func labelFor(_ value1: String) -> String { tr("Screen.labelFor", "for {1}", value1) }
        static var labelLocalCommand: String { tr("Screen.labelLocalCommand", "local command") }
        static var labelMacosRequiresApprovalUnderLoginItems: String { tr("Screen.labelMacosRequiresApprovalUnderLoginItems", "macOS requires approval under Login Items.") }
        static var labelMentionsCommands2: String { tr("Screen.labelMentionsCommands2", "mentions commands") }
        static var labelMentionsNetwork2: String { tr("Screen.labelMentionsNetwork2", "mentions network access") }
        static var labelMentionsOutsideFiles2: String { tr("Screen.labelMentionsOutsideFiles2", "mentions outside files") }
        static func labelOn3(_ date: String) -> String { tr("Screen.labelOn3", "on {1}", date) }
        static var labelOovraNet: String { tr("Screen.labelOovraNet", "oovra.net") }
        static var labelPnpmDev: String { tr("Screen.labelPnpmDev", "pnpm dev") }
        static var labelRuleFile: String { tr("Screen.labelRuleFile", "rule file") }
        static var labelThisSession: String { tr("Screen.labelThisSession", "this session") }
        static func labelTook(_ value1: String) -> String { tr("Screen.labelTook", "took {1}", value1) }
        static var labelUnderAMinute: String { tr("Screen.labelUnderAMinute", "under a minute") }
        static var labelWindowGetselectionWindowGetselectionRemoveallranges: String { tr("Screen.labelWindowGetselectionWindowGetselectionRemoveallranges", "window.getSelection && window.getSelection().removeAllRanges()") }
        static var labelYourHomeFolder: String { tr("Screen.labelYourHomeFolder", "your home folder") }
        static func labelExitN(_ value1: String, _ value2: String, _ value3: String) -> String { tr("Screen.labelExitN", "{1} (exit {2})\n{3}", value1, value2, value3) }
        static func labelParts(_ value1: String, _ value2: String) -> String { tr("Screen.labelParts", "{1} ({2} parts)", value1, value2) }
        static func labelB(_ value1: String) -> String { tr("Screen.labelB", "{1} B", value1) }
        static func labelConversationLengthIs(_ value1: String, _ value2: String, _ value3: String) -> String { tr("Screen.labelConversationLengthIs", "{1} Conversation length is {2}.{3}", value1, value2, value3) }
        static func labelGb(_ value1: String) -> String { tr("Screen.labelGb", "{1} GB", value1) }
        static func labelInstallingRequiresYourPasswordSoRunThe(_ value1: String) -> String { tr("Screen.labelInstallingRequiresYourPasswordSoRunThe", "{1} Installing requires your password, so run the command yourself.", value1) }
        static func labelKb(_ value1: String) -> String { tr("Screen.labelKb", "{1} KB", value1) }
        static func labelMb(_ value1: String) -> String { tr("Screen.labelMb", "{1} MB", value1) }
        static func labelActive(_ value1: String) -> String { tr("Screen.labelActive", "{1} ready", value1) }
        static func labelAnd(_ value1: String, _ value2: String) -> String { tr("Screen.labelAnd", "{1} and {2}", value1, value2) }
        static func labelAndMore2(_ value1: String, _ value2: String) -> String { tr("Screen.labelAndMore2", "{1} and {2} more", value1, value2) }
        static func labelBelongsToMacosAndCanTBe(_ value1: String) -> String { tr("Screen.labelBelongsToMacosAndCanTBe", "{1} belongs to macOS and can’t be changed.", value1) }
        static func labelCanOnlyBeUsedWithoutModifiersIn(_ value1: String) -> String { tr("Screen.labelCanOnlyBeUsedWithoutModifiersIn", "{1} needs a modifier key outside the message box, the session list, and Checks.", value1) }
        static func labelCanOnlyBeUsedWithoutModifiersIn3(_ value1: String) -> String { tr("Screen.labelCanOnlyBeUsedWithoutModifiersIn3", "{1} needs a modifier key outside the session list and Checks.", value1) }
        static func labelCanOnlyBeUsedWithoutModifiersIn2(_ value1: String) -> String { tr("Screen.labelCanOnlyBeUsedWithoutModifiersIn2", "{1} needs a modifier key outside the session list.", value1) }
        static func labelChanged(_ value1: String) -> String { tr("Screen.labelChanged", "{1} changed", value1) }
        static func labelConnecting2(_ value1: String) -> String { tr("Screen.labelConnecting2", "{1} connecting", value1) }
        static func labelEarlierSteps(_ value1: String) -> String { tr("Screen.labelEarlierSteps", "{1} earlier steps", value1) }
        static func labelEst(_ value1: String) -> String { tr("Screen.labelEst", "{1} est.", value1) }
        static func labelFailed2(_ value1: String) -> String { tr("Screen.labelFailed2", "{1} failed", value1) }
        static func labelFailedToLoad(_ value1: String) -> String { tr("Screen.labelFailedToLoad", "Couldn’t load {1}", value1) }
        static func labelFilesChangedTheBiggestIs(_ value1: String, _ value2: String) -> String { tr("Screen.labelFilesChangedTheBiggestIs", "{1} files changed. The biggest is {2}.", value1, value2) }
        static func labelFilesChanged(_ value1: String) -> String { tr("Screen.labelFilesChanged", "{1} files changed.", value1) }
        static func labelH(_ value1: String) -> String { tr("Screen.labelH", "{1} h", value1) }
        static func labelHidden(_ value1: String) -> String { tr("Screen.labelHidden", "{1} hidden", value1) }
        static func labelImages(_ value1: String) -> String { tr("Screen.labelImages", "{1} images", value1) }
        static func labelIsNotThere(_ value1: String) -> String { tr("Screen.labelIsNotThere", "{1} not found.", value1) }
        static func labelIsReservedForClosingPanelsAndCan(_ value1: String) -> String { tr("Screen.labelIsReservedForClosingPanelsAndCan", "{1} is reserved for closing panels and can’t be changed.", value1) }
        static func labelIsThereAlready(_ value1: String) -> String { tr("Screen.labelIsThereAlready", "{1} already exists.", value1) }
        static func labelIsTooOldForHypergravityUpdateIt(_ value1: String) -> String { tr("Screen.labelIsTooOldForHypergravityUpdateIt", "{1} is too old for Hypergravity. Update it on your computer.", value1) }
        static func labelIsUsedByHypergravityMenusAndCan(_ value1: String) -> String { tr("Screen.labelIsUsedByHypergravityMenusAndCan", "{1} is used by Hypergravity menus and can’t be changed.", value1) }
        static func labelIsUsedForEditingTextInThis(_ value1: String) -> String { tr("Screen.labelIsUsedForEditingTextInThis", "{1} is used for editing text in this view.", value1) }
        static func labelIsnTIn(_ value1: String, _ value2: String) -> String { tr("Screen.labelIsnTIn", "{1} isn’t in {2}.", value1, value2) }
        static func labelIsnTInstalledOnYourMac(_ value1: String) -> String { tr("Screen.labelIsnTInstalledOnYourMac", "{1} isn’t installed on your computer.", value1) }
        static func labelIsnTResponding(_ value1: String) -> String { tr("Screen.labelIsnTResponding", "{1} isn’t responding.", value1) }
        static func labelIsnTSignedInOnYourMac(_ value1: String) -> String { tr("Screen.labelIsnTSignedInOnYourMac", "{1} isn’t signed in on your computer.", value1) }
        static func labelMin(_ value1: String) -> String { tr("Screen.labelMin", "{1} min", value1) }
        static func labelMinDayFailures(_ value1: String, _ value2: String, _ value3: String, _ value4: String) -> String { tr("Screen.labelMinDayFailures", "{1} min, usage limit {2}, {3} per day, {4} failures", value1, value2, value3, value4) }
        static func labelMore(_ value1: String) -> String { tr("Screen.labelMore", "{1} more", value1) }
        static func labelOf2(_ value1: String, _ value2: String) -> String { tr("Screen.labelOf2", "{1} of {2}", value1, value2) }
        static func labelOfMemoryFree(_ value1: String, _ value2: String) -> String { tr("Screen.labelOfMemoryFree", "{1} of {2} memory free", value1, value2) }
        static func labelOfPlaces(_ value1: String, _ value2: String) -> String { tr("Screen.labelOfPlaces", "{1} of {2} places", value1, value2) }
        static func labelOfUsedByModel(_ value1: String, _ value2: String) -> String { tr("Screen.labelOfUsedByModel", "{1} of {2} used by model", value1, value2) }
        static func labelOf(_ value1: String, _ value2: String) -> String { tr("Screen.labelOf", "{1} of {2}. ", value1, value2) }
        static func labelOff2(_ value1: String) -> String { tr("Screen.labelOff2", "{1} off", value1) }
        static func labelOn2(_ value1: String) -> String { tr("Screen.labelOn2", "{1} on", value1) }
        static func labelPercent(_ value1: String) -> String { tr("Screen.labelPercent", "{1} percent", value1) }
        static func labelRead(_ value1: String) -> String { tr("Screen.labelRead", "{1} read", value1) }
        static func labelS(_ value1: String) -> String { tr("Screen.labelS", "{1} s", value1) }
        static func labelSessionsArenTDone(_ value1: String) -> String { tr("Screen.labelSessionsArenTDone", "{1} sessions aren’t done", value1) }
        static func labelUnknown2(_ value1: String) -> String { tr("Screen.labelUnknown2", "{1} unknown", value1) }
        static func labelWaitingForSignIn2(_ value1: String) -> String { tr("Screen.labelWaitingForSignIn2", "{1} waiting for sign-in", value1) }
        static func labelWonTFit(_ value1: String) -> String { tr("Screen.labelWonTFit", "{1} won’t fit in memory", value1) }
        static func labelAttention(_ count: Int, _ value1: String) -> String { trPlural("Screen.labelAttention", count, "{1} needs attention", "{1} need attention", value1) }
        static func labelOnlyOnYourMac(_ count: Int, _ value1: String) -> String { trPlural("Screen.labelOnlyOnYourMac", count, "{1} is only on your computer.", "{1} are only on your computer.", value1) }
        static func labelSignIn(_ count: Int, _ value1: String) -> String { trPlural("Screen.labelSignIn", count, "{1} needs sign-in", "{1} need sign-in", value1) }
        static func labelUnloadedFirstToMakeRoom(_ count: Int, _ value1: String) -> String { trPlural("Screen.labelUnloadedFirstToMakeRoom", count, "{1} was unloaded first to make room.", "{1} were unloaded first to make room.", value1) }
        static func labelIn(_ value1: String, _ value2: String) -> String { tr("Screen.labelIn", "{1}, in {2}", value1, value2) }
        static func labelStep(_ value1: String, _ value2: String) -> String { tr("Screen.labelStep", "{1}, step {2}", value1, value2) }
        static func labelTarget(_ value1: String, _ value2: String) -> String { tr("Screen.labelTarget", "{1}, target {2}", value1, value2) }
        static func labelText2(_ value1: String, _ value2: String) -> String { tr("Screen.labelText2", "{1}, text {2}", value1, value2) }
        static func labelAddedAndRemoved(_ value1: String, _ value2: String, _ value3: String) -> String { tr("Screen.labelAddedAndRemoved", "{1}, {2} added and {3} removed.", value1, value2, value3) }
        static func labelAdded(_ value1: String, _ value2: String) -> String { tr("Screen.labelAdded", "{1}, {2} added.", value1, value2) }
        static func labelRemoved(_ value1: String, _ value2: String) -> String { tr("Screen.labelRemoved", "{1}, {2} removed.", value1, value2) }
        static func labelAnd3(_ value1: String, _ value2: String, _ value3: String) -> String { tr("Screen.labelAnd3", "{1}, {2}, and {3}", value1, value2, value3) }
        static func labelAndMore(_ value1: String, _ value2: String, _ value3: String) -> String { tr("Screen.labelAndMore", "{1}, {2}, and {3} more", value1, value2, value3) }
        static func labelAndMore3(_ value1: String, _ value2: String, _ value3: String) -> String { tr("Screen.labelAndMore3", "{1}: {2} And {3} more.", value1, value2, value3) }
        static func labelNotInYet(_ count: Int, _ value1: String, _ value2: String, _ value3: String) -> String { trPlural("Screen.labelNotInYet", count, "{1}{2} isn’t in {3} yet.", "{1}{2} aren’t in {3} yet.", value1, value2, value3) }
        static var labelOovraCorp: String { tr("Screen.labelOovraCorp", "© 2026 Oovra Corp.") }
        static func labelIsnTDone(_ value1: String) -> String { tr("Screen.labelIsnTDone", "“{1}” isn’t done", value1) }
        static var labelTo: String { tr("Screen.labelTo", "⌘1 to ⌘9") }
    }
}

extension Copy {
    enum Transcript {
        static var branchExample: String { "main" }
        static var labelWaitingToRunACommand: String { tr("Transcript.labelWaitingToRunACommand", "Waiting to run a command") }
        static var labelWaitingToRun: String { tr("Transcript.labelWaitingToRun", "Waiting to run") }
        static func labelCreate(_ value1: String) -> String { tr("Transcript.labelCreate", "Create {1}?", value1) }
        static func labelChange(_ value1: String) -> String { tr("Transcript.labelChange", "Change {1}?", value1) }
        static var labelWaitingToCreate: String { tr("Transcript.labelWaitingToCreate", "Waiting to create") }
        static var labelWaitingToChange: String { tr("Transcript.labelWaitingToChange", "Waiting to change") }
        static var labelWaitingToRead: String { tr("Transcript.labelWaitingToRead", "Waiting to read") }
        static var labelWaitingToSearchTheWeb: String { tr("Transcript.labelWaitingToSearchTheWeb", "Waiting to search the web") }
        static var labelWaitingToSearchTheWebFor: String { tr("Transcript.labelWaitingToSearchTheWebFor", "Waiting to search the web for") }
        static var labelWaitingToUse: String { tr("Transcript.labelWaitingToUse", "Waiting to use") }
        static var labelWaitingForApprovalToContinue: String { tr("Transcript.labelWaitingForApprovalToContinue", "Waiting for approval to continue") }
        static var labelNoLineBreakAtEndOfFile: String { tr("Transcript.labelNoLineBreakAtEndOfFile", "No line break at end of file") }
        static var labelDone: String { tr("Transcript.labelDone", "done") }
        static var labelPlanDone: String { tr("Transcript.labelPlanDone", "plan done") }
        static var labelStopped: String { tr("Transcript.labelStopped", "Stopped") }
        static var labelStopped2: String { tr("Transcript.labelStopped2", "stopped") }
        static var labelStoppedWithoutAnAnswer: String { tr("Transcript.labelStoppedWithoutAnAnswer", "Stopped without an answer") }
        static var labelStoppedWithoutAnAnswer2: String { tr("Transcript.labelStoppedWithoutAnAnswer2", "stopped without an answer") }
        static var labelAnswerCutOff: String { tr("Transcript.labelAnswerCutOff", "answer cut off") }
        static var labelStoppedByYou: String { tr("Transcript.labelStoppedByYou", "Stopped by you") }
        static var labelStoppedByYou2: String { tr("Transcript.labelStoppedByYou2", "stopped by you") }
        static func labelReachedLimitOfTurns(_ value1: String) -> String { tr("Transcript.labelReachedLimitOfTurns", "The agent stopped at its own limit of {1} steps", value1) } // words: draft
        static var labelReachedOwnStepLimit: String { tr("Transcript.labelReachedOwnStepLimit", "The agent stopped at its own step limit") } // words: draft
        static var labelReachedTurnLimit: String { tr("Transcript.labelReachedTurnLimit", "at the agent’s limit") } // words: draft
        static var labelCutOffWhenHypergravityClosedOnYour: String { tr("Transcript.labelCutOffWhenHypergravityClosedOnYour", "Cut off when Hypergravity closed on your computer") }
        static var labelCutOff: String { tr("Transcript.labelCutOff", "cut off") }
        static var labelFailed: String { tr("Transcript.labelFailed", "failed") }
        static var labelFinish: String { tr("Transcript.labelFinish", "finish") }
        static var labelQuestionAnswered: String { tr("Transcript.labelQuestionAnswered", "Question answered") }
        static var labelWaitingForYourAnswer: String { tr("Transcript.labelWaitingForYourAnswer", "Waiting for your answer") }
        static var labelQuestionUnanswered: String { tr("Transcript.labelQuestionUnanswered", "Question unanswered") }
        static var labelCouldnTAskAQuestion: String { tr("Transcript.labelCouldnTAskAQuestion", "Couldn’t ask a question") }
        static var labelRunning: String { tr("Transcript.labelRunning", "Running") }
        static var labelRan: String { tr("Transcript.labelRan", "Ran") }
        static var labelRun: String { tr("Transcript.labelRun", "run") }
        static var labelACommand: String { tr("Transcript.labelACommand", "a command") }
        static var labelWriting: String { tr("Transcript.labelWriting", "Writing") }
        static var labelWrote: String { tr("Transcript.labelWrote", "Wrote") }
        static var labelWrite: String { tr("Transcript.labelWrite", "write") }
        static var labelAFile: String { tr("Transcript.labelAFile", "a file") }
        static var labelChanging: String { tr("Transcript.labelChanging", "Changing") }
        static var labelChanged: String { tr("Transcript.labelChanged", "Changed") }
        static var labelChange2: String { tr("Transcript.labelChange2", "change") }
        static var labelReading: String { tr("Transcript.labelReading", "Reading") }
        static var labelRead: String { tr("Transcript.labelRead", "Read") }
        static var labelRead2: String { tr("Transcript.labelRead2", "read") }
        static func labelPagesTo(_ value1: String, _ value2: String) -> String { tr("Transcript.labelPagesTo", "pages {1} to {2}", value1, value2) }
        static func labelPage(_ value1: String) -> String { tr("Transcript.labelPage", "page {1}", value1) }
        static func labelRunningOcrOnOf(_ value1: String) -> String { tr("Transcript.labelRunningOcrOnOf", "Reading text from {1} of", value1) }
        static func labelRanOcrOnOf(_ value1: String) -> String { tr("Transcript.labelRanOcrOnOf", "Read text from {1} of", value1) }
        static func labelRunOcrOnOf(_ value1: String) -> String { tr("Transcript.labelRunOcrOnOf", "read text from {1} of", value1) }
        static var labelADocument: String { tr("Transcript.labelADocument", "a document") }
        static var labelRunningOcrOn: String { tr("Transcript.labelRunningOcrOn", "Reading text from") }
        static var labelRanOcrOn: String { tr("Transcript.labelRanOcrOn", "Read text from") }
        static var labelRunOcrOn: String { tr("Transcript.labelRunOcrOn", "read text from") }
        static var labelLooking: String { tr("Transcript.labelLooking", "Looking") }
        static var labelLooked: String { tr("Transcript.labelLooked", "Looked") }
        static var labelLook: String { tr("Transcript.labelLook", "look") }
        static var labelIn: String { tr("Transcript.labelIn", "in") }
        static var labelInTheFolder: String { tr("Transcript.labelInTheFolder", "in the folder") }
        static var labelFor: String { tr("Transcript.labelFor", "for") }
        static var labelForFiles: String { tr("Transcript.labelForFiles", "for files") }
        static var labelSearching: String { tr("Transcript.labelSearching", "Searching") }
        static var labelSearched: String { tr("Transcript.labelSearched", "Searched") }
        static var labelSearch: String { tr("Transcript.labelSearch", "search") }
        static var labelFiles: String { tr("Transcript.labelFiles", "files") }
        static var labelChecking: String { tr("Transcript.labelChecking", "Checking") }
        static var labelChecked: String { tr("Transcript.labelChecked", "Checked") }
        static var labelCheck: String { tr("Transcript.labelCheck", "check") }
        static var labelChanges: String { tr("Transcript.labelChanges", "changes") }
        static var labelViewing: String { tr("Transcript.labelViewing", "Viewing") }
        static var labelViewed: String { tr("Transcript.labelViewed", "Viewed") }
        static var labelView: String { tr("Transcript.labelView", "view") }
        static var labelChangesIn: String { tr("Transcript.labelChangesIn", "changes in") }
        static var labelUpdating: String { tr("Transcript.labelUpdating", "Updating") }
        static var labelUpdated: String { tr("Transcript.labelUpdated", "Updated") }
        static var labelUpdate: String { tr("Transcript.labelUpdate", "update") }
        static var labelPlan: String { tr("Transcript.labelPlan", "plan") }
        static var labelMoving: String { tr("Transcript.labelMoving", "Moving") }
        static var labelMoved: String { tr("Transcript.labelMoved", "Moved") }
        static var labelMove: String { tr("Transcript.labelMove", "move") }
        static var labelToNextStep: String { tr("Transcript.labelToNextStep", "to the next step") }
        static var labelSearchingTheWeb: String { tr("Transcript.labelSearchingTheWeb", "Searching the web") }
        static var labelSearchedTheWeb: String { tr("Transcript.labelSearchedTheWeb", "Searched the web") }
        static var labelSearchTheWeb: String { tr("Transcript.labelSearchTheWeb", "search the web") }
        static var labelAWebPage: String { tr("Transcript.labelAWebPage", "a web page") }
        static var labelTool: String { tr("Transcript.labelTool", "tool") }
        static func labelOn(_ value1: String) -> String { tr("Transcript.labelOn", " on {1}", value1) }
        static var labelToolsFor: String { tr("Transcript.labelToolsFor", "tools for") }
        static var labelToolsOn: String { tr("Transcript.labelToolsOn", "tools on") }
        static var labelTools: String { tr("Transcript.labelTools", "tools") }
        static var labelUsing: String { tr("Transcript.labelUsing", "Using") }
        static var labelUsed: String { tr("Transcript.labelUsed", "Used") }
        static var labelUse: String { tr("Transcript.labelUse", "use") }
        static var labelAToolOn: String { tr("Transcript.labelAToolOn", "a tool on") }
        static var labelATool: String { tr("Transcript.labelATool", "a tool") }
        static var labelLoading: String { tr("Transcript.labelLoading", "Loading") }
        static var labelLoaded: String { tr("Transcript.labelLoaded", "Loaded") }
        static var labelLoad: String { tr("Transcript.labelLoad", "load") }
        static func labelFrom(_ value1: String) -> String { tr("Transcript.labelFrom", " from {1}", value1) }
        static var labelSkill: String { tr("Transcript.labelSkill", "skill") }
        static var labelSkillsFor: String { tr("Transcript.labelSkillsFor", "skills for") }
        static var labelASkill: String { tr("Transcript.labelASkill", "a skill") }
        /// "Asking Codex  Write the tests", with the agent and the task behind it.
        static var labelAsking: String { tr("Transcript.labelAsking", "Asking") } // words: draft
        static var labelAsked: String { tr("Transcript.labelAsked", "Asked") } // words: draft
        static var labelAsk: String { tr("Transcript.labelAsk", "ask") } // words: draft
        static var labelUsingAnotherAgent: String { tr("Transcript.labelUsingAnotherAgent", "Using another agent") }
        static var labelUsedAnotherAgent: String { tr("Transcript.labelUsedAnotherAgent", "Used another agent") }
        static var labelUseAnotherAgent: String { tr("Transcript.labelUseAnotherAgent", "use another agent") }
        static func labelFailed2(_ value1: String) -> String { tr("Transcript.labelFailed2", "{1} failed", value1) }
        static var labelThinking: String { tr("Transcript.labelThinking", "Thinking") }
        static var labelThought: String { tr("Transcript.labelThought", "Thought") }
        static func labelRead3(_ value1: String) -> String { tr("Transcript.labelRead3", "read {1}", value1) }
        static func labelLookedIn(_ value1: String) -> String { tr("Transcript.labelLookedIn", "looked in {1}", value1) }
        static var labelCheckedTheWeb: String { tr("Transcript.labelCheckedTheWeb", "checked the web") }
        static var labelSearchedOnce: String { tr("Transcript.labelSearchedOnce", "searched once") }
        static func labelSearchedTimes(_ value1: String) -> String { tr("Transcript.labelSearchedTimes", "searched {1} times", value1) }
        static var labelCheckedChanges: String { tr("Transcript.labelCheckedChanges", "checked changes") }
        static var labelUpdatedPlan: String { tr("Transcript.labelUpdatedPlan", "updated plan") }
        static func labelChecked2(_ value1: String) -> String { tr("Transcript.labelChecked2", "checked {1}", value1) }
        static func labelLoaded2(_ value1: String) -> String { tr("Transcript.labelLoaded2", "loaded {1}", value1) }
        static var labelSearchedSkills: String { tr("Transcript.labelSearchedSkills", "searched skills") }
        static func labelSearchedSkillsTimes(_ value1: String) -> String { tr("Transcript.labelSearchedSkillsTimes", "searched skills {1} times", value1) }
        static var labelHidesDetails: String { tr("Transcript.labelHidesDetails", "Hides details") }
        static var labelShowsDetails: String { tr("Transcript.labelShowsDetails", "Shows details") }
        static var labelHideDetails: String { tr("Transcript.labelHideDetails", "Hide details") }
        static var labelShowDetails: String { tr("Transcript.labelShowDetails", "Show details") }
        static var labelDenied: String { tr("Transcript.labelDenied", "denied") }
        static var labelSkipped: String { tr("Transcript.labelSkipped", "skipped") }
        static var labelNotAllowed: String { tr("Transcript.labelNotAllowed", "not allowed") }
        static var labelTimedOut: String { tr("Transcript.labelTimedOut", "timed out") }
        static func labelOfFailed(_ value1: String, _ value2: String) -> String { tr("Transcript.labelOfFailed", "{1} of {2} failed", value1, value2) }
        static func planNext(_ done: String, _ total: String, _ step: String) -> String { tr("Transcript.planNext", "{1} of {2} done, next: {3}", done, total, step) } // words: draft
        static func planUnfinished(_ done: String, _ total: String, _ step: String) -> String { tr("Transcript.planUnfinished", "{1} of {2} done, not finished: {3}", done, total, step) } // words: draft
        static var labelPlanDone2: String { tr("Transcript.labelPlanDone2", "Plan done") }
        static var labelNotFinished2: String { tr("Transcript.labelNotFinished2", "Not finished") }
        static var labelWorking: String { tr("Transcript.labelWorking", "Working") }
        static func remaining(_ open: Int, _ total: Int) -> String { trPlural("Transcript.remaining", total, "{1} of {2} step left", "{1} of {2} steps left", "\(open)", "\(total)") }
        static func labeled(_ title: String, _ value: String) -> String { tr("Transcript.labeled", "{1}: {2}", "\(title)", "\(value)") }
    }
}

extension Copy {
    enum ConnectionNotice {
        static var connectionThisDeviceIsOffline: String { tr("ConnectionNotice.connectionThisDeviceIsOffline", "This device is offline") }
        static func connectionCanTReachYourFromHere(_ value: String) -> String { tr("ConnectionNotice.connectionCanTReachYourFromHere", "Can’t reach your {1} from here", "\(value)") }
        static func connectionCanTReachYourRemote(_ value: String) -> String { tr("ConnectionNotice.connectionCanTReachYourRemote", "Can’t reach your {1}", "\(value)") }
        static func connectionCanTVerifyYour(_ value: String) -> String { tr("ConnectionNotice.connectionCanTVerifyYour", "Can’t verify your {1}", "\(value)") }
        static var connectionPairingNoLongerValid: String { tr("ConnectionNotice.connectionPairingNoLongerValid", "Pairing no longer valid") }
        static var connectionReconnectsAutomaticallyWhenANetworkIs: String { tr("ConnectionNotice.connectionReconnectsAutomaticallyWhenANetworkIs", "Reconnects automatically when a network is available.") }
        static var connectionThisPairingOnlyWorksOnThe: String { tr("ConnectionNotice.connectionThisPairingOnlyWorksOnThe", "This pairing only works on the same Wi-Fi network. Scan the QR code on your computer to connect from anywhere.") }
        static var connectionYourMacMayBeAsleepOr: String { tr("ConnectionNotice.connectionYourMacMayBeAsleepOr", "Your computer may be asleep, or Hypergravity isn’t open.") }
        static var connectionYourMacMayBeAsleepOrRemote: String { tr("ConnectionNotice.connectionYourMacMayBeAsleepOrRemote", "Your computer may be asleep or off Wi-Fi, or Hypergravity isn’t open.") }
        static var connectionRelaySleep: String { tr("ConnectionNotice.connectionYourMacMayBeAsleepOrRemote.2", " Your computer may be asleep, or Hypergravity isn’t open.") }
        static var connectionAnotherComputerAnsweredAtTheSaved: String { tr("ConnectionNotice.connectionAnotherComputerAnsweredAtTheSaved", "Another computer responded at the saved address, so your pairing key wasn’t sent. If you set up Hypergravity on your computer again, pair again.") }
        static var connectionYourMacNoLongerAcceptsThis: String { tr("ConnectionNotice.connectionYourMacNoLongerAcceptsThis", "Your computer no longer accepts this pairing key. Scan the QR code on your computer to pair again.") }
        static func connectionIfItDoesnTOpenAfter(_ value: String) -> String { tr("ConnectionNotice.connectionIfItDoesnTOpenAfter", " If it doesn’t open after a restart, turn on “{1}” in Hypergravity on your computer.", "\(value)") }
        static var connectionScanCode: String { tr("ConnectionNotice.connectionScanCode", "Scan code") }
        static var connectionPairAgain: String { tr("ConnectionNotice.connectionPairAgain", "Pair again") }

    }
}

// MARK: - Talking on the iPhone

/// Draft UI text for standalone iPhone screens and Keychain address settings.
enum PhoneLocalExtraCopy {
    static var start: String { tr("PhoneLocalExtra.start", "Start") } // words: draft
    static var newConversation: String { tr("PhoneLocalExtra.newConversation", "New conversation") } // words: draft
    static var askPrompt: String { tr("PhoneLocalExtra.askPrompt", "Ask a short question") } // words: draft
    static var send: String { tr("PhoneLocalExtra.send", "Send") } // words: draft
    static var stop: String { tr("PhoneLocalExtra.stop", "Stop") } // words: draft
    static var thinking: String { tr("PhoneLocalExtra.thinking", "Thinking") } // words: draft
    static var you: String { tr("PhoneLocalExtra.you", "You") } // words: draft
    static var addresses: String { tr("PhoneLocalExtra.addresses", "Addresses") } // words: draft
    static var manageAddresses: String { tr("PhoneLocalExtra.manageAddresses", "Manage addresses") } // words: draft
    static var addAddress: String { tr("PhoneLocalExtra.addAddress", "Add address") } // words: draft
    static var editAddress: String { tr("PhoneLocalExtra.editAddress", "Edit address") } // words: draft
    static var save: String { tr("PhoneLocalExtra.save", "Save") } // words: draft
    static var saving: String { tr("PhoneLocalExtra.saving", "Saving") } // words: draft
    static var cancel: String { tr("PhoneLocalExtra.cancel", "Cancel") } // words: draft
    static var done: String { tr("PhoneLocalExtra.done", "Done") } // words: draft
    static var delete: String { tr("PhoneLocalExtra.delete", "Delete") } // words: draft
    static var deleteConversationTitle: String { tr("PhoneLocalExtra.deleteConversationTitle", "Delete this conversation?") } // words: draft
    static var deleteConversationLocalNote: String { tr("PhoneLocalExtra.deleteConversationLocalNote", "Deletes this conversation from this iPhone.") } // words: draft
    static var deleteConversationSyncedNote: String { tr("PhoneLocalExtra.deleteConversationSyncedNote", "Deletes this copy from this iPhone. Any copy on your computer won’t be deleted.") } // words: draft
    static var deleteAddressTitle: String { tr("PhoneLocalExtra.deleteAddressTitle", "Remove this address?") } // words: draft
    static var deleteAddressNote: String { tr("PhoneLocalExtra.deleteAddressNote", "Removes this address and deletes its key from this iPhone’s Keychain. Existing conversations won’t be deleted.") } // words: draft
    static var chooseModel: String { tr("PhoneLocalExtra.chooseModel", "Choose model") } // words: draft
    static var appleSection: String { tr("PhoneLocalExtra.appleSection", "Apple’s model") } // words: draft
    static var addressesSection: String { tr("PhoneLocalExtra.addressesSection", "Keyed HTTPS addresses") } // words: draft
    static var noAddressesYet: String { tr("PhoneLocalExtra.noAddressesYet", "No addresses saved yet") } // words: draft
    static var copySection: String { tr("PhoneLocalExtra.copySection", "Copy to computer") } // words: draft
    static var nameLabel: String { tr("PhoneLocalExtra.nameLabel", "Name") } // words: draft
    static var namePlaceholder: String { tr("PhoneLocalExtra.namePlaceholder", "OpenRouter") } // words: draft
    static var formatLabel: String { tr("PhoneLocalExtra.formatLabel", "Format") } // words: draft
    static var urlLabel: String { tr("PhoneLocalExtra.urlLabel", "Address") } // words: draft
    static var urlPlaceholder: String { tr("PhoneLocalExtra.urlPlaceholder", "https://openrouter.ai/api/v1") } // words: draft
    static var modelLabel: String { tr("PhoneLocalExtra.modelLabel", "Model") } // words: draft
    static var modelPlaceholder: String { tr("PhoneLocalExtra.modelPlaceholder", "gpt-4o-mini") } // words: draft
    static var keyLabel: String { tr("PhoneLocalExtra.keyLabel", "API key") } // words: draft
    static var keyNewPlaceholder: String { tr("PhoneLocalExtra.keyNewPlaceholder", "Enter API key") } // words: draft
    static var keyKeepPlaceholder: String { tr("PhoneLocalExtra.keyKeepPlaceholder", "Leave blank to keep the saved key") } // words: draft
    static var removeSavedKey: String { tr("PhoneLocalExtra.removeSavedKey", "Remove saved key") } // words: draft
    static var deletedOnMacNote: String { tr("PhoneLocalExtra.deletedOnMacNote", "This conversation was deleted on your computer. New messages stay on this iPhone.") } // words: draft
    static var modelFixedNote: String { tr("PhoneLocalExtra.modelFixedNote", "Start a new conversation to switch models.") } // words: draft
    static var keyInMessageWarning: String { tr("PhoneLocalExtra.keyInMessageWarning", "This message may contain a key. Remove it before sending.") } // words: draft
    static var sendAnyway: String { tr("PhoneLocalExtra.sendAnyway", "Send anyway") } // words: draft
    static var dismiss: String { tr("PhoneLocalExtra.dismiss", "Dismiss") } // words: draft
    static var open: String { tr("PhoneLocalExtra.open", "Open") } // words: draft
    static var messageLabel: String { tr("PhoneLocalExtra.messageLabel", "Message") } // words: draft

    // words: draft
    static func addressesSummary(count: Int, usage: Int) -> String {
        if count <= 0 && usage <= 0 {
            return tr("PhoneLocalExtra.noneSaved", "No addresses saved") // words: draft
        }
        if count <= 0 {
            return Copy.PhoneLocal.dailyUsage(usage)
        }
        let countText = trPlural("PhoneLocalExtra.addressCount", count, "{1} address", "{1} addresses", CountWords.number(count))
        if usage <= 0 {
            return countText
        }
        return "\(countText), \(Copy.PhoneLocal.dailyUsage(usage))"
    }

    // words: draft
    static func endpointRowNote(protocolName: String, host: String?, modelID: String) -> String {
        let parts = [protocolName, host ?? "", modelID]
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        return parts.joined(separator: ", ")
    }

    // words: draft
    static func pendingCopyNote(count: Int, unsupported: Bool) -> String? {
        guard count > 0 else { return nil }
        if unsupported {
            return Copy.PhoneLocal.olderMacCopyError
        }
        return Copy.PhoneLocal.copyToMacBanner(count)
    }
}

extension Copy {
    enum Transport {
        static var updateMac: String { tr("Transport.updateMac", "Update Hypergravity on your computer to use this feature.") } // words: draft
        static var unpaired: String { tr("Transport.unpaired", "This device isn’t paired with a computer yet.") }
        static func invalidAddress(_ value: String) -> String { tr("Transport.invalidAddress", "This address isn’t valid: {1}.", "\(value)") }
        static var rejectedKey: String { tr("Transport.rejectedKey", "Your computer doesn’t accept this pairing key anymore. Scan the QR code on your computer to pair again.") }
        static var denied: String { tr("Transport.denied", "Your computer didn’t allow that.") }
        static var untrustedServer: String { tr("Transport.untrustedServer", "Something else responded instead of your computer.") }
        static func serverError(_ value: String) -> String { tr("Transport.serverError", "Your computer couldn’t do that ({1}).", "\(value)") }
        static var notResponding: String { tr("Transport.notResponding", "Couldn’t reach your computer.") }
        static var relayOffline: String { tr("Transport.relayOffline", "Your computer isn’t connected to the relay.") }
        static var relayFull: String { tr("Transport.relayFull", "Too many devices are connected to the relay.") }
        static var relayRejectedKey: String { tr("Transport.relayRejectedKey", "The relay rejected this pairing key. Scan the QR code on your computer to pair again.") }
        static var replyTooLarge: String { tr("Transport.replyTooLarge", "The response from your computer is too large for the relay.") }
        static var invalidReply: String { tr("Transport.invalidReply", "Your computer sent a response this app doesn’t recognize. Update Hypergravity on both devices.") }
        static var offline: String { tr("Transport.offline", "Offline") }
        static var connecting: String { tr("Transport.connecting", "Connecting") }
        static var connectedOther: String { tr("Transport.connectedOther", "Connected") }
        static func reconnecting(_ value: String) -> String { tr("Transport.reconnecting", "Reconnecting, attempt {1}", "\(value)") }
        static var missingHelper: String { tr("Transport.missingHelper", "Hypergravity is missing a required component. Reinstall the app.") }
    }
}

extension Copy {
    enum Phrase {
        static func agentStage(_ first: String, _ second: String) -> String {
            tr("Phrase.agentStage", "{1}, {2}", first, second)
        }
        static func allowPhone(_ first: String, _ second: String) -> String {
            tr("Phrase.allowPhone", "{1}, {2}", first, second)
        }
        static func approval(_ first: String, _ second: String) -> String {
            tr("Phrase.approval", "{1}: {2}", first, second)
        }
        static func audioClip(_ first: String, _ second: String) -> String {
            tr("Phrase.audioClip", "{1}, {2}", first, second)
        }
        static func changeRights(_ first: String, _ second: String) -> String {
            tr("Phrase.changeRights", "{1} {2}", first, second)
        }
        static func clip(_ first: String, _ second: String) -> String {
            tr("Phrase.clip", "{1}, {2}", first, second)
        }
        static func forgetFolder(_ first: String, _ second: String) -> String {
            tr("Phrase.forgetFolder", "{1} {2}", first, second)
        }
        static func includeRepository(_ first: String, _ second: String) -> String {
            tr("Phrase.includeRepository", "{1}, {2}", first, second)
        }
        static func limitRemaining(_ first: String, _ second: String) -> String {
            tr("Phrase.limitRemaining", "{1} {2}", first, second)
        }
        static func modelAction(_ first: String, _ second: String) -> String {
            tr("Phrase.modelAction", "{1} {2}", first, second)
        }
        static func openSetting(_ first: String, _ second: String) -> String {
            tr("Phrase.openSetting", "{1}, {2}", first, second)
        }
        static func pairPermissions(_ first: String, _ second: String) -> String {
            tr("Phrase.pairPermissions", "{1} {2}", first, second)
        }
        static func payloadHash(_ first: String, _ second: String) -> String {
            tr("Phrase.payloadHash", "{1}: {2}", first, second)
        }
        static func reinstall(_ first: String, _ second: String) -> String {
            tr("Phrase.reinstall", "{1} {2}", first, second)
        }
        static func repositories(_ first: String, _ second: String) -> String {
            tr("Phrase.repositories", "{1}, {2}", first, second)
        }
        static func requestTitle(_ first: String, _ second: String) -> String {
            tr("Phrase.requestTitle", "{1} {2}", first, second)
        }
        static func resumeSource(_ first: String, _ second: String) -> String {
            tr("Phrase.resumeSource", "{1}, {2}", first, second)
        }
        static func stepEffect(_ first: String, _ second: String, _ third: String) -> String {
            tr("Phrase.stepEffect", "{1}, {2}, {3}", first, second, third)
        }
        static func stepState(_ first: String, _ second: String, _ third: String) -> String {
            tr("Phrase.stepState", "{1}, {2}, {3}", first, second, third)
        }
        static func webDomains(_ first: String, _ second: String) -> String {
            tr("Phrase.webDomains", "{1}, {2}", first, second)
        }
        static func webProvider(_ first: String, _ second: String) -> String {
            tr("Phrase.webProvider", "{1}, {2}", first, second)
        }
        static func workerName(_ first: String, _ second: String) -> String {
            tr("Phrase.workerName", "{1}, {2}", first, second)
        }
    }
}

extension Copy {
    enum Summary {
        static var iPhone: String { tr("Summary.iPhone", "iPhone") }
        static var iPad: String { tr("Summary.iPad", "iPad") }
        static func working(_ count: Int) -> String {
            trPlural("Summary.working", count, "{1} working", "{1} working", CountWords.number(count))
        }
        static func waiting(_ count: Int) -> String {
            trPlural("Summary.waiting", count, "{1} waiting", "{1} waiting", CountWords.number(count))
        }
        static func needsYou(_ count: Int) -> String {
            trPlural("Summary.needsYou", count, "{1} needs you", "{1} need you", CountWords.number(count))
        }
        static func ready(_ count: Int) -> String {
            trPlural("Summary.ready", count, "{1} ready", "{1} ready", CountWords.number(count))
        }
        static func done(_ count: Int) -> String {
            trPlural("Summary.done", count, "{1} done", "{1} done", CountWords.number(count))
        }
        static func waitsFor(_ first: String) -> String { tr("Summary.waitsFor", "1 waiting for {1}", "\(first)") }
        static func ended(_ first: String, _ second: String) -> String { tr("Summary.ended", "{1}, {2}", "\(first)", "\(second)") }
        static func notStarted(_ first: String) -> String { tr("Summary.notStarted", "{1}, not started", "\(first)") }
        static var notStartedAlone: String { tr("Summary.notStartedAlone", "Not started") } // words: draft
        static var less: String { tr("Summary.less", "Hide details") }
        static var details: String { tr("Summary.details", "Show details") }
        static func loading(_ first: String, _ second: String) -> String { tr("Summary.loading", "Loading {1}, {2}", "\(first)", "\(second)") }
        static var missingStudio: String { tr("Summary.missingStudio", "LM Studio not installed") }
        static var needStudio: String { tr("Summary.needStudio", "Needed for models on this computer.") }
        static var closedStudio: String { tr("Summary.closedStudio", "LM Studio isn’t open") }
        static var openStudio: String { tr("Summary.openStudio", "Open it to run models on this computer.") }
        static var noModels: String { tr("Summary.noModels", "No models") }
        static func notResponding(_ first: String) -> String { tr("Summary.notResponding", "LM Studio on {1} isn’t responding.", "\(first)") }
        static var stopping: String { tr("Summary.stopping", "Hypergravity keeps stopping") }
        static func memory(_ first: String, _ second: String) -> String { tr("Summary.memory", "{1} of {2} memory free.", "\(first)", "\(second)") }
        static func progress(_ first: String) -> String { tr("Summary.progress", "Loading, {1}%", "\(first)") }
        static var stopped: String { tr("Summary.stopped", "Not running") }
        static var starting: String { tr("Summary.starting", "Starting") }
        static var checking: String { tr("Summary.checking", "This computer") }
        static var loadOnSend: String { tr("Summary.loadOnSend", "A model loads when you send a message.") }
        static var readyModel: String { tr("Summary.readyModel", "Ready") }
        static var onDisk: String { tr("Summary.onDisk", "Loaded, mostly moved to disk.") }
        static var loaded: String { tr("Summary.loaded", "Loaded.") }
        static var deleted: String { tr("Summary.deleted", "Deleted") }
        static var newFile: String { tr("Summary.newFile", "New") }
        static func changedPlaces(_ count: Int) -> String {
            trPlural("Summary.changedPlaces", count, "Changed in {1} place", "Changed in {1} places", CountWords.number(count))
        }
        static var changed: String { tr("Summary.changed", "Changed") }
        static var thisMac: String { tr("Summary.thisMac", "This computer") }
        static var thisSession: String { tr("Summary.thisSession", "this session") }
        static var theModel: String { tr("Summary.theModel", "the model") }
        static var global: String { tr("Summary.global", "global") }
        static var hidden: String { tr("Summary.hidden", "hidden") }
        static var shadowed: String { tr("Summary.shadowed", "shadowed") }
        static var off: String { tr("Summary.off", "off") }
    }
}

extension Copy {
    enum CommandReason {
        static var closeTheOpenPromptFirst: String { tr("CommandReason.closeTheOpenPromptFirst", "Close the open prompt first.") }
        static var closeTheOpenSearchPanelFirst: String { tr("CommandReason.closeTheOpenSearchPanelFirst", "Close the open search panel first.") }
        static var openASessionFirst: String { tr("CommandReason.openASessionFirst", "Open a session first.") }
        static var filesArentAvailableYet: String { tr("CommandReason.filesArentAvailableYet", "Files aren’t available yet.") }
        static var openAFileFirst: String { tr("CommandReason.openAFileFirst", "Open a file first.") }
        static var fileCantBeEditedRightNow: String { tr("CommandReason.fileCantBeEditedRightNow", "This file can’t be edited right now.") }
        static var noProjectOpen: String { tr("CommandReason.noProjectOpen", "No project open.") }
        static var updateHypergravityOnYourMac: String { tr("CommandReason.updateHypergravityOnYourMac", "Update Hypergravity on your computer.") }
        static var notConnectedYet: String { tr("CommandReason.notConnectedYet", "Not connected yet.") }
        static var openAWindowFirst: String { tr("CommandReason.openAWindowFirst", "Open a window first.") }
        static var waitForTheCurrentDecisionTo: String { tr("CommandReason.waitForTheCurrentDecisionTo", "Wait for the current decision to finish.") }
        static var decisionsArentReadyYet: String { tr("CommandReason.decisionsArentReadyYet", "Decisions aren’t ready yet.") }
        static var removeTheAttachedAudioClipFirst: String { tr("CommandReason.removeTheAttachedAudioClipFirst", "Remove the attached audio clip first.") }
        static var waitForTheCurrentActionTo: String { tr("CommandReason.waitForTheCurrentActionTo", "Wait for the current action to finish.") }
        static var noSessionsWaitingForYou: String { tr("CommandReason.noSessionsWaitingForYou", "No sessions waiting for you.") }
        static var noOtherSessionToOpen: String { tr("CommandReason.noOtherSessionToOpen", "No other session to open.") }
        static var notAvailableInASingleSession: String { tr("CommandReason.notAvailableInASingleSession", "Not available in a single-session window.") }
        static var alreadyInASeparateWindow: String { tr("CommandReason.alreadyInASeparateWindow", "Already in a separate window.") }
        static var unarchiveThisSessionFirst: String { tr("CommandReason.unarchiveThisSessionFirst", "Restore this session first.") }
        static var waitUntilThisSessionStops: String { tr("CommandReason.waitUntilThisSessionStops", "Wait until this session stops.") }
        static var noChecksForThisSession: String { tr("CommandReason.noChecksForThisSession", "No checks for this session.") }
        static var noChangesToCopy: String { tr("CommandReason.noChangesToCopy", "No changes to copy.") }
        static var noNightShiftRunning: String { tr("CommandReason.noNightShiftRunning", "Night shift isn’t running.") }
        static var nothingIsRunning: String { tr("CommandReason.nothingIsRunning", "Nothing is running.") }
        static var nothingIsWaitingForApproval: String { tr("CommandReason.nothingIsWaitingForApproval", "Nothing is waiting for approval.") }
        static var writeAMessageFirst: String { tr("CommandReason.writeAMessageFirst", "Write a message first.") }
    }
}

extension Copy {
    enum Validation {
        static var openGuestLinkInYourBrowser: String { tr("Validation.openGuestLinkInYourBrowser", "Open guest link in your browser?") }
        static var hypergravityIsWorking: String { tr("Validation.hypergravityIsWorking", "Hypergravity is working") }
        static var couldntUpdateLoginItemsAddHypergravity: String { tr("Validation.couldntUpdateLoginItemsAddHypergravity", "Couldn’t update Login Items. Add Hypergravity in System Settings under Login Items.") }
        static var couldntUpdateLoginItemsRemoveHypergravity: String { tr("Validation.couldntUpdateLoginItemsRemoveHypergravity", "Couldn’t update Login Items. Remove Hypergravity in System Settings under Login Items.") }
        static func isTooOldForHypergravityUpdate(_ value: String) -> String { tr("Validation.isTooOldForHypergravityUpdate", "{1} is too old for Hypergravity. Update it on your computer.", value) }
        static var enterARemoteHttpsServerAddress: String { tr("Validation.enterARemoteHttpsServerAddress", "Enter a remote https:// server address.") }
        static var enterAProjectPath: String { tr("Validation.enterAProjectPath", "Enter a project path.") }
        static func limitReached(_ value: String) -> String { tr("Validation.limitReached", "Limit reached. {1}", value) }
        static func usesInstalledOnYourMacWith(_ value: String) -> String { tr("Validation.usesInstalledOnYourMacWith", "Uses {1} installed on your computer with your account and plan.", value) }
        static func lastError(_ value: String, _ second: String) -> String { tr("Validation.lastError", "{1} Last error: {2}", value, second) }
        static var enterAKeyToSave: String { tr("Validation.enterAKeyToSave", "Enter a key to save.") }
        static var commandIsEmpty: String { tr("Validation.commandIsEmpty", "Command is empty.") }
        static var deviceRightsMustBeLookAnswer: String { tr("Validation.deviceRightsMustBeLookAnswer", "Device rights must be “look”, “answer”, or “all”.") }
        static var pairingKindMustBePhoneOr: String { tr("Validation.pairingKindMustBePhoneOr", "Pairing kind must be “phone” or “mac”.") }
        static var pairingRightsMustBeLookAnswer: String { tr("Validation.pairingRightsMustBeLookAnswer", "Pairing rights must be “look”, “answer”, or “all”.") }
        static var installingTheRemoteHelperRequiresConfirmation: String { tr("Validation.installingTheRemoteHelperRequiresConfirmation", "Confirm before installing Hypergravity.") }
        static var movingASessionRequiresConfirmation: String { tr("Validation.movingASessionRequiresConfirmation", "Confirm before moving a session.") }
    }
}

extension Copy {
    enum Bridge {
        static var previewExceedsTheKbLimit: String { tr("Bridge.previewExceedsTheKbLimit", "Preview exceeds the 256 KB limit.") }
        static var bridgeIsDisabledForThisPreview: String { tr("Bridge.bridgeIsDisabledForThisPreview", "The bridge is turned off for this preview.") }
        static var invalidRequest: String { tr("Bridge.invalidRequest", "Invalid request.") }
        static var unsupportedMethod: String { tr("Bridge.unsupportedMethod", "Unsupported method.") }
        static var thisActionRequiresAClickInside: String { tr("Bridge.thisActionRequiresAClickInside", "This action requires a click inside the preview.") }
        static var waitAMomentBeforeTryingAgain: String { tr("Bridge.waitAMomentBeforeTryingAgain", "Wait a moment before trying again.") }
        static var tooManyToolRequestsWaitA: String { tr("Bridge.tooManyToolRequestsWaitA", "Too many tool requests. Wait a moment before trying again.") }
        static var onlyHttpsLinksCanBeOpened: String { tr("Bridge.onlyHttpsLinksCanBeOpened", "Only HTTPS links can be opened.") }
        static var messageTextIsEmpty: String { tr("Bridge.messageTextIsEmpty", "Message text is empty.") }
        static var toolServerDoesNotMatchThis: String { tr("Bridge.toolServerDoesNotMatchThis", "The MCP server doesn’t match this app.") }
        static var toolIsNotAllowedForThis: String { tr("Bridge.toolIsNotAllowedForThis", "The tool isn’t allowed for this app.") }
        static func toolCallsAreBlockedInMode(_ value: String) -> String { tr("Bridge.toolCallsAreBlockedInMode", "Tool calls aren’t allowed in {1} mode.", value) }
        static var toolCallsArentAvailableHere: String { tr("Bridge.toolCallsArentAvailableHere", "Tool calls aren’t available here.") }
    }
}

extension Copy {
    enum GitResult {
        static var committed: String { tr("GitResult.committed", "Committed") }
        static var committedAndPushed: String { tr("GitResult.committedAndPushed", "Committed and pushed") }
        static func mergedInto(_ value: String) -> String { tr("GitResult.mergedInto", "Merged into {1}", value) }
        static func switchedTo(_ value: String) -> String { tr("GitResult.switchedTo", "Switched to {1}", value) }
        static func onInASeparateCopy(_ value: String) -> String { tr("GitResult.onInASeparateCopy", "On {1}, in a separate copy", value) }
        static func on(_ value: String) -> String { tr("GitResult.on", "On {1}", value) }
        static func exitedWithCode(_ value: String) -> String { tr("GitResult.exitedWithCode", "Exited with code {1}", value) }
    }
}

extension Copy {
    enum Socket {
        static var newSession: String { tr("Socket.newSession", "New session") }
        static var failedWithNoDetails: String { tr("Socket.failedWithNoDetails", "Failed with no details.") }
        static var updateHypergravityOnYourMacTo: String { tr("Socket.updateHypergravityOnYourMacTo", "Update Hypergravity on your computer to start a clean handover. Files are unchanged.") }
        static var yourMacIsntRespondingFilesAre: String { tr("Socket.yourMacIsntRespondingFilesAre", "Couldn’t reach your computer. Files are unchanged.") }
        static var yourMacDeniedAccessToThis: String { tr("Socket.yourMacDeniedAccessToThis", "Your computer denied access to this session.") }
        static var thisSessionNoLongerExistsOn: String { tr("Socket.thisSessionNoLongerExistsOn", "This session no longer exists on your computer.") }
        static var yourMacClosedTheConnectionTo: String { tr("Socket.yourMacClosedTheConnectionTo", "Your computer closed the connection to this session. Try again, or pair again if it keeps happening.") }
        static func yourMessageIsntSentYet(_ value: String) -> String { tr("Socket.yourMessageIsntSentYet", "Your message wasn’t sent. {1}", value) }
        static var yourMacIsntRespondingYourMessage: String { tr("Socket.yourMacIsntRespondingYourMessage", "Couldn’t reach your computer. Your message wasn’t sent.") }
        static var yourMacIsntRespondingTheMessage: String { tr("Socket.yourMacIsntRespondingTheMessage", "Couldn’t reach your computer. The message is still queued.") }
        static func theMessageIsStillInLine(_ value: String) -> String { tr("Socket.theMessageIsStillInLine", "The message is still queued. {1}", value) }
        static var notStoppedYourMacIsntResponding: String { tr("Socket.notStoppedYourMacIsntResponding", "Couldn’t reach your computer to stop the session.") }
        static func notStopped(_ value: String) -> String { tr("Socket.notStopped", "Couldn’t stop the session. {1}", value) }
        static var yourDecisionDidntReachYourMac: String { tr("Socket.yourDecisionDidntReachYourMac", "Your decision didn’t reach your computer. Try again.") }
        static var yourAnswerDidntReachYourMac: String { tr("Socket.yourAnswerDidntReachYourMac", "Your answer didn’t reach your computer. Try again.") }
        static var outputShortened: String { tr("Socket.outputShortened", "\n[Output shortened]") }
        static func userAnswered(_ value: String) -> String { tr("Socket.userAnswered", "You answered: {1}", value) }
    }
}

extension Copy {
    enum DecisionError {
        static var missingAction: String { tr("DecisionError.missingAction", "Missing action.") }
        static var missingSessionId: String { tr("DecisionError.missingSessionId", "Missing session ID.") }
        static var questionAnswersMustGoToApi: String { tr("DecisionError.questionAnswersMustGoToApi", "Question answers must go to /api/questions/{1}.", "{id}") }
        static var actionIsNotOfferedForThis: String { tr("DecisionError.actionIsNotOfferedForThis", "That action isn’t available for this item.") }
        static var unsupportedApprovalAction: String { tr("DecisionError.unsupportedApprovalAction", "Unsupported approval action.") }
        static var ruleHoldsCannotBeAnsweredAs: String { tr("DecisionError.ruleHoldsCannotBeAnsweredAs", "Held steps can’t be answered as questions.") }
        static var missingQuestionId: String { tr("DecisionError.missingQuestionId", "Missing question ID.") }
        static var answerCannotBeEmpty: String { tr("DecisionError.answerCannotBeEmpty", "The answer can’t be empty.") }
        static var customAnswersAreDisabledForThis: String { tr("DecisionError.customAnswersAreDisabledForThis", "Custom answers aren’t allowed for this question.") }
        static var ruleHoldsUsePutAsideInstead: String { tr("DecisionError.ruleHoldsUsePutAsideInstead", "Held steps use “Set aside” instead of “Later”.") }
        static var laterTimeMustBeInThe: String { tr("DecisionError.laterTimeMustBeInThe", "The “Later” time must be in the future.") }
        static var missingRuleId: String { tr("DecisionError.missingRuleId", "Missing rule ID.") }
        static var ruleStepsCannotBeAlwaysAllowed: String { tr("DecisionError.ruleStepsCannotBeAlwaysAllowed", "Rule steps can’t be set to always allow.") }
        static var missingRuleStepTargetOrPayload: String { tr("DecisionError.missingRuleStepTargetOrPayload", "Missing rule step target or payload hash.") }
        static var unsupportedRuleStepAction: String { tr("DecisionError.unsupportedRuleStepAction", "Unsupported rule step action.") }
    }
}

extension Copy {
    enum ReadAloud {
        static func duration(_ h: String, _ m: String) -> String { tr("ReadAloud.duration", "{1} {2}", h, m) }
        static func hours(_ count: Int) -> String {
            trPlural("ReadAloud.hours", count, "{1} hour", "{1} hours", String(count))
        }
        static func minutes(_ count: Int) -> String {
            trPlural("ReadAloud.minutes", count, "{1} minute", "{1} minutes", String(count))
        }
        static func lines(_ count: Int, _ spoken: String) -> String {
            trPlural("ReadAloud.lines", count, "{1} line", "{1} lines", spoken)
        }
        static func ready(_ count: Int, _ spoken: String) -> String {
            trPlural("ReadAloud.ready", count, "{1} ready", "{1} ready", spoken)
        }
        static func needsYou(_ count: Int, _ spoken: String) -> String {
            trPlural("ReadAloud.needsYou", count, "{1} needs you", "{1} needs you", spoken)
        }
        static func notDone(_ count: Int, _ spoken: String) -> String {
            trPlural("ReadAloud.notDone", count, "{1} not done", "{1} not done", spoken)
        }
        static var oneFileChanged: String { tr("ReadAloud.oneFileChanged", "One file changed") }
        static func oneFileChangedOther(_ value: String) -> String { tr("ReadAloud.oneFileChangedOther", "One file changed, {1}", value) }
        static var lastNightNothingRan: String { tr("ReadAloud.lastNightNothingRan", "Last night, nothing ran.") }
        static func lastNight(_ value: String) -> String { tr("ReadAloud.lastNight", "Last night, {1}.", value) }
        static func totalTime(_ value: String) -> String { tr("ReadAloud.totalTime", "Total time {1}", value) }
        static func about(_ value: String) -> String { tr("ReadAloud.about", "about ${1}", value) }
        static var labelFree: String { tr("ReadAloud.labelFree", "free") }
        static func mergeIntoMain(_ value: String) -> String { tr("ReadAloud.mergeIntoMain", "Merge {1} into main", value) }
        static func mergeAllPartsOfIntoMain(_ value: String) -> String { tr("ReadAloud.mergeAllPartsOfIntoMain", "Merge all parts of {1} into main", value) }
        static var thisCommand: String { tr("ReadAloud.thisCommand", "this command") }
        static var thisProject: String { tr("ReadAloud.thisProject", "this project") }
        static func alwaysAllowIn(_ value: String, _ second: String) -> String { tr("ReadAloud.alwaysAllowIn", "Always allow {1} in {2}", value, second) }
        static func removeTheCopyFor(_ value: String) -> String { tr("ReadAloud.removeTheCopyFor", "Remove the copy for {1}", value) }
        static func removeTheOtherCopyFor(_ value: String) -> String { tr("ReadAloud.removeTheOtherCopyFor", "Remove the other copy for {1}", value) }
        static func keepFromThisRace(_ value: String) -> String { tr("ReadAloud.keepFromThisRace", "Keep {1} from this race", value) }
        static func restoreFilesFor(_ value: String) -> String { tr("ReadAloud.restoreFilesFor", "Restore files for {1}", value) }
        static func push(_ value: String) -> String { tr("ReadAloud.push", "Push {1}", value) }
        static func labelFor(_ value: String, _ second: String) -> String { tr("ReadAloud.labelFor", "{1} for {2}", value, second) }
    }
}

extension Copy {
    enum Install {
        static var install: String { tr("Install.install", "Install") }  // words: draft
    }
}

extension Copy {
    enum Sure {
        static var bypass: String { tr("Sure.bypass", "Turn on Bypass") }  // words: draft
        static func moreInTest(_ count: Int) -> String {
            trPlural("Sure.moreInTest", count, "{1} more change in this test", "{1} more changes in this test", "\(CountWords.number(count))") // words: draft
        }
        static var pairTitle: String { tr("Sure.pairTitle", "Pair this iPhone?") }  // words: draft
        static var pairUndo: String { tr("Sure.pairUndo", "You can unpair it in Settings.") }  // words: draft
        static var localOnly: String { tr("Sure.localOnly", "Your computer may still list this iPhone. You can remove it on your computer.") }  // words: draft
        static var replaceMac: String { tr("Sure.replaceMac", "Replaces the current pairing and clears its drafts and waiting messages on this iPhone.") }  // words: draft
        static var addComputer: String { tr("Sure.addComputer", "Adds this computer alongside your other paired computers. You can pair up to 3 computers.") }  // words: draft
        static var forget: String { tr("Sure.forget", "Forget this computer?") }  // words: draft
        static var pairAgain: String { tr("Sure.pairAgain", "You can scan a new QR code to pair again. Cleared message drafts can’t be restored.") }  // words: draft
        static var widget: String { tr("Sure.widget", "Remove widget") }  // words: draft
        static var changeBack: String { tr("Sure.changeBack", "You can change this setting back. Work already done will remain.") }  // words: draft
        static var loadAgain: String { tr("Sure.loadAgain", "You can load the model again.") }  // words: draft
        static var projectLabel: String { tr("Sure.projectLabel", "Project") }  // words: draft
        static var into: String { tr("Sure.into", "Into") }  // words: draft
        static var branch: String { tr("Sure.branch", "Branch") }  // words: draft
        static var changes: String { tr("Sure.changes", "Changes") }  // words: draft
        static var checks: String { tr("Sure.checks", "Checks") }  // words: draft
        static var afterwards: String { tr("Sure.afterwards", "Afterwards") }  // words: draft
        static var undoLabel: String { tr("Sure.undoLabel", "Undo") }  // words: draft
        static var passed: String { tr("Sure.passed", "Passed") }  // words: draft
        static var failed: String { tr("Sure.failed", "Failed") }  // words: draft
        static var task: String { tr("Sure.task", "Task") }  // words: draft
        static var back: String { tr("Sure.back", "Back") }  // words: draft
        static var detail: String { tr("Sure.detail", "Details") }  // words: draft
        static var noChanges: String { tr("Sure.noChanges", "No changes to show") }  // words: draft
        static var acceptRule: String { tr("Sure.accept_rule", "Create rule") }  // words: draft
        static var access: String { tr("Sure.access", "Change access") }  // words: draft
        static var account: String { tr("Sure.account", "Remove account") }  // words: draft
        static var addServer: String { tr("Sure.add_server", "Add tool server") }  // words: draft
        static var agent: String { tr("Sure.agent", "Remove agent") }  // words: draft
        static var allowApp: String { tr("Sure.allow_app", "Allow app") }  // words: draft
        static var always: String { tr("Sure.always", "Always allow") }  // words: draft
        static var apps: String { tr("Sure.apps", "Allow app use") }  // words: draft
        static var appsFree: String { tr("Sure.appsFree", "Allow without asking") }  // words: draft
        static var autoMerge: String { tr("Sure.auto_merge", "Change automatic merge") }  // words: draft
        static var base: String { tr("Sure.base", "Change target branch") }  // words: draft
        static var closePr: String { tr("Sure.close_pr", "Close pull request") }  // words: draft
        static var comment: String { tr("Sure.comment", "Delete comment") }  // words: draft
        static var commit: String { tr("Sure.commit", "Commit on shared branch") }  // words: draft
        static var commitPush: String { tr("Sure.commit_push", "Commit and push") }  // words: draft
        static var copy: String { tr("Sure.copy", "Remove copy") }  // words: draft
        static var deleteSession: String { tr("Sure.delete_session", "Delete session") }  // words: draft
        static var device: String { tr("Sure.device", "Remove device") }  // words: draft
        static var discard: String { tr("Sure.discard", "Discard changes") }  // words: draft
        static var disconnect: String { tr("Sure.disconnect", "Disconnect account") }  // words: draft
        static var download: String { tr("Sure.download", "Cancel download") }  // words: draft
        static var editRule: String { tr("Sure.edit_rule", "Change rule") }  // words: draft
        static var editServer: String { tr("Sure.edit_server", "Change MCP server") }  // words: draft
        static var enable: String { tr("Sure.enable", "Turn on rule") }  // words: draft
        static var endGuest: String { tr("Sure.end_guest", "Revoke guest link") }  // words: draft
        static var endpoint: String { tr("Sure.endpoint", "Remove connection") }  // words: draft
        static var file: String { tr("Sure.file", "Move to Trash") }  // words: draft
        static var folder: String { tr("Sure.folder", "Remove folder") }  // words: draft
        static var guest: String { tr("Sure.guest", "Create guest link") }  // words: draft
        static var hook: String { tr("Sure.hook", "Trust hook") }  // words: draft
        static var index: String { tr("Sure.index", "Clear list") }  // words: draft
        static var install: String { tr("Sure.install", "Install helper") }  // words: draft
        static var issue: String { tr("Sure.issue", "Update issue") }  // words: draft
        static var keys: String { tr("Sure.keys", "Change keys") }  // words: draft
        static var lines: String { tr("Sure.lines", "Delete saved lines") }  // words: draft
        static var linkPr: String { tr("Sure.link_pr", "Link pull request") }  // words: draft
        static var merge: String { tr("Sure.merge", "Merge") }  // words: draft
        static var mergeAll: String { tr("Sure.merge_all", "Merge all") }  // words: draft
        static var mergePr: String { tr("Sure.merge_pr", "Merge pull request") }  // words: draft
        static var model: String { tr("Sure.model", "Move to Trash") }  // words: draft
        static var move: String { tr("Sure.move", "Move session") }  // words: draft
        static var night: String { tr("Sure.night", "Start night") }  // words: draft
        static var nightTask: String { tr("Sure.night_task", "Remove task") }  // words: draft
        static var pair: String { tr("Sure.pair", "Allow full access") }  // words: draft
        static var place: String { tr("Sure.place", "Remove computer") }  // words: draft
        static var port: String { tr("Sure.port", "Forward port") }  // words: draft
        static var publish: String { tr("Sure.publish", "Publish project") }  // words: draft
        static var pull: String { tr("Sure.pull", "Open pull request") }  // words: draft
        static var pulls: String { tr("Sure.pulls", "Open pull requests") }  // words: draft
        static var push: String { tr("Sure.push", "Push") }  // words: draft
        static var ready: String { tr("Sure.ready", "Request review") }  // words: draft
        static var reclaim: String { tr("Sure.reclaim", "Recover session") }  // words: draft
        static var reopenPr: String { tr("Sure.reopen_pr", "Reopen pull request") }  // words: draft
        static var restore: String { tr("Sure.restore", "Restore files") }  // words: draft
        static var reviewers: String { tr("Sure.reviewers", "Invite reviewers") }  // words: draft
        static var revoke: String { tr("Sure.revoke", "Remove permission") }  // words: draft
        static var revokeApp: String { tr("Sure.revoke_app", "Remove permission") }  // words: draft
        static var rights: String { tr("Sure.rights", "Change access") }  // words: draft
        static var rotate: String { tr("Sure.rotate", "Replace key") }  // words: draft
        static var rule: String { tr("Sure.rule", "Delete rule") }  // words: draft
        static var runRule: String { tr("Sure.run_rule", "Run rule") }  // words: draft
        static var server: String { tr("Sure.server", "Remove MCP server") }  // words: draft
        static var site: String { tr("Sure.site", "Allow site") }  // words: draft
        static var space: String { tr("Sure.space", "Delete folders") }  // words: draft
        static var squash: String { tr("Sure.squash", "Squash and merge") }  // words: draft
        static var stop: String { tr("Sure.stop", "Stop program") }  // words: draft
        static var stopNight: String { tr("Sure.stop_night", "Stop Night shift") }  // words: draft
        static var stopServer: String { tr("Sure.stop_server", "Stop MCP server") }  // words: draft
        static var terminal: String { tr("Sure.terminal", "Close terminal") }  // words: draft
        static var trust: String { tr("Sure.trust", "Allow commands") }  // words: draft
        static var undoMerge: String { tr("Sure.undo_merge", "Undo merge") }  // words: draft
        static var uninstall: String { tr("Sure.uninstall", "Remove helper") }  // words: draft
        static var unpair: String { tr("Sure.unpair", "Unpair device") }  // words: draft
        static func anyway(_ action: String) -> String { tr("Sure.anyway", "{1} anyway", action) }  // words: draft
        static func question(_ action: String) -> String { tr("Sure.question", "{1}?", action) }  // words: draft
        static var look: String { tr("Sure.look", "Checking details") }  // words: draft
        static var changed: String { tr("Sure.changed", "The details changed while this was open. Review them again.") }  // words: draft
        static var old: String { tr("Sure.old", "This version of Hypergravity on your computer can’t check for changes. Review the details before continuing.") }  // words: draft
        static var undo: String { tr("Sure.undo", "This can’t be undone.") }  // words: draft
        static var review: String { tr("Sure.review", "Review") }  // words: draft
        static var cancel: String { tr("Sure.cancel", "Cancel") }  // words: draft
        static var retry: String { tr("Sure.retry", "Try again") }  // words: draft
        static var unavailable: String { tr("Sure.unavailable", "Couldn’t check the details. Nothing was changed.") }  // words: draft
        static var project: String { tr("Sure.project", "Remove project") }  // words: draft
        static var projectUndo: String { tr("Sure.projectUndo", "You can add the folder again. Its files won’t be deleted.") }  // words: draft
    }
}

extension Copy {
    enum Updates {
        static var openCopy: String { tr("Updates.openCopy", "Open installed copy") }  // words: draft
        static func openTitle(_ version: String) -> String { tr("Updates.openTitle", "Open Hypergravity {1} in Applications?", version) }  // words: draft
        static var existing: String { tr("Updates.existing", "The same or a newer version is already in Applications.") }  // words: draft
        static var unchanged: String { tr("Updates.unchanged", "Neither copy will change.") }  // words: draft
        static var older: String { tr("Updates.older", "An older version is already in Applications. In Finder, drag this app to Applications and choose Replace.") }  // words: draft
        static var foreign: String { tr("Updates.foreign", "Another app has this name in Applications. Check it in Finder before trying again.") }  // words: draft
        static var updates: String { tr("Updates.updates", "Updates") }  // words: draft
        static var menu: String { tr("Updates.menu", "Check for updates…") }  // words: draft
        static var automatic: String { tr("Updates.automatic", "Check automatically") }  // words: draft
        static var privacy: String { tr("Updates.privacy", "Checks one public file once a day without sending details about you or this computer.") }  // words: draft
        static var check: String { tr("Updates.check", "Check for updates") }  // words: draft
        static var look: String { tr("Updates.look", "Review update") }  // words: draft
        static var stop: String { tr("Updates.stop", "Stop") }  // words: draft
        static var later: String { tr("Updates.later", "Later") }  // words: draft
        static var skip: String { tr("Updates.skip", "Skip this version") }  // words: draft
        static var now: String { tr("Updates.now", "Stop work and update now") }  // words: draft
        static var manual: String { tr("Updates.manual", "This version doesn’t update itself.") }  // words: draft
        static var move: String { tr("Updates.move", "Install in Applications") }  // words: draft
        static var moveFirst: String { tr("Updates.moveFirst", "Install this copy in Applications to get updates.") }  // words: draft
        static var website: String { tr("Updates.website", "The app can’t be replaced here. Download the new version from the website.") }  // words: draft
        static var disabled: String { tr("Updates.disabled", "Updates are off because the app can’t read or save its update files.") }  // words: draft
        static var help: String { tr("Updates.help", "Hypergravity isn’t ready. Open this copy on its own and try again.") }  // words: draft
        static var timeout: String { tr("Updates.timeout", "Nothing was installed. Your current version is still in use.") }  // words: draft
        static var busy: String { tr("Updates.busy", "Close other copies of Hypergravity and `hyg` in Terminal, then try again.") }  // words: draft
        static var restoreFailed: String { tr("Updates.restoreFailed", "Restored the previous version, but couldn’t restore the backup. Your current data and settings are still in use.") }  // words: draft
        static var failed: String { tr("Updates.failed", "The update didn’t start. Restored the previous version.") }  // words: draft
        static var cost: String { tr("Updates.cost", "Waiting for a connection that allows downloads.") }  // words: draft
        static var checkFailed: String { tr("Updates.checkFailed", "Couldn’t verify the update. Your current version is unchanged.") }  // words: draft
        static var open: String { tr("Updates.open", "See what’s new") }  // words: draft
        static var waiting: String { tr("Updates.waiting", "Ready, waiting for work to finish") }  // words: draft
        static var space: String { tr("Updates.space", "Couldn’t save the update. Check free disk space and permissions.") }  // words: draft
        static var resume: String { tr("Updates.resume", "The download stopped. Try again to continue.") }  // words: draft
        static var interrupted: String { tr("Updates.interrupted", "Couldn’t reach the update server. Try again later.") }  // words: draft
        static var back: String { tr("Updates.back", "Go back") }  // words: draft
        static var previous: String { tr("Updates.previous", "Previous version") }  // words: draft
        static var checking: String { tr("Updates.checking", "Checking for updates") }  // words: draft
        static var verifying: String { tr("Updates.verifying", "Verifying the update") }  // words: draft
        static var restarting: String { tr("Updates.restarting", "Saving your work and reopening") }  // words: draft
        static var none: String { tr("Updates.none", "Not checked yet") }  // words: draft
        static var done: String { tr("Updates.done", "Done") }  // words: draft
        static var undo: String { tr("Updates.undo", "You can go back in Settings for 14 days.") }  // words: draft
        static var wait: String { tr("Updates.wait", "Wait for work to finish") }  // words: draft
        static var apply: String { tr("Updates.apply", "Update and reopen") }  // words: draft
        static var stopWork: String { tr("Updates.stopWork", "Updating now will stop work in progress.") }  // words: draft
        static var reopen: String { tr("Updates.reopen", "Hypergravity closes and reopens. Your sessions won’t be deleted.") }  // words: draft
        static var installTitle: String { tr("Updates.installTitle", "Install Hypergravity in Applications?") }  // words: draft
        static var installOpen: String { tr("Updates.installOpen", "Hypergravity will open from Applications and can update itself.") }  // words: draft
        static var opening: String { tr("Updates.opening", "Opening Hypergravity") }  // words: draft
        static var installing: String { tr("Updates.installing", "Installing in Applications") }  // words: draft
        static var original: String { tr("Updates.original", "The original copy won’t be moved or deleted.") }  // words: draft
        static var costTitle: String { tr("Updates.costTitle", "Use this connection for the update?") }  // words: draft
        static var allow: String { tr("Updates.allow", "Use this connection") }  // words: draft
        static var money: String { tr("Updates.money", "This connection may cost extra or is set to limit data use.") }  // words: draft
        static var once: String { tr("Updates.once", "Only this update will use this connection.") }  // words: draft
        static func backTitle(_ from: String, _ to: String) -> String { tr("Updates.backTitle", "Go back from {1} to {2}?", from, to) }  // words: draft
        static func title(_ from: String, _ to: String) -> String { tr("Updates.title", "Update from {1} to {2}?", from, to) }  // words: draft
        static func sizeLine(_ size: String) -> String { tr("Updates.sizeLine", "Download {1}", size) }  // words: draft
        static func returnTo(_ version: String) -> String { tr("Updates.returnTo", "You can go back to {1} in Settings for 14 days.", version) }  // words: draft
        static func downloading(_ percent: String) -> String { tr("Updates.downloading", "Downloading {1}%", percent) }  // words: draft
        static func kept(_ version: String, _ size: String, _ date: String) -> String { tr("Updates.kept", "{1}, {2}, kept until {3}", version, size, date) }  // words: draft
        static func installed(_ version: String) -> String { tr("Updates.installed", "Now running {1}", version) }  // words: draft
        static func ready(_ version: String) -> String { tr("Updates.ready", "Version {1} is ready", version) }  // words: draft
        static func latest(_ date: String) -> String { tr("Updates.latest", "Up to date, checked {1}", date) }  // words: draft
        static func last(_ date: String) -> String { tr("Updates.last", "Last checked {1}", date) }  // words: draft
        static func news(_ version: String) -> String { tr("Updates.news", "Hypergravity {1}", version) }  // words: draft
    }
}

extension Copy {
    /// Before the first word: the start page of the Mac, and a new session on the iPhone.
    enum StartPage {
        /// Where: above the plans and the free model, while nobody can work yet. Longest: 130.
        /// One whose program asks for a key right here is told what is true for it: it goes through, and nothing is kept.
        static func choice(isAskedHere: Bool) -> String {  // words: draft
            if isAskedHere { return tr("StartPage.choice.asked", "Use a plan you have or a free model on this computer. Hypergravity never keeps your password.") }  // words: draft
            return AgentInfo.Device.this == .mac
                ? tr("StartPage.choice.mac", "Use a plan you have or a free model on this computer. Hypergravity never sees your password.")  // words: draft
                : tr("StartPage.choice.phone", "Use a plan you have or a free model on your computer. Hypergravity never sees your password.")  // words: draft
        }
        /// Where: below "Claude", "ChatGPT" or "Google": the program it works through. The button beside it says what is missing.
        /// Longest: 50.
        static func with(_ program: String) -> String { tr("StartPage.with", "With {1}", program) }  // words: draft
        /// When: no button can install it. Without a program where that has the same name.
        static func notInstalled(_ program: String?) -> String {  // words: draft
            guard let program else { return tr("StartPage.notInstalled.same", "Not installed yet") }  // words: draft
            return tr("StartPage.notInstalled", "With {1}, not installed yet", program)  // words: draft
        }
        static var notSignedIn: String { tr("StartPage.notSignedIn", "Not signed in yet") }  // words: draft
        /// Where: the same line on the phone, for a program that can only be signed in to on the Mac. Longest: 60.
        static func signInOnMac(_ program: String?) -> String {  // words: draft
            guard let program else { return tr("StartPage.signInOnMac.same", "Sign in on your computer") }  // words: draft
            return tr("StartPage.signInOnMac", "With {1}, sign in on your computer", program)  // words: draft
        }
        /// Where: the same line while its installer runs. Longest: 40.
        static func installing(_ program: String) -> String { tr("StartPage.installing", "Installing {1}", program) }  // words: draft
        /// Where: below it when the installer ended without it, with the last thing it said.
        static func notInstalled(_ program: String, because line: String?) -> String {  // words: draft
            guard let line, !line.isEmpty else { return tr("StartPage.installFailed", "{1} wasn’t installed.", program) }  // words: draft
            return tr("StartPage.installFailed.because", "Couldn’t install {1}. The installer stopped with “{2}”.", program, line)  // words: draft
        }
        /// Where: below the free model. When: models are here, and none of them fits. Longest: 70.
        static func tooLarge(_ models: [String]) -> String {  // words: draft
            if let only = models.first, models.count == 1 { return tr("StartPage.tooLarge.one", "{1} is too large for your computer’s memory", only) }  // words: draft
            return tr("StartPage.tooLarge", "{1} models here are too large for your computer’s memory", CountWords.number(models.count))  // words: draft
        }
        /// Where: buttons beside it. Longest: 14.
        static var showDetails: String { tr("StartPage.showDetails", "Show details") }  // words: draft
        static var hideDetails: String { tr("StartPage.hideDetails", "Hide details") }  // words: draft
        /// Where: button beside a message that waits. It stays in the box and does not start by itself. Longest: 14.
        static var dontStart: String { tr("StartPage.dontStart", "Don’t start") }  // words: draft
        /// Where: below the box, when a message was sent before anybody could work. Longest: 56.
        static var startsWithAnybody: String { tr("StartPage.startsWithAnybody", "Starting when a plan or a model is ready") }  // words: draft

        /// Where: above one or two rows over the message box: a session that waits, or changes without a commit. Longest: 40.
        static var goingOn: String { tr("StartPage.goingOn", "Pick up where you left off") }  // words: draft
        /// Where: the same place when nothing goes on there yet, above up to three ideas. Longest: 40.
        static var ideas: String { tr("StartPage.ideas", "Ideas to start with") }  // words: draft
        /// Where: starting points without a project, and what they write into the box. Some texts end where the person goes on.
        static var app: String { tr("StartPage.app", "Work in an app") }  // words: draft
        static var appText: String { tr("StartPage.appText", "Open Notes and") + " " }  // words: draft
        static var document: String { tr("StartPage.document", "Write a document") }  // words: draft
        static var documentText: String { tr("StartPage.documentText", "Write a document about") + " " }  // words: draft
        static var table: String { tr("StartPage.table", "Make a table") }  // words: draft
        static var tableText: String { tr("StartPage.tableText", "Make a table of") + " " }  // words: draft
        static var tidy: String { tr("StartPage.tidy", "Tidy up a folder") }  // words: draft
        static var tidyText: String {  // words: draft
            tr("StartPage.tidyText", "Tidy up this folder. Show me your plan first, and move files only after I agree.")  // words: draft
        }
        static var plan: String { tr("StartPage.plan", "Turn an idea into a plan") }  // words: draft
        static var planText: String { tr("StartPage.planText", "Turn this idea into a plan:") + " " }  // words: draft
        /// Where: the start page and the list, when another program listens where Hypergravity does and something is paired.
        static var connectionTaken: String { tr("StartPage.connectionTaken", "Another program is using Hypergravity’s connection") }  // words: draft
        /// Below it. The other one is a number further.
        static func anotherConnection(devicesFollow: Bool) -> String {  // words: draft
            devicesFollow
                ? tr("StartPage.anotherConnection", "Hypergravity can use another connection and start right away. Paired devices reconnect automatically.")  // words: draft
                : tr("StartPage.anotherConnectionPairAgain", "Hypergravity can use another connection and start right away. Pair your devices again after that.")  // words: draft
        }
        static var quitTheOther: String { tr("StartPage.quitTheOther", "Quit that program, then try again.") }  // words: draft
        static var useAnother: String { tr("StartPage.useAnother", "Use another connection") }  // words: draft
        /// In small print below it.
        static func ports(_ port: String, free: String?) -> String {  // words: draft
            free.map { tr("StartPage.portsOther", "Port {1} is in use. Port {2} is free.", port, $0) } ?? tr("StartPage.ports", "Port {1} is in use.", port)  // words: draft
        }
        /// Where: said by VoiceOver for the name of a project below the box.
        static func work(in folder: String) -> String { tr("StartPage.workIn", "Work in {1}", folder) }  // words: draft
    }
}

extension Copy {
    enum Permissions {
        static var desktop: String { tr("Permissions.desktop", "Desktop") } // words: draft
        static var documents: String { tr("Permissions.documents", "Documents") } // words: draft
        static var downloads: String { tr("Permissions.downloads", "Downloads") } // words: draft
        static var drives: String { tr("Permissions.drives", "Connected drives") } // words: draft
        static var accessibility: String { tr("Permissions.accessibility", "Accessibility") } // words: draft
        static var screen: String { tr("Permissions.screen", "Screen Recording") } // words: draft
        static var network: String { tr("Permissions.network", "Local network") } // words: draft
        static var login: String { tr("Permissions.login", "Open at login") } // words: draft
        static var awake: String { tr("Permissions.awake", "Stay awake on power") } // words: draft
        static var notifications: String { tr("Permissions.notifications", "Notifications") } // words: draft
        static var microphone: String { tr("Permissions.microphone", "Microphone") } // words: draft
        static var speech: String { tr("Permissions.speech", "Speech recognition") } // words: draft
        static var disk: String { tr("Permissions.disk", "Full Disk Access") } // words: draft
        static var files: String { tr("Permissions.files", "Your files") } // words: draft
        static var filesNote: String { tr("Permissions.filesNote", "Let agents use files on your Desktop, in Documents and Downloads, and on connected drives.") } // words: draft
        static var allow: String { tr("Permissions.allow", "Allow") } // words: draft
        static var apps: String { tr("Permissions.apps", "Work in your apps") } // words: draft
        static var appsNote: String { tr("Permissions.appsNote", "Turn on Accessibility for Hypergravity Hands so agents can click and type.") } // words: draft
        static var settings: String { tr("Permissions.settings", "Open Settings") } // words: draft
        static var windows: String { tr("Permissions.windows", "See your apps") } // words: draft
        static var windowsNote: String { tr("Permissions.windowsNote", "Turn on Screen Recording for Hypergravity Hands so agents can see windows.") } // words: draft
        static var reach: String { tr("Permissions.reach", "Reach this computer") } // words: draft
        static var reachNote: String { tr("Permissions.reachNote", "Let your phone find this computer on the same network.") } // words: draft
        static var loginNote: String { tr("Permissions.loginNote", "Open Hypergravity when you log in so your phone can reach this computer.") } // words: draft
        static var turnOn: String { tr("Permissions.turnOn", "Turn on") } // words: draft
        static var reachable: String { tr("Permissions.reachable", "Stay reachable") } // words: draft
        static var awakeNote: String { tr("Permissions.awakeNote", "While a phone is paired, keep this computer awake when plugged in, even if the screen goes dark.") } // words: draft
        static var keep: String { tr("Permissions.keep", "Keep awake") } // words: draft
        static var alerts: String { tr("Permissions.alerts", "When work needs you") } // words: draft
        static var alertsNote: String { tr("Permissions.alertsNote", "Get a notification when an agent needs your answer.") } // words: draft
        static var talk: String { tr("Permissions.talk", "Talk to Hypergravity") } // words: draft
        static var voiceNote: String { tr("Permissions.voiceNote", "Use the microphone and speech recognition to dictate messages.") } // words: draft
        static var diskNote: String { tr("Permissions.diskNote", "Can stop prompts for other apps’ data and lets agents read mail and messages.") } // words: draft
        static func more(_ v0: String, _ v1: String) -> String { tr("Permissions.more", "Your computer still needs {1} and {2} more.", v0, v1) } // words: draft
        static func missing(_ v0: String) -> String { tr("Permissions.missing", "Your computer still needs {1}.", v0) } // words: draft
        static var allowed: String { tr("Permissions.allowed", "Allowed") } // words: draft
        static var notAllowed: String { tr("Permissions.notAllowed", "Not allowed") } // words: draft
        static var turnOff: String { tr("Permissions.turnOff", "Turn off") } // words: draft
        static var turnOffNote: String { tr("Permissions.turnOffNote", "Turn off staying awake for a paired phone") } // words: draft
        static func allowItem(_ v0: String) -> String { tr("Permissions.allowItem", "Allow {1}", v0) } // words: draft
        static var app: String { tr("Permissions.app", "Hypergravity") } // words: draft
        static var hands: String { tr("Permissions.hands", "Hypergravity Hands") } // words: draft
        static var close: String { tr("Permissions.close", "Close") } // words: draft
        static func switchOn(_ v0: String) -> String { tr("Permissions.switchOn", "Switch on {1} in the window that opened. This goes on by itself.", v0) } // words: draft
        static func left(_ v0: String) -> String { tr("Permissions.left", "{1} left", v0) } // words: draft
        static var title: String { tr("Permissions.title", "Permissions") } // words: draft
        static var begin: String { tr("Permissions.begin", "Begin") } // words: draft
        static var reopen: String { tr("Permissions.reopen", "Open again") } // words: draft
        static var skip: String { tr("Permissions.skip", "Not now") } // words: draft
    }
}
