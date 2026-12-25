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
        static let look = "Review"

        /// Where: a button. When: an older helper on the Mac, which sends no words of its own,
        /// waits for a yes to a command or a change. Longest: 14.
        static let allow = "Allow"

        /// Where: plain words next to `allow`. When: the same. Says no to this one thing, and the
        /// agent goes on without it. Longest: 10.
        static let refuse = "Deny"

        // words: draft
        /// Where: on the Mac the tip of the button "Always here" beside `allow`, on the page with
        /// the whole command one quiet line below it, and VoiceOver on both. When: the agent asks
        /// to run a command. From then on exactly this command runs in this project without
        /// asking, and nothing else does. Longest: 70.
        static let alwaysNote = "Always here allows exactly this command in this project from now on."

        /// Where: a button. When: the agent asked a question and waits. On the iPhone it opens
        /// the page with the question, on the Mac it sends what was chosen or typed. Longest: 14.
        static let answer = "Answer"

        /// Where: plain red words in the row. When: something is under way: the agent, the checks
        /// or a merge, or the agent has asked a question and nobody wants to answer it. Ends it at
        /// once. Longest: 10.
        static let stop = "Stop"

        /// Where: a button. When: the last run ended before the work was over. Asks the agent to
        /// finish what is still open. Longest: 14.
        static let goOn = "Continue"

        /// Where: the sentence. When: the agent waits for a person, but what it asks has not
        /// arrived on this device yet. Usually for less than a second. Longest: 40.
        static let waits = "Waiting for you"

        /// Where: the sentence. When: the last question was answered, no files were changed, and
        /// the person is looking at the answer right now. Longest: 40.
        static let answered = "Answered"

        /// Where: the sentence. When: the connection to the Mac was lost while the agent was
        /// working. It probably goes on, but nobody knows. Longest: 60.
        static let lostTouch = "Lost connection to Mac while working"

        /// Where: the end of the sentence. When: the agent has a plan and works on one of its
        /// steps. `line` is what it does, such as "Writes `importer.py`". Longest addition: 18.
        static func step(_ line: String, _ number: Int, of count: Int) -> String { "\(line), step \(number) of \(count)" }

        /// Where: small, below the sentence. When something ended, and how long it took. `time`
        /// is "1:41 PM" or "3 Dec", `duration` is "2 min 10 s". Longest: 34.
        static func ended(_ time: String, after duration: String) -> String { "\(time), took \(duration)" }

        /// Where: VoiceOver only, for the button `stop`. Longest: 30.
        static let stopSpoken = "Stop current action"

        /// Where: VoiceOver only, as a hint on the sentence. When: a tap opens the whole command,
        /// change, question or list of steps. Longest: 60.
        static let opensAll = "Shows full details"

        /// Where: an error line above the message box. When: a button was pressed, but the
        /// session had moved on in the meantime, so nothing was done. The row already shows the
        /// new state. Longest: 120.
        static let changedMeanwhile = "Session state changed, so nothing was done. Review the updated state."
    }

    // MARK: - The marks before a session

    /// Where: VoiceOver only, for the small mark before a title or a sentence. Longest each: 20.
    enum Mark {
        static let working = "Working"
        /// A person has to do something.
        static let needsYou = "Needs you"
        /// Finished, and there is something to do with it.
        static let ready = "Ready"
        static let done = "Done"
        /// It ended before the work was over.
        static let stopped = "Stopped"
        static let failed = "Failed"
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
        /// When: the button was "Sort it out". The agent got both versions of the lines. `branch` is
        /// usually "main".
        static func fixClash(_ branch: String) -> String { "Asked agent to resolve the clash with \(branch)" }
        /// When: the button was "Continue" or "Try again", after the last run had ended too early.
        static let goOn = "Asked agent to continue"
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
        // words: draft
        static func elsewhere(from device: AgentInfo.Device) -> String {
            "Signing in on your \(device == .mac ? "iPhone" : "Mac"). Finish there, or cancel and start here."
        }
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
}
