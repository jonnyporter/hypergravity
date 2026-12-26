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
        static var lostTouch: String { tr("Row.lostTouch", "Lost connection to Mac while working") }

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
        /// Where: the heading of the first group. When: these sessions cannot go on without a
        /// person: an approval, a question, failed checks, a clash, a used up limit. Longest: 24.
        static let needsYou = "Needs you"

        /// Where: a heading. When: these are finished and wait to be read, checked or merged.
        /// Longest: 24.
        static let ready = "Ready"

        /// Where: a heading. When: something is under way in these. Longest: 24.
        static let working = "Working"

        /// Where: a heading. When: nothing is left to do in these. Longest: 24.
        static let done = "Done"

        /// Where: plain words below the newest few of `done`. Shows the rest. Longest: 24.
        static func all(_ count: Int) -> String { "Show all \(CountWords.number(count))" }

        /// Where: the same place, once all are shown. Longest: 24.
        static let fewer = "Show fewer"

        /// Where: the title beside the black hole at the top of the Mac app's list. Below it stand
        /// the model and the free memory. Longest: 16.
        static let thisMac = "This Mac"

        /// Where: the same on the iPhone. `kind` is "MacBook", "Mac mini" or "Mac". Longest
        /// without the kind: 10.
        static func yourMac(_ kind: String) -> String { "Your \(kind)" }

        /// Where: beside the black hole on the iPhone, the third line below the name of the Mac and
        /// "LM Studio is not open". Longest: 40.
        static let opensLMStudio = "Open it on your Mac to use its models."

        /// Where: the same line, below "No model loaded". When: the Mac does not tell how much
        /// memory is free. Longest: 40.
        static let loadsOne = "Your Mac loads a model when you start."

        /// Where: below a title. When: a question is open and its words are not known on this
        /// device yet. Longest: 40.
        static let asks = "Waiting for your answer"

        // words: draft
        /// Where: list order toggle. Longest: 14 each.
        static let byState = "By state"
        // words: draft
        static let byProject = "By project"
        // words: draft
        /// Where: group headings and disclosure footers. Longest: 14 each.
        static let pinned = "Pinned"
        // words: draft
        static let later = "Later"
        // words: draft
        static let archived = "Archived"
        // words: draft
        /// Where: disclosure footers showing hidden counts. Longest: 20 each.
        static func laterCount(_ count: Int) -> String { "Later, \(CountWords.number(count))" }
        // words: draft
        static func archivedCount(_ count: Int) -> String { "Archived, \(CountWords.number(count))" }
        // words: draft
        /// Where: inline batch approval button. Longest: 14.
        static func allowAll(_ count: Int) -> String { "Allow all \(CountWords.number(count))" }
        // words: draft
        /// Where: note above inline batch approval button. Longest: 56 each.
        static func sameCommandOne(_ title: String) -> String { "Same command in \(title)" }
        // words: draft
        static func sameCommandMany(_ count: Int) -> String {
            "Same command in \(CountWords.number(count, "other session", "other sessions"))"
        }
        // words: draft
        /// Where: inline question controls in a session row. Longest: 20 each.
        static let otherOption = "Other…"
        // words: draft
        static let typeAnswer = "Type an answer"
        // words: draft
        static let sendAnswer = "Send"
        // words: draft
        /// Where: busy labels for inline row buttons. Longest: 12 each.
        static let allowing = "Allowing"
        // words: draft
        static let sending = "Sending"
        // words: draft
        static let stopping = "Stopping"
        // words: draft
        /// Where: session row menu and swipe actions. Longest: 12 each.
        static let pin = "Pin"
        // words: draft
        static let unpin = "Unpin"
        // words: draft
        static let archive = "Archive"
        // words: draft
        static let unarchive = "Unarchive"
        // words: draft
        /// Where: Later preset menu. Longest: 28 each.
        static let laterOneHour = "In 1 hour"
        // words: draft
        static let laterToday = "Later today, 6:00 PM"
        // words: draft
        static let laterTomorrow = "Tomorrow, 9:00 AM"
        // words: draft
        static let laterMonday = "Next Monday, 9:00 AM"
        // words: draft
        static let laterUntilNeedsYou = "Until it needs you"
        // words: draft
        /// Where: expanded Later rows. Longest: 24 each.
        static func untilTime(_ time: String) -> String { "Until \(time)" }
        // words: draft
        static let untilNeedsYou = "Until it needs you"
        // words: draft
        static let bringBack = "Bring back"
        // words: draft
        /// Where: 6-second undo strip at the bottom of the list. Longest: 48.
        static func undidMove(_ verb: String, _ title: String) -> String { "\(verb) “\(title)”" }
        // words: draft
        static let archivedVerb = "Archived"
        // words: draft
        static let unarchivedVerb = "Unarchived"
        // words: draft
        static let laterVerb = "Put aside"
        // words: draft
        static let broughtBackVerb = "Brought back"
        // words: draft
        static let pinnedVerb = "Pinned"
        // words: draft
        static let unpinnedVerb = "Unpinned"
        // words: draft
        static let deletedVerb = "Deleted"
        // words: draft
        static let undo = "Undo"
        // words: draft
        static let undoing = "Undoing"
        // words: draft
        /// Where: fixed header line shown while list order is frozen. Longest: 24 each.
        static func updatesPending(_ count: Int) -> String { CountWords.number(count, "update", "updates") }
        // words: draft
        static let reorder = "Reorder"
        // words: draft
        /// Where: search field and empty states. Longest: 48 each.
        static let searchPlaceholder = "Search sessions, branches, messages"
        // words: draft
        static let searchEmpty = "No sessions yet."
        // words: draft
        static let searchNoMatch = "No matching sessions."
        // words: draft
        /// Where: search status notices. Longest: 110 each.
        static let searchIndexing = "Indexing older messages. More results appear shortly."
        // words: draft
        static let searchLocalOnly = "Searching titles and folders only. Update Hypergravity on your Mac for full search."
        // words: draft
        /// Where: menu bar tooltip when sessions wait. Longest: 36.
        static func menuBarNeedYou(_ count: Int) -> String {
            count == 1 ? "Hypergravity, 1 session needs you" : "Hypergravity, \(CountWords.number(count)) sessions need you"
        }
        // words: draft
        /// Where: error line when undoing fails. Longest: 40.
        static let couldNotUndo = "Couldn’t undo that action."
    }

    // MARK: - The facts under the title

    /// Where: short facts side by side under the title of a session, for example
    /// "+55 -3   34 passed   no clash   not in main". They are in small letters because they are
    /// read as one line. Each one can be tapped and opens the page behind it. Longest each: 24,
    /// names of branches and sessions not counted.
    enum Fact {
        /// No checks are chosen for this project.
        static let noChecks = "no checks"
        /// The project is being searched for commands that check it.
        static let looksForChecks = "looking for checks"
        /// Checks of another project run first.
        static let checksWait = "checks waiting"
        static let checksRun = "running checks"
        /// There is no result, or files changed after the last one.
        static let notChecked = "not checked"
        static let checksStopped = "checks stopped"
        static func passed(_ count: Int) -> String { "\(CountWords.number(count)) passed" }
        /// The output did not say how many.
        static let checksPassed = "checks passed"
        static func failed(_ count: Int) -> String { "\(CountWords.number(count)) failed" }
        static let checksFailed = "checks failed"
        // words: draft
        static func guardBlocked(_ count: Int) -> String { "\(CountWords.number(count)) blocked" }
        /// Nobody else changed the same lines, neither in the main branch nor in other work.
        static let noClash = "no clash"
        static let looksForClashes = "checking clashes"
        /// The same lines were changed there too. `name` is a branch, or a session's title that is
        /// cut after about 24 letters.
        static func clash(_ name: String) -> String { "clash with \(name)" }
        static let someClash = "clash"
        /// The same file was changed there too, but other lines. Git can join that by itself.
        static func sameFile(_ name: String) -> String { "same file as \(name)" }
        static let someFile = "same file"
        /// The work is not in the branch it belongs into.
        static func notIn(_ branch: String) -> String { "not in \(branch)" }
        /// Every line of it was found there.
        static func isIn(_ branch: String) -> String { "in \(branch)" }
        /// It was merged, but these lines are not there any more.
        static func lost(_ count: Int) -> String { "\(CountWords.lines(count)) missing" }
        /// It was merged, but it is not certain that these lines arrived.
        static func notFound(_ count: Int) -> String { "\(CountWords.lines(count)) not found" }
        static func looksIn(_ branch: String) -> String { "verifying in \(branch)" }
        /// Several of these are being found out at once, right after something has changed. It
        /// stands for a second or less.
        static let looksAtTheRest = "checking the rest"

        /// Where: VoiceOver only. The name of the whole line, then what a tap on each fact does.
        /// Longest each: 60.
        static let all = "Session summary"
        static let opensChanges = "Shows changed files"
        static let opensChecks = "Shows checks"
        static let opensClash = "Shows both versions"
        static let opensMain = "Shows merge status"
    }

    // MARK: - The page Checks

    enum Checks {
        /// Where: the name of the page, on the iPhone at its top, on the Mac as a tab. Longest: 12.
        static let name = "Checks"
        /// Where: the page of the Mac app's settings that lists all keys. Longest: 40.
        static let key = "Show or hide checks"

        /// Where: the large title of the page, one of the following. Longest each: 48.
        /// When: the project is being searched for commands that check it.
        static let looking = "Looking for checks"
        /// When: nothing was found.
        static let nothing = "No checks found"
        /// When: some were found, but nobody has said yet which of them may run.
        static let choose = "No checks chosen"
        /// When: the person changes a choice made earlier.
        static let chooseAgain = "Choose checks to run"
        /// When: some are chosen, and there is no result for this work.
        static let notRun = "Not checked yet"
        /// When: there is a result, but files were changed after it.
        static let old = "Not checked since last change"
        /// When: checks of other work run first.
        static let waiting = "Waiting for other checks"
        /// When: they run. `name` is a command such as "pytest". Longest without the name: 12.
        static func running(_ name: String) -> String { "Running \(name)" }
        static let runningSome = "Running checks"
        /// When: a person stopped them.
        static let stopped = "Checks stopped"
        /// When: they are over, with numbers from the output.
        static func numbers(passed: Int, failed: Int) -> String {
            let (good, bad) = ("\(CountWords.number(passed)) passed", "\(CountWords.number(failed)) failed")
            if failed == 0 { return good }
            return passed == 0 ? bad : "\(bad), \(good)"
        }
        /// When: they are over, and the output has no numbers.
        static func passed(_ name: String) -> String { "\(name) passed" }
        static func allPassed(_ count: Int) -> String { "All \(CountWords.number(count)) passed" }
        static func failed(_ name: String) -> String { "\(name) failed" }
        static func someFailed(_ failed: Int, of count: Int) -> String { "\(failed) of \(count) checks failed" }
        // words: draft
        static func blocked(_ count: Int) -> String { "\(CountWords.number(count, "check", "checks")) blocked" }
        // words: draft
        static let guardBlockedLabel = "Blocked"
        // words: draft
        static let guardWarningLabel = "Warning"
        // words: draft
        static let guardWarnings = "Test warnings"
        // words: draft
        static let guardBefore = "Before"
        // words: draft
        static let guardAfter = "After"
        // words: draft
        static func guardBeforeLine(_ line: Int) -> String { "Before, line \(CountWords.number(line))" }
        // words: draft
        static func guardAfterLine(_ line: Int) -> String { "After, line \(CountWords.number(line))" }
        // words: draft
        static func showMoreFindings(_ count: Int) -> String { "Show \(CountWords.number(count)) more" }

        /// Where: one or two sentences below the title. Longest each: 220.
        /// When: nothing was found. Says what checks are and that the project's files name none.
        static func nothingNote(_ project: String) -> String {
            "Checks are commands that test or build \(project). None were found in its files. Enter a command below."
        }
        /// When: choosing for the first time. It has to say that these are commands of the
        /// project that run its code on the Mac, and that one chooses once for the whole project.
        static func chooseNote(_ project: String) -> String {
            "These commands from \(project) run its code on your Mac to verify changes. "
                + "Choose which ones Hypergravity can run. You only choose once for the whole project."
        }
        /// When: changing the choice.
        static func chooseAgainNote(_ project: String) -> String { "Applies to all sessions in \(project)." }
        /// When: chosen, never run for this work.
        static func notRunNote(_ names: [String], _ project: String) -> String {
            names.count == 1 ? "\(names[0]) is chosen for \(project)." : "\(names.count) checks are chosen for \(project)."
        }
        /// When: the result is out of date. `sum` is what came out ("34 passed"), `time` is when.
        static func oldNote(_ sum: String, _ time: String?) -> String { "Last result: \(sum)\(time.map { ", \($0)" } ?? "")." }
        /// When: waiting. Why only one runs at a time.
        static let waitingNote = "Checks run one project at a time to keep your Mac responsive."
        /// When: running in a thrown-away copy that holds exactly the files of this work, so
        /// nothing else can influence the result.
        static let inCopy = "Running in a clean copy of these files."
        /// When: running in the folder itself, because the project needs more than its files.
        static let inFolder = "Running in this folder."
        /// When: the same two, after it is over.
        static let wasInCopy = "Ran in a clean copy of these files."
        static let wasInFolder = "Ran in this folder."

        /// Where: a small heading above the first lines of the first failure. Longest: 50.
        static let firstFailure = "First failure"
        /// When: several checks ran. `name` is the one that failed first.
        static func firstFailure(in name: String) -> String { "First failure in \(name)" }

        /// Where: at the right end of the row of one check, before the seconds. Longest each: 14.
        static func rowPassed(_ count: Int) -> String { count > 0 ? "\(CountWords.number(count)) passed" : "passed" }
        static func rowFailed(_ count: Int) -> String { count > 0 ? "\(CountWords.number(count)) failed" : "failed" }
        static let rowStopped = "stopped"

        /// Where: below the names of the tests that failed, when there are more than eight.
        /// Longest: 20.
        static func moreFailed(_ count: Int) -> String { "and \(CountWords.number(count)) more" }

        /// Where: plain words below a check. Opens and closes what it printed. `lines` is "142
        /// lines". Longest: 36.
        static func showOutput(_ lines: String) -> String { "Show output, \(lines)" }
        static let hideOutput = "Hide output"

        /// Where: a switch below the checks, with a line below it. When on, the chosen checks run
        /// by themselves after every run that changed files. Longest: 40, the lines 70.
        static let byItself = "Run checks after every change"
        static let byItselfOn = "Checks run after an agent changes files."
        static let byItselfOff = "Checks run only when you start them."

        /// Where: plain words at the end of the page. Leads to the list of all checks. `more` is
        /// how many are not chosen. Longest: 36.
        static func chooseOthers(_ more: Int) -> String { more > 0 ? "Choose checks, \(more) more available" : "Choose checks" }

        /// Where: a small heading above a field for a command, below the checks that were found, or
        /// alone where nothing was found. What is typed there runs together with the ticked ones.
        /// Longest: 50.
        static let own = "Custom command"

        /// Where: at the start of a command that does not run at the top of the project but in
        /// one of its folders. Longest without the folder: 6.
        static func command(_ command: String, in folder: String) -> String { "\(command), in \(folder)" }

        /// Where: the box with what a running check prints. When: it has printed nothing so far.
        /// Longest: 40.
        static let printsNothing = "No output yet"
        /// Where: VoiceOver only, the name of that box. Longest: 40.
        static let output = "Check output"
        /// Where: a small button over the box. When: someone has scrolled up while it runs. Leads
        /// back to the newest line. Longest: 20.
        static let toEnd = "Jump to latest"

        /// Where: the button at the bottom of the page. Longest each: 14.
        /// Saves the ticked checks for the whole project and runs them.
        static let useThese = "Save and run"
        /// The same, when nothing was found and a command was typed.
        static let useOwn = "Save and run"
        /// The same, when none is ticked any more: from now on none run.
        static let useNone = "Disable checks"
        static let cancel = "Cancel"
        static let run = "Run checks"
        static let runAgain = "Run again"
        static let stop = "Stop"
        /// When nothing was found.
        static let lookAgain = "Search again"
    }

    // MARK: - The page about the main branch

    /// In all of these `branch` is the real name of the branch the work belongs into, usually
    /// "main". Such a name can be long, so the lengths do not count it.
    enum Main {
        /// Where: the name of the page, on the iPhone at its top, on the Mac as a tab.
        static func name(_ branch: String) -> String { branch }

        /// Where: the large title of the page, one of the following. Longest each: 48.
        /// When: it is being merged right now.
        static func landing(_ branch: String) -> String { "Merging into \(branch)" }
        /// When: nobody has merged it yet, or merging stopped before anything was changed.
        static func open(_ branch: String) -> String { "Not merged into \(branch)" }
        /// When: it was merged, and every line that it added was found there.
        static func isIn(_ lines: Int, _ branch: String) -> String {
            // The Mac says the same for one line, or when it does not know how many.
            lines > 1 ? "All \(CountWords.lines(lines)) in \(branch)" : "Merged into \(branch)"
        }
        /// When: it was merged, but these lines are not there. Something went wrong.
        static func lost(_ lines: Int, _ branch: String) -> String { "\(CountWords.lines(lines)) missing from \(branch)" }
        /// When: it was merged, but the files were changed so much afterwards that some lines
        /// cannot be followed. That may be fine.
        static func unclear(_ lines: Int, _ branch: String) -> String { "\(CountWords.lines(lines)) not found in \(branch)" }
        /// When: it was merged a moment ago, and every line is being looked for.
        static func looking(_ branch: String) -> String { "Verifying lines in \(branch)" }

        /// Where: one or two sentences below the title. Longest each: 200.
        /// When: merging stopped, and the reason stands above this in one sentence of the Mac.
        /// Nothing was lost and nothing is half done.
        static func unchangedNote(_ branch: String) -> String { "\(branch) is unchanged." }
        /// When: not merged yet. `commits` and `files` that are not committed would go there.
        static func openNote(commits: Int, files: Int, _ branch: String) -> String {
            let parts = [commits > 0 ? CountWords.commits(commits) : nil, files > 0 ? "uncommitted changes in \(CountWords.files(files))" : nil]
            let what = parts.compactMap { $0 }.joined(separator: " and ")
            return what.isEmpty ? "" : "\(what.prefix(1).uppercased() + what.dropFirst()) will merge into \(branch)."
        }
        /// When: the same, and the branch has commits that this work does not know yet.
        static func behindNote(_ commits: Int, _ branch: String) -> String {
            "\(branch) has \(CountWords.number(commits, "new commit", "new commits")). When you merge into \(branch), "
                + "\(commits == 1 ? "that commit is" : "those commits are") merged into this copy first."
        }
        /// When: lines are missing. `lines` says how many.
        static func lostNote(_ lines: Int) -> String {
            lines == 1 ? "This line was part of this session and is no longer there."
                : "These lines were part of this session and are no longer there."
        }
        /// The same, when the lines and the commits that took them out follow below.
        static func lostNoteWithLines(_ lines: Int) -> String {
            lines == 1 ? "This line was part of this session and is no longer there. The commit that removed it is listed below."
                : "These lines were part of this session and are no longer there. Commits that removed them are listed below."
        }
        /// When: some lines were not found.
        static func unclearNote(_ lines: Int) -> String {
            lines == 1 ? "Later commits changed the file too much to tell whether this missing line matters. Review the file to be sure."
                : "Later commits changed these files too much to tell whether these missing lines matter. Review the files to be sure."
        }

        /// Where: a small heading above the steps. When: not merged yet. The steps say what the
        /// button will do. Longest: 40.
        static let stepsAhead = "Merge steps"

        /// Where: the steps of merging, one below the other, each with a mark: done, under way,
        /// still to come. They are read both before ("what it will do") and while it runs.
        /// Longest each: 44.
        /// Commits what is not committed yet.
        static let commit = "Commit uncommitted changes"
        /// Looks whether the branch has changed the same lines in the meantime.
        static func compare(_ branch: String) -> String { "Check for changes in \(branch)" }
        /// Joins what is new there with this work, in this work's own copy.
        static let takeIn = "Merge new changes into this copy"
        /// Runs the chosen checks on the result, before anything is changed in the branch.
        static let check = "Run checks"
        static func merge(_ branch: String) -> String { "Merge into \(branch)" }
        /// Looks whether every line that this work added is really there afterwards.
        static func prove(_ branch: String) -> String { "Verify lines in \(branch)" }

        /// Where: at the left of short facts, with the value at the right. When: merged.
        /// Longest each: 14, the values 40.
        static let merged = "Merged"
        static let checked = "Checked"
        static let leftOver = "Remaining"
        /// When: someone has changed some of its lines in main since then, on purpose. The value is
        /// "3 lines".
        static let changedLater = "Changed later"
        /// The value of `checked`.
        static func checkedValue(_ passed: Int) -> String { passed > 0 ? "\(CountWords.number(passed)) passed" : "Passed" }
        /// The value of `leftOver`. The work had a folder of its own, a copy of the project. It is
        /// still on the disk, and nothing in it is missing in the branch.
        static let copyLeft = "Session copy on disk, nothing missing"
        /// The same, after the copy was removed.
        static let nothingLeft = "None"

        /// Where: a small heading above the commits of this work. Longest: 30.
        static let commits = "Commits"

        /// Where: a small line above lines that did not arrive. `path` is a file.
        static func place(_ path: String, line: Int?) -> String { line.map { "\(path), line \($0)" } ?? path }
        /// Where: a small line below them. When: it is known which commit dropped them. `title` is
        /// the commit's, `author` a name or nothing, `time` such as "1:41 PM". Longest without
        /// these: 20.
        static func takenOut(_ title: String, author: String?, time: String?) -> String {
            let by = [author.map { "by \($0)" }, time].compactMap { $0 }.joined(separator: ", ")
            return "Removed in “\(title)”\(by.isEmpty ? "" : ", \(by)")"
        }
        /// The other way round: this work had deleted the lines, and they are there again.
        static func broughtBack(_ title: String, author: String?, time: String?) -> String {
            let by = [author.map { "by \($0)" }, time].compactMap { $0 }.joined(separator: ", ")
            return "Added back in “\(title)”\(by.isEmpty ? "" : ", \(by)")"
        }
        /// The same, when nobody knows with which commit. Longest: 60.
        static func isBack(_ lines: Int) -> String {
            lines == 1 ? "This session removed this line, but it is back." : "This session removed these lines, but they are back."
        }
        /// Where: below the lines. When: there are more at this place than can be shown. Longest: 24.
        static func more(_ count: Int) -> String { "and \(CountWords.number(count, "more line", "more lines"))" }
        /// Where: in place of the lines. When: the Mac could not say which ones. Longest: 80.
        static let linesUnknown = "Couldn’t tell which lines are missing."
    }

    // MARK: - The page about a clash

    enum Clash {
        /// Where: the name of the page, on the iPhone at its top, on the Mac as a tab. Two sides
        /// have changed the same lines. Longest: 12.
        static let name = "Clash"

        /// Where: the large title of the page, one of the following. Longest each: 48, names of
        /// files not counted. When: both sides are being fetched.
        static let looking = "Comparing both versions"
        /// When: by now there is none any more, for example because the other side has changed.
        static let gone = "No clashes remaining"
        /// When: the same lines were changed in one or more places of one file.
        static func places(_ count: Int, in file: String) -> String { "\(CountWords.number(count, "place", "places")) in \(file)" }
        /// When: in several files.
        static func places(_ count: Int, files: Int) -> String { "\(CountWords.number(count, "place", "places")) in \(CountWords.files(files))" }
        /// When: only whole files clash, see `wholeNote`.
        static func whole(_ file: String) -> String { "\(file) clashes as a whole" }
        static func whole(_ count: Int) -> String { "\(CountWords.files(count)) clash as a whole" }
        /// When: both.
        static func both(_ places: String, _ whole: String) -> String { "\(places), and \(whole)" }
        /// When: both changed the same file, but different lines. That is no clash, Git joins it
        /// by itself. `file` is a name, or "3 files".
        static func sameFile(_ file: String) -> String { "Both changed \(file)" }
        /// Where: the sentence below that title. Longest: 160.
        static let sameFileNote = "Different lines were changed, so Git can merge both automatically."

        /// Where: small labels above the lines of a place, one below the other: what both started
        /// from, then this session's lines below its name, then the other side's below its name.
        /// Longest: 20.
        static let before = "Before"
        /// Where: in place of the lines of one side. When: it deleted them. Longest: 40.
        static let removed = "Lines removed"
        /// When: it has the lines as they were before. Longest: 40.
        static let unchanged = "Unchanged"
        /// Where: in place of the lines below `before`. When: there was nothing at this place, and
        /// both sides put something there. Longest: 60.
        static let bothAdded = "Both sides added lines here."
        /// Where: below the path of a file. When: it cannot be shown line by line: one side deleted
        /// it and the other changed it, or it is a picture or the like that both changed.
        /// Longest: 90.
        static let wholeNote = "Changes to this file can’t be compared line by line."
        /// Where: the label of the other side. When: its work is in the main branch already.
        /// Longest without the names: 6.
        static func label(_ title: String, in branch: String) -> String { "\(title), in \(branch)" }
        /// Where: the same. When: its name is not known. Longest: 30.
        static let someone = "Other changes"

        /// Where: the sentence below the title. When: the clash is with the main branch, and the
        /// button "Resolve clash" stands on the screen. Says what that button does: the agent of this
        /// session gets both versions and what each of them wanted, takes in what is new in the
        /// branch, and changes the lines so that both work. Longest: 180.
        static func fixNote(_ branch: String) -> String {
            "The agent merges new changes from \(branch), reviews both versions and their intent, and edits the lines so both work."
        }
        /// When: the clash is with work that is not in the main branch either. Nobody has to do
        /// anything now: whoever is merged second has to take the other's lines in. Longest: 180.
        static func laterNote(_ branch: String) -> String {
            "No action needed now. Whichever merges into \(branch) second brings in the other’s changes."
        }

        /// Where: words side by side, one for each other side, when there is more than one. `name`
        /// is a session's title or a branch. A tap shows that side. Longest without the name: 6.
        static func side(_ name: String) -> String { name }

        /// Where: VoiceOver only, the name of these words. Longest: 40.
        static let sides = "Clashes with"
    }

    // MARK: - The title of a session

    enum Head {
        /// Where: the quiet line under the title of a session, after the project and the agent.
        /// When: it works in a second folder of its own, with its own branch, so nothing it does
        /// touches the person's files before it is merged. `place` is what stands before it, for
        /// example "fieldnotes, Codex". Longest without `place`: 20.
        static func inOwnCopy(_ place: String) -> String { "\(place), in its own copy" }
    }

    // MARK: - The message box

    /// The box has three choices, in plain words below the field: how freely it works, who works,
    /// and where. These four stand below the line on which one chooses how freely. Only one of
    /// them shows, for the stop that is chosen. They have to say what the agent does by itself and
    /// what it asks for first, so that nobody has to try it out. Longest each: 80.
    enum Freely {
        /// The stop "Ask".
        static let ask = "Reads and answers. Makes no changes."
        /// The stop "Plan".
        static let plan = "Reads and proposes a plan first. Makes no changes."
        /// The stop "Agent".
        static let agent = "Works on your project. Asks before editing files or running commands."
        /// The stop "Agent", with `asksForFiles` turned off.
        static let agentWithFiles = "Edits files without asking. Asks before running commands."
        /// The stop "Auto". Choosing it leads to a question of its own.
        static let auto = "Edits files and runs commands without asking."

        /// Where: a switch below that line, on for every new session. When: only the stop "Agent"
        /// uses it. While it is off, files are changed without a question, and commands are still
        /// asked for. Longest: 34.
        static let asksForFiles = "Ask before editing files"
        /// Where: under the switch. When: another stop than "Agent" is chosen, so the switch rests.
        /// Longest: 60.
        static let asksForFilesRests = "Only applies in Agent mode."
    }

    enum Box {
        /// Where: VoiceOver only, for the small drawing of a picture in the box on the iPhone. It
        /// opens the photo library. Longest: 30.
        static let addPicture = "Add image"
        /// Where: the same drawing. When: a picture is being made smaller for sending. Longest: 40.
        static let addingPicture = "Adding image"
        /// Where: VoiceOver only, for the choice of who works, in the box. What is chosen is read
        /// after it, a model or an agent. Longest: 20.
        static let worker = "Agent or model"
    }

    // MARK: - The list of changes

    enum Changes {
        /// Where: under the name of a file in the list of changes. When: several sessions, or a
        /// person, work in the same folder, and this file was not changed by this session. `how`
        /// is "Changed", "New" or "Deleted". Longest without `how`: 30.
        static func byOthers(_ how: String) -> String { "\(how), outside this session" }

        /// Where: VoiceOver only, for one line of a file, where the eye sees green or red. `line` is
        /// the code itself. Longest without `line`: 20.
        static func added(_ line: String) -> String { "Added: \(line)" }
        static func removed(_ line: String) -> String { "Removed: \(line)" }

        /// Where: a quiet line under the title of the list. When: there are thousands of new files
        /// or very large ones that Git does not know, for example in `node_modules`. They are only
        /// counted, are not in the list, and no commit takes them. Longest: 120.
        static func leftOut(_ files: Int, _ places: [String]) -> String {
            let count = CountWords.number(files, "new file", "new files")
            return "\(count)\(places.first.map { " in \($0)" } ?? "") \(files == 1 ? "is" : "are") excluded from this list and from commits."
        }

        // words: draft
        static let checking = "Checking changes and tests"
        // words: draft
        static let hideSpaces = "Hide spaces"
        // words: draft
        static let showSpaces = "Show spaces"
        // words: draft
        static let find = "Find"
        // words: draft
        static let noMatches = "No matches"
        // words: draft
        static let comment = "Comment"
        // words: draft
        static func commentCount(_ count: Int) -> String { CountWords.number(count, "line comment", "line comments") }
        // words: draft
        static let takeBack = "Discard section"
        // words: draft
        static func takeBackAsk(_ file: String) -> String { "Discard this section of \(file)?" }
        // words: draft
        static let takeBackNote = "Discards these uncommitted changes. A backup is saved first so you can undo."
        // words: draft
        static let partChanged = "This section changed on disk. Reload changes before discarding it."
        // words: draft
        static let undoPart = "Undo"
        // words: draft
        static let include = "Include"
        // words: draft
        static let leaveOut = "Leave out"
        // words: draft
        static let fine = "Mark reviewed"
        // words: draft
        /// Where: a file or section that was marked.
        static let isFine = "Reviewed"
        // words: draft
        static let unmark = "Mark unreviewed"
        // words: draft
        static let leftOutPart = "Left out"
        // words: draft
        static let commentPlaceholder = "Write a comment for the next message"
        // words: draft
        static func commentOnLine(_ line: Int) -> String { "Comment on line \(CountWords.number(line))" }
        // words: draft
        static let commentSave = "Save"
        // words: draft
        static let commentCancel = "Cancel"
        // words: draft
        static let commentRemove = "Remove"
        // words: draft
        static let commentSaving = "Saving"
        // words: draft
        static let commentEditHint = "Edits or removes comment"
        // words: draft
        static let commentRemoved = "Comment removed"
        // words: draft
        static let takeBackDone = "Section discarded"
        // words: draft
        static let takeBackWorking = "Discarding section"
        // words: draft
        static let takeBackFailed = "Couldn’t discard section."
        // words: draft
        static let takeBackUndone = "Section restored"
        // words: draft
        static let undoingPart = "Undoing"
        // words: draft
        static let notFineChanged = "File changed since it was marked reviewed."
        // words: draft
        static func asOf(_ time: String) -> String { "As of \(time)" }
        // words: draft
        static let connection = "Connection"
        // words: draft
        static let tryAgain = "Try again"
        // words: draft
        static let close = "Close"
        // words: draft
        static let done = "Done"
        // words: draft
        static let pendingCommentsHint = "Opens changes at the first commented line"
        // words: draft
        static let closeFind = "Close find"
        // words: draft
        static let dismiss = "Dismiss"
        // words: draft
        static let takeBackDoneNote = "Those uncommitted changes were discarded. You can still undo this."
        // words: draft
        static let takeBackDoneNoteNoUndo = "Those uncommitted changes were discarded."
        // words: draft
        static let takeBackUndoneNote = "That section is back as it was."
        // words: draft
        static let sentCommentReadOnly = "Sent comments can’t be edited or removed."
        // words: draft
        static let findPlaceholder = "Find in changes"
        // words: draft
        static func partUndone(_ file: String) -> String { "Discarded a section of \(file)." }
        // words: draft
        static func guardRemoved(_ count: Int) -> String {
            count == 1 ? "1 check changed" : "\(CountWords.number(count)) checks changed"
        }
        // words: draft
        static func fineNote(_ how: String) -> String { "Reviewed, \(how)" }
        // words: draft
        static let bucketBlocked = "Blocked"
        // words: draft
        static let bucketFlagged = "Read first"
        // words: draft
        static let bucketOther = "Other changes"
        // words: draft
        static let bucketFine = "Reviewed"
        // words: draft
        static let bucketFolded = "Folded"
        // words: draft
        static let reviewNotes = "Review notes"
        // words: draft
        static let placesToRead = "Places to read first"
        // words: draft
        static let guardFindings = "Test issues"
        // words: draft
        static let onlyWhitespace = "Whitespace changes hidden"
        // words: draft
        static let onlyWhitespaceNote = "Turn on Show spaces to view whitespace-only edits."
    }

    // MARK: - Commit and pull request

    enum Git {
        /// Where: above the button that commits, in the side panel on the Mac and on the page for
        /// it on the iPhone. When: someone wants
        /// to open a pull request while there are changes that are not committed. A pull request
        /// can only hold commits, so they have to be committed first, and the form for the pull
        /// request comes right after. Longest: 120.
        static let commitFirst = "Pull requests only include commits. Commit your changes first to continue."
        /// Where: above a field for the name of a new branch. When: someone wants to open a pull
        /// request, but the work is on the main branch itself. After this the form goes on.
        /// Longest: 120.
        static func branchFirst(_ branch: String) -> String { "This session is on \(branch). A pull request needs its own branch." }
        /// Where: instead of the form. When: the project is not on GitHub, or the program that
        /// talks to GitHub is missing or not signed in. Longest: 120.
        static let noGitHub = "Pull requests require a project on GitHub with the gh command installed and signed in."
        /// Where: instead of the form. When: there is no commit yet that main does not have.
        /// Longest: 80.
        static let nothingToAsk = "No new commits for a pull request yet."
        /// Where: plain words that put the form away. Longest: 14.
        static let notNow = "Cancel"
    }

    // MARK: - What the app asked for the person

    /// A button such as "Fix them" makes Hypergravity write a message to the agent. In the
    /// conversation it is not a bubble like the person's own words but one quiet line, which opens
    /// to the whole message. Longest each: 50, names not counted.
    enum Asked {
        /// When: the button was "Fix them". The agent got the names of the failed checks and what
        /// they printed.
        static let fixChecks = "Asked agent to fix failed checks"
        // words: draft
        static func fixChecksAuto(round: Int, of total: Int) -> String {
            "Asked agent to fix failed checks, round \(CountWords.number(round)) of \(CountWords.number(total))"
        }
        /// When: the button was "Sort it out". The agent got both versions of the lines. `branch` is
        /// usually "main".
        static func fixClash(_ branch: String) -> String { "Asked agent to resolve the clash with \(branch)" }
        /// When: the button was "Continue" or "Try again", after the last run had ended too early.
        static let goOn = "Asked agent to continue"
        // words: draft
        static let handOver = "Handed over to another agent"
        static let afterLimit = "Limit reached. Handed over to another agent" // words: draft
        // words: draft
        static let handOverClean = "Started clean, kept agreed goal"
        // words: draft
        static func handOver(to agent: String, step: String?, keptAttempts: Int) -> String {
            let place = step.flatMap { $0.isEmpty ? nil : " at \($0)" } ?? ""
            if keptAttempts > 0 {
                let tries = CountWords.number(keptAttempts, "failed attempt", "failed attempts")
                return "Handed over to \(agent)\(place), kept goal and \(tries)" // words: draft
            }
            return "Handed over to \(agent)\(place), kept agreed goal" // words: draft
        }
        // words: draft
        static func handOverClean(to agent: String) -> String {
            "Started clean with \(agent), kept agreed goal" // words: draft
        }
        /// When: another button of a newer helper, which this app does not know.
        static let something = "Sent request to agent"
        /// Where: VoiceOver only, as a hint on that line. Longest each: 60.
        static let opens = "Shows full message"
        /// When: it is open.
        static let closes = "Hides full message"
    }

    // MARK: - The agents on the Mac

    /// Claude Code, Codex and Antigravity. They stand where one chooses who works, and in the
    /// settings of the Mac app. Someone who is signed in to them on the Mac is ready without a
    /// click. What is wrong and what helps comes from the Mac as a sentence.
    enum Agents {
        /// Where: the name of the page in the settings of the Mac app, and its title. Longest: 14.
        static let name = "Agents"
        /// Where: one or two sentences below that title. It has to say that these run on this Mac
        /// with the person's own account and plan, and that Hypergravity never sees a password.
        /// Longest: 200.
        static let note = "Agents run on this Mac using your own account and plan. Hypergravity never sees your password."

        /// Where: small, under the name of an agent. When: it is being looked for, which takes a
        /// second or two. Longest: 40.
        static let checking = "Checking status"
        /// When: it is signed in and can work. Longest: 20.
        static let ready = "Ready"
        /// The same, when its plan is known. `plan` is "Plus", "Pro 100" or "Max". Longest without
        /// it: 20.
        static func ready(_ plan: String) -> String { "Ready, \(plan)" }
        /// Where: after that. When: the program is the one inside another app of its maker. `app`
        /// is "ChatGPT" or "Gemini". Longest without it: 24.
        static func inside(_ app: String) -> String { "from the \(app) app" }

        /// Where: buttons of one agent, one of the following. Longest each: 18.
        /// When: nobody is signed in, and signing in is possible from this device. Opens the page
        /// of the maker.
        static let signIn = "Sign in"
        /// When: it has to be signed in or updated in Terminal. Copies the command that stands
        /// above the button.
        static let copyCommand = "Copy command"
        /// The same button and the one for the code, for two seconds after a click.
        static let copied = "Copied"
        /// When: it is not installed. Opens the page of the maker.
        static let get = "Open website"
        /// When: someone is signing in right now. Ends that.
        static let cancel = "Cancel"
        /// When: signing in failed, and the reason stands above. Takes the reason away.
        static let dismiss = "Dismiss"
        /// When: someone signs in on the iPhone, and a code stands above. Opens the page on which
        /// it has to be typed.
        static let openPage = "Open sign-in page"
        /// When: the same. Copies the code.
        static let copyCode = "Copy code"
        /// Where: VoiceOver only, before the letters of that code. Longest: 20.
        static let code = "Sign-in code"
        /// Where: under the name of the agent, above "Cancel". When: someone is signing in on the
        /// other device, which shows the page or the code. Longest: 90.
        static func elsewhere(from device: AgentInfo.Device) -> String {
            "Signing in on your \(device == .mac ? "iPhone" : "Mac"). Finish there, or cancel and start here."
        }

        // words: draft
        /// Where: quiet link beside the Agents heading on This Mac. Longest: 18.
        static let manage = "Manage agents"
        // words: draft
        /// Where: note below the Agents list on iPhone. Longest: 72.
        static let manageOnMac = "Manage accounts, endpoints, and external agents on your Mac."

        // words: draft
        /// Where: button and sheet heading for adding a second account. Longest: 24.
        static let addAccount = "Add account"
        // words: draft
        static let addAccountHeading = "Add another account"
        // words: draft
        /// Where: note in the Add account sheet. Longest: 100.
        static let addAccountNote = "Each account keeps its own sign-in folder. Hypergravity never reads your password or login."
        // words: draft
        /// Where: note when an agent cannot use a separate sign-in folder. Longest: 70.
        static let accountUnsupported = "This agent doesn’t support separate sign-in folders yet."
        // words: draft
        /// Where: confirmation question before removing an account.
        static func removeAccountQuestion(_ displayName: String) -> String {
            "Remove \(displayName)? Sessions stay, and its sign-in folder stays on disk."
        }
        // words: draft
        static let remove = "Remove"

        // words: draft
        /// Where: section heading and button in Settings, Agents. Longest: 24.
        static let customACPHeading = "Custom ACP agents"
        // words: draft
        static let addACP = "Add ACP agent"
        // words: draft
        /// Where: note in the Add ACP agent sheet. Longest: 90.
        static let acpProbeNote = "Hypergravity runs the program once to verify ACP version 1 before saving it."
        // words: draft
        static let acpProbeFailed = "Couldn’t verify ACP version 1. Check the command path and try again."

        // words: draft
        /// Where: section heading and button in Settings, Agents. Longest: 24.
        static let customEndpointsHeading = "Custom endpoints"
        // words: draft
        static let addEndpoint = "Add endpoint"
        // words: draft
        /// Where: standing text on an endpoint row. Longest: 24.
        static let endpointKeySaved = "Custom, key saved"
        // words: draft
        static let endpointKeyMissing = "Custom, key missing"
        // words: draft
        /// Where: note in the Add endpoint sheet. Longest: 110.
        static let endpointKeyNote = "API keys stay in your Mac’s Keychain. Hypergravity never shows, logs, or passes them to other agents."
        // words: draft
        /// Where: validation error for an insecure non-loopback endpoint URL. Longest: 70.
        static let endpointURLError = "Endpoint address must use https:// unless it’s on this Mac."
        // words: draft
        static let testConnection = "Test connection"
        // words: draft
        static let checkingConnection = "Checking connection"
        // words: draft
        static func endpointTestFailed(_ reason: String) -> String {
            let cleaned = cleanedTestReason(reason)
            guard !cleaned.isEmpty else { return "Couldn’t reach endpoint. Key stays saved." }
            return "Couldn’t reach endpoint: \(cleaned). Key stays saved."
        }
        // words: draft
        static func endpointTestFailedNoKey(_ reason: String) -> String {
            let cleaned = cleanedTestReason(reason)
            guard !cleaned.isEmpty else { return "Couldn’t reach endpoint." }
            return "Couldn’t reach endpoint: \(cleaned)."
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
            "Remove \(name)? Its API key is removed from Keychain. Sessions stay."
        }
        // words: draft
        static let emptyEndpointKey = "Enter an API key, or leave the field unchanged to keep the saved key."

        // words: draft
        /// Where: section heading and notes for external MCP access in Settings, Agents.
        static let externalAgentsHeading = "External agents"
        // words: draft
        static let externalAgentsOff = "Let other agents ask Hypergravity about clashes, checks, commits, questions, and merges over MCP."
        // words: draft
        static let externalAgentsOn = "Accepting MCP requests on this Mac using a separate access key. Merges always wait for your approval."
        // words: draft
        static let copySetup = "Copy setup"
        // words: draft
        static let resetAccessKey = "Reset access key"

        // words: draft
        /// Where: note on an agent row when its installed version is older than recommended.
        static func outOfDate(name: String, version: String, command: String) -> String {
            "\(name) \(version) is older than recommended. Run `\(command)` in Terminal to update."
        }

        // words: draft
        /// Where: folded sub-agent count under a parent step in the transcript.
        static func subAgentsSummary(agents: Int, steps: Int) -> String {
            "\(CountWords.number(agents, "other agent", "other agents")), \(CountWords.number(steps, "step", "steps"))"
        }
        // words: draft
        static let subAgentStopped = "Stopped with parent step"

        // words: draft
        /// Where: worker picker search field and group headings above four choices.
        static let pickerSearch = "Search agents or models"
        // words: draft
        static func pickerLocal(on device: AgentInfo.Device = .this) -> String {
            device == .mac ? "Models on this Mac" : "Models on your Mac"
        }
        // words: draft
        static let pickerAgents = "Agents"
        // words: draft
        static let pickerEndpoints = "Custom endpoints"
        // words: draft
        static let pickerNoMatch = "No matching agents or models."

        // words: draft
        /// Where: shown when management routes return 404 on an older helper.
        static let olderHelper = "Update Hypergravity on your Mac to manage accounts, endpoints, and external agents."
        // words: draft
        static let mcpOutsideProject = "This folder isn’t one of your projects."
        // words: draft
        static func mcpMergeApproval(_ branch: String) -> String {
            "Waiting to merge \(branch) for an external agent"
        }
        // words: draft
        static let removeRunningBlock = "Stop the running session before removing this agent."

        // words: draft
        /// Where: compact state labels in MacScreen, AgentDetailSheet, and WorkerPicker. Longest: 20 each.
        static let notSignedIn = "Not signed in"
        // words: draft
        static let notInstalled = "Not installed"
        // words: draft
        static let outOfDateLabel = "Out of date"
        // words: draft
        static let unavailable = "Unavailable"
        // words: draft
        /// Where: VoiceOver hint on an agent row in MacScreen. Longest: 40.
        static let detailHint = "Shows details and sign-in options"
        // words: draft
        /// Where: shown in AgentDetailSheet if the agent is removed on the Mac while open.
        static let removedFromMac = "This agent is no longer on your Mac."
        // words: draft
        /// Where: fact labels and headings in AgentDetailSheet. Longest: 24 each.
        static let accountField = "Account"
        // words: draft
        static let typeField = "Type"
        // words: draft
        static let customACPType = "Custom ACP agent"
        // words: draft
        static let protocolField = "Protocol"
        // words: draft
        static let hostField = "Host"
        // words: draft
        static let keyField = "Key"
        // words: draft
        static let keySaved = "Saved"
        // words: draft
        static let keyMissing = "Missing"
        // words: draft
        /// Where: problem note for an API endpoint with no saved key and no helper detail.
        static let endpointKeyMissingNote = "No API key is saved for this endpoint."
        // words: draft
        static let versionField = "Version"
        // words: draft
        static let planField = "Plan"
        // words: draft
        static let foundInField = "Found in"
        // words: draft
        static let usageHeading = "Usage"
        // words: draft
        static let modelsHeading = "Models"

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
                return signIn.hasFailed && agent.help(on: device) == .signIn
            }
            return agent.help(on: device) == .signIn
        }

        /// Allows a filled accent button only when one expanded agent on screen shows `AgentSetup`.
        static func showsFilledSetup(
            in expandedAgents: [AgentInfo],
            for agent: AgentInfo,
            on device: AgentInfo.Device = .this
        ) -> Bool {
            expandedAgents.filter(showsSetup(for:)).count == 1 && showsFilledSignIn(for: agent, on: device)
        }

        /// Uses flat matched rows only when search narrowed an agent's models to a subset.
        static func usesFlatModelList(isFiltered: Bool, matchedCount: Int, totalCount: Int) -> Bool {
            isFiltered && matchedCount < totalCount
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

        static func resolvedSelection(requested: String?, currentWorker: Worker?, agents: [AgentInfo]) -> String {
            func isValid(_ id: String) -> Bool {
                id == Worker.local || agents.contains(where: { $0.id == id })
            }
            if let requested, isValid(requested) { return requested }
            if let currentID = currentWorker?.agentID, isValid(currentID) { return currentID }
            return Worker.local
        }

        static func pickerRowNote(for entry: WorkerPickerModel.Entry, isSearching: Bool) -> String? {
            switch entry {
            case let .local(matchedModels):
                guard isSearching, !matchedModels.isEmpty else { return nil }
                return matchedModels.prefix(2).map(\.displayName).joined(separator: ", ")
            case let .agent(agent, matchedModels):
                if agent.kind == .api {
                    let meta = [agent.endpointProtocol?.displayName, agent.baseURLHost]
                        .compactMap { $0 }
                        .joined(separator: ", ")
                    if agent.state != .ready, let problem = problemLine(for: agent) {
                        let joined = SentenceWords.joined([meta.isEmpty ? nil : meta, problem])
                        return joined.isEmpty ? nil : joined
                    }
                    if isSearching, !matchedModels.isEmpty, matchedModels.count < agent.models.count {
                        let names = matchedModels.prefix(2).map(\.name).joined(separator: ", ")
                        return meta.isEmpty ? names : "\(meta), \(names)"
                    }
                    return meta.isEmpty ? nil : meta
                }
                if agent.state != .ready { return problemLine(for: agent) }
                if isSearching, !matchedModels.isEmpty {
                    return matchedModels.prefix(2).map(\.name).joined(separator: ", ")
                }
                return agent.standing
            }
        }

        static func pickerRowTrailing(for entry: WorkerPickerModel.Entry) -> String? {
            guard case let .agent(agent, _) = entry else { return nil }
            if agent.kind == .api {
                return agent.hasKey ? endpointKeySaved : endpointKeyMissing
            }
            return agent.state == .ready ? nil : statusLabel(for: agent)
        }

        // words: draft
        /// Where: section heading in Settings, Agents. Longest: 20.
        static let installedAgentsHeading = "Installed agents"
        // words: draft
        static let accountMakerLabel = "Agent"
        // words: draft
        static let accountLabelField = "Account name"
        // words: draft
        static let accountLabelPlaceholder = "Work"
        // words: draft
        static let addingAccount = "Adding account"
        // words: draft
        static let acpNameField = "Name"
        // words: draft
        static let acpCommandField = "Command path"
        // words: draft
        static let acpArgsField = "Arguments"
        // words: draft
        static let acpArgsPlaceholder = "acp"
        // words: draft
        static let addingACP = "Checking program"
        // words: draft
        static let endpointNameField = "Name"
        // words: draft
        static let endpointNamePlaceholder = "OpenRouter"
        // words: draft
        static let endpointProtocolField = "Protocol"
        // words: draft
        static let endpointURLField = "Address"
        // words: draft
        static let endpointURLPlaceholder = "https://openrouter.ai/api/v1"
        // words: draft
        static let endpointModelField = "Default model"
        // words: draft
        static let endpointModelPlaceholder = "anthropic/claude-sonnet-4"
        // words: draft
        static let endpointExtraModelsField = "More models"
        // words: draft
        static let endpointExtraModelsPlaceholder = "One model per line"
        // words: draft
        static let endpointKeyField = "API key"
        // words: draft
        static let endpointKeyKeepPlaceholder = "Leave empty to keep saved key"
        // words: draft
        static let endpointKeyNewPlaceholder = "Enter API key"
        // words: draft
        static let endpointClearKey = "Remove saved key"
        // words: draft
        static let endpointTestOK = "Connection worked."
        // words: draft
        static func endpointTestOKModels(_ count: Int) -> String {
            "Connection worked, \(CountWords.number(count, "model", "models")) found."
        }
        // words: draft
        static let editEndpoint = "Edit"
        // words: draft
        static let editEndpointHeading = "Edit endpoint"
        // words: draft
        static let save = "Save"
        // words: draft
        static let saving = "Saving"
        // words: draft
        static let add = "Add"
        // words: draft
        static let externalAgentsOffState = "Off"
        // words: draft
        static func externalAgentsOnState(_ toolCount: Int) -> String {
            "On, \(CountWords.number(toolCount, "tool", "tools"))"
        }
        // words: draft
        static func externalAgentsClients(_ count: Int) -> String {
            CountWords.number(count, "app connected", "apps connected")
        }
        // words: draft
        static let externalAgentsResetTitle = "Reset access key?"
        // words: draft
        static let externalAgentsResetQuestion = "Reset the access key for external agents? Apps using the old key will need to reconnect."
        // words: draft
        static let externalAgentsResetDone = "Access key updated. Copy the setup again if needed."
        // words: draft
        static let externalAgentsNoSetup = "Turn on external agents to copy the setup."
        // words: draft
        static let noCustomACPYet = "No custom ACP agents yet."
        // words: draft
        static let noCustomEndpointsYet = "No custom endpoints yet."
        // words: draft
        static let accountLabelRequired = "Enter an account name."
        // words: draft
        static let acpNameRequired = "Enter a name."
        // words: draft
        static let acpCommandRequired = "Enter a command path."
        // words: draft
        static let endpointNameRequired = "Enter a name."
        // words: draft
        static let endpointModelRequired = "Enter a default model."
        // words: draft
        static let endpointKeyRequired = "Enter an API key."
        // words: draft
        static let pickerBack = "All agents"
        // words: draft
        static let pickerClearSearch = "Clear"
        // words: draft
        static let notConnected = "Hypergravity is still starting. Try again in a moment."
        // words: draft
        static let tryAgain = "Try again"
        // words: draft
        static let mcpDisconnected = "Connect to Hypergravity on your Mac to manage external agents."
    }

    // MARK: - An approval in the conversation

    enum Approval {
        /// Where: small, below a command that waits for a yes. When: macOS lets it write only in
        /// the folder of this work and in the places where build tools keep their files. `folder`
        /// is a path such as "~/Developer/relay-app". Longest without the folder: 60.
        static func stays(in folder: String?) -> String {
            "Can only write inside \(folder ?? "this folder") and build caches."
        }
        /// Where: the same place, in red. When: nothing holds it back. Longest: 60.
        static let anywhere = "This command can write anywhere on your Mac."
        /// Where: the same place, in red. When: the command holds characters that cannot be seen,
        /// which could make it look like another command. Longest: 90.
        static let hidden = "Command contains invisible characters. Review carefully before allowing."

        /// Where: plain words in the box. When: only the beginning is shown. Opens all of it.
        /// Longest: 30.
        static func all(_ lines: Int) -> String { "Show all \(CountWords.lines(lines))" }

        /// Where: plain words below the buttons where a change is shown in full. When: it asks
        /// before it changes a file. Says yes to this one and to every later change of files in
        /// this session. Commands are still asked for. Longest: 50.
        static let allChanges = "Allow all file changes in this session"

        /// Where: plain words on the same page. Says no and ends the run. Longest: 20.
        static let stop = "Deny and stop"

        /// Where: VoiceOver only, the name of the box in the conversation. Longest: 40.
        static let box = "Approval request"
    }

    // MARK: - Questions before something is gone

    /// Taking a model out of memory while a session works with it. Nobody is asked otherwise.
    enum Unload {
        /// Where: the title of the question. `sessions` work with it right now, one at least.
        /// Longest: 48.
        static func question(sessions: Int) -> String {
            sessions > 1 ? "Unload while \(CountWords.number(sessions)) sessions are working?" : "Unload while a session is working?"
        }
        /// Where: below it. Longest: 90.
        static func note(sessions: Int) -> String {
            sessions > 1 ? "The sessions stop until a model is loaded again." : "The session stops until a model is loaded again."
        }
        /// Where: the button in the list of models, and the one that answers the question. All
        /// that are loaded go at once. Longest each: 12.
        static func action(models: Int) -> String { models > 1 ? "Unload all" : "Unload" }
        /// When: it is under way.
        static let working = "Unloading"
    }

    /// Before a session is deleted.
    enum Delete {
        /// Where: below the question. `isInCopy`: the session has a folder of its own, a copy of
        /// the project, which goes too. Longest: 210.
        static func note(isWorking: Bool, isInCopy: Bool) -> String {
            (isWorking ? "This stops the session and deletes the conversation on your Mac and iPhone. " : "This deletes the conversation on your Mac and iPhone. ")
                + (isInCopy ? "The session’s copy of the project is deleted too, or kept on disk if it has changes that aren’t merged or committed elsewhere."
                    : "Changed files in the project stay as they are.")
        }
    }

    // MARK: - Putting files back

    /// The question before files are put back to where they were before a message, and what comes
    /// after it. The same on both devices. The titles are at most 28 long.
    enum Restore {
        /// Where: the name of the page, and the title while it looks what would change.
        static let name = "Restore files"
        static let looking = "Checking changes since that message."
        /// When: files would change. The message follows below, then the files.
        static let question = "Restore files?"
        static let before = "Restore to before this message:"
        /// When: no file would change. The message follows below.
        static let nothing = "Nothing to restore"
        static let nothingNote = "Files already match how they were before this message:"
        static let working = "Restoring files"
        static let workingNote = "This takes a moment."
        static let done = "Files restored"
        static let doneNote = "Back to how they were before that message."
        static let undone = "Undone"
        static let undoneNote = "Files are back to how they were before you reverted them."
        /// When: it did not work. What went wrong follows as a sentence of the Mac.
        static let couldNotLook = "Couldn’t check changes"
        static let couldNotRestore = "Couldn’t restore files"
        static let couldNotUndo = "Couldn’t undo"
        /// Where: in place of a message that is only an image.
        static let image = "Image"
    }

    // MARK: - Pairing and tips

    enum Pairing {
        /// Where: on the pages where one pairs, in red. When: nothing answered at the addresses
        /// that were tried. `isOnline`: the phone has a network at all. `isNear`: it is on Wi-Fi.
        /// `hasRelay`: the code or the fields hold the relay, so it does not have to be near.
        /// Longest: 180.
        static func noAnswer(isOnline: Bool, isNear: Bool, hasRelay: Bool) -> String {
            if !isOnline {
                return hasRelay ? "Offline. Connect to the internet and try again."
                    : "Offline. Connect to the same Wi-Fi as your Mac and try again."
            }
            if hasRelay {
                return "Couldn’t reach your Mac directly or through the relay. Check that your Mac is awake and online, and that Hypergravity is open."
            }
            return isNear
                ? "Couldn’t reach your Mac. Check that Hypergravity is open on your Mac, both devices are on the same Wi-Fi, and Local Network is enabled in Settings."
                : "Your Mac didn’t respond, and this code has no relay. Join your Mac’s Wi-Fi and try again, or turn on “Relay” in Hypergravity settings on your Mac and scan or paste the new code."
        }
        /// Where: the same place. When: someone chose "Paste link" and has copied nothing. Longest: 120.
        static let nothingToPaste = "Nothing to paste. Copy the pairing link in Hypergravity on your Mac first."
    }

    enum Relay {
        /// Where: in the settings of the Mac app, below the switch for the relay. When: it was
        /// turned on or the page was opened a few seconds ago, and it is not connected yet.
        /// Longest: 60.
        static let connecting = "Connecting to the relay."
        static let connected = "Relay connected."
        /// When: the same, for longer.
        static let noAnswer = "Relay isn’t responding. Hypergravity retries automatically."
        /// Where: on the page Connection on the iPhone, below the ways to the Mac. `ways` says how
        /// many are set up, the relay is one of them. With only one there is nothing to switch.
        static func ways(_ ways: Int) -> String {
            let change = ways > 1 ? "Hypergravity switches between \(ways > 2 ? "routes" : "both") automatically. " : ""
            return change + "The relay forwards encrypted messages and can’t read them."
        }
    }

    enum Tip {
        /// Where: above the button that tips. When: the App Store answered and has no tips.
        /// Longest: 100.
        static let notAvailable = "Tips aren’t available from the App Store right now."
        /// When: the App Store did not answer.
        static let noStore = "Couldn’t reach the App Store. Check your connection and try again."
        static let tryAgain = "Try again"
        /// Where: the same place, in red. When: the App Store took the money, but the phone could
        /// not note it. The app does that by itself at its next start. Nobody should pay twice.
        /// Longest: 140.
        static let notNoted = "Your tip went through, so don’t tip again. Hypergravity couldn’t record it yet and will try again next time you open the app."
    }

    // MARK: - Files

    /// The page with the names and values of a project, for the most part keys.
    enum Env {
        /// Where: below "Env", the first row above the files on the iPhone. Longest: 36.
        static let whatItIs = "Keys and settings from .env"
        /// Where: in the question of the system for the face or the code of the iPhone. When: somebody
        /// wants to see or copy a hidden value. Longest: 50.
        static let faceReason = "View or copy hidden values in .env"
        /// Where: a notice. When: this iPhone has neither Face ID nor a code. Longest: 70.
        static let noPasscode = "Set a passcode on this iPhone to view or copy values here."
        /// Where: a tab beside "Files", and the title of the page. Longest: 6.
        static let title = "Env"
        /// Where: the list of commands with their keys. Longest: 40.
        static let command = "Show or hide .env"
        /// Where: a button above the rows. When: always. It opens the file as it is. Longest: 10.
        static let asText = "As text"
        /// Where: the field of a name nobody has set. When: the example or the code has the name. Longest: 12.
        static let missing = "Missing"
        /// Where: in place of a value. When: the name is there and nothing stands after it. Longest: 8.
        static let empty = "Empty"
        /// Where: a field, before anything is typed. When: the cursor is in it, and the old value stays
        /// hidden. Longest: 12.
        static let newValue = "Enter value"
        /// Where: the last row of a file, below the names. When: always. One can type a name there.
        /// Longest: 12.
        static let newName = "New name"
        /// Where: beside that, where the value will stand. When: no name is typed yet. True: many lines
        /// with names and values can be pasted there at once. Longest: 20.
        static let orLines = "or paste .env lines"
        /// Where: a small heading above closed rows, each with the path of a file. When: the folder of the
        /// session isn't a project itself but holds some, and they have files of their own. Longest: 34.
        static let ofProjects = "Project .env files in this folder"
        /// Where: beside "As text", above the rows. When: names have no value yet. Longest: 14.
        static func missing(_ count: Int) -> String { "\(count) missing" }
        /// Where: the quiet word beside the name of the file. When: a value was saved in the project,
        /// and copies of sessions got it too. Longest: 26.
        static func savedToo(_ copies: Int) -> String { copies == 1 ? "Saved, also in 1 copy" : "Saved, also in \(copies) copies" }
        /// Where: below that row. When: what was typed can't be a name. Longest: 44.
        static let wrongName = "Letters, digits, and _. No leading digit."
        /// Where: below a missing name, a link to that line. When: we found where it stands. Longest: 44.
        static func reason(_ file: String, _ why: MissingName.Reason) -> String { why == .code ? "\(file) reads it" : "In \(file)" }
        /// Where: a button beside that. When: the project, or the copy of a session, has a value for the
        /// name. A click takes it from there. Longest: 24.
        static let takeFromProject = "Use project value"
        static let takeFromCopy = "Use copy’s value"
        /// Where: below all rows. When: always. True: a program needs its keys, so it can read them, also
        /// when an agent starts it. The agent itself gets only names. Longest: 120.
        static let programs = "Agents see names, not values. Programs an agent runs can still read this file."
        /// Where: below a name. When: it sounds secret, and a build puts names like it into the website. Longest: 60.
        static let isPublic = "Exposed to every browser that opens the site."
        /// Where: below a name such as PATH or NODE_OPTIONS. Longest: 50.
        static let risky = "Changes how programs start."
        /// Where: below a name. When: its value has a character that nobody sees, most often from the
        /// page it was copied from. Longest: 60.
        static let unseen = "Contains an invisible character. Re-enter the value."
        /// Where: below a name. When: it stands more than once in the file. True: the last one counts. Longest: 48.
        static let twice = "Listed more than once. The last value counts."
        /// Where: below a name. When: copies of sessions have another value. Longest: 48.
        static func differs(_ count: Int) -> String { count == 1 ? "Different value in 1 copy" : "Different value in \(count) copies" }
        /// Where: below a name. When: this is the copy of a session, and the project has another value. Longest: 44.
        static let projectDiffers = "Different value in project"
        /// Where: the buttons beside these two. The first brings that value here, the second takes the
        /// one from here to the project and into all copies. Longest: 22.
        static let takeIt = "Use that value"
        static let everywhere = "Use this everywhere"
        /// Where: above the rows. When: Git doesn’t have the file yet, and the rules of the project want
        /// it in there. Longest: 80.
        static let goesToGit = "This file isn’t ignored by Git. The next commit will include its values."
        /// Where: above the rows. When: Git already has this file. True: whoever has the repository can
        /// read the values, also after they are taken out. Longest: 110.
        static let inGit = "This file is in Git. Anyone with the Git history can read its values, even if removed. Replace these keys."
        /// Where: in place of the rows. When: there is an example and no .env yet. Longest: 24.
        static let none = "No .env yet"
        /// Where: below that. Longest: 60.
        static func fromExample(_ file: String) -> String { "\(file) has the names this project needs." }
        /// Where: the button below that. When: one click copies the example. Longest: 14.
        static let make = "Create .env"
        /// Where: a notice. When: what was pasted, or added, has another value for names that are there.
        /// All the others are saved already. Longest: 90.
        static func replace(_ names: [String], risky: [String]) -> String {
            let there = names.count == 1 ? "\(names[0]) already has a value." : "\(names.count) names already have values: \(names.formatted(.list(type: .and)))."
            let new = "\(risky.formatted(.list(type: .and))) \(risky.count == 1 ? "changes" : "change") how programs start."
            return [names.isEmpty ? nil : there, risky.isEmpty ? nil : new].compactMap(\.self).joined(separator: " ")
        }
        /// Where: the two buttons of that notice. Longest: 14.
        static let replaceButton = "Replace"
        static func keepOld(_ count: Int) -> String { count == 1 ? "Keep old" : "Keep old ones" }
        /// Where: the two buttons in place of those. When: the names are new, and only change how
        /// programs start. Longest: 12.
        static let addButton = "Add"
        static let leaveOut = "Skip"
        /// VoiceOver: the button "Undo" beside "Saved". When: a value was changed, or a name taken out.
        static func undo(_ name: String) -> String { "Undo change to \(name)" }
        /// Where: a notice. When: pasted text had no line with a name and a value, or nothing new. Longest: 60.
        static let nothingToPaste = "No new NAME=value lines found."
        /// Where: the menu of a row. Longest: 14.
        static let copyName = "Copy name"
        static let remove = "Remove"
        /// Where: a line below the rows. When: values changed or went away while an agent worked, and the
        /// old ones are kept. Longest: 70.
        static func changed(_ names: [String], _ who: String?, isGone: Bool) -> String {
            if isGone { return who.map { "\($0) deleted .env" } ?? ".env was deleted" }
            if names.count == 1 { return who.map { "\($0) changed \(names[0])" } ?? "\(names[0]) changed" }
            return who.map { "\($0) changed \(names.count) values: \(names.formatted(.list(type: .and)))" } ?? "\(names.count) values changed: \(names.formatted(.list(type: .and)))"
        }
        /// Where: the button beside that. When: the old values are written back. Longest: 14.
        static let restore = "Restore"
        /// Where: below the rows. When: a line is no name with a value, and no comment. Longest: 50.
        static func oddLine(_ line: Int) -> String { "Line \(line) isn’t a valid NAME=value line." }
        /// Where: a file that has keys and isn’t a list of names, such as server.pem. Longest: 60.
        static let secretFile = "Hidden by default because this file contains keys."
        /// Where: the button below that. Longest: 12.
        static let showText = "Show file"

        // MARK: Only spoken

        /// VoiceOver: the field with the value of a name.
        static func value(of name: String) -> String { "Value of \(name)" }
        /// VoiceOver: what the field says while the value is hidden.
        static let hidden = "Hidden"
        /// VoiceOver, and the help of the signs beside a value.
        static func show(_ name: String) -> String { "Show \(name)" }
        static func hide(_ name: String) -> String { "Hide \(name)" }
        static func copy(_ name: String) -> String { "Copy \(name) value" }

        // MARK: A key in a message

        // words: draft
        /// Where: above the message box. When: the text that is not sent yet has something that looks like
        /// a key. `shown` is its first four letters and "…". Longest: 40.
        static func keyInMessage(_ shown: String, isStopped: Bool = false) -> String {
            isStopped ? "Not sent yet. Key: \(shown)" : "\(shown) looks like a key."
        }
        // words: draft
        /// Where: above the message box. When: the key's name already has another value in the file.
        /// Longest: 44.
        static func keyTaken(_ name: String, isStopped: Bool = false) -> String {
            isStopped ? "Not sent yet. \(name) exists." : "\(name) already exists."
        }
        /// Where: the button beside that. When: a click writes the value into the file under this name and
        /// leaves only the name in the message. Moving never sends the message. Longest: 40.
        static func moveTo(_ file: String, as name: String) -> String { "Move to \(file) as \(name)" }
        /// Where: the other button beside it. When: it is no key, or one wants to send it. Longest: 14.
        static let leaveIt = "Keep as is"
        /// Where: in place of that. When: Return was pressed, and the message waits because of the key. Longest: 14.
        static let sendAnyway = "Send anyway"
        /// Where: a button beside "Replace". When: the name has another value already. It keeps both. Longest: 30.
        static func addAs(_ name: String) -> String { "Add as \(name)" }

        // MARK: An agent asks for one

        /// Where: the title of a card. When: an agent needs a value that is not there. Longest: 60.
        static func needs(_ who: String, _ name: String) -> String { "\(who) needs \(name)" }
        /// When: we don’t know which one it is.
        static let someAgent = "The agent"
        /// Where: the empty field of that card. When: the name is not in the file yet. Longest: 10.
        static let value = "Value"
        /// Where: below the field of that card. True: the value goes into the file, and the agent only hears
        /// that it is there. Longest: 90.
        static func goesInto(_ file: String, _ who: String) -> String { "Saved to \(file). \(who) only sees that it’s set, not the value." }
        /// Where: the filled button of that card. Longest: 10.
        static let save = "Save"
        /// Where: the other button. When: the work goes on without it. Longest: 14.
        static let without = "Skip"
    }

    /// The page for a file that one can type in, the list of files, and finding in them. A file
    /// saves by itself a moment after the last letter. An agent can write into it at the same time.
    enum Files {
        /// Where: the page with all files, on the iPhone. Longest: 10.
        static let title = "Files"
        /// Where: a button at the top of a file on the iPhone. When: one only reads yet. Longest: 6.
        static let edit = "Edit"
        /// Where: the same button, and one above the keyboard. When: one types. Longest: 6.
        static let done = "Done"
        /// Where: a key above the keyboard of the iPhone. Longest: 4.
        static let tab = "Tab"
        /// VoiceOver: a key above the keyboard of the iPhone.
        static let redo = "Redo"
        /// Where: the empty field above the files on the iPhone. True: it finds names of files, and lines in them. Longest: 32.
        static let searchBoth = "Find files or text"
        /// VoiceOver: a folder in the list.
        static let isOpen = "Open"
        /// VoiceOver: a folder in the list.
        static let isClosed = "Closed"
        /// Where: small and quiet, at the right of the file's name. When: all that was typed is on
        /// the disk. It stands there most of the time. Longest: 14.
        static let saved = "Saved"
        /// When: something was typed, and it is written a moment later. Longest: 14.
        static let saving = "Saving"
        /// When: it could not be written, in red. The reason stands below. Longest: 14.
        static let notSaved = "Not saved"
        /// When: the file belongs to no project, so it is only written with Command S. Longest: 14.
        static let edited = "Unsaved"
        /// Where: a button. When: the same. Longest: 10.
        static let save = "Save"
        /// Where: a button beside the reason. When: writing or reading failed. Longest: 14.
        static let tryAgain = "Try again"

        /// Where: small, below the name of the file: the folder it is in, and whether that is the
        /// session's own copy or the folder of the project itself. `folder` is empty at the top.
        /// Longest without the folder: 28.
        static func place(_ folder: String, isInCopy: Bool) -> String {
            let words = isInCopy ? "in this session’s copy" : "in the project folder"
            return folder.isEmpty ? words.prefix(1).uppercased() + words.dropFirst() : "\(folder), \(words)"
        }
        /// When: the file belongs to no project. Longest without the folder: 24.
        static func alone(_ folder: String) -> String { "\(folder), not in a project" }

        /// Where: read aloud for the arrow before the name. It leads to the list. Longest: 30.
        static let back = "All files"
        /// Where: read aloud for the three dots at the right, and shown by the pointer. Longest: 30.
        static let more = "File actions"
        /// Where: entries of that menu. Longest each: 30.
        static let ownWindow = "Open in separate window"
        static func openIn(_ app: String) -> String { "Open in \(app)" }
        static let openOutside = "Open in default app"
        static let showInFinder = "Show in Finder"
        static let copyPath = "Copy path"
        static let rename = "Rename"
        static let renameOne = "Rename…"
        static let toTrash = "Move to Trash"
        static let newFile = "New file"
        static let make = "Create"
        static let cancel = "Cancel"
        static let newFolder = "New folder"
        static let undo = "Undo"

        /// Where: in place of the text. When: it is being read, longer than a moment. Longest: 40.
        static let opening = "Opening file"
        /// Where: a line above the text. When: the file is larger than 2 MB. Longest: 90.
        static let large = "Files over 2 MB can be viewed here, not edited."
        /// When: its letters are not written as UTF-8, so saving could damage them. Longest: 90.
        static let encoding = "This file isn’t UTF-8. View-only here because saving could damage text."
        /// When: the file is locked for this person. Longest: 90.
        static let readOnly = "This file is read-only."
        /// Where: in place of the text. When: it is no text, or larger than 5 MB. Longest: 60.
        static let noText = "This isn’t a text file."
        static let tooLarge = "Files over 5 MB can’t be shown here."

        /// Where: a line above the text. When: an agent wrote the whole file and left out lines
        /// that the person had typed before. They stand below. `who` is its name if it is known.
        /// Longest without the name: 60.
        static func dropped(_ count: Int, _ who: String?) -> String {
            let lines = count == 1 ? "1 line" : "\(count) lines"
            return who.map { "\($0) removed \(lines) you typed" } ?? "\(lines) you typed \(count == 1 ? "was" : "were") removed"
        }
        /// Where: above the list of files, and at the end of a run. When: the same, in a file that is not open.
        static func dropped(_ count: Int, _ who: String?, in file: String) -> String { "\(dropped(count, who)) in \(file)" }
        /// Where: a button beside it that opens the file, where the lines can come back. Longest: 14.
        static let look = "Open file"
        /// Where: two buttons beside it. Longest each: 14.
        static let putBack = "Restore"
        static let letGo = "Dismiss"
        /// Where: in place of that line, with only "Dismiss" beside it. When: the lines were typed
        /// on another branch than the one the folder is on now. Longest without the name: 70.
        static func droppedElsewhere(_ branch: String) -> String { "You typed these lines on another branch. The folder is on \(branch) now." }

        /// Where: a line above the text, which can't be edited until it is answered. When: Git
        /// changed the branch in this folder while something typed was not saved yet. Longest
        /// without the name: 80.
        static func otherBranch(_ branch: String) -> String { "Branch changed to \(branch). You have unsaved edits." }
        /// Where: two buttons beside it. The first puts what was typed into the file of the new
        /// branch, the second shows that file as it is. Longest each without the name: 16.
        static func intoBranch(_ branch: String) -> String { "Save to \(branch)" }
        static let discard = "Discard edits"

        /// Where: a line above the text. When: the file is no longer there. Its text still is, here.
        /// Longest without the name: 60.
        static func gone(_ name: String) -> String { "\(name) is no longer on disk. Its text is still here." }
        /// Where: a button beside it. Longest: 18.
        static let makeAgain = "Save new file"

        /// Where: the large title in place of the text. When: the person and somebody else changed
        /// the same lines. Longest without the name: 40.
        static func clash(_ who: String?) -> String { who.map { "\($0) changed the same lines" } ?? "The same lines changed on disk" }
        /// Where: the sentence below. Longest: 100.
        static func clashNote(_ places: Int) -> String {
            places == 1 ? "Choose what to keep. Until then, both versions stay as they are."
                : "Choose what to keep in each of \(places) places. Until then, both versions stay as they are."
        }
        /// Where: small, above the person's lines of a place. Longest: 20.
        static let you = "You"
        /// Where: above the other lines. When: nobody knows who wrote them. Longest: 20.
        static let onDisk = "On disk"
        /// Where: three buttons below each place. Longest each without the name: 14.
        static let keepMine = "Keep mine"
        static func useTheirs(_ who: String?) -> String { who.map { "Use \($0)’s" } ?? "Use other" }
        static let keepBoth = "Keep both"

        /// Where: the quiet words in an empty field above the list of files. Longest: 24.
        static let find = "Find file"
        /// Where: in place of the list. When: nothing has that name. Longest: 40.
        static let nothing = "No matching files"
        /// When: the folder has no files. Longest: 40.
        static let empty = "Empty folder"
        /// Where: small, at the right of a file in the list. When: it is new, or changed, since the
        /// session began or since the last commit. Longest: 8.
        static let isNew = "New"
        static let isChanged = "Changed"
        /// Where: a command of the menu and the page with all keys. When: one looks for a file by
        /// its name. In the empty field of that panel too. Longest: 24.
        static let goToFile = "Go to file"
        /// The same for words in all files of the folder. Longest: 24.
        static let findWords = "Find in files"
        /// The same for a line of the open file. Longest: 24.
        static let goToLine = "Go to line"
        /// Where: the page with all keys. When: everything saves by itself, and this does it at once. Longest: 24.
        static let saveNow = "Save file now"
        /// Where: what VoiceOver says for the name of a file that leads there.
        static func open(_ name: String) -> String { "Open \(name)" }
        /// Where: three small switches beside the field for words in files, seen as signs. When:
        /// the pointer rests on one, and what VoiceOver says. Longest: 24.
        static let matchCase = "Match case"
        static let wholeWords = "Whole words"
        static let pattern = "Regular expression"
        /// Where: under that field. When: no file has these words. Longest: 40.
        static let noWords = "No matches"
        /// Where: under the last line that was found. When: there are more than are shown. Longest: 60.
        static func moreWords(_ count: Int) -> String { "First \(count) matches, type more to narrow results" }
        /// Where: what VoiceOver says for a line that was found.
        static func lineSays(_ line: Int, _ text: String) -> String { "Line \(line): \(text)" }
        /// Where: under a picture. Longest: 24.
        static func size(_ size: (Int, Int)) -> String { "\(size.0) × \(size.1)" }
        /// Where: in place of a picture. When: the file can’t be read as one. Longest: 60.
        static let noPicture = "Can’t read this file as an image."
        /// Where: a line below the list, with "Undo". When: a file was just deleted. Longest
        /// without the name: 24.
        static func trashed(_ name: String) -> String { "Moved \(name) to Trash" }

        /// Where: the menu that opens with a click of the right button in the text. Longest: 14.
        static let cut = "Cut"
        static let copy = "Copy"
        static let paste = "Paste"
        static let selectAll = "Select all"

        /// Where: read aloud as the name of the text one types in. Longest without the name: 20.
        static func textOf(_ name: String) -> String { "Contents of \(name)" }

        // words: draft
        /// Where: above the message box when files were changed by hand since the last message, and
        /// above a sent message that took them along. When: 1 to 3 files were changed. True: the
        /// agent hears about these files with the message. Longest without the file names: 34.
        static func changedByHand(_ names: [String]) -> String {
            let list: String
            switch names.count {
            case 0: list = ""
            case 1: list = names[0]
            case 2: list = "\(names[0]) and \(names[1])"
            default: list = "\(names.dropLast().joined(separator: ", ")), and \(names[names.count - 1])"
            }
            return "You changed \(list)"
        }
        // words: draft
        /// Where: the same place. When: more than 3 files were changed by hand. True: the agent
        /// hears about all of them with the message. Longest: 34.
        static func changedByHand(_ count: Int) -> String { "You changed \(CountWords.files(count))" }
    }

    // MARK: - Conversation length

    /// Choosing how long a conversation a local model holds.
    enum Length {
        // words: draft
        /// Where: heading above the control, and VoiceOver label of the field and slider.
        /// Longest: 24.
        static let title = "Conversation length"
        // words: draft
        /// Where: row that lets the Mac pick a length up to 128K that fits. Longest: 14.
        static let automatic = "Automatic"
        // words: draft
        /// Where: in the mono field when automatic is chosen and no length is known for it.
        /// Longest: 8.
        static let automaticShort = "Auto"
        // words: draft
        /// Where: note below Automatic when the length for this model is known, such as "128K".
        /// Longest without the length: 20.
        static func automaticNote(_ length: String) -> String { "\(length) with this model" }
        // words: draft
        /// Where: quiet line below the slider. True: this is what the model needs once the
        /// conversation fills up, not when it starts. `memory` is like "23.4 GB". Longest: 60.
        static func memoryWhenFull(_ memory: String) -> String { "Needs \(memory) of memory when full." }
        // words: draft
        /// Where: quiet line below the slider when the person asked for more than this Mac fits
        /// with this model. `length` is like "745K". Longest: 64.
        static func mostPossible(_ length: String, on device: AgentInfo.Device = .this) -> String {
            "Up to \(length) fits on \(device == .mac ? "this" : "your") Mac with this model."
        }
        // words: draft
        /// Where: quiet line below the slider for a model that reports no maximum length.
        /// Longest: 44.
        static let noLimit = "This model doesn’t list a limit."
        // words: draft
        /// Where: button beside a loaded model in This Mac when another length is chosen.
        /// `length` is nil for automatic, or a length like "256K". Longest: 28.
        static func reload(_ length: String?) -> String {
            length.map { "Reload with \($0)" } ?? "Reload with automatic"
        }
        // words: draft
        /// Where: VoiceOver value of the slider. Speaks the length and memory when full, never a
        /// percentage.
        static func spoken(_ length: String, memory: String?) -> String {
            memory.map { "\(length), \($0) of memory when full" } ?? length
        }
        // words: draft
        /// Where: VoiceOver hint on a quick button that is longer than what fits on this Mac.
        static func exceedsHint(_ possible: String) -> String { "Uses \(possible), the most that fits" }
    }

    // MARK: - Models on this Mac

    /// The page for this Mac and the page of one model. Helper sentences (`line`, `notes`,
    /// `left_line`, `room_line`, `memory_note`, Trash questions) are shown as the helper sends them.
    enum Models {
        // words: draft
        /// Where: back button at the top of a model's page and the get-a-model page. Longest: 16.
        static let back = "This Mac"
        // words: draft
        /// Where: heading above the list of models. Longest: 24.
        static func listHeading(on device: AgentInfo.Device = .this) -> String {
            device == .mac ? "Models on this Mac" : "Models on your Mac"
        }
        // words: draft
        /// Where: quiet prompt in the search field above the list when there are more than six.
        /// Longest: 12.
        static let search = "Search"
        // words: draft
        /// Where: VoiceOver label for the search field. Longest: 20.
        static let searchLabel = "Search models"
        // words: draft
        /// Where: in place of the list when search matches nothing. Longest: 30.
        static let noMatch = "No matching models."
        // words: draft
        /// Where: heading above the thinking effort chooser in both pickers. Longest: 20.
        static let thinkingEffort = "Thinking effort"
        // words: draft
        /// Where: quiet disclosure row above older model versions of an agent. Longest: 20.
        static let olderVersions = "Older versions"
        // words: draft
        /// Where: quiet word at the right of an agent's default model. Longest: 12.
        static let defaultTag = "Default"
        // words: draft
        /// Where: in place of the list when there are no models on this Mac at all. Longest: 40.
        static let none = "No models on this Mac yet."
        // words: draft
        /// Where: in place of an empty model list when all places are readable. Longest: 64.
        static func noModels(on device: AgentInfo.Device = .this) -> String {
            "No models on \(device == .mac ? "this" : "your") Mac. Download one or add a model folder."
        }
        // words: draft
        /// Where: in place of an empty model list only when the helper runs models with LM Studio
        /// and LM Studio is closed. Longest: 44.
        static func lmStudioClosed(on device: AgentInfo.Device = .this) -> String {
            "LM Studio isn’t open on \(device == .mac ? "this" : "your") Mac."
        }
        // words: draft
        /// Where: below a `drive_silent` or `no_access` place line above the model list.
        /// True: macOS often shows a permission prompt on the Mac's screen after an update.
        /// Longest: 140.
        static func placeAccessHelp(forDrive: Bool, on device: AgentInfo.Device = .this) -> String {
            let target = forDrive ? "that drive" : "that folder"
            if device == .mac {
                return "macOS may be asking whether Hypergravity can read \(target). Allow it, or turn it on in Privacy & Security, Files & Folders."
            }
            return "macOS may be asking on your Mac’s screen whether Hypergravity can read \(target). Allow it there."
        }
        // words: draft
        /// Where: in place of the list while the helper is still looking for the first time.
        /// Longest: 30.
        static let looking = "Looking for models"
        // words: draft
        /// Where: filled button when there are no models on this Mac yet. Longest: 16.
        static let getAModel = "Get a model"
        // words: draft
        /// Where: placeholder page until the get-a-model page is built. Longest: 60.
        static let getModelNote = "Downloading models from here isn’t available yet."
        // words: draft
        /// Where: quiet word beside the places line below the list. Opens model settings.
        /// Longest: 12.
        static let folders = "Folders"

        // MARK: Offers

        // words: draft
        /// Where: quiet word in a row and filled button on a model's page. Longest each: 20.
        static let load = "Load"
        // words: draft
        static let unload = "Unload"
        // words: draft
        static let cancel = "Cancel"
        // words: draft
        static let pause = "Pause"
        // words: draft
        static let resume = "Resume"
        // words: draft
        static let downloadRest = "Finish download"
        // words: draft
        static let openSetting = "Open Settings"
        // words: draft
        /// Where: quiet word in the helper section when a helper model can be fetched.
        /// `size` is like "1.1 GB", or nil if unknown. Longest: 18.
        static func getHelper(_ size: String?) -> String {
            size.map { "Download, \($0)" } ?? "Download"
        }

        // MARK: Now line

        // words: draft
        /// Where: the line under the memory numbers when a model is loaded or loading.
        static let loaded = "Loaded"
        // words: draft
        static let loading = "Loading"
        // words: draft
        static func loading(percent: Int) -> String { "Loading, \(percent)%" }
        // words: draft
        static let reading = "Reading"
        // words: draft
        static func reading(percent: Int) -> String { "Reading, \(percent)%" }
        // words: draft
        static let writing = "Writing"
        // words: draft
        static func writing(wordsPerSecond: Int) -> String {
            wordsPerSecond == 1 ? "Writing, 1 word a second" : "Writing, \(CountWords.number(wordsPerSecond)) words a second"
        }
        // words: draft
        static let preparing = "Preparing"
        // words: draft
        static func unloadsIn(minutes: Int) -> String {
            minutes == 1 ? "Unloads in 1 minute if unused" : "Unloads in \(CountWords.number(minutes)) minutes if unused"
        }
        // words: draft
        static let unloadsSoon = "Unloads in under a minute if unused"

        // MARK: Fallback state lines (when a helper sends no `line`)

        // words: draft
        static let downloading = "Downloading"
        // words: draft
        static let incomplete = "Download stopped, missing files"
        // words: draft
        static let driveMissing = "Drive disconnected"
        // words: draft
        static let driveSilent = "Drive not responding"
        // words: draft
        static let placeUnavailable = "Folder isn’t available"
        // words: draft
        static let noAccess = "macOS doesn’t allow access to its folder"
        // words: draft
        static let unsupported = "Not supported in this version"

        // MARK: Facts on a model's page

        // words: draft
        static let sizeOnDisk = "Size on disk"
        // words: draft
        static let memoryWhenLoaded = "Memory when loaded"
        // words: draft
        static let longestConversation = "Longest conversation"
        // words: draft
        static let canUseTools = "Can use tools"
        // words: draft
        static let thinksFirst = "Thinks first"
        // words: draft
        static let canReadImages = "Can read images"
        // words: draft
        static let location = "Location"
        // words: draft
        static let sharedWith = "Also used by"
        // words: draft
        static let showInFinder = "Show in Finder"
        // words: draft
        static let yes = "Yes"
        // words: draft
        static let no = "No"
        // words: draft
        /// Where: value of Longest conversation when this Mac fits less than the model's limit.
        static func longestCapped(max: String, possible: String) -> String { "\(max), \(possible) fits" }
        // words: draft
        /// Where: value of Longest conversation when the model lists no limit of its own.
        static func longestPossible(_ possible: String) -> String { "\(possible) fits" }

        // MARK: Helper model

        // words: draft
        /// Where: heading above the helper model section on a model's page. Longest: 20.
        static let helperHeading = "Helper model"
        // words: draft
        /// Where: one sentence under the heading explaining what a helper model does. Longest: 120.
        static let helperNote = "A small second model guesses the next words ahead so replies arrive faster. Answers stay the same."

        // MARK: Trash

        // words: draft
        /// Where: quiet red word at the bottom of a model's page, and confirming button in its sheet.
        static let moveToTrash = "Move to Trash"
        // words: draft
        /// Where: fallback title of the confirmation sheet if the helper's question has no question mark.
        static let trashTitle = "Move to Trash?"

        // MARK: Places summary

        // words: draft
        /// Where: quiet line below the list of models. `places` is like "LM Studio and Hugging Face".
        static func lookedIn(_ places: String) -> String { "Looked in \(places)." }
        // words: draft
        /// Where: second sentence of that quiet line when non-chat files were skipped.
        static func leftOut(_ count: Int) -> String {
            count == 1
                ? "Skipped 1 file that isn’t a conversation model."
                : "Skipped \(CountWords.files(count)) that aren’t conversation models."
        }

        // MARK: Get a model

        // words: draft
        /// Where: quiet prompt in the search field at the top of the get-a-model page. Longest: 40.
        static let searchHubPrompt = "Search models or paste a link"
        // words: draft
        /// Where: VoiceOver label for the search field on the get-a-model page. Longest: 34.
        static let searchHubLabel = "Search models on huggingface.co"
        // words: draft
        /// Where: quiet word inside the search field to clear it. Longest: 8.
        static let clear = "Clear"
        // words: draft
        /// Where: error when an action is requested while another one is running on that model.
        static let busy = "Another action is running on this model. Try again when it finishes."
        // words: draft
        /// Where: quiet note on a model's page on the iPhone when macOS blocks access to its folder.
        static let noAccessOnMac = "Allow Hypergravity to read this folder in Privacy & Security, Files & Folders on your Mac."
        // words: draft
        /// Where: heading above the helper's suggestions when the search field is empty. Longest: 28.
        static let suggestedHeading = "Suggested for this Mac"
        // words: draft
        /// Where: heading above the helper's suggestions on the Mac or iPhone. Longest: 28.
        static func suggestedHeading(on device: AgentInfo.Device) -> String {
            device == .mac ? "Suggested for this Mac" : "Suggested for your Mac"
        }
        // words: draft
        /// Where: heading above search results on the get-a-model page. Longest: 16.
        static let searchResultsHeading = "Results"
        // words: draft
        /// Where: heading and status line while huggingface.co is being searched. Longest: 16.
        static let searching = "Searching"
        // words: draft
        /// Where: button at the right of an offer row to download the model. Longest: 8.
        static let get = "Download"
        // words: draft
        /// Where: button in place of Get when a model requires an account on huggingface.co. Longest: 14.
        static let openPage = "Open page"
        // words: draft
        /// Where: quiet link in an offer's expanded details. Longest: 26.
        static let showOnHuggingFace = "Show on huggingface.co"
        // words: draft
        /// Where: status line on a row in Get a model once its download finishes and it can be loaded. Longest: 12.
        static let ready = "Ready"
        // words: draft
        /// Where: status line when a downloaded model fits only if other apps close. Longest: 42.
        static let readyTight = "Ready, fits if you close other apps"
        // words: draft
        /// Where: fallback line on a gated offer if the helper sent no `gated_line`. Longest: 90.
        static let gatedLine = "You need an account and must accept this model’s terms on huggingface.co."
        // words: draft
        /// Where: fit description for a model or variant that fits comfortably in memory. Longest: 24.
        static let fitYes = "Fits in memory"
        // words: draft
        /// Where: fit description when other apps must give memory back. Longest: 36.
        static let fitTight = "Fits if you close other apps"
        // words: draft
        /// Where: fit description when a variant does not fit on this Mac. Longest: 40.
        static let fitTooLarge = "Too large for your Mac’s memory"
        // words: draft
        /// Where: download speed appended to a running download line, such as "50 MB a second".
        static func speed(_ rate: String) -> String { "\(rate) a second" }
        // words: draft
        /// Where: fact labels inside an offer's expanded details on the get-a-model page. Longest each: 24.
        static let publisher = "Publisher"
        // words: draft
        static let format = "Format"
        // words: draft
        static let memory = "Memory"
        // words: draft
        static let variants = "Variants"
        // words: draft
        /// Where: fallback license line if the helper sent `licence` without `licence_line`.
        static func license(_ name: String) -> String { "Model license, \(name)" }
        // words: draft
        /// Where: fallback helper line if the helper sent `helper_bytes` without `helper_line`.
        static func helperAlong(_ size: String) -> String { "Includes a helper model (\(size)) for faster replies" }
        // words: draft
        /// Where: VoiceOver hints on an offer row that expands and collapses details in place. Longest each: 30.
        static let showsDetails = "Shows model details"
        // words: draft
        static let hidesDetails = "Hides model details"

        // MARK: Settings

        // words: draft
        /// Where: entry in the settings sidebar of the Mac app. Longest: 12.
        static let settingsName = "Models"
        // words: draft
        /// Where: quiet line in model settings while settings are loading from this Mac. Longest: 24.
        static let loadingSettings = "Loading settings"

        // words: draft
        /// Where: heading of the folders section in model settings. Longest: 16.
        static let foldersHeading = "Folders"
        // words: draft
        /// Where: count beside a folder name in model settings. Longest: 18.
        static func folderModelCount(_ count: Int) -> String {
            count == 0 ? "No models" : CountWords.number(count, "model", "models")
        }
        // words: draft
        /// Where: fallback line on a folder row when macOS blocks access and the helper sent no line.
        /// Longest: 50.
        static let placeNoAccess = "macOS doesn’t allow access to this folder."
        // words: draft
        /// Where: in place of the folder list when no model folders exist yet. Longest: 44.
        static let noFolders = "No model folders found yet."
        // words: draft
        /// Where: button under the list of folders in model settings. Longest: 18.
        static let addFolder = "Add folder"
        // words: draft
        /// Where: confirm button and message of the folder panel for adding a model folder.
        static let addFolderPrompt = "Add"
        // words: draft
        static let addFolderMessage = "Choose a folder that holds models."
        // words: draft
        /// Where: quiet button on a folder row that the person added in Hypergravity. Longest: 12.
        static let forgetFolder = "Forget"
        // words: draft
        /// Where: quiet line below added folders in model settings. True: forgetting only removes
        /// the folder from Hypergravity's list and never touches files. Longest: 100.
        static let forgetFolderNote = "Forgetting a folder stops Hypergravity from looking there. Its files stay on disk."

        // words: draft
        /// Where: heading above the download destination folder in model settings. Longest: 24.
        static let newModelsGoTo = "Download folder"
        // words: draft
        /// Where: button beside the download destination folder in model settings. Longest: 12.
        static let changeFolder = "Change"
        // words: draft
        /// Where: confirm button and message of the folder panel for choosing where new models go.
        static let chooseFolderPrompt = "Choose"
        // words: draft
        static let chooseFolderMessage = "Choose where new models are saved."
        // words: draft
        /// Where: button shown beside Change only after the person chose a custom folder. Longest: 16.
        static let useDefaultFolder = "Use default"

        // words: draft
        /// Where: heading above the idle unload picker in model settings. Longest: 28.
        static let unloadAfter = "Unload unused models after"
        // words: draft
        /// Where: one sentence below the idle unload heading in model settings. Longest: 90.
        static let unloadAfterNote = "Frees memory for other apps when no session is using the model."
        // words: draft
        /// Where: option in the idle unload picker in model settings. Longest: 10.
        static func idleMinutes(_ minutes: Int) -> String { "\(CountWords.number(minutes)) min" }
        // words: draft
        static let idleNever = "Never"

        // words: draft
        /// Where: heading above the disk space setting for saved conversation state in model settings.
        /// Longest: 44.
        static let keepReadHeading = "Disk space for what models have read"
        // words: draft
        /// Where: one sentence below the disk space heading in model settings. Longest: 110.
        static let keepReadNote = "Lets a long conversation continue right away after a pause instead of being read again."
        // words: draft
        /// Where: VoiceOver label for the GB text field in model settings. Longest: 44.
        static let keepReadFieldLabel = "Disk space in gigabytes"
        // words: draft
        /// Where: unit beside the GB text field in model settings. Longest: 4.
        static let gigabytesUnit = "GB"
        // words: draft
        /// Where: options in the disk space picker in model settings. Longest: 10.
        static let keepReadOff = "Off"
        // words: draft
        static func keepReadAmount(_ gigabytes: Int) -> String { "\(CountWords.number(gigabytes)) GB" }

        // words: draft
        /// Where: heading above the choice of program that runs models in model settings. Longest: 24.
        static let runWithHeading = "Run models with"
        // words: draft
        /// Where: option in model settings for Hypergravity's built-in model runner. This is the only
        /// place in the app where the name Perigee appears. Longest: 12.
        static let runnerPerigee = "Perigee"
        // words: draft
        /// Where: one sentence below Perigee in model settings. Longest: 90.
        static let runnerPerigeeNote = "Runs models directly in Hypergravity without another app."
        // words: draft
        /// Where: option in model settings when LM Studio is installed or chosen. Longest: 14.
        static let runnerLMStudio = "LM Studio"
        // words: draft
        /// Where: one sentence below LM Studio in model settings. Longest: 90.
        static let runnerLMStudioNote = "Uses LM Studio to run models from its folder."

        // words: draft
        /// Where: heading above the LM Studio address field in model settings, shown only when
        /// LM Studio is chosen or installed. Longest: 24.
        static let lmStudioAddress = "LM Studio address"
        // words: draft
        /// Where: note below LM Studio address in model settings. Longest: 70.
        static let lmStudioAddressNote = "LM Studio can also run on another Mac on your network."
        // words: draft
        /// Where: button beside the LM Studio address field in model settings. Longest: 10.
        static let save = "Save"
    }

    // MARK: - The project page

    enum Project {
        // words: draft
        /// Where: sidebar section heading on Mac and entry row on iPhone. Longest: 20.
        static let name = "Projects"
        // words: draft
        /// Where: session menu item on Mac. Longest: 20.
        static let openProject = "Open project"
        // words: draft
        /// Where: bar button to start a session in this project. Longest: 20.
        static let newSession = "New session"

        // words: draft
        /// Where: filled main button when two or more sessions are ready to merge. Longest: 18.
        static func mergeReady(_ count: Int) -> String { "Merge \(CountWords.number(count)) ready" }
        // words: draft
        /// Where: disabled main button while queued merges run. Longest: 18.
        static let merging = "Merging"

        // words: draft
        /// Where: filled main button in a folder without Git. Longest: 16.
        static let startGit = "Start Git"
        // words: draft
        /// Where: disabled main button while Git starts in the folder. Longest: 16.
        static let startingGit = "Starting Git"
        // words: draft
        /// Where: inline confirmation title before running git init. Longest: 120.
        static func startGitTitle(_ name: String) -> String { "Start Git in \(name)?" }
        // words: draft
        /// Where: inline confirmation explanation before running git init. Longest: 120.
        static let startGitNote = "Creates an empty Git repository here. No files are changed or committed."

        // words: draft
        /// Where: section headings on the project page. Longest each: 20.
        static let toCleanUp = "To clean up"
        // words: draft
        static let running = "Running"
        // words: draft
        static let checkpoints = "Checkpoints"
        // words: draft
        static let preferences = "Settings"

        // words: draft
        /// Where: placeholder in the filter field when a project has many graph items. Longest: 40.
        static let filterPlaceholder = "Filter items"
        // words: draft
        /// Where: footer below landed items when older merges were capped. Longest: 40.
        static func moreInMain(_ count: Int, _ branch: String) -> String { "\(CountWords.number(count)) older in \(branch)" }
        // words: draft
        /// Where: clash note below a piece row in the project picture. Longest: 80.
        static func clashesWith(_ title: String, _ files: String) -> String { "Clashes with \(title): \(files)" }

        // words: draft
        /// Where: quiet action on a landed session copy row. Longest each: 16.
        static let removeCopy = "Remove copy"
        // words: draft
        static let removing = "Removing"
        // words: draft
        /// Where: quiet action on a running port or root web page on Mac. Longest: 16.
        static let openInBrowser = "Open"
        // words: draft
        /// Where: quiet action for one port when a running program listens on several. Longest: 16.
        static func openPort(_ port: Int) -> String { "Open \(port)" }
        // words: draft
        /// Where: second-press stop action on a program that did not exit. Longest each: 16.
        static let forceStop = "Force stop"
        // words: draft
        static let stopping = "Stopping"
        // words: draft
        /// Where: action in piece detail when linked to a session. Longest: 16.
        static let openSession = "Open session"

        // words: draft
        /// Where: checkpoint section action and inline label field. Longest each: 24.
        static let saveCheckpoint = "Save checkpoint"
        // words: draft
        static let saving = "Saving"
        // words: draft
        static let checkpointLabel = "Optional name"
        // words: draft
        /// Where: empty state in the checkpoints section. Longest: 90.
        static let noCheckpoints = "No checkpoints saved yet. Save one before a risky change."

        // words: draft
        /// Where: title and fallback button label in the checkpoint restore sheet. Longest each: 20.
        static let restoreTitle = "Restore files?"
        // words: draft
        static let restoreButton = "Restore files"
        // words: draft
        /// Where: restore button showing how many files are selected. Longest: 22.
        static func restoreSelected(_ count: Int) -> String {
            count == 1 ? "Restore 1 file" : "Restore \(CountWords.number(count)) files"
        }
        // words: draft
        /// Where: note shown when HEAD moved since the checkpoint was saved. Longest: 90.
        static let branchMovedNote = "Commits stay as they are. Only the selected files change."
        // words: draft
        /// Where: note shown after a checkpoint restore completes. Longest: 90.
        static let restoredNote = "Files restored. A safety checkpoint was saved first."
        // words: draft
        /// Where: note shown when restore moved new files into quarantine. Longest: 100.
        static func movedAside(_ count: Int, _ folder: String) -> String {
            count == 1 ? "Moved 1 new file to \(folder)." : "Moved \(CountWords.number(count)) new files to \(folder)."
        }

        // words: draft
        /// Where: landing-mode choices in preferences. Longest each: 24.
        static func landsByMerge(_ branch: String) -> String { "Merge into \(branch)" }
        // words: draft
        static let landsByPR = "Open pull request"
        // words: draft
        /// Where: always-allowed commands list and remove action. Longest each: 20.
        static let alwaysAllowed = "Always allowed"
        // words: draft
        static let removeAllowed = "Remove"

        // words: draft
        /// Where: iPhone fallback when the Mac helper predates project routes. Longest: 80.
        static let updateMac = "Update Hypergravity on your Mac to view projects."

        // words: draft
        /// Where: filled main button when any piece has missing lines. Longest: 20.
        static let showMissingLines = "Show missing lines"
        // words: draft
        /// Where: quiet status beside the orbit ring while scanning a project. Longest: 24.
        static let scanning = "Scanning project"
        // words: draft
        /// Where: fallback button when a project folder no longer exists. Longest: 12.
        static let back = "Back"
        // words: draft
        /// Where: section heading for root HTML files when no programs run. Longest: 16.
        static let webPages = "Pages"
        // words: draft
        /// Where: inline save button for a new checkpoint. Longest: 12.
        static let save = "Save"
        // words: draft
        /// Where: save button in the inline project checks picker. Longest: 16.
        static let saveChecks = "Save checks"
        // words: draft
        /// Where: shown when the project graph filter matches nothing. Longest: 30.
        static let noMatches = "No matching items."
        // words: draft
        /// Where: clash note when no file names were returned. Longest: 60.
        static func clashesWithTitle(_ title: String) -> String { "Clashes with \(title)" }
        // words: draft
        /// Where: running program port label without thousands separators. Longest: 16.
        static func port(_ port: Int) -> String { "port \(port)" }
        // words: draft
        /// Where: running program ports label without thousands separators. Longest: 32.
        static func ports(_ ports: String) -> String { "ports \(ports)" }
        // words: draft
        /// Where: running program process identifier label. Longest: 18.
        static func pid(_ pid: Int) -> String { "PID \(pid)" }
        // words: draft
        /// Where: quiet notice above a cached project when the Mac cannot be reached. Longest: 70.
        static let offlineNote = "Can’t reach your Mac. Showing last known state."
        // words: draft
        /// Where: timestamp below the offline notice. Longest: 40.
        static func lastUpdated(_ time: String) -> String { "Last updated \(time)" }
        // words: draft
        /// Where: VoiceOver container label for the main-branch picture.
        static func graphLabel(_ target: String, in project: String) -> String { "Work heading to \(target) in \(project)" }
        // words: draft
        /// Where: VoiceOver hint on a piece row in the main-branch picture.
        static let pieceHint = "Shows details"
        // words: draft
        /// Where: VoiceOver stage words for piece rows.
        static let stageLost = "missing lines"
        // words: draft
        static let stageCommitted = "committed"
        // words: draft
        static let stageWorking = "working"
        // words: draft
        static func stageUnclear(_ target: String) -> String { "unclear in \(target)" }
        // words: draft
        static func stageLanded(_ target: String) -> String { "in \(target)" }

        // words: draft
        /// Where: loading line while piece detail loads. Longest: 24.
        static let loadingDetails = "Loading details"
        // words: draft
        /// Where: quiet action in piece detail on Mac. Longest: 20.
        static let openTerminal = "Open Terminal"
        // words: draft
        /// Where: section heading above missing lines in piece detail. Longest: 20.
        static let missingLines = "Missing lines"
        // words: draft
        /// Where: fact labels in piece detail. Longest each: 20.
        static let branch = "Branch"
        // words: draft
        static let folder = "Folder"
        // words: draft
        static let uncommitted = "Uncommitted"
        // words: draft
        static let changes = "Changes"
        // words: draft
        /// Where: note in piece detail when a scan did not finish. Longest: 80.
        static let incompleteNote = "Scan was incomplete. Some commits or lines may be missing."
        // words: draft
        /// Where: empty state in piece detail with no commits, missing lines, or clashes. Longest: 40.
        static let noCommitsYet = "No commits yet."
        // words: draft
        /// Where: stage labels in piece detail. Longest each: 20.
        static let pieceStageLost = "Missing lines"
        // words: draft
        static let pieceStageCommitted = "Committed"
        // words: draft
        static let pieceStageWorking = "Working"
        // words: draft
        static let pieceStageUnclear = "Unclear"
        // words: draft
        static func inBranch(_ branch: String) -> String { "In \(branch)" }

        // words: draft
        /// Where: loading line while checkpoint restore previews files. Longest: 24.
        static let checkingFiles = "Checking files"
        // words: draft
        /// Where: note when restoring a checkpoint would change no files. Longest: 60.
        static let checkpointNoChanges = "Files already match this checkpoint."
        // words: draft
        /// Where: quiet button to untick all files in checkpoint restore. Longest: 18.
        static let selectNone = "Select none"
        // words: draft
        /// Where: file change descriptions in checkpoint preview. Longest each: 28.
        static let changeModified = "Restores saved version"
        // words: draft
        static let changeCreated = "Restores deleted file"
        // words: draft
        static let changeRemoved = "Moves new file aside"
        // words: draft
        /// Where: checkpoint origin labels. Longest each: 20.
        static let checkpointByHand = "Saved by you"
        // words: draft
        static let checkpointByItself = "Automatic"
        // words: draft
        static let checkpointBefore = "Before restore"
        // words: draft
        /// Where: section headings in checkpoint restore summary. Longest each: 24.
        static let restoredFilesHeading = "Restored files"
        // words: draft
        static let movedAsideHeading = "Moved aside"
        // words: draft
        /// Where: fallback shown when checkpoints route returns 404 on an older helper. Longest: 80.
        static let checkpointsUnavailableTitle = "Checkpoints unavailable"
        // words: draft
        static let checkpointsUnavailable = "Update Hypergravity on your Mac to use checkpoints."
        // words: draft
        /// Where: notice when opening another checkpoint while a restore is running. Longest: 90.
        static let restoreBusyTitle = "Restore in progress"
        // words: draft
        static let anotherRestoreRunning = "Another restore is in progress. Wait for it to finish and try again."
        // words: draft
        /// Where: Mac search panel placeholder and empty-match line when projects are included. Longest: 40.
        static let searchPlaceholder = "Search sessions or projects"
        // words: draft
        static let searchNoMatch = "No matching sessions or projects."
        // words: draft
        static let overviewTab = "Overview"
    }

    // MARK: - First start

    enum FirstStart {
        // words: draft
        /// Where: StartView and HomeScreen section 1 heading. Longest: 30.
        static let whoHeading = "Agent"
        // words: draft
        /// Where: StartView and HomeScreen section 2 heading. Longest: 12.
        static let whereHeading = "Folder"
        // words: draft
        /// Where: StartView and HomeScreen starters heading. Longest: 24.
        static let startersHeading = "Try starting with"
        // words: draft
        /// Where: StartView and HomeScreen empty message box prompt. Longest: 28.
        static let prompt = "What should the agent do?"
        // words: draft
        /// Where: StartView and HomeScreen folder picker row when choosing manually. Longest: 20.
        static let chooseFolder = "Choose folder"
        // words: draft
        /// Where: StartView and HomeScreen worker picker when no worker is ready. Longest: 12.
        static let noAgent = "No agent"

        // words: draft
        /// Where: empty Mac suggested free-model row subtitle. Longest: 60.
        static func suggestedModel(size: String, minMinutes: Int, maxMinutes: Int, on device: AgentInfo.Device = .this) -> String {
            let whereText = device == .mac ? "this Mac" : "your Mac"
            let range = minMinutes == maxMinutes ? "about \(minMinutes) min" : "about \(minMinutes) to \(maxMinutes) min"
            return "Free model on \(whereText), \(size), \(range)"
        }
        // words: draft
        /// Where: empty Mac suggested free-model row subtitle when under 1 minute. Longest: 50.
        static func suggestedModelUnderMinute(size: String, on device: AgentInfo.Device = .this) -> String {
            "Free model on \(device == .mac ? "this Mac" : "your Mac"), \(size), under 1 min"
        }
        // words: draft
        /// Where: quiet link beside the suggested free model on first start. Longest: 16.
        static let moreModels = "More models"
        // words: draft
        /// Where: fallback line when suggested models return an empty list without a helper line. Longest: 44.
        static let noSuggestedModels = "No suggested models fit this Mac."
        // words: draft
        /// Where: fallback line when suggested models return an empty list on Mac or iPhone. Longest: 44.
        static func noSuggestedModels(on device: AgentInfo.Device) -> String {
            "No suggested models fit \(device == .mac ? "this Mac" : "your Mac")."
        }
        // words: draft
        /// Where: fallback line when /api/models/suggested returns 409 without a detail message. Longest: 50.
        static let localModelsUnavailable = "Models on this Mac aren’t available yet."
        // words: draft
        /// Where: fallback line when /api/models/suggested returns 409 without a detail message on Mac or iPhone. Longest: 50.
        static func localModelsUnavailable(on device: AgentInfo.Device) -> String {
            "Models on \(device == .mac ? "this Mac" : "your Mac") aren’t available yet."
        }

        // words: draft
        /// Where: filled box button while the selected model is downloading. Longest: 20.
        static let startWhenReady = "Start when ready"
        // words: draft
        /// Where: queued start status line above the box while download runs. Longest: 56.
        static func startsWhenReady(_ model: String) -> String {
            "Starting when \(model) is ready"
        }
        // words: draft
        /// Where: queued start status line above the box while download is paused or offline. Longest: 56.
        static func waitingForDownload(_ model: String) -> String {
            "Waiting for \(model) download to resume"
        }
        // words: draft
        /// Where: error line when a queued start is cleared after a failed or canceled download. Longest: 90.
        static func notStartedDownloadFailed(_ model: String) -> String {
            "Session not started because \(model) didn’t finish downloading."
        }

        // words: draft
        /// Where: count of uncommitted changes in a suggested folder row or starter. Longest: 30.
        static func uncommittedChanges(_ count: Int) -> String {
            CountWords.number(count, "uncommitted change", "uncommitted changes")
        }
        // words: draft
        /// Where: suggested folder row subtitle on Mac, with optional uncommitted count. Longest: 60.
        static func folderSubtitle(shortPath: String, openFiles: Int?) -> String {
            guard let openFiles, openFiles > 0 else { return shortPath }
            return "\(shortPath), \(uncommittedChanges(openFiles))"
        }
        // words: draft
        /// Where: folder row while /api/workspaces/suggested is still scanning. Longest: 24.
        static let lookingForFolders = "Looking for folders"

        // words: draft
        /// Where: fallback starter labels and prompts (labels at most 46 characters).
        static func starterUncommitted(_ count: Int) -> String {
            "Continue with my \(uncommittedChanges(count))"
        }
        // words: draft
        static func starterUncommittedPrompt(_ count: Int) -> String {
            "Review my \(uncommittedChanges(count)) in this folder and help finish what is left."
        }
        // words: draft
        static let starterWebColors = "Change the colors on the main page"
        // words: draft
        static let starterWebColorsPrompt = "Suggest and apply an updated color palette on the main page."
        // words: draft
        static let starterWebPhone = "Make this page work better on a phone"
        // words: draft
        static let starterWebPhonePrompt = "Update the layout of this page so it works well on a phone screen."
        // words: draft
        static let starterWebOverview = "Explain how this site is put together"
        // words: draft
        static let starterWebOverviewPrompt = "Explain how this site is structured and where the main pages live."
        // words: draft
        static let starterChecksFail = "Explain why a check fails"
        // words: draft
        static let starterChecksFailPrompt = "Run the project checks and explain any failure you find."
        // words: draft
        static let starterChecksTests = "Add tests for the newest changes"
        // words: draft
        static let starterChecksTestsPrompt = "Add tests covering the newest changes in this project."
        // words: draft
        static let starterOverview = "Explain how this project works"
        // words: draft
        static let starterOverviewPrompt = "Explain the layout of this project and where the main files live."
        // words: draft
        static let starterEmptyWebsite = "Create a small website here"
        // words: draft
        static let starterEmptyWebsitePrompt = "Create a simple website with an index page and clean styling in this folder."
        // words: draft
        static let starterEmptyScript = "Start a Python script in this folder"
        // words: draft
        static let starterEmptyScriptPrompt = "Create a small Python script in this folder and explain how to run it."
        // words: draft
        static let starterEmptyProject = "Set up a new project here"
        // words: draft
        static let starterEmptyProjectPrompt = "Set up a starter project layout in this folder and tell me what was added."
        // words: draft
        static let starterSummarize = "Summarize the files in this folder"
        // words: draft
        static let starterSummarizePrompt = "Summarize what the files in this folder are for."
        // words: draft
        static let starterOrganize = "Clean up and organize these files"
        // words: draft
        static let starterOrganizePrompt = "Suggest a cleaner organization for the files in this folder and apply it."

        // words: draft
        /// Where: pre-prompt under Choose a folder in StartView. Longest: 80.
        static let macFoldersHint = "macOS may ask for access so Hypergravity can read and edit files there."
        // words: draft
        /// Where: pre-prompt beside Add folder in MacView Model folders. Longest: 90.
        static let macDrivesHint = "macOS may ask for drive access so Hypergravity can read projects or models there."
        // words: draft
        /// Where: pre-prompt in PairView beside the phone row. Longest: 86.
        static let macLocalNetworkHint = "macOS may ask for local network access so your iPhone can connect on Wi-Fi."
        // words: draft
        /// Where: pre-prompt on PairScreen below Scan pairing code. Longest: 50.
        static let iosCameraHint = "Your camera is only used to scan the code."
        // words: draft
        /// Where: pre-prompt on PairScreen and ScanScreen before local network prompt. Longest: 74.
        static let iosLocalNetworkHint = "iOS may ask for local network access to reach your Mac on Wi-Fi."

        // words: draft
        /// Where: PairScreen line describing what the Mac needs before scanning. Longest: 80.
        static let pairMacRequirement = "Open Hypergravity on your Mac and choose Pair a phone to show a code."
        // words: draft
        /// Where: This Mac (MacView and MacScreen) agents section heading. Longest: 14.
        static let agentsHeading = "Agents"
        // words: draft
        /// Where: This Mac empty agents note on an older helper. Longest: 64.
        static let updateMacForAgents = "Update Hypergravity on your Mac to manage agents here."
        // words: draft
        /// Where: This Mac empty agents note when a current helper returns an empty list. Longest: 48.
        static let noAgentsFound = "No agents available on your Mac."
        // words: draft
        /// Where: This Mac agents note when fetching agents fails with a non-404 error. Longest: 48.
        static let agentsLoadFailed = "Couldn’t load agents from your Mac."

        // words: draft
        /// Where: Sidebar This Mac subtitle when no model is loaded and nothing is ready. Longest: 30.
        static let noAgentOrModel = "No agent or model"
        // words: draft
        /// Where: Sidebar This Mac subtitle when one agent is ready. Longest: 30.
        static func agentReady(_ name: String) -> String { "\(name) ready" }
        // words: draft
        /// Where: Sidebar This Mac subtitle and PairView row note for ready agents. Longest: 30.
        static func agentsReady(_ count: Int) -> String { CountWords.number(count, "agent ready", "agents ready") }
        // words: draft
        /// Where: Sidebar This Mac subtitle and PairView row note for ready models. Longest: 30.
        static func modelsReady(_ count: Int) -> String { CountWords.number(count, "model ready", "models ready") }

        // words: draft
        /// Where: PairView ready-to-work row title when at least one agent or model is ready. Longest: 60.
        static let pairReadyTitle = "Ready to work"
        // words: draft
        /// Where: PairView ready-to-work row title when nothing is ready. Longest: 60.
        static let pairNotReadyTitle = "No agent or model ready"
        // words: draft
        /// Where: PairView ready-to-work row note when nothing is ready. Longest: 60.
        static let pairNotReadyNote = "Sign in to an agent or download a model on your Mac."
        // words: draft
        /// Where: StartView error line when Start is triggered with no ready agent or model. Longest: 60.
        static let noWorkerToStart = "Sign in to an agent or download a model first."
    }

    // MARK: - Agreed goal and review

    enum Agreed {
        // words: draft
        static let label = "Agreed"
        // words: draft
        static let empty = "No agreed goal yet"
        // words: draft
        static let edit = "Edit"
        // words: draft
        static let goal = "Goal"
        // words: draft
        static let decisions = "Decisions"
        // words: draft
        static let boundaries = "Boundaries"
        // words: draft
        static let failed = "Tried and failed"
        // words: draft
        static let checks = "Checks"
        // words: draft
        static let save = "Save"
        // words: draft
        static let cancel = "Cancel"
        // words: draft
        static let saving = "Saving"
        // words: draft
        static func decisionsCount(_ count: Int) -> String { CountWords.number(count, "decision", "decisions") }
        // words: draft
        static func boundariesCount(_ count: Int) -> String { CountWords.number(count, "boundary", "boundaries") }
        // words: draft
        static let goalPlaceholder = "What this work should accomplish"
        // words: draft
        static let decisionsPlaceholder = "One decision per line"
        // words: draft
        static let boundariesPlaceholder = "One boundary per line"
        // words: draft
        static let checksPlaceholder = "One check per line"
        // words: draft
        static let dismiss = "Dismiss"
        // words: draft
        static let loadLatest = "Load latest"
        // words: draft
        static let opensDetails = "Shows or hides agreed details"
        // words: draft
        static let reload = "Reload"
        // words: draft
        static let clearFailed = "Dismiss"
        // words: draft
        static let hide = "Done"
        // words: draft
        static let conflict = "Updated elsewhere. Reload to review the latest version before saving."
    }

    enum Review {
        // words: draft
        static func readFirst(first: Int, total: Int) -> String {
            "\(CountWords.number(first)) of \(CountWords.number(total)) lines to read first"
        }
        // words: draft
        static let packages = "New packages"
        // words: draft
        static let database = "Database change"
        // words: draft
        static let auth = "Sign-in change"
        // words: draft
        static let money = "Payment or billing"
        // words: draft
        static let key = "Key or secret change"
        // words: draft
        static let command = "Runs a command"
        // words: draft
        static let network = "New network address"
        // words: draft
        static let build = "Build setting"
        // words: draft
        static let agent = "Agent instruction"
        // words: draft
        static let deleted = "File removed"
        // words: draft
        static let interface = "Public interface"
        // words: draft
        static let untested = "Untested branch"
        // words: draft
        static let moved = "Moved code folded"
        // words: draft
        static func reviewWith(_ agent: String) -> String { "Review with \(agent)" }
        // words: draft
        static let reviewLocal = "Review locally"
        // words: draft
        static let reviewing = "Reviewing changes against the goal"
        // words: draft
        static let stale = "Out of date after edits"
        // words: draft
        static let reviewAgain = "Review again"
        // words: draft
        static let stop = "Stop"
        // words: draft
        static let noAgent = "No agent ready on this Mac to review these changes."
        // words: draft
        static let rounds = "Automatic fix rounds"
        // words: draft
        static let roundsNote = "Sends failed checks back to the agent up to this many times."
        // words: draft
        static let readFirstLabel = "Read first"
        // words: draft
        static func readFirstHint(_ file: String) -> String { "Opens \(file)" }
        // words: draft
        static let findPlaceholder = "Find file or changed line"
        // words: draft
        static let clear = "Clear"
        // words: draft
        static func showMore(_ count: Int) -> String { "Show \(CountWords.number(count)) more" }
        // words: draft
        static let reviewFailed = "Review failed."
        // words: draft
        static let reviewCancelled = "Review stopped."
        // words: draft
        static func reviewSheetTitle(_ agent: String) -> String { "Review with \(agent)?" }
        // words: draft
        static let reviewSheetLocalTitle = "Review locally?"
        // words: draft
        static func reviewSheetNote(_ agent: String) -> String {
            "Sends these changes to \(agent) in read-only mode to compare against the agreed goal."
        }
        // words: draft
        static let reviewSheetLocalNote = "Uses the model on your Mac in read-only mode. Nothing leaves your Mac."
        // words: draft
        static let startReview = "Review"
        // words: draft
        static func folded(_ why: String) -> String {
            switch why {
            case "moved": return moved
            case "lock": return "Lock file folded"
            case "generated": return "Generated file folded"
            case "whitespace": return "Whitespace folded"
            case "renamed": return "Renamed file folded"
            default: return why
            }
        }
        // words: draft
        static let blockedBucket = "Needs you"
        // words: draft
        static let flaggedBucket = "Read first"
        // words: draft
        static let otherBucket = "Other files"
        // words: draft
        static let fineBucket = "Reviewed and folded"
        // words: draft
        static func fineWithReason(_ reason: String) -> String { "\(Copy.Changes.isFine), \(reason)" }
        // words: draft
        static func noteOnLine(_ line: Int) -> String { "Line \(CountWords.number(line))" }
    }

    // MARK: - Merge queue, hooks, pull requests, issues, and line origin

    enum MergeQueue {
        // words: draft
        static func mergeAll(_ count: Int, branch: String = "main") -> String {
            count == 1 ? "Merge into \(branch)" : "Merge all \(CountWords.number(count))"
        }
        // words: draft
        static func confirmTitle(_ count: Int, branch: String = "main") -> String {
            count == 1 ? "Merge 1 session into \(branch)?" : "Merge \(CountWords.number(count)) sessions into \(branch)?"
        }
        // words: draft
        static func confirmNote(branch: String = "main") -> String {
            "Merges in order, runs checks, and verifies lines in \(branch)."
        }
        // words: draft
        static let autoResolve = "Ask agents to resolve clashes"
        // words: draft
        static let autoResolveNote = "Sends both versions and both goals, up to 2 rounds."
        // words: draft
        static func confirmButton(_ count: Int) -> String { "Merge \(CountWords.number(count))" }
        // words: draft
        static let heading = "Merge queue"
        // words: draft
        static func waitingFor(_ title: String) -> String { "Waiting for \(title)" }
        // words: draft
        static func resolvingClash(round: Int, of total: Int = 2) -> String {
            "Resolving clash, round \(CountWords.number(round)) of \(CountWords.number(total))"
        }
        // words: draft
        static func stackedOn(_ title: String) -> String { "Stacked on \(title)" }
        // words: draft
        static let cancel = "Cancel"
        // words: draft
        static func haltedLost(_ lines: Int, branch: String = "main") -> String {
            "Merge queue stopped because \(CountWords.lines(lines)) \(lines == 1 ? "is" : "are") missing from \(branch)."
        }
        // words: draft
        static func trashIn(hours: Int) -> String { "Moves to Trash in \(CountWords.number(hours)) h" }
        // words: draft
        static func trashedAfterDay(branch: String = "main") -> String {
            "Moved copy to Trash after 1 day in \(branch)"
        }
        // words: draft
        static let autoTrashRule = "Move verified copies to Trash"
        // words: draft
        static let stripNamesRule = "Leave agent names out of commits"
        // words: draft
        static func fetchRule(branch: String = "main") -> String {
            "Fetch \(branch) before starting or merging"
        }
        // words: draft
        static let hostAccountRule = "Account for this project"
        // words: draft
        static let changeOnMac = "Change on your Mac."
        // words: draft
        static let cancelling = "Canceling"
        // words: draft
        static let autoTrashOff = "Off"
        // words: draft
        static func autoTrashHours(_ hours: Int) -> String {
            if hours == 1 { return "1 hour" }
            if hours == 24 { return "1 day" }
            if hours % 24 == 0 { return "\(CountWords.number(hours / 24)) days" }
            return "\(CountWords.number(hours)) hours"
        }
        // words: draft
        static let ruleOn = "On"
        // words: draft
        static let ruleOff = "Off"
        // words: draft
        static let fetchRuleOn = "Fetches before starting or merging."
        // words: draft
        static let fetchRuleOff = "Uses the local branch until you fetch."
        // words: draft
        static func everythingIn(_ branch: String = "main") -> String { "Everything is in \(branch)" }
        // words: draft
        static let readyOutsideQueue = "Ready outside queue"
        // words: draft
        static func inMainTrashNote(_ branch: String = "main") -> String {
            "In \(branch), copies move to Trash after 1 day."
        }
        // words: draft
        static let autoTrashNever = "Never"
        // words: draft
        static let autoTrashDay = "1 day"
        // words: draft
        static let autoTrashWeek = "7 days"
        // words: draft
        static let revokeHooks = "Revoke trusted hooks"
        // words: draft
        static let publishProject = "Publish repository"
        // words: draft
        static let publishName = "Repository name"
        // words: draft
        static let publishPrivate = "Private"
        // words: draft
        static let publishPublic = "Public"
        // words: draft
        static let publishButton = "Publish"
        // words: draft
        static let publishing = "Publishing"
        // words: draft
        static let showMore = "Show more"
        // words: draft
        static let checkingRequests = "Checking pull requests"
        // words: draft
        static let checkingIssues = "Checking issues"
        // words: draft
        static let rulesHeading = "Settings"
        // words: draft
        static let pullRequestsHeading = "Pull requests"
        // words: draft
        static let issuesSearch = "Search issues"
        // words: draft
        static let targetBranch = "Target branch"
        // words: draft
        static let remoteCreated = "Repository published"
        // words: draft
        static func issuePrompt(number: Int, title: String) -> String {
            "Work on issue #\(number): \(title)"
        }
    }

    enum Hook {
        // words: draft
        static func runs(_ name: String, _ summary: String) -> String {
            "Hook \(name) runs `\(summary)`"
        }
        // words: draft
        static let trust = "Trust hook"
        // words: draft
        static let changed = "This hook changed since you allowed it."
        // words: draft
        static let missingHash = "This hook wasn’t allowed because its approval has no file hash. Review and trust it again."
        // words: draft
        static let show = "Show hook"
        // words: draft
        static let hide = "Hide hook"
    }

    enum PullRequest {
        // words: draft
        static func tab(_ number: Int) -> String { "PR \(number)" }
        // words: draft
        static func checksFailed(_ count: Int, number: Int) -> String {
            "\(CountWords.number(count, "check", "checks")) failed on pull request \(number)"
        }
        // words: draft
        static func unresolvedComments(_ count: Int, number: Int) -> String {
            "\(CountWords.number(count, "unresolved comment", "unresolved comments")) on pull request \(number)"
        }
        // words: draft
        static let wakeToggle = "Wake agent on failures"
        // words: draft
        static let wakeNote = "Edits and checks locally. Never pushes or replies on its own."
        // words: draft
        static let merge = "Merge pull request"
        // words: draft
        static let squash = "Squash and merge"
        // words: draft
        static let enableAutoMerge = "Enable auto-merge"
        // words: draft
        static let disableAutoMerge = "Disable auto-merge"
        // words: draft
        static let markReady = "Mark ready"
        // words: draft
        static let close = "Close"
        // words: draft
        static let reopen = "Reopen"
        // words: draft
        static let postReply = "Post reply"
        // words: draft
        static let pushUpdate = "Push update"
        // words: draft
        static func retargetTo(_ branch: String) -> String { "Retarget to \(branch)" }
        // words: draft
        static let filterMine = "Mine"
        // words: draft
        static let filterReview = "Needs review"
        // words: draft
        static let filterOpen = "All open"
        // words: draft
        static let empty = "No open pull requests"
        // words: draft
        static func openOn(_ host: String) -> String { "Open on \(host)" }
        // words: draft
        static func notSignedIn(host: String, command: String) -> String {
            "Not signed in to \(host). Run `\(command)` in Terminal."
        }
        // words: draft
        static let draftLabel = "Suggested text, edit before sending"
        // words: draft
        static let heading = "Pull requests"
        // words: draft
        static let checking = "Checking pull requests"
        // words: draft
        static let showMore = "Show more"
        // words: draft
        static func commentsHeading(_ unresolved: Int) -> String {
            unresolved > 0 ? "Comments, \(CountWords.number(unresolved)) unresolved" : "Comments"
        }
        // words: draft
        static let replyPlaceholder = "Write a reply"
        // words: draft
        static let posting = "Posting"
        // words: draft
        static let localEditsOnly = "Local edits only until you push."
        // words: draft
        static func watchRoundsReached(_ round: Int) -> String {
            "Stopped after \(CountWords.number(round, "round", "rounds"))."
        }
        // words: draft
        static let resolved = "Resolved"
        static let outdated = "Earlier version" // words: draft
        // words: draft
        static let drafting = "Drafting"
        // words: draft
        static let draftText = "Draft text"
        // words: draft
        static let gitOptions = "Git options"
        // words: draft
        static let autoMergeOn = "Auto-merge on"
        // words: draft
        static let autoMergeOff = "Auto-merge off"
        // words: draft
        static let reviewers = "Reviewers"
        // words: draft
        static func confirmMerge(_ number: Int, sha: String?) -> String {
            if let sha, !sha.isEmpty { return "Merge pull request \(number) at \(sha)?" }
            return "Merge pull request \(number)?"
        }
        // words: draft
        static func confirmSquash(_ number: Int, sha: String?) -> String {
            if let sha, !sha.isEmpty { return "Squash and merge pull request \(number) at \(sha)?" }
            return "Squash and merge pull request \(number)?"
        }
        // words: draft
        static func confirmClose(_ number: Int) -> String {
            "Close pull request \(number)?"
        }
        // words: draft
        static let confirmNote = "This runs on the remote host right away."
        // words: draft
        static let noDetails = "Update Hypergravity on your Mac to use pull request actions."
        // words: draft
        static let noPullRequest = "No pull request"
        // words: draft
        static let loading = "Checking pull request"
        // words: draft
        static let checksHeading = "Checks"
        // words: draft
        static let noChecks = "No checks reported"
        // words: draft
        static let allChecksPassed = "All checks passed"
        // words: draft
        static let checksRunning = "Checks running"
        // words: draft
        static let commentsHeading = "Comments"
        // words: draft
        static func commentsUnresolved(_ count: Int) -> String {
            "Comments, \(CountWords.number(count)) unresolved"
        }
        // words: draft
        static let noComments = "No comments"
        // words: draft
        static func intoBranch(_ branch: String) -> String { "Into \(branch)" }
        // words: draft
        static let watchLimit = "Stopped after 3 rounds."
        // words: draft
        static let fallbackTab = "PR"
    }

    enum Issues {
        // words: draft
        static let heading = "Issues"
        // words: draft
        static let empty = "No open issues"
        // words: draft
        static let startSession = "Start session"
        // words: draft
        static let taintedNote = "This session read outside text. Commands and sends ask first."
        // words: draft
        static let searchPrompt = "Search issues"
        // words: draft
        static let checking = "Checking issues"
        // words: draft
        static let starting = "Starting"
    }

    enum WhyLine {
        // words: draft
        static let menuItem = "Why is this line here?"
        // words: draft
        static let heading = "Why is this line here?"
        // words: draft
        static let checking = "Checking history"
        // words: draft
        static let missing = "Not committed yet"
        // words: draft
        static let openMessage = "Open message"
        // words: draft
        static let commit = "Commit"
        // words: draft
        static let earlierHistory = "Earlier history"
        // words: draft
        static let heldBackNote = "Request text is hidden."
        // words: draft
        static let timedOut = "Still reading history. Try again in a moment."
        // words: draft
        static let cancel = "Cancel"
        // words: draft
        static func outside(author: String?, date: String?) -> String {
            if let author, !author.isEmpty, let date, !date.isEmpty {
                return "Committed by \(author) on \(date), outside Hypergravity"
            }
            if let author, !author.isEmpty {
                return "Committed by \(author), outside Hypergravity"
            }
            if let date, !date.isEmpty {
                return "Committed on \(date), outside Hypergravity"
            }
            return "Committed outside Hypergravity"
        }
    }

    // MARK: - Web, tools, and skills

    enum Tools {
        // words: draft
        /// Where: row under models on This Mac / Your Mac, and the Tools page title. Longest: 12.
        static let title = "Tools"
        // words: draft
        /// Where: back button on Mac Tools page. Longest: 16.
        static let back = "This Mac"
        // words: draft
        /// Where: search field prompt and VoiceOver label on Tools. Longest: 30.
        static let searchPlaceholder = "Search servers and skills"
        // words: draft
        static let searchLabel = "Search servers and skills"
        // words: draft
        /// Where: shown when search matches no servers or skills. Longest: 36.
        static let noMatch = "No matching servers or skills"
        // words: draft
        /// Where: filled primary button on Tools. Longest: 16.
        static let addServer = "Add server"
        // words: draft
        /// Where: filled button when the helper cannot be reached. Longest: 14.
        static let tryAgain = "Try again"

        // words: draft
        /// Where: Web section heading and toggle title. Longest: 28.
        static let webHeading = "Web"
        // words: draft
        static let webTitle = "Web search and reading"
        // words: draft
        /// Where: explanation below the Web switch on Mac and iPhone. Longest: 120.
        static let webNote = "Off until turned on. Models on this Mac send only your search words or exact URLs. Ask mode stays read-only."
        // words: draft
        static let webNotePhone = "Off until turned on. Only search words or exact URLs leave your Mac."
        // words: draft
        /// Where: Web provider and domain configuration rows. Longest: 24 each.
        static let provider = "Provider"
        // words: draft
        static let providerDuckDuckGo = "DuckDuckGo"
        // words: draft
        static let providerCustom = "Custom"
        // words: draft
        static let providerChange = "Change"
        // words: draft
        static let allowedDomains = "Allowed domains"
        // words: draft
        static let allowedDomainsEmpty = "None yet"
        // words: draft
        static let allowedDomainsEdit = "Edit"
        // words: draft
        static let blockedDomains = "Blocked domains"
        // words: draft
        /// Where: warning when editing a custom web search address with a new origin. Longest: 60.
        static let originChangeWarning = "Changing this address deletes the saved key."

        // words: draft
        /// Where: MCP servers section heading and empty state. Longest: 36.
        static let serversHeading = "MCP servers"
        // words: draft
        static let serversEmpty = "No MCP servers added yet"
        // words: draft
        /// Where: trailing summary counts beside MCP servers heading. Longest: 24 each.
        static func serversActive(_ count: Int) -> String { "\(CountWords.number(count)) active" }
        // words: draft
        static func serversNeedSignIn(_ count: Int) -> String {
            "\(CountWords.number(count)) \(count == 1 ? "needs" : "need") sign-in"
        }

        // words: draft
        /// Where: MCP server status labels. Longest: 24 each.
        static let stateReady = "Ready"
        // words: draft
        static let stateConnecting = "Connecting"
        // words: draft
        static let stateSigningIn = "Waiting for sign-in"
        // words: draft
        static let stateSignInNeeded = "Sign-in needed"
        // words: draft
        static let stateOff = "Off"
        // words: draft
        static let stateStopped = "Stopped"
        // words: draft
        static let stateFailed = "Failed"
        // words: draft
        static let stateTooManyTools = "Too many tools"

        // words: draft
        /// Where: warning shown before saving a local command MCP server. Longest: 110.
        static let stdioWarning = "This command runs on your Mac with your account. It does not receive your Hypergravity pairing key."
        // words: draft
        /// Where: note beside a tool whose server marks it read-only. Longest: 32.
        static let claimsReadOnly = "Server claims read-only"
        // words: draft
        /// Where: warning on a tool whose schema changed after approval. Longest: 80.
        static let schemaChanged = "This tool changed since you allowed it. Review before allowing again."
        // words: draft
        /// Where: notice on a server exposing more than 64 tools. Longest: 90.
        static func tooManyTools(_ count: Int) -> String {
            "This server lists \(CountWords.number(count)) tools. Choose up to 64 to save conversation length."
        }
        // words: draft
        /// Where: agent coverage line on server detail. Longest: 30.
        static func agentCoverage(_ count: Int, of total: Int = 4) -> String {
            "Used by \(CountWords.number(count)) of \(CountWords.number(total)) agents"
        }

        // words: draft
        /// Where: buttons and trust segments on server detail. Longest: 16 each.
        static let signIn = "Sign in"
        // words: draft
        static let signInFailed = "Sign-in failed"
        // words: draft
        static let cancel = "Cancel"
        // words: draft
        static let save = "Save"
        // words: draft
        static let add = "Add"
        // words: draft
        static let stop = "Stop"
        // words: draft
        static let retry = "Retry"
        // words: draft
        static let remove = "Remove"
        // words: draft
        static let trustAsk = "Ask"
        // words: draft
        static let trustAllow = "Allow"
        // words: draft
        static let trustBlocked = "Block"

        // words: draft
        /// Where: confirmation before removing an MCP server. Longest: 100.
        static func removeServerTitle(_ name: String) -> String { "Remove \(name) server?" }
        // words: draft
        static let removeServerNote = "Stops its connection and deletes saved keys. Existing sessions keep their history."

        // words: draft
        /// Where: Skills section heading, empty state, actions, and overflow links.
        static let skillsHeading = "Skills"
        // words: draft
        static let skillsEmpty = "No skills found. Add a folder or place a SKILL.md in a project."
        // words: draft
        static let addFolder = "Add folder"
        // words: draft
        static let forgetFolder = "Forget"
        // words: draft
        static let enable = "Enable"
        // words: draft
        static let hide = "Hide"
        // words: draft
        static let revealInFinder = "Reveal in Finder"
        // words: draft
        static func showAll(_ count: Int) -> String { "Show all \(CountWords.number(count))" }
        // words: draft
        static let showFewer = "Show fewer"

        // words: draft
        /// Where: skill detail capability cues and warnings.
        static let cueCommands = "Mentions commands"
        // words: draft
        static let cueNetwork = "Mentions network"
        // words: draft
        static let cueOutsideFiles = "Mentions outside files"
        // words: draft
        static let skillUnseenWarning = "This skill contains invisible characters. Review before enabling."
        // words: draft
        static let skillShadowed = "Hidden by a project skill with the same name."

        // words: draft
        /// Where: scanning state and phone-only boundary note. Longest: 40 each.
        static let looking = "Checking servers and skills"
        // words: draft
        static let finishOnMac = "Finish on your Mac."

        // words: draft
        /// Where: approval lines for web searches, web reads, and MCP tools.
        static func approveSearch(_ query: String) -> String { "Waiting to search the web for “\(query)”" }
        // words: draft
        static func approveFetch(_ place: String) -> String { "Waiting to read \(place)" }
        // words: draft
        static func approveTool(_ tool: String, on server: String) -> String { "Waiting to run `\(tool)` on \(server)" }

        // words: draft
        /// Where: session taint banner and external-agent note. Longest: 110.
        static func outsideReadNotice(_ first: String, moreCount: Int = 0) -> String {
            if moreCount <= 0 {
                return "Read outside text from \(first). Commands and sends ask first, even in Auto."
            }
            return "Read outside text from \(first) and \(CountWords.number(moreCount)) more. Commands and sends ask first, even in Auto."
        }
        // words: draft
        static let outsideReadExternalNote = "Commands already started by this agent may finish."

        // words: draft
        /// Where: Reset care button and confirmation on a tainted session.
        static let resetCare = "Restore mode"
        // words: draft
        static let resetCareTitle = "Restore session mode?"
        // words: draft
        static let resetCareNote = "Commands and sends follow your session mode again."

        // words: draft
        /// Where: errors for disabled web access, older helpers, and failed servers.
        static let webDisabled = "Web access is turned off. Turn it on under This Mac, Tools."
        // words: draft
        static let updateMac = "Update Hypergravity on your Mac to manage web access, MCP servers, and skills."
        // words: draft
        static func serverFailed(_ name: String) -> String { "\(name) couldn’t start. Other servers still work." }

        // words: draft
        /// Where: Mac Tools forms, detail rows, and inline notes.
        static let serverName = "Name"
        // words: draft
        static let serverNamePlaceholder = "Linear"
        // words: draft
        static let transport = "Connection"
        // words: draft
        static let transportHTTP = "Remote address"
        // words: draft
        static let transportStdio = "Local command"
        // words: draft
        static let serverURL = "Address"
        // words: draft
        static let serverURLPlaceholder = "https://mcp.example.com/mcp"
        // words: draft
        static let serverCommand = "Command"
        // words: draft
        static let serverCommandPlaceholder = "npx"
        // words: draft
        static let serverArgs = "Arguments"
        // words: draft
        static let serverArgsPlaceholder = "-y server-package"
        // words: draft
        static let serverEnvKeys = "Environment variables"
        // words: draft
        static let serverEnvKeysPlaceholder = "One name per line"
        // words: draft
        static let serverAuth = "Sign-in"
        // words: draft
        static let authNone = "None"
        // words: draft
        static let authOAuth = "OAuth"
        // words: draft
        static let authHeader = "Header key"
        // words: draft
        static let authEnv = "Environment key"
        // words: draft
        static let serverHeaderName = "Header name"
        // words: draft
        static let serverHeaderPlaceholder = "Authorization"
        // words: draft
        static let serverScope = "Scope"
        // words: draft
        static let scopeGlobal = "Global"
        // words: draft
        static let scopeProject = "Project"
        // words: draft
        static let serverProject = "Project folder"
        // words: draft
        static let serverProjectPlaceholder = "/path/to/project"
        // words: draft
        static let chooseFolder = "Choose"
        // words: draft
        static let serverTimeout = "Timeout (seconds)"
        // words: draft
        static let customURL = "Search address"
        // words: draft
        static let customURLPlaceholder = "https://search.example.com/query"
        // words: draft
        static let allowedDomainsPlaceholder = "docs.rs, github.com"
        // words: draft
        static let blockedDomainsPlaceholder = "One domain per line"
        // words: draft
        static let webKeyLabel = "API key"
        // words: draft
        static let webKeyPlaceholder = "Paste key"
        // words: draft
        static let clearKey = "Clear key"
        // words: draft
        static let secretHeading = "Sign-in"
        // words: draft
        static let secretSaved = "Saved"
        // words: draft
        static let secretNotSet = "Not set"
        // words: draft
        static let secretValuePlaceholder = "Paste value"
        // words: draft
        static let envKeyName = "Variable name"
        // words: draft
        static let envKeyPlaceholder = "API_TOKEN"
        // words: draft
        static let processHeading = "Running process"
        // words: draft
        static let toolsListHeading = "Tools"
        // words: draft
        static let noToolsYet = "No tools reported yet"
        // words: draft
        static let scriptsHeading = "Scripts"
        // words: draft
        static let allowedToolsHeading = "Allowed tools"
        // words: draft
        static let previewHeading = "SKILL.md"
        // words: draft
        static let detailsHeading = "Details"
        // words: draft
        static let cuesHeading = "Capabilities"
        // words: draft
        static let skillFoldersHeading = "Skill folders"
        // words: draft
        static let forgetFolderTitle = "Forget this folder?"
        // words: draft
        static let forgetFolderNote = "Hypergravity stops looking here. Files on disk stay untouched."
        // words: draft
        static let done = "Done"
        // words: draft
        static let clear = "Clear"
        // words: draft
        static let missingServer = "This server is no longer available."
        // words: draft
        static let missingSkill = "This skill is no longer available."
        // words: draft
        static let invalidURL = "Enter an HTTPS address, or an HTTP address on localhost."
        // words: draft
        static let nameRequired = "Enter a name."
        // words: draft
        static let commandRequired = "Enter a command."
        // words: draft
        static let projectRequired = "Choose a project folder."
        // words: draft
        static let invalidTimeout = "Enter a timeout from 5 to 120 seconds."
        // words: draft
        static let envKeyRequired = "Enter a variable name."
        // words: draft
        static let headerNameRequired = "Enter a header name."
        // words: draft
        static let requestTimedOut = "Request timed out. Try again."
        // words: draft
        static let webSaving = "Web settings are still saving. Try again in a moment."
        // words: draft
        static let tooManyToolsCapped = "This server lists more than 64 tools. Only the first 64 are loaded here."
    }

    // MARK: - Limits, hand-over, guards, races, and split work

    enum Workers {
        // words: draft
        static let heading = "Agents and limits"
        // words: draft
        static let aheadOfPace = "Running ahead of pace"
        // words: draft
        static let roomForLongWork = "Room for long work"
        // words: draft
        static let paceTight = "Usage pace is tight"
        // words: draft
        static let noFinishedSessions = "No finished sessions yet"
        // words: draft
        static let deletedSession = "Deleted session"
        // words: draft
        static let usageHeading = "Usage, last 7 days"
        // words: draft
        static let noUsageRecorded = "No usage recorded in the last 7 days"
        // words: draft
        static let noCostReported = "Doesn’t report cost"
        // words: draft
        static let checkingStatus = "Checking status"
        // words: draft
        static let loadingUsage = "Loading usage"
        // words: draft
        static let autoHandOver = "Hand over automatically when a limit is reached"
        // words: draft
        static let suggestLocal = "Suggest a model on this Mac when a limit is low"
        // words: draft
        static let changeDefaultsOnMac = "Change defaults on your Mac."
        // words: draft
        static let stopGuards = "Stop guards"
        // words: draft
        static let noSnapshotNote = "No checkpoint for this folder. Check changed files before continuing."
        // words: draft
        static let cleanHandOver = "Clean handover"
        // words: draft
        static let startRace = "Start race"
        // words: draft
        static let copyRemoved = "Copy removed"
        // words: draft
        static let removeOtherCopy = "Remove other copy"
        // words: draft
        static let raceNeedsGit = "Races require a Git project so each agent works in its own copy."
        // words: draft
        static let splitPlan = "Split plan"
        // words: draft
        static let splitNeedsGit = "Split plans require a Git project."
        // words: draft
        static let mergeIntoMain = "Merge into main"
        // words: draft
        static func keepRace(_ agent: String) -> String { "Keep \(agent)" }
        // words: draft
        static func startParts(_ count: Int) -> String {
            count == 1 ? "Start 1 part" : "Start \(CountWords.number(count)) parts" // words: draft
        }
        // words: draft
        static func mergeInto(_ branch: String) -> String { "Merge into \(branch)" }
        // words: draft
        static func handingOver(to agent: String, step: String?) -> String {
            let place = step.flatMap { $0.isEmpty ? nil : " at \($0)" } ?? ""
            return "Handing over to \(agent)\(place)" // words: draft
        }
        // words: draft
        static func handOverFailed(_ agent: String) -> String {
            "Couldn’t hand over to \(agent). Files are unchanged. Try again or pick another agent." // words: draft
        }
        // words: draft
        static func remainingUsage(percent: Int, span: String, reset: String?) -> String {
            let base = "\(CountWords.number(percent))% of \(span) left"
            guard let reset, !reset.isEmpty else { return base }
            return "\(base), resets \(reset)" // words: draft
        }
        // words: draft
        static func guardsSummary(sameError: Int, noProgress: Int, minFreeGB: Double) -> String {
            let free = MemoryWords.number(minFreeGB)
            return "Same error \(CountWords.number(sameError)) times, \(CountWords.number(noProgress)) turns without progress, emptied file, under \(free) GB free" // words: draft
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
            let core = "\(CountWords.number(landed)) of \(CountWords.number(sessions)) reached main"
            var parts: [String] = []
            if let project, !project.isEmpty {
                parts.append("In \(project), \(core)")
            } else {
                parts.append(core)
            }
            if let medianMinutes {
                parts.append("\(Int(max(0, medianMinutes).rounded())) min median")
            }
            if let medianRounds {
                let count = Int(max(0, medianRounds).rounded())
                parts.append(CountWords.number(count, "round", "rounds"))
            }
            return parts.joined(separator: ", ")
        }
        // words: draft
        static func localCost(read: String) -> String { "\(read), $0" }
        // words: draft
        static func apiCost(read: String, cachePercent: Int?, usd: String?) -> String {
            var parts = ["\(read) read"]
            if let cachePercent, cachePercent > 0 { parts.append("\(cachePercent)% cached") }
            if let usd { parts.append("about \(usd) if billed by API") }
            return parts.joined(separator: ", ")
        }
        // words: draft
        static let raceHeading = "Race"
        // words: draft
        static let splitPlanHeading = "Split plan"
        // words: draft
        static let recommended = "Recommended"
        // words: draft
        static let kept = "Kept"
        // words: draft
        static let removeLoserTitle = "Remove the other copy?"
        // words: draft
        static let removeLoserNote = "Moves the other copy to Trash and archives its session. Race results stay saved."
        // words: draft
        static let removeLoserConfirm = "Remove copy"
        // words: draft
        static let racesUnavailable = "Update Hypergravity on your Mac to use races."
        // words: draft
        static let groupsUnavailable = "Update Hypergravity on your Mac to use split plans."
        // words: draft
        static let runsUnavailable = "Update Hypergravity on your Mac to see session history."
        // words: draft
        static let updateMacForWorkers = "Update Hypergravity on your Mac to see pacing, records, and usage."
        // words: draft
        static let viewSessions = "Sessions"
        // words: draft
        static let viewGroup = "View plan"
        // words: draft
        static let viewRace = "View race"
        // words: draft
        static let loadingRace = "Loading race"
        // words: draft
        static let loadingGroup = "Loading plan"
        // words: draft
        static let draftingParts = "Drafting parts"
        // words: draft
        static let startingRace = "Starting 2 copies"
        // words: draft
        static let removingCopy = "Removing copy"
        // words: draft
        static let racePromptPlaceholder = "Describe the task for both agents"
        // words: draft
        static let raceNeedTwoAgents = "Choose 2 ready agents to compare."
        // words: draft
        static let racePromptRequired = "Enter a task before starting."
        // words: draft
        static let raceFirstAgent = "First agent"
        // words: draft
        static let raceSecondAgent = "Second agent"
        // words: draft
        static let touchesLabel = "Touches"
        // words: draft
        static let afterLabel = "After"
        // words: draft
        static let agentLabel = "Agent"
        // words: draft
        static let readOnlyOn = "On"
        // words: draft
        static let readOnlyOff = "Off"
        // words: draft
        static let cancel = "Cancel"
        // words: draft
        static let done = "Done"
        // words: draft
        static let tryAgain = "Try again"
        // words: draft
        static let close = "Close"
        // words: draft
        static let showMore = "Show more"
        // words: draft
        static func planTitle(_ title: String, parts: Int) -> String {
            parts > 1 ? "\(title) (\(CountWords.number(parts)) parts)" : title
        }
        // words: draft
        static func partProgress(_ part: Int, of total: Int) -> String {
            guard part > 0, total > 0 else { return "" }
            return "Part \(CountWords.number(part)) of \(CountWords.number(total))"
        }
        // words: draft
        static func groupWaitsFor(_ title: String) -> String { "Waiting for \(title)" }
        // words: draft
        static func stageLabel(_ stage: String) -> String {
            switch stage {
            case "draft": return "Draft"
            case "waiting": return "Waiting"
            case "starting": return "Starting"
            case "working": return "Working"
            case "landing": return "Merging"
            case "ready": return "Ready"
            case "needs_you": return "Needs you"
            case "failed": return "Failed"
            case "blocked": return "Needs you"
            case "done": return "Done"
            case "merged": return "Merged" // words: draft
            case "landed": return "In main"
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

    // MARK: - Speaking and listening

    enum Speaking {
        static let nothingToRead = "Nothing to read aloud yet." // words: draft
        static let readAloudHint = "Reads the last answer aloud" // words: draft
        static let readSummaryHint = "Reads a summary of these changes aloud" // words: draft
        static let micMode = "Microphone mode" // words: draft
        static let firstMessage = "First message" // words: draft
        static let morningReport = "Morning report" // words: draft
        // words: draft
        /// Where: mic button label. Longest: 16.
        static let dictate = "Dictate"
        // words: draft
        /// Where: VoiceOver hint and tooltip on the mic button. Longest: 48.
        static let holdHint = "Hold to speak, or tap to start and stop"
        // words: draft
        /// Where: mic mode picker options. Longest: 26 each.
        static let modeDictate = "Dictate on this device"
        // words: draft
        static let modeRecordAudio = "Record audio"
        // words: draft
        /// Where: inline status while listening or preparing speech packs. Longest: 36 each.
        static let listening = "Listening"
        // words: draft
        static let listeningWithDictionary = "Listening, project dictionary active"
        // words: draft
        static let listeningForAnswer = "Listening for your answer"
        // words: draft
        static let confirming = "Confirming"
        // words: draft
        static let preparingSpeech = "Preparing speech recognition"
        // words: draft
        static let preparingVoice = "Preparing voice"
        // words: draft
        static let recordingAudio = "Recording audio"
        // words: draft
        static let stop = "Stop"
        // words: draft
        static let releaseHint = "Release to finish"
        // words: draft
        /// Where: quiet note on an attached audio clip pill. Longest: 48.
        static let clip = "Audio clip" // words: draft
        static let audioClipNote = "Audio clip, leaves this device when sent"
        // words: draft
        /// Where: error lines for audio size, duration, frame cap, and model support. Longest: 80 each.
        static let audioTooLarge = "This audio clip is over the 4 MB limit. Shorten it and try again."
        // words: draft
        static let audioTooLong = "This audio clip is over 5 minutes. Shorten it and try again."
        // words: draft
        static let messageTooLarge = "This message is over the 12 MB limit. Remove an image or shorten the clip."
        // words: draft
        static let audioUnsupported = "This model doesn’t support audio. Choose another model or dictate instead."
        // words: draft
        /// Where: error line when a dictation language pack is not installed locally. Longest: 80.
        static func missingLanguage(_ language: String) -> String {
            "Speech recognition for \(language) isn’t installed."
        }
        // words: draft
        /// Where: recovery buttons beside dictation errors. Longest: 20 each.
        static let downloadLanguage = "Download language"
        // words: draft
        static let openSettings = "Open Settings"
        // words: draft
        /// Where: inline undo button after filler cleanup and dictionary formatting. Longest: 16.
        static let undoCleanup = "Undo cleanup"
        // words: draft
        /// Where: pre-prompt note before microphone permission request. Longest: 90.
        static let micPermissionNote = "Microphone audio stays on this device unless you record a clip to send."
        // words: draft
        /// Where: errors when permissions or speech engines are unavailable. Longest: 70 each.
        static let micDenied = "Microphone access is off in Settings. Turn it on to speak."
        // words: draft
        static let speechDenied = "Speech recognition is off in Settings. Turn it on to dictate."
        // words: draft
        static let micUnavailable = "Speech recognition isn’t available on this device."
        // words: draft
        static let recordingFailed = "Couldn’t record audio. No clip was attached."
        // words: draft
        static let dictationFailed = "Couldn’t recognize speech. Your draft is unchanged."
        // words: draft
        static let noVoiceAvailable = "No system voice is available to read this aloud."
        // words: draft
        /// Where: read-aloud controls. Longest: 16 each.
        static let readAloud = "Read aloud"
        // words: draft
        static let readSummary = "Read summary"
        // words: draft
        static let stopReading = "Stop reading"
        // words: draft
        static let readingAloud = "Reading aloud"
        // words: draft
        /// Where: disabled composer note on an imported iPhone session. Longest: 70.
        static let importedPhoneNote = "Copied from your iPhone. Choose an agent to continue here."
        // words: draft
        /// Where: VoiceOver label and hint for removing an attached audio clip.
        static let removeClip = "Remove audio clip"
        // words: draft
        static let removeClipHint = "Deletes the attached audio clip"
    }

    // MARK: - Terminal, actions, setup, and disk space

    enum Terminal {
        // words: draft
        static let title = "Terminal"
        // words: draft
        static let newTab = "New terminal"
        // words: draft
        static let close = "Close"
        // words: draft
        static let askAbout = "Ask about this"
        // words: draft
        static let opening = "Opening shell"
        // words: draft
        static let loadingSaved = "Loading saved output"
        // words: draft
        static let previousOutput = "Previous output, shell ended"
        // words: draft
        static let startShell = "Start shell"
        // words: draft
        static let endShellAsk = "End running shell?"
        // words: draft
        static let empty = "No terminals yet"
        // words: draft
        static let disconnected = "Disconnected"
        // words: draft
        static let closing = "Closing"
        // words: draft
        static let preparingExcerpt = "Preparing excerpt"
        // words: draft
        static let connecting = "Connecting"
        // words: draft
        static let phoneOff = "Terminal access is off for this iPhone. Allow it on your Mac under Settings, Connection, Phones."
        // words: draft
        static let allowPhone = "Allow terminal"
        // words: draft
        static let allowPhoneNote = "Gives this phone full shell access on your Mac. Turn off anytime to disconnect."
        // words: draft
        static let updateMac = "Update Hypergravity on your Mac to use the terminal."
        // words: draft
        static let closeTab = "Close tab"
        // words: draft
        static let endShell = "End shell"
        // words: draft
        static let resize = "Resize terminal"
        // words: draft
        static let askShort = "Ask"
        // words: draft
        static let openTermNote = "Open terminal"
        // words: draft
        static let sessionMenu = "Session actions"
        // words: draft
        static let phoneNeedsFullAccess = "Requires full access on this phone."
        // words: draft
        static let phoneNotPaired = "That phone isn’t paired anymore."
        // words: draft
        static let couldNotTurnOff = "Couldn’t turn off terminal access for this phone. Try again."
        // words: draft
        static let notConnected = "Not connected"
        // words: draft
        static func lastSeen(_ time: String) -> String { "Last seen \(time)" }
    }

    enum Actions {
        // words: draft
        static let title = "Actions"
        // words: draft
        static let fromT3 = "From t3.json"
        // words: draft
        static let suggested = "Suggested"
        // words: draft
        static let empty = "No actions yet. Add t3.json or use suggestions."
        // words: draft
        static let run = "Run"
        // words: draft
        static let stop = "Stop"
        // words: draft
        static let open = "Open"
        // words: draft
        static let add = "Add"
        // words: draft
        static let addTitle = "Add action"
        // words: draft
        static let addSave = "Save action"
        // words: draft
        static let addNote = "Saves to t3.json. Asks before first run."
        // words: draft
        static func trustAsk(_ name: String) -> String { "Allow “\(name)” to run on your Mac?" }
        // words: draft
        static let trustNote = "Runs this exact command in the project folder. Asks again if t3.json changes."
        // words: draft
        static let trustRun = "Allow and run"
        // words: draft
        static let needsApproval = "Needs approval"
        // words: draft
        static let starting = "Starting"
        // words: draft
        static let stopping = "Stopping"
        // words: draft
        static let saving = "Saving"
        // words: draft
        static let showAll = "Show all"
        // words: draft
        static let runsOnNewCopy = "runs on new copy"
        // words: draft
        static let searchPlaceholder = "Search actions"
        // words: draft
        static let noMatches = "No matching actions"
        // words: draft
        static func running(_ age: String) -> String { "running \(age)" }
        // words: draft
        static let commandLabel = "Command"
        // words: draft
        static let previewURLLabel = "Preview URL"
        // words: draft
        static func exited(code: Int) -> String { "Action exited with code \(code)." }

        // words: draft
        static let nameField = "Name"
        // words: draft
        static let commandField = "Command"
        // words: draft
        static let previewURLField = "Preview URL"
        // words: draft
        static let previewURLPlaceholder = "http://localhost:5173"
        // words: draft
        static let runOnCreate = "Run on new copy"
        // words: draft
        static let runAsync = "Run in background"
        // words: draft
        static let stopOnSettle = "Stop when merged"
        // words: draft
        static let runOnSettle = "Run when merged"
        // words: draft
        static let nameRequired = "Enter a name for this action."
        // words: draft
        static let commandRequired = "Enter a command to run."
        // words: draft
        static let invalidPreviewURL = "Preview URL must start with http:// or https://."
        // words: draft
        static let notConnected = "Hypergravity isn’t connected right now."
        // words: draft
        static let badT3JSON = "Couldn’t read t3.json. Fix it before adding an action."
        // words: draft
        static let cancel = "Cancel"
    }

    enum Setup {
        // words: draft
        static func running(_ step: String) -> String { "Setting up copy, running \(step)" }
        // words: draft
        static func failed(_ why: String) -> String { "Setup failed: \(why). Copy is ready." }
        // words: draft
        static let openOutput = "Open output"
        // words: draft
        static let open = "Open"
        // words: draft
        static let retry = "Retry"
        // words: draft
        static let dismiss = "Dismiss"
        // words: draft
        static let stop = "Stop"
    }

    enum Space {
        // words: draft
        static let title = "Disk space"
        // words: draft
        static let clearCaches = "Clear caches"
        // words: draft
        static func summary(_ count: Int, _ size: String) -> String {
            count == 1 ? "1 copy uses \(size)" : "\(CountWords.number(count)) copies use \(size)"
        }
        // words: draft
        static func clearable(_ size: String) -> String {
            "\(size) in package and build folders, work stays safe"
        }
        // words: draft
        static func clearAsk(_ size: String, _ count: Int) -> String {
            count == 1 ? "Clear \(size) from 1 copy?" : "Clear \(size) from \(CountWords.number(count)) copies?"
        }
        // words: draft
        static let clearNote = "Removes only reinstallable package and build folders. Uncommitted changes stay untouched."
        // words: draft
        static let empty = "No extra copies on disk"
        // words: draft
        static func andMore(_ count: Int) -> String { "and \(CountWords.number(count)) more" }
        // words: draft
        static let measuring = "Measuring copies"
        // words: draft
        static let clearing = "Clearing caches"
        // words: draft
        static let reinstallNote = "Packages must be reinstalled when a copy is reopened."
    }

    // MARK: - Places, device rights, and guest links

    enum Places {
        // words: draft
        static let title = "Places"
        // words: draft
        static let addPlace = "Add place"
        // words: draft
        static let computersHeading = "Computers"
        // words: draft
        static let pairedDevicesHeading = "Paired devices"
        // words: draft
        static let thisDeviceHeading = "This device"
        // words: draft
        static let guestLinksHeading = "Guest links"
        // words: draft
        static let pairDevice = "Pair device"
        // words: draft
        static let emptyComputers = "Pair another Mac or add an SSH computer."
        // words: draft
        static let thisMac = "This Mac"
        // words: draft
        static func local(on device: AgentInfo.Device = .this) -> String {
            device == .mac ? "This Mac" : "Your Mac"
        }
        // words: draft
        static let pairedMac = "Paired Mac"
        // words: draft
        static let ssh = "SSH"
        // words: draft
        static let computer = "Computer"
        // words: draft
        static let checkingComputer = "Checking computer"
        // words: draft
        static let helperMissing = "Hypergravity not installed"
        // words: draft
        static let offline = "Offline"
        // words: draft
        static let needsRemoval = "Needs removal"
        // words: draft
        static let installHelper = "Install Hypergravity"
        // words: draft
        static let removeHelper = "Remove Hypergravity"
        // words: draft
        static let checkAgain = "Check again"
        // words: draft
        static let forgetPlace = "Forget place"
        // words: draft
        static let sshTrustNote = "Uses your SSH config, SSH agent, and host keys. Hypergravity never reads key files."
        // words: draft
        static func installConfirmTitle(_ name: String) -> String { "Install Hypergravity on \(name)?" }
        // words: draft
        static let installConfirmNote = "Uses about 45 MB at ~/.hypergravity/remote. Opens no network ports."
        // words: draft
        static func removeConfirmTitle(_ name: String) -> String { "Remove Hypergravity from \(name)?" }
        // words: draft
        static let removeConfirmNote = "Sessions stay on your Mac."
        // words: draft
        static func missingAgent(agent: String, place: String) -> String {
            "\(agent) isn’t installed on \(place). Install it there or choose another agent."
        }
        // words: draft
        static let rightsLookOnly = "View only"
        // words: draft
        static let rightsLookOnlyNote = "View sessions and changes."
        // words: draft
        static let rightsAnswer = "Answer"
        // words: draft
        static let rightsAnswerNote = "View, answer approvals, and stop runs."
        // words: draft
        static let rightsAll = "Everything"
        // words: draft
        static let rightsAllNote = "Full control, including edits and keys."
        // words: draft
        static let rightsMacOnly = "This Mac"
        // words: draft
        static let rightsGuest = "Guest"
        // words: draft
        static let rightsUnknown = "Restricted"
        // words: draft
        static let rightsUnknownNote = "Unrecognized rights. Update Hypergravity on both devices."
        // words: draft
        static let changeRightsOnMac = "Change rights on your Mac."
        // words: draft
        static let moveToPlace = "Move to place"
        // words: draft
        static let move = "Move"
        // words: draft
        static func moveConfirmTitle(_ place: String) -> String { "Move session to \(place)?" }
        // words: draft
        static let moveConfirmNote = "Secrets and .env files stay on this Mac."
        // words: draft
        static func movingTo(_ place: String) -> String { "Moving to \(place)" }
        // words: draft
        static func moveBlockedSecrets(_ paths: [String]) -> String {
            let list = paths.joined(separator: ", ")
            guard !list.isEmpty else { return "Can’t move because Git tracks secret files." }
            return "Can’t move because Git tracks secret files: \(list)."
        }
        // words: draft
        static func moveMissingEnv(keys: [String], place: String) -> String {
            let list = keys.joined(separator: ", ")
            guard !list.isEmpty else { return "Missing environment keys on \(place). Add them there before running." }
            return "Missing environment keys on \(place): \(list). Add them there before running."
        }
        // words: draft
        static let moveDropped = "Connection dropped during move."
        // words: draft
        static let forkHere = "Fork here"
        // words: draft
        static let forkConfirmTitle = "Fork this session here?"
        // words: draft
        static let forkConfirmNote = "Creates a separate copy on this Mac so both sides never overwrite each other."
        // words: draft
        static let moved = "Moved"
        // words: draft
        static func movedTo(_ place: String) -> String { "Moved to \(place)" }
        // words: draft
        static func portForwardError(port: Int, place: String) -> String {
            "Couldn’t reach port \(port) on \(place). The tunnel was closed."
        }
        // words: draft
        static let share = "Share"
        // words: draft
        static let ttlOneDay = "1 day"
        // words: draft
        static let ttlSevenDays = "7 days"
        // words: draft
        static let createLink = "Create link"
        // words: draft
        static let revoke = "Revoke"
        // words: draft
        static let guestPrivacyNote = "Shows this session and its changes only. Never keys, other sessions, or files outside it."
        // words: draft
        static func expiresIn(_ span: String) -> String { "Expires in \(span)" }
        // words: draft
        static let expired = "Expired"
        // words: draft
        static let revoked = "Revoked"
        // words: draft
        static func waitingSuggestions(_ count: Int) -> String {
            count == 1
                ? "1 suggestion waiting for review"
                : "\(CountWords.number(count)) suggestions waiting for review"
        }
        // words: draft
        static func guestSuggested(_ label: String) -> String {
            "\(label) suggested a message. Nothing runs until you accept."
        }
        // words: draft
        static let guestFallback = "Guest"
        // words: draft
        static let accept = "Accept"
        // words: draft
        static let dismiss = "Dismiss"
        // words: draft
        static let olderHelper = "Update Hypergravity on your Mac to manage places, device rights, and guest links."
        // words: draft
        static let placeSearch = "Search places or models"
        // words: draft
        static let placeNoMatch = "No matching places or models"
        // words: draft
        static func remoteModelLabel(model: String, place: String) -> String { "\(model), \(place)" }
        // words: draft
        static func showAll(_ count: Int) -> String { "Show all \(CountWords.number(count))" }
        // words: draft
        static let showFewer = "Show fewer"
        // words: draft
        static let waitingForDevice = "Waiting for device"
        // words: draft
        static let pairingExpired = "Pairing code expired. Make a new one."
        // words: draft
        static let kindPhone = "Phone"
        // words: draft
        static let kindMac = "Mac"
        // words: draft
        static let kindGuest = "Guest"
        // words: draft
        static let kindDevice = "Device"
        // words: draft
        static let connected = "Connected"
        // words: draft
        static let viaRelay = "Via relay"
        // words: draft
        static let viaTailscale = "Via Tailscale"
        // words: draft
        static let sameNetwork = "Same network"
        // words: draft
        static let here = "Here"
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
        static func thisDeviceName(isPad: Bool) -> String { isPad ? "This iPad" : "This iPhone" }
        // words: draft
        static let copyLink = "Copy link"
        // words: draft
        static let copied = "Copied"
        // words: draft
        static let guestLabelPlaceholder = "Name (optional)"
        // words: draft
        static let revoking = "Revoking"
        // words: draft
        static let revokeAction = "Revoke link"
        // words: draft
        static let revokeConfirmTitle = "Revoke this guest link?"
        // words: draft
        static let revokeConfirmNote = "Anyone with this link loses access right away."
        // words: draft
        static let createdLinkTitle = "Guest link created"
        // words: draft
        static let createdLinkNote = "Shown once. Copy it now before closing."
        // words: draft
        static let creatingLink = "Creating link"
        // words: draft
        static let sharedSessionFallback = "Shared session"
        // words: draft
        static let moreActions = "More"
        // words: draft
        static let sessionActionsLabel = "Session actions"
        // words: draft
        static let moveWorkingNote = "Wait for the current run to finish before moving."
        // words: draft
        static let moveNoTargets = "No ready computers to move to"
        // words: draft
        static let moveNoProjectMatch = "No matching project on this computer yet"
        // words: draft
        static let moveNoRemote = "No Git remote"
        // words: draft
        static let moveOptionsHeading = "Destination"
        // words: draft
        static let moving = "Moving"
        // words: draft
        static let forking = "Forking"
        // words: draft
        static let switchPlaceInMove = "Use Move to place to change where an existing session runs."
        // words: draft
        static let loadingPlaces = "Loading computers"
        // words: draft
        static let loadingRights = "Checking device rights"
        // words: draft
        static let rightsLoadFailed = "Couldn’t check rights for this device."
        // words: draft
        static let placesManageOnMac = "Add SSH computers, install Hypergravity, or remove places on your Mac."
        // words: draft
        static let cachedPlacesNote = "Showing last known computers while your Mac is unreachable."
        // words: draft
        static let preflightHeading = "System"
        // words: draft
        static let modelsHeading = "Models"
        // words: draft
        static let agentsHeading = "Agents"
        // words: draft
        static let projectsHeading = "Matching projects"
        // words: draft
        static let noModelsReported = "No models reported"
        // words: draft
        static let modelLoaded = "loaded"
        // words: draft
        static let modelNotLoaded = "not loaded"
        // words: draft
        static let helperPrefix = "Hypergravity"
        // words: draft
        static let platformLabel = "Platform"
        // words: draft
        static let hostLabel = "SSH host"
        // words: draft
        static let helperLabel = "Hypergravity"
        // words: draft
        static let pythonVersionLabel = "Python"
        // words: draft
        static let gitVersionLabel = "Git"
        // words: draft
        static let diskFreeLabel = "Free disk space"
        // words: draft
        static let engineLabel = "Model runner"
        // words: draft
        static let enginePresent = "Available"
        // words: draft
        static let engineAbsent = "Not installed"
        // words: draft
        static let missingLabel = "Missing"
        // words: draft
        static let acceptFailed = "Couldn’t accept this suggestion. It’s still waiting for review."
        // words: draft
        static let dismissFailed = "Couldn’t dismiss this suggestion. It’s still waiting for review."
        // words: draft
        static let revokeFailed = "Couldn’t revoke this guest link. It still works."
        // words: draft
        static let moveFailed = "Couldn’t move this session. It stayed on this Mac."
        // words: draft
        static let forkFailed = "Couldn’t fork this session. Nothing changed."
        // words: draft
        static let accepting = "Accepting"
        // words: draft
        static let dismissing = "Dismissing"
        // words: draft
        static let readFullMessage = "Read full message"
        // words: draft
        static let suggestionTitle = "Suggested message"
        // words: draft
        static let suggestionContinues = "Read the full message before accepting."
        // words: draft
        static let done = "Done"
        // words: draft
        static let cancel = "Cancel"
        // words: draft
        static let tryAgain = "Try again"
        // words: draft
        static let close = "Close"
    }

    // MARK: - Rules

    enum Rules {
        // words: draft
        static let title = "Rules"
        // words: draft
        static let back = "Rules"
        // words: draft
        static let newRule = "New rule"
        // words: draft
        static let editRule = "Edit rule"
        // words: draft
        static let previewRule = "Preview rule"
        // words: draft
        static let allRules = "All rules"
        // words: draft
        static let stoppedBanner = "All rules are stopped."
        // words: draft
        static func summary(_ on: Int, _ waiting: Int, pausedAll: Bool = false) -> String {
            if pausedAll { return "All stopped" }
            if on <= 0 && waiting <= 0 { return "None on" }
            var parts: [String] = []
            if on > 0 { parts.append("\(CountWords.number(on)) on") }
            if waiting > 0 { parts.append("\(CountWords.number(waiting)) waiting") }
            return parts.joined(separator: ", ")
        }
        // words: draft
        static let empty = "No rules yet. Describe a recurring task in one sentence."
        // words: draft
        static let loading = "Loading rules"
        // words: draft
        static let readingSentence = "Reading sentence"
        // words: draft
        static let searchPlaceholder = "Search rules"
        // words: draft
        static let noMatch = "No matching rules"
        // words: draft
        static func showAll(_ count: Int) -> String { "Show all \(CountWords.number(count))" }
        // words: draft
        static let showFewer = "Show fewer"
        // words: draft
        static let waitingSection = "Waiting for you"
        // words: draft
        static let suggestionsSection = "Suggestions"
        // words: draft
        static let activeSection = "On"
        // words: draft
        static let pausedSection = "Paused"
        // words: draft
        static let editorPrompt = "Describe the rule in one sentence"
        // words: draft
        static let partWhen = "When"
        // words: draft
        static let partWhere = "Project"
        // words: draft
        static let partWho = "Agent"
        // words: draft
        static let partMayDo = "Permissions"
        // words: draft
        static let partStopWhen = "Stop when"
        // words: draft
        static func lastThree(_ text: String) -> String { "Would have run: \(text)" }
        // words: draft
        static let dstGapNote = "Clocks skip this time in spring, so it runs at the next valid time."
        // words: draft
        static let dstFoldNote = "Clocks repeat this time in fall, so it runs once on the first occurrence."
        // words: draft
        static let limitsNote = "Works in its own copy. Asks before merging, pushing, publishing, sending, buying, deleting, or changing rules."
        // words: draft
        static let turnOn = "Turn on rule"
        // words: draft
        static let saveChanges = "Save changes"
        // words: draft
        static let runNow = "Run now"
        // words: draft
        static let openFile = "Open file"
        // words: draft
        static let openProject = "Open project"
        // words: draft
        static let reviewChange = "Review change"
        // words: draft
        static let history = "History"
        // words: draft
        static let noHistory = "No runs yet"
        // words: draft
        static let allow = "Allow"
        // words: draft
        static let deny = "Deny"
        // words: draft
        static let markDone = "Mark done"
        // words: draft
        static let cancelRun = "Cancel run"
        // words: draft
        static let cancel = "Cancel"
        // words: draft
        static let tryAgain = "Try again"
        // words: draft
        static let deleteRule = "Delete rule"
        // words: draft
        static let rotateSecret = "Rotate secret"
        // words: draft
        static let review = "Review"
        // words: draft
        static let dismiss = "Dismiss"
        // words: draft
        static let notNow = "Not now"
        // words: draft
        static let neverForThis = "Never suggest this"
        // words: draft
        static let addRule = "Add rule"
        // words: draft
        static let saveToAgents = "Save to AGENTS.md"
        // words: draft
        static let quietNone = "Nothing to do"
        // words: draft
        static let missedSkipped = "Skipped while Mac slept"
        // words: draft
        static let missedOnce = "Missed while Mac slept, ran once"
        // words: draft
        static let failedThree = "Failed 3 times, stopped."
        // words: draft
        static let fileChanged = "Rule file changed. Review it before turning back on."
        // words: draft
        static let diskLow = "Paused until more disk space is free."
        // words: draft
        static let uncertain = "Check whether this finished before running it again."
        // words: draft
        static let relayMissing = "Update the relay to receive web messages."
        // words: draft
        static let macOnlyHook = "Create or rotate web message secrets on your Mac."
        // words: draft
        static let externalBudget = "This agent reports usage after each turn, not mid-turn."
        // words: draft
        static let updateMac = "Update Hypergravity on your Mac to manage rules."
        // words: draft
        static let finishOnMac = "Finish on your Mac."
        // words: draft
        static let fileNotFound = "Rule file not found."
        // words: draft
        static func heldFor(_ duration: String) -> String { "Held \(duration)" }
        // words: draft
        static func sessionsCount(_ count: Int) -> String { CountWords.number(count, "session", "sessions") }
        // words: draft
        static func moreEvents(_ count: Int) -> String { "and \(CountWords.number(count, "more event", "more events"))" }
        // words: draft
        static func offerHeading(_ project: String) -> String { "Suggested rule for \(project)" }
        // words: draft
        static func addToFile(_ fileName: String) -> String { "Add to \(fileName):" }
        // words: draft
        static func fromSources(_ text: String) -> String { "From: \(text)" }
        // words: draft
        static func deleteAsk(_ name: String) -> String { "Delete “\(name)”?" }
        // words: draft
        static let deleteNote = "Keeps the rule file unless you choose to remove it."
        // words: draft
        static let agentRefused = "Agents can suggest rules, not create, change, or start them."
        // words: draft
        static let keyUnavailable = "Can’t save web message secret because the Mac Keychain key is unavailable."
        // words: draft
        static let budgetMinutesError = "Time limit must be between 1 and 120 minutes."
        // words: draft
        static let budgetWorkError = "Work budget must be between 1,000 and 500,000."
        // words: draft
        static let budgetRunsError = "Runs per day must be between 1 and 48."
        // words: draft
        static let budgetFailuresError = "Failure stop limit must be between 1 and 3."
        // words: draft
        static let nameRequiredError = "Enter a rule name."
        // words: draft
        static let slugInvalidError = "Use lowercase letters, digits, and hyphens."
        // words: draft
        static let zoneInvalidError = "Choose a valid time zone."
        // words: draft
        static let cronInvalidError = "Enter valid schedule fields."
        // words: draft
        static let timeInvalidError = "Use a 24-hour time such as 08:00."
        // words: draft
        static let timeRequiredError = "Choose a run time."
        // words: draft
        static let daysRequiredError = "Choose at least one day."
        // words: draft
        static let localEventInvalidError = "Choose a valid local event."
        // words: draft
        static let githubEventInvalidError = "Choose at least one GitHub event."
        // words: draft
        static let intervalInvalidError = "Check interval must be between 60 and 3,600 seconds."
        // words: draft
        static let webhookFormatInvalidError = "Choose a supported web message format."
        // words: draft
        static let filtersLimitError = "Use at most 10 message filters."
        // words: draft
        static let filterInvalidError = "Each message filter needs a key, match rule, and value."
        // words: draft
        static let triggerInvalidError = "Choose a supported trigger."
        // words: draft
        static let mayDoInvalidError = "Choose Ask, Plan, or Agent mode."
        // words: draft
        static let stepsLimitError = "Use at most 20 steps per rule."
        // words: draft
        static let stepsRequiredError = "Add at least one step."
        // words: draft
        static let stepIDError = "Each step needs a unique ID."
        // words: draft
        static let stepKindError = "Each step needs a supported type, effect, and run rule."
        // words: draft
        static let stepContentError = "Fill in the required command, question, or approval action for each step."
        // words: draft
        static let stepTimingError = "Step retries and timeout must be valid."
        // words: draft
        static let edit = "Edit"
        // words: draft
        static let delete = "Delete"
        // words: draft
        static let removeRuleFile = "Also remove rule file"
        // words: draft
        static let loadMore = "Load more"
        // words: draft
        static let hookAddress = "Web message address"
        // words: draft
        static let hookSecret = "Signing secret"
        // words: draft
        static let copyOnceNote = "Shown once. Save it now."
        // words: draft
        static let copy = "Copy"
        // words: draft
        static let copied = "Copied"
        // words: draft
        static let nameLabel = "Name"
        // words: draft
        static let triggerLabel = "Trigger"
        // words: draft
        static let triggerSchedule = "Schedule"
        // words: draft
        static let triggerLocal = "Local"
        // words: draft
        static let triggerGitHub = "GitHub"
        // words: draft
        static let triggerWebhook = "Web message"
        // words: draft
        static let daysLabel = "Days"
        // words: draft
        static let timeLabel = "Time"
        // words: draft
        static let zoneLabel = "Time zone"
        // words: draft
        static let missedPolicyLabel = "If Mac slept"
        // words: draft
        static let missedOnceOption = "Run once"
        // words: draft
        static let missedSkipOption = "Skip"
        // words: draft
        static let eventLabel = "Event"
        // words: draft
        static let branchLabel = "Branch"
        // words: draft
        static let intervalLabel = "Check interval in seconds"
        // words: draft
        static let labelsLabel = "Labels"
        // words: draft
        static let authorLabel = "Author filter"
        // words: draft
        static let formatLabel = "Format"
        // words: draft
        static let acceptQueuedLabel = "Accept queued messages"
        // words: draft
        static let filtersLabel = "Message filters"
        // words: draft
        static let addFilter = "Add filter"
        // words: draft
        static let removeFilter = "Remove"
        // words: draft
        static let projectRelLabel = "Project subfolder"
        // words: draft
        static let sessionLabel = "Session"
        // words: draft
        static let sessionNew = "New session"
        // words: draft
        static let sessionSame = "Same session"
        // words: draft
        static let ownCopyLabel = "Own copy"
        // words: draft
        static let agentLabel = "Agent"
        // words: draft
        static let modelLabel = "Model"
        // words: draft
        static let effortLabel = "Effort"
        // words: draft
        static let modeLabel = "Mode"
        // words: draft
        static let modeAsk = "Ask"
        // words: draft
        static let modePlan = "Plan"
        // words: draft
        static let modeAgent = "Agent"
        // words: draft
        static let commandsLabel = "Commands"
        // words: draft
        static let pathsLabel = "Allowed paths"
        // words: draft
        static let maxMinutesLabel = "Max minutes"
        // words: draft
        static let maxWorkLabel = "Max work budget"
        // words: draft
        static let maxRunsLabel = "Max runs per day"
        // words: draft
        static let maxFailuresLabel = "Stop after failures"
        // words: draft
        static let wideningNote = "Widening permissions pauses this rule until you review it."
        // words: draft
        static let filesSafeNote = "Rule files stayed safe."
        // words: draft
        static let stateChangedError = "Rule state changed elsewhere. Reload and review before trying again."
        // words: draft
        static let validationError = "Check the rule fields and try again."
        // words: draft
        static let payloadHashLabel = "Approval hash"
        // words: draft
        static let payloadMissingError = "Approval hash is missing, so nothing was allowed."
        // words: draft
        static let macNotReachable = "Your Mac isn’t reachable. Showing last known rules."
        // words: draft
        static let previewFallbackNote = "Couldn’t read that sentence automatically. Set the parts below."
        // words: draft
        static let emptyHistorySteps = "No step details recorded"
        // words: draft
        static let commaSeparatedHint = "Separate entries with commas"
        // words: draft
        static let filterKeyHint = "payload.action"
        // words: draft
        static let filterValueHint = "Value"
        // words: draft
        static let clearSearch = "Clear search"
        // words: draft
        static let askModeStepError = "Ask mode allows only read-only steps."
        // words: draft
        static let stepsLabel = "Steps"
        // words: draft
        static let stepPromptLabel = "Step prompt"
        // words: draft
        static let noProjectYet = "Open a project on your Mac before creating a rule."
        // words: draft
        static let selectProject = "Choose a project"
        // words: draft
        static let projectLabel = "Project"
    }

    // MARK: - Standalone iPhone conversations

    enum PhoneLocal {
        // words: draft
        /// Where: outlined link on PairScreen and OfflineHome. Longest: 24.
        static let entry = "Talk on this iPhone"
        // words: draft
        /// Where: screen heading for standalone conversations on iPhone. Longest: 20.
        static let screenTitle = "On this iPhone"
        // words: draft
        /// Where: empty state when no standalone conversations exist yet. Longest: 48.
        static let empty = "No conversations on this iPhone yet"
        // words: draft
        /// Where: backend picker row and transcript label. Longest: 32.
        static let appleModelName = "Apple’s model on this iPhone"
        // words: draft
        /// Where: compact backend chip label. Longest: 16.
        static let appleModelShortName = "Apple’s model"
        // words: draft
        /// Where: honest scope note at top of standalone conversation. Longest: 96.
        static let appleModelLimitNote = "Best for short questions and titles. Not suited for code edits, large files, or current news."
        // words: draft
        static let appleModelLimit = appleModelLimitNote
        // words: draft
        /// Where: shown when Apple Intelligence is unavailable for any reason. Longest: 96.
        static let appleModelUnavailable = "Apple’s model isn’t available on this iPhone. Add an address with your own key instead."
        // words: draft
        static let appleModelNotEligible = "This iPhone doesn’t support Apple’s model. Add an address with your own key instead."
        // words: draft
        static let appleModelDisabled = "Turn on Apple Intelligence in Settings to use Apple’s model on this iPhone."
        // words: draft
        static let appleModelPreparing = "Apple’s model is still getting ready on this iPhone. Try again shortly."
        // words: draft
        static let appleModelEmptyReply = "Apple’s model returned no answer. Try rephrasing your question."
        // words: draft
        static let appleModelFailed = "Apple’s model couldn’t answer right now. Your conversation stayed safe."
        // words: draft
        /// Where: note in the keyed address form on iPhone. Longest: 96.
        static let keyedAddressFormNote = "API keys stay in this iPhone’s Keychain and are never sent to your Mac or the relay."
        // words: draft
        static let keyNote = keyedAddressFormNote
        // words: draft
        static let keySaved = "Key saved"
        // words: draft
        static let keyMissing = "Key missing"
        // words: draft
        /// Where: URL validation error in the keyed address form. Longest: 70.
        static let addressURLError = "Enter an HTTPS address without a key or query."
        // words: draft
        static let urlError = addressURLError
        // words: draft
        static let endpointKeyMissingError = "No API key is saved for this address. Add a key and try again."
        // words: draft
        static let endpointEmptyKeyError = "Enter an API key before saving."
        // words: draft
        static func endpointKeychainError(_ status: Int32) -> String {
            "Couldn’t access this iPhone’s Keychain (\(status)). Your conversations stayed safe."
        }
        // words: draft
        static let endpointEmptyReply = "This address returned no answer. Try again."
        // words: draft
        static let endpointBadResponse = "This address returned a reply Hypergravity doesn’t recognize."
        // words: draft
        static let endpointNetworkError = "Couldn’t reach this address. Check your connection and try again."
        // words: draft
        static let endpointRedirectBlocked = "This address tried to redirect, so the key wasn’t forwarded."
        // words: draft
        static func endpointHTTPStatus(_ code: Int) -> String {
            switch code {
            case 401, 403:
                return "The saved key was rejected. Update the key and try again."
            case 404:
                return "This address didn’t match an API route. Check the path and try again."
            case 429:
                return "Too many requests to this address. Wait a moment and try again."
            default:
                return "This address returned error \(code). Try again later."
            }
        }
        // words: draft
        static let endpointUnavailable = "Add a valid https address and save its key before sending."
        // words: draft
        /// Where: reconnect banner and button to copy standalone conversations to Mac. Longest: 60.
        static let copyToMacButton = "Copy to Mac"
        // words: draft
        static let copyButton = copyToMacButton
        // words: draft
        static func copyBanner(_ count: Int) -> String { copyToMacBanner(count) }
        // words: draft
        static func copyToMacBanner(_ count: Int) -> String {
            count == 1
                ? "1 iPhone conversation ready to copy to your Mac"
                : "\(CountWords.number(count)) iPhone conversations ready to copy to your Mac"
        }
        // words: draft
        static func copying(_ count: Int) -> String {
            count == 1 ? "Copying 1 conversation" : "Copying \(CountWords.number(count)) conversations"
        }
        // words: draft
        /// Where: switch in iPhone keyed addresses settings, off by default. Longest: 40.
        static let autoCopySwitch = "Copy automatically when Mac connects"
        // words: draft
        static let autoCopy = autoCopySwitch
        // words: draft
        /// Where: shown when POST /api/sessions/import-phone returns 404. Longest: 80.
        static let olderMacCopyError = "Update Hypergravity on your Mac to copy iPhone conversations there."
        // words: draft
        static let waitingForUpdatedMac = "Waiting for Mac app update"
        // words: draft
        static let deletedOnMac = "Deleted on your Mac"
        // words: draft
        static let syncedStatus = "Copied to Mac"
        // words: draft
        static let pendingSyncStatus = "Ready to copy"
        // words: draft
        static let localOnlyStatus = "On this iPhone"
        // words: draft
        static let copyFailedNote = "Couldn’t copy to your Mac. Conversations stayed on this iPhone."
        // words: draft
        static func dailyUsage(_ count: Int) -> String {
            count == 1 ? "1 message today" : "\(CountWords.number(count)) messages today"
        }
        // words: draft
        /// Where: note shown on sessions imported from iPhone. Longest: 70.
        static let importNote = "Copied from your iPhone. Choose an agent to continue here."
    }

    // MARK: - Decisions queue

    enum Decisions {
        // words: draft
        /// Where: Decisions heading. Longest: 16.
        static let title = "Decisions"
        // words: draft
        static let heading = title
        // words: draft
        /// Where: empty Decisions queue state. Longest: 30.
        static let empty = "Nothing waiting for you"
        // words: draft
        static let checking = "Checking for decisions"
        // words: draft
        /// Where: summary line with decision count and rough time. Longest: 40.
        static func summary(_ count: Int, seconds: Int) -> String {
            summary(count: count, estimatedSeconds: seconds)
        }
        // words: draft
        static func summary(count: Int, estimatedSeconds: Int) -> String {
            let items = CountWords.number(count, "decision", "decisions")
            if estimatedSeconds < 45 {
                return "\(items), under a minute"
            }
            if estimatedSeconds < 90 {
                return "\(items), about a minute"
            }
            let minutes = max(2, Int((Double(estimatedSeconds) / 60.0).rounded()))
            return "\(items), about \(CountWords.number(minutes)) minutes"
        }
        // words: draft
        /// Where: index label in Decisions header. Longest: 16.
        static func index(_ current: Int, of total: Int) -> String {
            "\(CountWords.number(current)) of \(CountWords.number(total))"
        }
        // words: draft
        /// Where: heading above upcoming decisions. Longest: 12.
        static let upNext = "Up next"
        // words: draft
        /// Where: overflow line under the capped Up next list. Longest: 20.
        static func more(_ count: Int) -> String { CountWords.more(count) }
        // words: draft
        static func andMore(_ count: Int) -> String {
            "and \(CountWords.number(count)) more"
        }
        // words: draft
        /// Where: Decisions buttons. Longest: 16 each.
        static let review = "Review"
        // words: draft
        static let later = "Later"
        // words: draft
        static let putAside = "Put aside"
        // words: draft
        static let openSession = "Open session"
        // words: draft
        static let voiceAnswer = "Answer by voice"
        // words: draft
        /// Where: must-read reason when approval is at stake. Longest: 60.
        static let mustReadAtStake = "High-risk action. Open to review before allowing."
        // words: draft
        /// Where: must-read reason when approval includes file changes. Longest: 60.
        static let mustReadChanges = "Open to review file changes before allowing."
        // words: draft
        static let mustReadDiff = mustReadChanges
        // words: draft
        /// Where: must-read reason when a command does not fit the banner. Longest: 60.
        static let mustReadFull = "Open to read the full command before allowing."
        // words: draft
        /// Where: must-read reason when a secret value is requested. Longest: 60.
        static let mustReadSecret = "Enter secret values in the private .env prompt."
        // words: draft
        /// Where: must-read reason when lines are missing from the target branch. Longest: 60.
        static let mustReadLost = "Review lines missing from main before deciding."
        // words: draft
        static func mustReadLost(branch: String = "main") -> String {
            "Review lines missing from \(branch) before deciding."
        }
        // words: draft
        /// Where: must-read reason for a held rule step that needs review. Longest: 60.
        static let mustReadRule = "Open this rule to review before allowing."
        // words: draft
        /// Where: must-read reason for an uncertain rule step after restart. Longest: 64.
        static let mustReadUncertain = "Check whether this finished before running it again."
        // words: draft
        /// Where: voice fallback when speech could not be matched. Longest: 60.
        static let voiceFallback = "Didn’t catch that. Say yes, no, later, or tap."
        // words: draft
        /// Where: voice refusal when an item must be opened first. Longest: 60.
        static let voiceMustReview = "Open this item to review before allowing."
        // words: draft
        static let voiceAtStake = voiceMustReview
        // words: draft
        /// Where: voice fallback when a question offers only fixed choices. Longest: 60.
        static let voiceChooseOption = "Say one of the listed options, or tap."
        // words: draft
        /// Where: spoken confirmation prompt before irreversible non-approval actions. Longest: 100.
        static func voiceConfirm(effect: String, verb: String) -> String {
            "\(effect). Say yes again to \(verb), or no to cancel."
        }
        // words: draft
        static func voiceReadBack(action: String, title: String, effect: String) -> String {
            let tail = effect.isEmpty ? "" : " \(effect)"
            return "\(action) \(title)\(tail). Say yes again to confirm, or no to cancel."
        }
        // words: draft
        static let staleError = Copy.Row.changedMeanwhile
        // words: draft
        /// Where: iPhone Decisions hint for headphone controls. Longest: 70.
        static let headphonesHint = "Headphones: Play reads, Next puts aside, Previous goes back."
    }

    // MARK: - Several repositories in one project

    enum Multi {
        // words: draft
        static func repositories(_ count: Int) -> String {
            CountWords.number(count, "repository", "repositories")
        }
        // words: draft
        static func inCopy(_ place: String, count: Int) -> String {
            "\(place), \(repositories(count)) in a copy"
        }
        // words: draft
        static func plainHeader(_ place: String, count: Int) -> String {
            "\(place), \(repositories(count))"
        }
        // words: draft
        static func changesSummary(changed: Int, unchanged: Int) -> String {
            if changed == 0 { return noChanges }
            if unchanged == 0 { return "\(repositories(changed)) changed" }
            return "\(repositories(changed)) changed, \(CountWords.number(unchanged)) unchanged"
        }
        // words: draft
        static func readyToMerge(ready: Int, total: Int, branch: String = "main") -> String {
            "\(CountWords.number(ready)) of \(CountWords.number(total)) ready to merge into \(branch)"
        }
        // words: draft
        static func commitMessageFor(_ name: String) -> String { "Commit message for \(name)" }
        // words: draft
        static func cleanRow(_ name: String, branch: String?) -> String {
            branch.map { "\(name), \($0), no changes" } ?? "\(name), no changes"
        }
        // words: draft
        static let noRemote = "No remote, local only"
        // words: draft
        static func plainRow(_ name: String, files: Int) -> String {
            "\(name), \(CountWords.files(files)) changed"
        }
        // words: draft
        static func readOnlyRow(_ name: String) -> String {
            "\(name), read only, excluded from merges"
        }
        // words: draft
        static let readOnlyNote = "Read only, excluded from merges"
        // words: draft
        static let commitAll = "Commit all"
        // words: draft
        static let pushAll = "Push all"
        // words: draft
        static let openPullRequests = "Open pull requests"
        // words: draft
        static let noChanges = "No changes"
        // words: draft
        static func commitPartial(committed: [String], failedName: String, detail: String) -> String {
            let trimmed = detail.trimmingCharacters(in: .whitespacesAndNewlines)
            let suffix = trimmed.isEmpty ? "" : (trimmed.hasSuffix(".") || trimmed.hasSuffix("…") ? "" : ".")
            let reason = trimmed.isEmpty ? "commit failed." : "\(trimmed)\(suffix)"
            if committed.isEmpty {
                return "Nothing committed. Stopped at \(failedName): \(reason)"
            }
            return "Committed \(committed.joined(separator: ", ")). Stopped at \(failedName): \(reason)"
        }
        // words: draft
        static func notInCount(_ branch: String, count: Int) -> String {
            count >= 2 ? "\(CountWords.number(count)) not in \(branch)" : "not in \(branch)"
        }
        // words: draft
        static func allInMain(_ lines: Int, branch: String, repos: Int) -> String {
            guard repos >= 2 else { return Copy.Main.isIn(lines, branch) }
            return lines > 1
                ? "All \(CountWords.lines(lines)) in \(branch) across \(repositories(repos))"
                : "Merged into \(branch) across \(repositories(repos))"
        }
        // words: draft
        static func unclearIn(_ repo: String) -> String {
            "Merged, couldn’t verify all lines in \(repo)"
        }
        // words: draft
        static func lostIn(_ missing: Int, branch: String, repo: String) -> String {
            "\(CountWords.lines(missing)) missing from \(branch) in \(repo)"
        }
        // words: draft
        static let prepareMerges = "Prepare merges"
        // words: draft
        static func confirmMergeTitle(_ count: Int, branch: String = "main") -> String {
            "Merge \(repositories(count)) into \(branch)?"
        }
        // words: draft
        static let confirmMergeNote = "Merges all or none, verifying every added line."
        // words: draft
        static func confirmMergeButton(_ count: Int) -> String { "Merge \(CountWords.number(count))" }
        // words: draft
        static func confirmPushTitle(_ count: Int) -> String { "Push \(repositories(count))?" }
        // words: draft
        static let confirmPushNote = "Pushes each repository with a remote in order. Never force-pushes."
        // words: draft
        static func confirmPushButton(_ count: Int) -> String { "Push \(CountWords.number(count))" }
        // words: draft
        static let undoMerge = "Undo merge"
        // words: draft
        static let undoMergeTitle = "Undo merge across all repositories?"
        // words: draft
        static let undoMergeSafeTitle = "Revert merged repositories?"
        // words: draft
        static let undoMergeNote = "Restores every repository to its state before this merge if nothing moved."
        // words: draft
        static let undoMergeSafeNote = "Reverts only repositories that haven’t moved or changed since this merge."
        // words: draft
        static func undoBlockedPushed(repo: String, remote: String? = nil) -> String {
            remote.map { "Can’t undo after pushing \(repo) to \($0)." } ?? "Can’t undo after pushing \(repo)."
        }
        // words: draft
        static let undoNothingMerged = "Nothing merged to undo."
        // words: draft
        static let undoWhileWorking = "Wait until the current step finishes."
        // words: draft
        static let undoWhileVerifying = "Wait until line verification finishes."
        // words: draft
        static let undoNotMultiRepo = "This session uses a single repository."
        // words: draft
        static func undoRefusedMoved(repo: String, branch: String = "main") -> String {
            "Couldn’t undo merge because \(branch) moved in \(repo). Nothing changed."
        }
        // words: draft
        static let relatedPullRequests = "Related pull requests"
        // words: draft
        static let repositoriesHeading = "Repositories"
        // words: draft
        static let saveRepositories = "Save repositories"
        // words: draft
        static func discoveryNote(_ count: Int) -> String {
            "\(repositories(count)) found in this folder. Choose which ones sessions copy."
        }
        // words: draft
        static let readOnlySwitch = "Read only, never copy or merge"
        // words: draft
        static let changeOnMac = "Change on your Mac."
        // words: draft
        static func unchangedShowAll(_ count: Int) -> String {
            "\(CountWords.number(count)) unchanged, show all"
        }
        // words: draft
        static func showAll(_ count: Int) -> String { "Show all \(CountWords.number(count))" }
        // words: draft
        static let showFewer = "Show fewer"
        // words: draft
        static let commit = "Commit"
        // words: draft
        static let committing = "Committing"
        // words: draft
        static let pushing = "Pushing"
        // words: draft
        static let merging = "Merging"
        // words: draft
        static let openingPullRequests = "Opening"
        // words: draft
        static let undoing = "Undoing"
        // words: draft
        static let saving = "Saving"
        // words: draft
        static let savedRepositories = "Repositories saved"
        // words: draft
        static func mergeInto(_ branch: String) -> String { "Merge into \(branch)" }
        // words: draft
        static let pushed = "Pushed"
        // words: draft
        static func pushRefused(_ detail: String?) -> String {
            let trimmed = detail?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return trimmed.isEmpty ? "Push refused" : "Push refused: \(trimmed)"
        }
        // words: draft
        static func pushPartial(pushed: [String], refusedName: String, detail: String) -> String {
            let trimmed = detail.trimmingCharacters(in: .whitespacesAndNewlines)
            let suffix = trimmed.isEmpty ? "" : (trimmed.hasSuffix(".") || trimmed.hasSuffix("…") ? "" : ".")
            let reason = trimmed.isEmpty ? "push refused." : "\(trimmed)\(suffix)"
            if pushed.isEmpty {
                return "Nothing pushed. Stopped at \(refusedName): \(reason)"
            }
            return "Pushed \(pushed.joined(separator: ", ")). Stopped at \(refusedName): \(reason)"
        }
        // words: draft
        static func pullRequestsPartial(opened: [String], failedName: String, detail: String) -> String {
            let trimmed = detail.trimmingCharacters(in: .whitespacesAndNewlines)
            let suffix = trimmed.isEmpty ? "" : (trimmed.hasSuffix(".") || trimmed.hasSuffix("…") ? "" : ".")
            let reason = trimmed.isEmpty ? "couldn’t open pull request." : "\(trimmed)\(suffix)"
            if opened.isEmpty {
                return "No pull requests opened. Stopped at \(failedName): \(reason)"
            }
            return "Opened for \(opened.joined(separator: ", ")). Stopped at \(failedName): \(reason)"
        }
        // words: draft
        static func pullRequestTitle(_ name: String) -> String { "Pull request title for \(name)" }
        // words: draft
        static let pullRequestBody = "Description"
        // words: draft
        static let openAsDraft = "Open as draft"
        // words: draft
        static func openPullRequestsTitle(_ count: Int) -> String {
            "Open \(CountWords.number(count, "pull request", "pull requests"))?"
        }
        // words: draft
        static let openPullRequestsNote = "Opens one pull request per eligible repository and links them together."
        // words: draft
        static func openPullRequestsButton(_ count: Int) -> String { "Open \(CountWords.number(count))" }
        // words: draft
        static func openPullRequestLink(_ number: Int) -> String { "Open pull request #\(number)" }
        // words: draft
        static let targetBranch = "Target branch"
        // words: draft
        static let includeSwitch = "Include in sessions"
        // words: draft
        static let submoduleKind = "Submodule"
        // words: draft
        static let plainKind = "Plain folder"
        // words: draft
        static let readOnlyKind = "Read only"
        // words: draft
        static func submoduleNeedsTarget(_ name: String) -> String {
            "\(name) needs a target branch."
        }
        // words: draft
        static func submoduleNeedsParent(_ name: String, parent: String) -> String {
            "\(name) can’t be included without \(parent)."
        }
        // words: draft
        static func blankPullRequestTitle(_ name: String) -> String {
            "Enter a title for \(name)."
        }
        // words: draft
        static func mergeMissingMessages(_ names: [String]) -> String {
            "Enter a commit message for \(names.joined(separator: ", ")) before merging."
        }
        // words: draft
        static func stateInMain(_ branch: String) -> String { "In \(branch)" }
        // words: draft
        static func stateNotMerged(_ branch: String) -> String { "Not merged into \(branch)" }
        // words: draft
        static func stateVerifying(_ branch: String) -> String { "Verifying in \(branch)" }
        // words: draft
        static func stateUnclear(_ branch: String) -> String { "Couldn’t verify in \(branch)" }
        // words: draft
        static func stateMissing(_ missing: Int, branch: String) -> String {
            "\(CountWords.lines(missing)) missing from \(branch)"
        }
        // words: draft
        static func undoSkipped(reverted: [String], skippedName: String, detail: String) -> String {
            let trimmed = detail.trimmingCharacters(in: .whitespacesAndNewlines)
            let suffix = trimmed.isEmpty ? "" : (trimmed.hasSuffix(".") || trimmed.hasSuffix("…") ? "" : ".")
            let reason = trimmed.isEmpty ? "couldn’t revert." : "\(trimmed)\(suffix)"
            if reverted.isEmpty {
                return "Nothing reverted. Stopped at \(skippedName): \(reason)"
            }
            return "Reverted \(reverted.joined(separator: ", ")). Stopped at \(skippedName): \(reason)"
        }
        // words: draft
        static let undoDone = "Merge undone"
        // words: draft
        static let noRemoteShort = "No remote"
        // words: draft
        static let askAboutChanges = "Ask about changes"
        // words: draft
        static let restore = "Restore"
        // words: draft
        static let singleColumn = "Single column"
        // words: draft
        static let sideBySide = "Side by side"
        // words: draft
        static func pushedAll(_ count: Int) -> String { "Pushed \(repositories(count))" }
        // words: draft
        static let undoMissingLandingID = "Couldn’t find the merge to undo."
        // words: draft
        static let changesNotLoaded = "Couldn’t load changes. Try again before merging."
        // words: draft
        static let openPullRequest = "Open pull request"
        // words: draft
        static func pushRefusedNote(_ pushed: [String]) -> String {
            "Remote \(pushed.joined(separator: ", ")) wasn’t changed."
        }
        // words: draft
        static func retryRepo(_ name: String) -> String { "Retry \(name)" }
        // words: draft
        static let confirmMergeTargetsNote = "Review each repository, target branch, and message before merging."
        // words: draft
        static let confirmPushTargetsNote = "Repositories with a remote push in order."
        // words: draft
        static func confirmPRButton(_ count: Int) -> String { "Open \(CountWords.number(count))" }
        // words: draft
        static let undoChanges = "Undo changes"
        // words: draft
        static let revertMerged = "Revert merged"
        // words: draft
        static let retryRemaining = "Retry remaining"
        // words: draft
        static let confirmUndoTargetsNote = "Each repository returns to its state before this merge."
        // words: draft
        static let missingLandingID = "Merge details aren’t available yet. Refresh and try again."
        // words: draft
        static let missingExpectedTip = "Refresh before continuing so every branch matches."
        // words: draft
        static let missingMessage = "Enter a commit message for each changed repository."
        // words: draft
        static let missingPRTitle = "Enter a title for each pull request."
        // words: draft
        static let submoduleLabel = "Submodule"
        // words: draft
        static let plainFolderLabel = "Plain folder"
        // words: draft
        static let localOnlyLabel = "Local only"
        // words: draft
        static let includedLabel = "Included"
        // words: draft
        static let notIncludedLabel = "Not included"
        // words: draft
        static let showDetails = "Show details"
        // words: draft
        static let hideDetails = "Hide details"
        // words: draft
        static let cachedOffline = "Showing last known status."
        // words: draft
        static let checkingRepos = "Checking repositories"
        // words: draft
        static let clashSameLines = "Main changed the same lines"
        // words: draft
        static let showMissingLines = "Show missing lines"
        // words: draft
        static let hideMissingLines = "Hide missing lines"
    }

    // MARK: - Documents, media, formulas, and sandboxed previews

    enum Docs {
        // words: draft
        static func rowsRange(start: Int, end: Int, total: Int) -> String {
            "Rows \(CountWords.number(start)) to \(CountWords.number(end)) of \(CountWords.number(total))"
        }
        // words: draft
        static let emptySheet = "This sheet is empty"
        // words: draft
        static let editAsText = "Edit as text"
        // words: draft
        static let tooLargeToEditAsText = "Too large to edit as text."
        // words: draft
        static func archiveItems(shown: Int, total: Int) -> String {
            let unit = total == 1 ? "item" : "items"
            return "\(CountWords.number(shown)) of \(CountWords.number(total)) \(unit)"
        }
        // words: draft
        static let emptyArchive = "This archive is empty"
        // words: draft
        static let unsafeEntry = "Skipped, unsafe path"
        // words: draft
        static let entryTooLarge = "Entry is too large to preview safely."
        // words: draft
        static let unsupportedArchive = "Can’t read this archive format. Open it on your Mac."
        // words: draft
        static let openingDocument = "Opening document"
        // words: draft
        static let readingRows = "Reading rows"
        // words: draft
        static let loadingPreview = "Loading preview"
        // words: draft
        static let openingEntry = "Opening entry"
        // words: draft
        static func download(_ size: String) -> String { "Download \(size)" }
        // words: draft
        static let showMore = "Show more"
        // words: draft
        static let showFewer = "Show fewer"
        // words: draft
        static func pageOf(current: Int, total: Int) -> String {
            "Page \(CountWords.number(current)) of \(CountWords.number(total))"
        }
        // words: draft
        static let blankPDFPage = "No readable text on this page."
        // words: draft
        static let passwordProtectedPDF = "This PDF is password-protected."
        // words: draft
        static let couldNotOpenFile = "Couldn’t open this file. It wasn’t changed on disk."
        // words: draft
        static let lostConnection = "Lost connection to Mac"
        // words: draft
        static let tryAgain = "Try again"
        // words: draft
        static let cancel = "Cancel"
        // words: draft
        static let pressPlay = "Press play to start"
        // words: draft
        static let openInDefaultApp = "Open in default app"
        // words: draft
        static let showInFinder = "Show in Finder"
        // words: draft
        static let changedUncompared = "Changed, couldn’t compare contents"
        // words: draft
        static func moreDiffLines(_ count: Int) -> String { CountWords.more(count) }
        // words: draft
        static let remoteImageNotLoaded = "Remote image not loaded"
        // words: draft
        static let openImageInBrowser = "Open image in browser"
        // words: draft
        static let copyLaTeX = "Copy LaTeX"
        // words: draft
        static let mathRenderFallback = "Couldn’t draw formula, showing source."
        // words: draft
        static let interactivePreview = "Interactive preview"
        // words: draft
        static let sandboxCaption = "No network, no file access"
        // words: draft
        static let expand = "Expand"
        // words: draft
        static let collapse = "Collapse"
        // words: draft
        static func openLinkTitle(_ host: String) -> String { "Open \(host) in your browser?" }
        // words: draft
        static let openLink = "Open link"
        // words: draft
        static let replaceDraft = "Replace draft"
        // words: draft
        static let appendDraft = "Append"
        // words: draft
        static func toolConfirm(app: String, tool: String) -> String { "\(app) is waiting to run \(tool)" }
        // words: draft
        static let waitingForApproval = "Waiting for approval"
        // words: draft
        static let allow = "Allow"
        // words: draft
        static let deny = "Deny"
        // words: draft
        static let captureWindow = "Capture window"
        // words: draft
        static let captureHint = "Click a window, or press Esc."
        // words: draft
        static let capturePermissionTitle = "Allow window capture?"
        // words: draft
        static let capturePermissionNote = "Hypergravity needs Screen Recording to capture the window you click, and Accessibility to read its text. Nothing leaves your Mac until you send."
        // words: draft
        static let captureBlockedApp = "This app can’t be captured for your privacy."
        // words: draft
        static let captureSecureField = "This window has a password field, so it can’t be captured."
        // words: draft
        static let capturePermissionNeeded = "Allow Screen Recording in System Settings, then try again."
        // words: draft
        static let captureAccessibilityNeeded = "Allow Accessibility in System Settings, then try again."
        // words: draft
        static let captureUnverified = "Couldn’t check this window for password fields, so it wasn’t captured."
        // words: draft
        static let captureFailed = "Couldn’t capture that window."
        // words: draft
        static let captureLimitReached = "A message can include at most 4 window captures."
        // words: draft
        static let captureTextUnavailable = "No readable text found."
        // words: draft
        static let captureShortcutHint = "⌘⇧-click in capture mode, Esc cancels"
        // words: draft
        static func windowChip(app: String, size: String) -> String { "Window: \(app), text \(size)" }
        // words: draft
        static let updateMacForPreviews = "Update Hypergravity on your Mac to see previews."
        // words: draft
        static let updateMacForFiles = "Update Hypergravity on your Mac to see files here."
        // words: draft
        static let updateMacForEnv = "Update Hypergravity on your Mac to see keys here."
        // words: draft
        static func readingDoc(_ name: String) -> String { "Reading \(name)" }
        // words: draft
        static func writingDoc(_ name: String) -> String { "Writing \(name)" }
        // words: draft
        static func ocrPage(_ page: Int, of name: String) -> String {
            "Running OCR on page \(CountWords.number(page)) of \(name)"
        }
        // words: draft
        static let previewTooLarge = "This file is over 250 MB, too large to preview here."
        // words: draft
        static let previewChanged = "This file changed while downloading. Try again."
        // words: draft
        static func downloaded(_ done: String, of total: String?) -> String {
            guard let total else { return done }
            return "\(done) of \(total)"
        }
        // words: draft
        static let play = "Play"
        // words: draft
        static let closeEntry = "Back to archive"
        // words: draft
        static let secretMaskedNote = "Sensitive values are hidden in this preview."
        // words: draft
        static let entryTruncated = "Showing the first part of this entry."
        // words: draft
        static let sheets = "Sheets"
        // words: draft
        static let rowColumn = "Row"
        // words: draft
        static let replaceDraftTitle = "Replace your unsent draft?"
        // words: draft
        static let replaceDraftNote = "Your draft won’t change unless you replace it or append to it."
        // words: draft
        static func morePreviews(_ count: Int) -> String {
            CountWords.number(count, "more preview not shown", "more previews not shown")
        }
        // words: draft
        static func queuedWindows(_ count: Int) -> String {
            CountWords.number(count, "window", "windows")
        }
        // words: draft
        static let showPreview = "Show preview"
        // words: draft
        static let previewNotShown = "Preview not shown"
    }

    // MARK: - Moving in: imports, keyboard, and trackers

    enum MovingIn {
        // words: draft
        /// Where: quiet entry link and import sheet heading. Longest: 32.
        static let importLink = "Continue from another tool"
        // words: draft
        static let importHeading = "Continue from another tool"
        // words: draft
        /// Where: search box prompt on the import sheet. Longest: 36.
        static let importSearchPlaceholder = "Search conversations"
        // words: draft
        static func importSearchPlaceholder(_ count: Int) -> String {
            "Search \(CountWords.number(count, "conversation", "conversations"))"
        }
        // words: draft
        /// Where: source filter option showing all external tools. Longest: 16.
        static let importAllSources = "All sources"
        // words: draft
        /// Where: source display names in rows and filter menus. Longest: 16.
        static let importSourceClaude = "Claude Code"
        // words: draft
        static let importSourceCodex = "Codex"
        // words: draft
        static let importSourcePi = "Pi"
        // words: draft
        static let importSourceT3Code = "T3 Code"
        // words: draft
        static let importSourceOther = "Other"
        // words: draft
        /// Where: privacy note under the import search bar. Longest: 140.
        static let importNote = "External passwords, keys, and settings aren’t opened. Project .env values are read only in memory to hide matching secrets."
        // words: draft
        static let importNotePhone = "Scanned on your Mac. External passwords, keys, and settings aren’t opened."
        // words: draft
        /// Where: empty and search-miss lines on the import sheet. Longest: 80.
        static let importEmpty = "Nothing scanned yet. Hypergravity only looks in other tools when you ask."
        // words: draft
        static let importNoMatch = "No matching conversations"
        // words: draft
        /// Where: scan and clear controls on Mac. Longest: 20.
        static let importScan = "Scan this Mac"
        // words: draft
        static let importScanAgain = "Scan again"
        // words: draft
        static let importScanning = "Scanning this Mac"
        // words: draft
        static let importCancel = "Cancel"
        // words: draft
        static let importShowMore = "Show more"
        // words: draft
        /// Where: resume-mode labels in import rows. Longest: 40.
        static let importNativeResume = "Resumes directly"
        // words: draft
        static let importSummaryResume = "Starts with summary and file link"
        // words: draft
        static let importAlreadyImported = "Already in Hypergravity"
        // words: draft
        static let importSummaryOnly = "Summary only"
        // words: draft
        /// Where: group and row counts. Longest: 20.
        static func importItemCount(_ count: Int) -> String { CountWords.number(count, "item", "items") }
        // words: draft
        static func importMessageCount(_ count: Int) -> String { CountWords.number(count, "message", "messages") }
        // words: draft
        /// Where: footer summary for the selected conversation. Longest: 120.
        static func importSelected(title: String, messages: Int, source: String) -> String {
            "Selected: \(title), \(importMessageCount(messages)), \(source)"
        }
        // words: draft
        /// Where: footer resume explanation lines. Longest: 120.
        static func importFooterNative(folder: String, command: String) -> String {
            "Opens in \(folder) using \(command)."
        }
        // words: draft
        static let importFooterCopy = "Opens a copy with a redacted summary and file link."
        // words: draft
        static let importFooterSummary = "Starts a new session with a redacted summary and a link to the original file."
        // words: draft
        static let importFooterCodexNote = "Earlier turns stay in Codex until your next reply."
        // words: draft
        /// Where: footer action buttons. Longest: 24.
        static let importContinue = "Continue session"
        // words: draft
        static let importOpenSession = "Open session"
        // words: draft
        static let importStartWithSummary = "Start with summary"
        // words: draft
        static let importClearIndex = "Clear list"
        // words: draft
        /// Where: confirmation before clearing the cached import index. Longest: 120.
        static let importClearTitle = "Clear scanned conversation list?"
        // words: draft
        static let importClearNote = "Removes the scanned list from Hypergravity only. Files in other tools and existing sessions aren’t changed."
        // words: draft
        /// Where: source and availability error lines. Longest: 110.
        static let importT3CodeError = "Couldn’t read T3 Code’s data on this Mac. Other tools were still scanned."
        // words: draft
        static func importSourceError(_ source: String) -> String {
            "Couldn’t read \(source) on this Mac. Other tools were still scanned."
        }
        // words: draft
        static let importFileMissing = "The original conversation file is no longer on this Mac. Start with the saved summary instead."
        // words: draft
        static let importUpdateMac = "Update Hypergravity on your Mac to import past conversations."
        // words: draft
        static let macOnly = "Do this on your Mac."
        // words: draft
        static let tryAgain = "Try again"
        // words: draft
        static let dismiss = "Dismiss"

        // words: draft
        /// Where: Keyboard settings heading and controls. Longest: 24.
        static let keyboardTitle = "Keyboard"
        // words: draft
        static let keyboardFilter = "Filter commands"
        // words: draft
        static let keyboardResetAll = "Reset all shortcuts"
        // words: draft
        static let keyboardExport = "Export"
        // words: draft
        static let keyboardImport = "Import"
        // words: draft
        static let keyboardChange = "Change"
        // words: draft
        static let keyboardReset = "Reset"
        // words: draft
        static let keyboardReplace = "Replace"
        // words: draft
        static let keyboardFileLabel = "~/.hypergravity/keybindings.json"
        // words: draft
        /// Where: confirmation before resetting all key bindings. Longest: 100.
        static let keyboardResetTitle = "Reset all shortcuts to defaults?"
        // words: draft
        static let keyboardResetNote = "Clears custom shortcuts in keybindings.json. You can export a backup first."
        // words: draft
        /// Where: shortcut scope labels. Longest: 20.
        static let keyboardScopeEverywhere = "Everywhere"
        // words: draft
        static let keyboardScopeComposer = "In message box"
        // words: draft
        static let keyboardScopeChanges = "In Changes"
        // words: draft
        static let keyboardScopeFiles = "In Files"
        // words: draft
        static let keyboardScopeChecks = "In Checks"
        // words: draft
        static let keyboardScopeList = "In session list"
        // words: draft
        /// Where: shortcut validation and file error lines. Longest: 90.
        static func keyboardReservedError(_ keys: String) -> String {
            "\(keys) belongs to macOS and can’t be changed."
        }
        // words: draft
        static func keyboardEditingError(_ keys: String) -> String {
            "\(keys) is used for editing text in this view."
        }
        // words: draft
        static func keyboardClashError(command: String, scope: String) -> String {
            "Already used by \(command) (\(scope))."
        }
        // words: draft
        static let keyboardModifierError = "Add Command, Option, or Control so this doesn’t block typing."
        // words: draft
        static let keyboardLoadError = "Couldn’t load keybindings.json. Previous shortcuts still work."
        // words: draft
        static let keyboardUpdateMac = "Update Hypergravity on your Mac to manage shortcuts."

        // words: draft
        /// Where: Trackers settings heading, empty state, and actions. Longest: 32.
        static let trackersTitle = "Trackers"
        // words: draft
        static let trackersEmpty = "No trackers connected"
        // words: draft
        static let trackersChecking = "Checking sign-in status"
        // words: draft
        static let trackersLinkPR = "Link pull request to issue"
        // words: draft
        static let trackersSignIn = "Sign in"
        // words: draft
        static let trackersSignOut = "Sign out"
        // words: draft
        static let trackersCopyCommand = "Copy command"
        // words: draft
        static let trackersSaveKey = "Save key"
        // words: draft
        static let trackersRemoveKey = "Remove key"
        // words: draft
        /// Where: tracker capability lines. Longest: 64.
        static let trackersCapIssuesAndPRs = "Issues and pull requests"
        // words: draft
        static let trackersCapIssuesOnly = "Issues only, pull requests use your Git host"
        // words: draft
        static let trackersCapPRsOnly = "Pull requests only"
        // words: draft
        static let trackersBitbucketNoIssues = "Issues aren’t enabled on this Bitbucket repository."
        // words: draft
        /// Where: tracker authentication note and states. Longest: 120.
        static let trackersAuthNote = "Signs in with the tracker’s CLI, OAuth, or a scoped key saved in Keychain. Hypergravity never sees your password."
        // words: draft
        static let trackersKeySaved = "Key saved in Keychain"
        // words: draft
        static let trackersKeyMissing = "Not signed in"
        // words: draft
        static let trackersSignedIn = "Signed in"
        // words: draft
        static func trackersSignedInAs(_ account: String) -> String { "Signed in as \(account)" }
        // words: draft
        static let trackersWaitingSignIn = "Waiting for sign-in"
        // words: draft
        static let trackersError = "Sign-in failed"
        // words: draft
        static let trackersUnavailable = "Unavailable"
        // words: draft
        static let trackersUpdateMac = "Update Hypergravity on your Mac to manage trackers."
        // words: draft
        static let trackersOriginChangeWarning = "Changing this address removes the saved key and sign-in."
        // words: draft
        static let trackersIssuesUnavailable = "Issues aren’t available for this project."
        // words: draft
        static let trackersConnectedHeading = "Connected"
        // words: draft
        static let trackersAvailableHeading = "Available"
        // words: draft
        static let trackersKeyField = "Scoped key"
        // words: draft
        static let trackersKeyPlaceholder = "Paste scoped key"
        // words: draft
        static let trackersAccountField = "Account (optional)"
        // words: draft
        static let trackersServerURLField = "Server address (optional)"
        // words: draft
        static let trackersServerURLPlaceholder = "https://tracker.example.com"
        // words: draft
        static let trackersURLError = "Enter an HTTPS address without a key or query."
        // words: draft
        static let trackersKeyRequired = "Enter a key to save."
        // words: draft
        static func trackersRemoveKeyTitle(_ name: String) -> String { "Remove saved key for \(name)?" }
        // words: draft
        static let trackersRemoveKeyNote = "Deletes the key stored in Keychain for this tracker."
        // words: draft
        static func trackersSignOutTitle(_ name: String) -> String { "Sign out of \(name)?" }
        // words: draft
        static let trackersSignOutNote = "Clears this tracker sign-in from Hypergravity."
        // words: draft
        static let trackersOpenSignInPage = "Open sign-in page"
        // words: draft
        static let trackersProjectBindingHeading = "Project trackers"
        // words: draft
        static let trackersNoProjects = "No projects yet. Open a folder in Hypergravity to choose a tracker."
        // words: draft
        static let trackersGitHostLabel = "Git host"
        // words: draft
        static let trackersGitHostNone = "Not detected"
        // words: draft
        static let trackersIssueTrackerLabel = "Issue tracker"
        // words: draft
        static let trackersSameAsGitHost = "Same as Git host"
        // words: draft
        static let trackersProjectKeyField = "Tracker project or team"
        // words: draft
        static let trackersProjectKeyPlaceholder = "LIN, PAY, or org/project"
        // words: draft
        static let trackersBindingSaved = "Project tracker saved"
        // words: draft
        static let trackersBindingCleared = "Project tracker cleared"
        // words: draft
        static let trackersChangeOriginTitle = "Change tracker address?"
        // words: draft
        static let trackersChangeOriginConfirm = "Change address"
        // words: draft
        static let trackersPRURLField = "Pull request address"
        // words: draft
        static let trackersPRURLPlaceholder = "https://github.com/org/project/pull/42"
        // words: draft
        static let trackersPRURLError = "Enter an HTTPS pull request address without a password."
        // words: draft
        static let trackersChooseIssueError = "Choose an issue to link."
        // words: draft
        static func trackersLinkPRConfirmTitle(_ issueKey: String, tracker: String) -> String {
            "Link pull request to \(issueKey) on \(tracker)?"
        }
        // words: draft
        static let trackersLinkPRConfirmButton = "Link pull request"
        // words: draft
        static func trackersLinkPRDone(_ issueKey: String) -> String {
            "Linked pull request to \(issueKey)"
        }
        // words: draft
        static let trackersLinkPRFailed = "Couldn’t link pull request to this issue."
        // words: draft
        /// Where: ConnectionScreen row title leading to ImportScreen. Longest: 24.
        static let importPhoneRowTitle = "Past conversations"
        // words: draft
        /// Where: ConnectionScreen and HomeScreen subtitle once scanned. Longest: 36.
        static func importRowCount(_ count: Int) -> String {
            "\(CountWords.number(count)) found on your Mac"
        }
        // words: draft
        /// Where: ConnectionScreen subtitle when supported but not scanned yet. Longest: 24.
        static let importRowNotScanned = "Not scanned yet"
        // words: draft
        /// Where: ImportScreen loading line before cached items arrive. Longest: 32.
        static let importLoading = "Loading conversations"
        // words: draft
        /// Where: ImportScreen error when loading fails. Longest: 80.
        static let importLoadFailed = "Couldn’t load past conversations. Original files stayed unchanged. Try again."
        // words: draft
        /// Where: ImportScreen error when continuing fails. Longest: 60.
        static let importContinueFailed = "Couldn’t continue this conversation. Try again."
        // words: draft
        /// Where: ImportScreen error when original file is gone and no summary exists. Longest: 90.
        static let importMissingFileNoSummary = "Original file is missing and there’s no saved summary. Other files stayed unchanged."
        // words: draft
        /// Where: ImportScreen note when Mac is unreachable and cached rows are shown. Longest: 80.
        static let importOfflineCached = "Showing cached conversations while your Mac is unreachable."
        // words: draft
        /// Where: ImportScreen Mac-only row title for scan and clear actions. Longest: 32.
        static let importScanClearTitle = "Scan again or clear list"
        // words: draft
        /// Where: TrackersScreen error when loading fails. Longest: 80.
        static let trackersLoadFailed = "Couldn’t load trackers. Try again when your Mac is reachable."
        // words: draft
        /// Where: TrackersScreen when a filter excludes existing adapters. Longest: 32.
        static let trackersNoMatch = "No matching trackers"
        // words: draft
        /// Where: TrackersScreen note when Mac is unreachable and cached rows are shown. Longest: 80.
        static let trackersOfflineCached = "Showing cached tracker status while your Mac is unreachable."
        // words: draft
        /// Where: TrackersScreen filter segment labels. Longest: 14.
        static let trackersFilterAll = "All"
        // words: draft
        static let trackersFilterConnected = "Connected"
        // words: draft
        static let trackersFilterIssues = "Issues"
        // words: draft
        static let trackersFilterPRs = "PRs"
        // words: draft
        /// Where: ConnectionScreen Trackers row summary parts. Longest: 36.
        static let trackersNoneConnected = "No trackers connected"
        // words: draft
        static func trackersRowReady(_ name: String) -> String { "\(name) ready" }
        // words: draft
        static func trackersRowNotSignedIn(_ name: String) -> String { "\(name) not signed in" }
        // words: draft
        static func trackersRowProblem(_ name: String) -> String { "\(name) needs sign-in" }
        // words: draft
        /// Where: ConnectionScreen heading above Colors, Trackers, Past conversations, and Support. Longest: 20.
        static let preferencesHeading = "Settings"
    }

    // MARK: - Preview and proof

    enum Preview {
        // words: draft
        static let lostMac = "Lost connection to Mac"
        // words: draft
        static let blockedPage = "That page is outside this project, so it stays closed."
        // words: draft
        static let noBootedSimulator = "No simulator is running. Start one on your Mac."
        // words: draft
        static let tryAgain = "Try again"
        // words: draft
        static let findOnPage = "Find on page"
        // words: draft
        static let size = "Size"
        // words: draft
        static let zoom = "Zoom"
        // words: draft
        static let next = "Next"
        // words: draft
        static let title = "Preview"
        // words: draft
        static let app = "App"
        // words: draft
        static let simulator = "Simulator"
        // words: draft
        static let window = "Window"
        // words: draft
        static let tablet = "Tablet"
        // words: draft
        static let phone = "Phone"
        // words: draft
        static let fit = "Fit"
        // words: draft
        static let desktop = "Desktop"
        // words: draft
        static let point = "Point"
        // words: draft
        static let record = "Record"
        // words: draft
        static let stopRecording = "Stop recording"
        // words: draft
        static let signIn = "Sign-in"
        // words: draft
        static let proof = "Proof"
        // words: draft
        static let reload = "Reload"
        // words: draft
        static let autoReload = "Auto-reload"
        // words: draft
        static let find = "Find"
        // words: draft
        static let noMatches = "No matches"
        // words: draft
        static let empty = "No running app found for this project"
        // words: draft
        static let looking = "Looking for a running app"
        // words: draft
        static let enterAddress = "Enter address"
        // words: draft
        static func runningOn(_ port: Int) -> String { "App running on port \(port)" }
        // words: draft
        static func overRelay(_ port: Int) -> String { "127.0.0.1:\(port) over relay" }
        // words: draft
        static func console(_ errs: Int, _ fails: Int) -> String {
            let errWord = errs == 1 ? "error" : "errors"
            let failWord = fails == 1 ? "failed load" : "failed loads"
            return "Console: \(errs) \(errWord), \(fails) \(failWord)"
        }
        // words: draft
        static func pinFallback(_ role: String, _ text: String, _ w: Int, _ h: Int) -> String {
            "The \(role) “\(text)”, \(w) by \(h)"
        }
        // words: draft
        static let pinLimit = "A message can include at most 8 pointed items."
        // words: draft
        static let signInNote = "Sign-ins stay inside Preview for this project only. Models never see them directly."
        // words: draft
        static let clearSignIn = "Clear sign-in"
        // words: draft
        static let signInMacOnly = "Sign in inside Preview on your Mac."
        // words: draft
        static let noSimulator = "No iOS simulator is available on this Mac."
        // words: draft
        static let askScreen = "macOS may ask for Screen Recording to show the simulator."
        // words: draft
        static let askAccessibility = "macOS may ask for Accessibility to tap inside the simulator."
        // words: draft
        static let portRefused = "Only apps started by this project can open here."
        // words: draft
        static let openMacView = "Open Preview on your Mac to use the browser."
        // words: draft
        static let updateMac = "Update Hypergravity on your Mac to use Preview and Proof."
        // words: draft
        static let reloadFailed = "Reload failed"
        // words: draft
        static let showOlder = "Show older"
        // words: draft
        static let showAll200 = "Show all 200"
        // words: draft
        static let clear = "Clear"
        // words: draft
        static let back = "Back"
        // words: draft
        static let forward = "Forward"
        // words: draft
        static let cancel = "Cancel"
        // words: draft
        static let confirmSignIn = "Sign in"
        // words: draft
        static let signInOriginLabel = "Site address"
        // words: draft
        static let signInActiveHeading = "Signed-in sites"
        // words: draft
        static let signInNoActive = "No signed-in sites for this project"
        // words: draft
        static let signInInvalidOrigin = "Enter an exact https:// address or a running port on this Mac."
        // words: draft
        static let signInMacAppMissing = "Restart Hypergravity to connect Preview sign-in and proof controls."
        // words: draft
        static let signInBlocked = "Couldn’t clear sign-in because Preview data is still stored. Try again."
        // words: draft
        static let recording = "Recording"
        // words: draft
        static let recordingLimit = "Recording stopped at the 60-second limit."
        // words: draft
        static let recordingTooLarge = "Recording stopped at the 20 MB limit."
        // words: draft
        static let recordingFailed = "Couldn’t record the preview. Try again."
        // words: draft
        static let captureFailed = "Couldn’t capture the preview. Try again."
        // words: draft
        static let findPlaceholder = "Find on page"
        // words: draft
        static let previousMatch = "Previous match"
        // words: draft
        static let nextMatch = "Next match"
        // words: draft
        static let closeFind = "Close find"
        // words: draft
        static let consoleTitle = "Console"
        // words: draft
        static let networkTitle = "Network"
        // words: draft
        static let helperUnavailable = "Hypergravity on your Mac isn’t reachable. Showing last frame."
        // words: draft
        static let connectionRefused = "Couldn’t reach this address. Check that the app is running."
        // words: draft
        static let openPreviewForProof = "Open a running app in Preview to capture proof."
        // words: draft
        static let sizeLabel = "Preview size"
        // words: draft
        static let zoomLabel = "Zoom"
        // words: draft
        static let modeLabel = "Preview mode"
        // words: draft
        static let pinHint = "Hold Option and click an element to point at it."
        // words: draft
        static func afterReading(_ host: String) -> String { "After reading \(host)" }

        // words: draft
        static let removePin = "Remove pointed item"
    }

    enum Proof {
        // words: draft
        static let title = "Proof"
        // words: draft
        static let before = "Before"
        // words: draft
        static let after = "After"
        // words: draft
        static let capture = "Capture proof"
        // words: draft
        static let saveBefore = "Save before"
        // words: draft
        static let stale = "Out of date after edits"
        // words: draft
        static let captureAgain = "Capture again"
        // words: draft
        static let signInWarn = "Captured while signed in. Keep private."
        // words: draft
        static let macOnly = "Captured while signed in. View it on your Mac."
        // words: draft
        static let sliderLabel = "Compare before and after"
        // words: draft
        static let empty = "No proof captured yet"
        // words: draft
        static let emptyNote = "Save a before image, then capture after your changes to compare them here."
        // words: draft
        static let loading = "Loading proof"
        // words: draft
        static let loadFailed = "Couldn’t load this proof. Try again."
        // words: draft
        static let recording = "Recording"
        // words: draft
        static func sliderValue(before: Int, after: Int) -> String {
            "\(before)% \(Self.before), \(after)% \(Self.after)"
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
        guard let apiError = error as? APIError else { return false }
        switch apiError {
        case let .serverError(statusCode, message):
            if statusCode == 405 { return true }
            guard statusCode == 404 else { return false }
            let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            return trimmed.isEmpty || trimmed == "not found"
        default:
            return false
        }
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
            case let .forbidden(message), let .refused(message, _):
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
        case .checking: return "Checking \(agent.displayName)"
        case .missing: return "\(agent.displayName) isn’t installed on your Mac."
        case .signedOut: return "\(agent.displayName) isn’t signed in on your Mac."
        case .tooOld: return "\(agent.displayName) is too old for Hypergravity. Update it on your Mac."
        case .problem: return "\(agent.displayName) isn’t responding."
        }
    }
}

/// Pure keyboard navigation decisions for the grouped WorkerChoice list.
enum PickerNavigation {
    enum EscapeAction: Equatable, Sendable {
        case clearSearch
        case back
        case close
    }

    static func escapeAction(hasQuery: Bool, isDrilledIn: Bool) -> EscapeAction {
        if hasQuery { return .clearSearch }
        if isDrilledIn { return .back }
        return .close
    }

    static func initialHighlight(
        current: String?,
        workerAgentID: String?,
        in entries: [WorkerPickerModel.Entry]
    ) -> String? {
        if let current, entries.contains(where: { $0.id == current }) {
            return current
        }
        if let workerAgentID, entries.contains(where: { $0.id == workerAgentID }) {
            return workerAgentID
        }
        return entries.first?.id
    }

    static func moveHighlight(
        current: String?,
        in entries: [WorkerPickerModel.Entry],
        offset: Int
    ) -> String? {
        guard !entries.isEmpty else { return nil }
        guard let current, let index = entries.firstIndex(where: { $0.id == current }) else {
            return offset >= 0 ? entries.first?.id : entries.last?.id
        }
        let next = min(max(index + offset, 0), entries.count - 1)
        return entries[next].id
    }

    static func enterAction(
        entries: [WorkerPickerModel.Entry],
        highlightedID: String?,
        currentWorker: Worker?,
        isWorking: Bool
    ) -> WorkerPickerModel.Entry? {
        guard !entries.isEmpty else { return nil }
        let target = highlightedID.flatMap { id in entries.first(where: { $0.id == id }) } ?? entries.first
        guard let target else { return nil }
        if isWorking {
            guard let currentWorker, target.id == currentWorker.agentID else { return nil }
        }
        return target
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
            case .invalidURL: return "Enter a remote https:// server address." // words: draft
            case .missingProject: return "Enter a project path." // words: draft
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
        if place.state == .checking {
            return Copy.Places.checkingComputer
        }
        var parts: [String] = []
        if place.kind == .ssh, let version = place.helperVersion, !version.isEmpty {
            parts.append("\(Copy.Places.helperPrefix) \(version)")
        } else if place.state == .helperMissing {
            parts.append(Copy.Places.helperMissing)
        } else if place.state == .offline {
            parts.append(Copy.Places.offline)
        } else if place.state == .needsRemoval {
            parts.append(Copy.Places.needsRemoval)
        }

        let loadedModels = place.models.filter(\.isLoaded).map { "\($0.name) \(Copy.Places.modelLoaded)" }
        let readyAgents = place.agents.filter { $0.state == .ready }.map { "\($0.displayName) ready" } // words: draft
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
            && !remotePlaces(from: places).isEmpty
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
        return places.filter { normalizedPlaceID($0.id) != current }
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

/// Place selection and worker construction rules for `WorkerPicker`.
enum WorkerPlaceSelection {
    static func shouldShowPlaces(support: PlacesFeatureSupport, places: [PlaceInfo]) -> Bool {
        support == .supported && !PlacesScreenState.remotePlaces(from: places).isEmpty
    }

    static func resolvedSelectedPlaceID(
        requested: String?,
        worker: Worker?,
        places: [PlaceInfo]
    ) -> String {
        if let requested, places.contains(where: { $0.id == requested }) {
            return requested
        }
        let workerPlace = PlacesScreenState.normalizedPlaceID(worker?.placeID)
        if places.contains(where: { $0.id == workerPlace }) {
            return workerPlace
        }
        return places.first(where: \.isLocal)?.id ?? PlaceInfo.localID
    }

    static func canPickPlace(
        _ place: PlaceInfo,
        currentWorker: Worker?,
        isWorking: Bool,
        allowsPlaceSwitch: Bool = true
    ) -> Bool {
        guard place.isReady else { return false }
        if isWorking || !allowsPlaceSwitch {
            return PlacesScreenState.normalizedPlaceID(currentWorker?.placeID) == PlacesScreenState.normalizedPlaceID(place.id)
        }
        return true
    }

    static func canPickRemoteModel(
        on place: PlaceInfo,
        currentWorker: Worker?,
        isWorking: Bool,
        allowsPlaceSwitch: Bool = true
    ) -> Bool {
        guard canPickPlace(place, currentWorker: currentWorker, isWorking: isWorking, allowsPlaceSwitch: allowsPlaceSwitch) else {
            return false
        }
        guard isWorking else { return true }
        return currentWorker?.isLocal == true
    }

    static func canPickRemoteAgent(
        _ agent: AgentInfo,
        on place: PlaceInfo,
        currentWorker: Worker?,
        isWorking: Bool,
        allowsPlaceSwitch: Bool = true
    ) -> Bool {
        guard canPickPlace(place, currentWorker: currentWorker, isWorking: isWorking, allowsPlaceSwitch: allowsPlaceSwitch),
              agent.state == .ready else {
            return false
        }
        guard isWorking else { return true }
        return currentWorker?.agentID == agent.id
    }

    static func remoteModelWorker(model: PlaceModel, on place: PlaceInfo) -> Worker {
        Worker(agentID: Worker.local, modelID: model.id, placeID: place.id)
    }

    static func remoteAgentWorker(agent: AgentInfo, modelID: String, on place: PlaceInfo) -> Worker {
        Worker(agentID: agent.id, modelID: modelID, placeID: place.id)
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
        let platform = [place.os ?? place.preflight?.os, place.arch ?? place.preflight?.arch]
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
        static let title = "Night shift"
        // words: draft
        static let lastNight = "Last night"
        // words: draft
        static let queueForTonight = "Queue for tonight"
        // words: draft
        static let slashCommand = "/tonight"
        // words: draft
        static let addFromIssues = "Add from issues"
        // words: draft
        static let editMorningTime = "Edit morning time"
        // words: draft
        static let emptyQueue = "No tasks queued for tonight."
        // words: draft
        static let buildingPlan = "Building tonight’s plan"
        // words: draft
        static let planHeading = "Plan before starting"
        // words: draft
        static let notTouchedNote = "Won’t merge into main, push, comment on PRs, or touch .env or non-Git folders."
        // words: draft
        static let addedToTonight = "Added to tonight"
        // words: draft
        static let nonGitRefusal = "Night shift requires a Git project so each task runs in its own copy."
        // words: draft
        static let changeOnMac = "Change on your Mac."
        // words: draft
        static let olderHelper = "Update Hypergravity on your Mac to use Night shift and Week."
        // words: draft
        static let resumedAfterRestart = "Resumed after restart, kept saved changes in a copy."
        // words: draft
        static let couldNotSave = "Couldn’t update Night shift. Your queue stayed unchanged. Try again."
        // words: draft
        static let morningTimeInvalid = "Choose a morning time between 4:00 AM and 11:00 AM."
        // words: draft
        static let diskFloorInvalid = "Choose a minimum free disk space between 1 GB and 100 GB."
        // words: draft
        static let planStale = "Tonight’s plan changed before starting. Review the updated plan."
        // words: draft
        static let fitsFree = "Fits, free"
        // words: draft
        static func fitsLeft(_ percent: Int) -> String { "Fits, \(CountWords.number(percent))% left" }
        // words: draft
        static let waitsLimitTight = "Waiting, near limit"
        // words: draft
        static let startNight = "Start night"
        // words: draft
        static let starting = "Starting"
        // words: draft
        static let pause = "Pause"
        // words: draft
        static let pausing = "Pausing"
        // words: draft
        static let resume = "Resume"
        // words: draft
        static let stop = "Stop"
        // words: draft
        static let stopping = "Stopping"
        // words: draft
        static let skip = "Skip"
        // words: draft
        static let save = "Save"
        // words: draft
        static let tryAgain = "Try again"
        // words: draft
        static let dismiss = "Dismiss"
        // words: draft
        static let openReport = "Open report"
        // words: draft
        static func reviewDecisions(_ count: Int) -> String {
            count == 1 ? "Review 1 decision" : "Review \(CountWords.number(count)) decisions"
        }
        // words: draft
        static func reviewShort(_ count: Int) -> String { "Review \(CountWords.number(count))" }
        // words: draft
        static func showAll(_ count: Int) -> String { "Show all \(CountWords.number(count))" }
        // words: draft
        static let showFewer = "Show fewer"
        // words: draft
        static func startConfirmTitle(_ count: Int) -> String {
            "Start \(CountWords.number(count, "task", "tasks")) tonight?"
        }
        // words: draft
        static let startConfirmNote = "Each task runs in its own copy. Never merges, pushes, or sends."
        // words: draft
        static func tonightSummary(tasks: Int, target: String?) -> String {
            guard tasks > 0 else { return emptyQueue }
            let countText = CountWords.number(tasks, "task", "tasks")
            if let target, !target.isEmpty {
                return "Tonight, \(countText) queued, morning target \(target)"
            }
            return "Tonight, \(countText) queued"
        }
        // words: draft
        static func lastNightSummary(ready: Int, needsYou: Int, notDone: Int, usd: String? = nil) -> String {
            var parts: [String] = []
            if ready > 0 || (needsYou == 0 && notDone == 0) {
                parts.append("\(CountWords.number(ready)) ready")
            }
            if needsYou > 0 {
                parts.append("\(CountWords.number(needsYou)) \(needsYou == 1 ? "needs" : "need") you")
            }
            if notDone > 0 {
                parts.append("\(CountWords.number(notDone)) not done")
            }
            if let usd, !usd.isEmpty {
                parts.append(usd == "$0" ? "$0" : "about \(usd)")
            }
            return "Last night, " + parts.joined(separator: ", ")
        }
        // words: draft
        static func homeUnreadStrip(ready: Int, needsYou: Int) -> String {
            var parts: [String] = []
            if ready > 0 { parts.append("\(CountWords.number(ready)) ready") }
            if needsYou > 0 { parts.append("\(CountWords.number(needsYou)) \(needsYou == 1 ? "needs" : "need") you") }
            parts.append(openReport)
            return "Last night: " + parts.joined(separator: ", ")
        }
        // words: draft
        static func reportCountsLine(ready: Int, needsYou: Int, notDone: Int) -> String {
            var parts: [String] = []
            if ready > 0 || (needsYou == 0 && notDone == 0) {
                parts.append("\(CountWords.number(ready)) ready")
            }
            if needsYou > 0 {
                parts.append("\(CountWords.number(needsYou)) \(needsYou == 1 ? "needs" : "need") you")
            }
            if notDone > 0 {
                parts.append("\(CountWords.number(notDone)) not done")
            }
            return parts.joined(separator: ", ")
        }
        // words: draft
        static let readyHeading = "Ready"
        // words: draft
        static let needsYouHeading = "Needs you"
        // words: draft
        static let notDoneHeading = "Not done"
        // words: draft
        static let costHeading = "What it cost"
        // words: draft
        static func localCost(tasks: Int) -> String {
            "This Mac, \(CountWords.number(tasks, "task", "tasks")), $0"
        }
        // words: draft
        static func agentCost(name: String, tasks: Int, usd: String) -> String {
            "\(name), \(CountWords.number(tasks, "task", "tasks")), about \(usd)"
        }
        // words: draft
        static func totalTime(_ duration: String) -> String { "Total time \(duration)" }
        // words: draft
        static func asOf(_ time: String) -> String { "As of \(time)" }
        // words: draft
        static func stoppedAt(_ time: String) -> String { "Stopped at \(time)" }
        // words: draft
        static func pluggedInStoppedAt(_ time: String) -> String { "Plugged in, stopped at \(time)" }
        // words: draft
        static func diskLow(free: Double, floor: Double) -> String {
            "Free disk space fell to \(formatGB(free, floor: floor)) GB, minimum is \(formatFloorGB(floor)) GB."
        }
        // words: draft
        static func onBattery(percent: Int?) -> String {
            guard let percent else { return "Mac unplugged, running on battery." }
            return "Mac unplugged, battery at \(CountWords.number(percent))%."
        }
        // words: draft
        static let tooWarm = "Mac too warm, waiting to cool down."
        // words: draft
        static let lowMemory = "Low memory, waiting to start the next task."
    }

    enum Week {
        // words: draft
        static let title = "Week"
        // words: draft
        static let empty = "No finished work in the last 7 days."
        // words: draft
        static let counting = "Counting this week"
        // words: draft
        static let inMainHeading = "In main"
        // words: draft
        static let waitingHeading = "Waiting"
        // words: draft
        static let caughtHeading = "Caught by checks"
        // words: draft
        static let reworkHeading = "Rework by agent"
        // words: draft
        static let spentHeading = "Spent"
        // words: draft
        static let alwaysHere = "Always here"
        // words: draft
        static let loadingSessions = "Loading sessions"
        // words: draft
        static let tryAgain = "Try again"
        // words: draft
        static let dismiss = "Dismiss"
        // words: draft
        static func showAll(_ count: Int) -> String { "Show all \(CountWords.number(count))" }
        // words: draft
        static let showFewer = "Show fewer"
        // words: draft
        static let olderHelper = "Update Hypergravity on your Mac to use Night shift and Week."
        // words: draft
        static func inMainLine(sessions: Int, lines: Int, branch: String = "main") -> String {
            let sessionText = CountWords.number(sessions, "session", "sessions")
            let base = "\(sessionText) reached \(branch)"
            guard lines > 0 else { return base }
            return "\(base), \(CountWords.lines(lines)) verified"
        }
        // words: draft
        static func waitForYou(duration: String, command: String?, project: String?) -> String {
            let cleanCommand = command?.trimmingCharacters(in: .whitespacesAndNewlines)
            let cleanProject = project?.trimmingCharacters(in: .whitespacesAndNewlines)
            guard let cleanCommand, !cleanCommand.isEmpty else {
                return "Sessions waited \(duration) for you."
            }
            let first = "Sessions waited \(duration) for you, mostly for `\(cleanCommand)`."
            guard let cleanProject, !cleanProject.isEmpty else { return first }
            return "\(first) Always allow it in \(cleanProject)?"
        }
        // words: draft
        static func youWaited(duration: String, median: String?) -> String {
            guard let median, !median.isEmpty else { return "You waited \(duration) for agents" }
            return "You waited \(duration) for agents, \(median) median"
        }
        // words: draft
        static func caughtLine(check: String, failures: Int, sessions: Int, removedTests: Int) -> String {
            var parts: [String] = []
            if failures > 0 {
                let failText = CountWords.number(failures, "failure", "failures")
                let sessionText = CountWords.number(sessions, "session", "sessions")
                parts.append("\(check) caught \(failText) in \(sessionText)")
            } else {
                parts.append(check)
            }
            if removedTests > 0 {
                parts.append("\(CountWords.number(removedTests, "test removal", "test removals")) stopped")
            }
            return parts.joined(separator: ", ")
        }
        // words: draft
        static func reworkLine(agent: String, inMain: Int, followUps: Int, undone: Int) -> String {
            var parts = ["\(CountWords.number(inMain)) in main"]
            if followUps > 0 {
                let fixText = followUps == 1 ? "1 needed a follow-up fix" : "\(CountWords.number(followUps)) needed follow-up fixes"
                parts.append(fixText)
            }
            if undone > 0 {
                parts.append("\(CountWords.number(undone)) undone")
            }
            return "\(agent): " + parts.joined(separator: ", ")
        }
        // words: draft
        static func spentLine(agent: String, read: String, cachePercent: Int?, usd: String?) -> String {
            var parts = ["\(read) read"]
            if let cachePercent, cachePercent > 0 {
                parts.append("\(CountWords.number(cachePercent))% cached")
            }
            if let usd, !usd.isEmpty {
                parts.append(usd == "$0" ? "$0" : "about \(usd)")
            }
            return "\(agent): " + parts.joined(separator: ", ")
        }
        // words: draft
        static func localSpentLine(agent: String, read: String) -> String {
            "\(agent): \(read) read, $0"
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
        guard !source.isEmpty else { return "Limit reached. \(line)" } // words: draft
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

    static func reconciledSelection(
        first: String,
        second: String,
        defaultAgentID: String?,
        availableIDs: [String]
    ) -> (first: String, second: String) {
        let resolvedFirst: String
        if availableIDs.contains(first) {
            resolvedFirst = first
        } else if let defaultAgentID, availableIDs.contains(defaultAgentID) {
            resolvedFirst = defaultAgentID
        } else {
            resolvedFirst = availableIDs.first ?? ""
        }
        let resolvedSecond: String
        if availableIDs.contains(second), second != resolvedFirst {
            resolvedSecond = second
        } else {
            resolvedSecond = availableIDs.first { $0 != resolvedFirst } ?? ""
        }
        return (resolvedFirst, resolvedSecond)
    }

    static func startValidationError(
        isGitRepo: Bool,
        isSupported: Bool,
        prompt: String,
        firstAgentID: String?,
        secondAgentID: String?,
        availableAgentIDs: Set<String>? = nil
    ) -> String? {
        guard isSupported else { return Copy.Workers.racesUnavailable }
        guard isGitRepo else { return Copy.Workers.raceNeedsGit }
        let first = firstAgentID?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let second = secondAgentID?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !first.isEmpty, !second.isEmpty, first != second else {
            return Copy.Workers.raceNeedTwoAgents
        }
        if let availableAgentIDs, !availableAgentIDs.contains(first) || !availableAgentIDs.contains(second) {
            return Copy.Workers.raceNeedTwoAgents
        }
        guard !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return Copy.Workers.racePromptRequired
        }
        return nil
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
    struct AgentChoice: Equatable, Identifiable, Sendable {
        let id: String
        let name: String
    }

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

    static func availableAgentChoices(
        agents: [AgentInfo],
        hasLocalModel: Bool,
        device: AgentInfo.Device = .this
    ) -> [AgentChoice] {
        var choices = agents
            .filter { $0.state == .ready }
            .map { AgentChoice(id: $0.id, name: $0.displayName) }
        if hasLocalModel {
            choices.append(AgentChoice(id: Worker.local, name: Copy.Places.local(on: device)))
        }
        return choices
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

    static let approvalFaceReason = NotificationCopy.faceReason
    static let approvalNoPasscode = NotificationCopy.noPasscode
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
        let lowered = message.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return lowered == "source_file_missing"
            || lowered.contains("source file")
            || lowered.contains("original file")
            || lowered.contains("original conversation file")
            || lowered.contains("file removed")
            || lowered.contains("file missing")
            || lowered.contains("no longer on this mac")
    }
}
