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
        static let look = "Look at it"

        /// Where: a button. When: an older helper on the Mac, which sends no words of its own,
        /// waits for a yes to a command or a change. Longest: 14.
        static let allow = "Allow"

        /// Where: plain words next to `allow`. When: the same. Says no to this one thing, and the
        /// agent goes on without it. Longest: 10.
        static let refuse = "No"

        /// Where: a button. When: the agent asked a question and waits. On the iPhone it opens
        /// the page with the question, on the Mac it sends what was chosen or typed. Longest: 14.
        static let answer = "Answer"

        /// Where: plain red words in the row. When: something is under way: the agent, the checks
        /// or a merge, or the agent has asked a question and nobody wants to answer it. Ends it at
        /// once. Longest: 10.
        static let stop = "Stop"

        /// Where: a button. When: the last run ended before the work was over. Asks the agent to
        /// finish what is still open. Longest: 14.
        static let goOn = "Go on"

        /// Where: the sentence. When: the agent waits for a person, but what it asks has not
        /// arrived on this device yet. Usually for less than a second. Longest: 40.
        static let waits = "Waits for you"

        /// Where: the sentence. When: the last question was answered, no files were changed, and
        /// the person is looking at the answer right now. Longest: 40.
        static let answered = "Answered"

        /// Where: the sentence. When: the connection to the Mac was lost while the agent was
        /// working. It probably goes on, but nobody knows. Longest: 60.
        static let lostTouch = "It was working when the Mac stopped answering"

        /// Where: the end of the sentence. When: the agent has a plan and works on one of its
        /// steps. `line` is what it does, such as "Writes `importer.py`". Longest addition: 18.
        static func step(_ line: String, _ number: Int, of count: Int) -> String { "\(line), step \(number) of \(count)" }

        /// Where: small, below the sentence. When something ended, and how long it took. `time`
        /// is "1:41 PM" or "3 Dec", `duration` is "2 min 10 s". Longest: 34.
        static func ended(_ time: String, after duration: String) -> String { "\(time), after \(duration)" }

        /// Where: VoiceOver only, for the button `stop`. Longest: 30.
        static let stopSpoken = "Stop it"

        /// Where: VoiceOver only, as a hint on the sentence. When: a tap opens the whole command,
        /// change, question or list of steps. Longest: 60.
        static let opensAll = "Shows all of it"

        /// Where: an error line above the message box. When: a button was pressed, but the
        /// session had moved on in the meantime, so nothing was done. The row already shows the
        /// new state. Longest: 120.
        static let changedMeanwhile = "Something has changed in the meantime. Look at it again."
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
        static func all(_ count: Int) -> String { "Show all \(count)" }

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
        static let loadsOne = "Your Mac loads one when you start."

        /// Where: below a title. When: a question is open and its words are not known on this
        /// device yet. Longest: 40.
        static let asks = "Asks you something"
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
        static let looksForChecks = "looks for checks"
        /// Checks of another project run first.
        static let checksWait = "checks wait"
        static let checksRun = "runs checks"
        /// There is no result, or files changed after the last one.
        static let notChecked = "not checked yet"
        static let checksStopped = "checks stopped"
        static func passed(_ count: Int) -> String { "\(count) passed" }
        /// The output did not say how many.
        static let checksPassed = "checks passed"
        static func failed(_ count: Int) -> String { "\(count) failed" }
        static let checksFailed = "checks failed"
        /// Nobody else changed the same lines, neither in the main branch nor in other work.
        static let noClash = "no clash"
        static let looksForClashes = "looks for clashes"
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
        static func lost(_ count: Int) -> String { "\(CountWords.lines(count)) lost" }
        /// It was merged, but it is not certain that these lines arrived.
        static func notFound(_ count: Int) -> String { "\(CountWords.lines(count)) not found" }
        static func looksIn(_ branch: String) -> String { "looks in \(branch)" }
        /// Several of these are being found out at once, right after something has changed. It
        /// stands for a second or less.
        static let looksAtTheRest = "looks at the rest"

        /// Where: VoiceOver only. The name of the whole line, then what a tap on each fact does.
        /// Longest each: 60.
        static let all = "Facts about this work"
        static let opensChanges = "Shows what changed"
        static let opensChecks = "Shows the checks"
        static let opensClash = "Shows both sides"
        static let opensMain = "Shows what is in the main branch"
    }

    // MARK: - The page Checks

    enum Checks {
        /// Where: the name of the page, on the iPhone at its top, on the Mac as a tab. Longest: 12.
        static let name = "Checks"
        /// Where: the page of the Mac app's settings that lists all keys. Longest: 40.
        static let key = "Show or hide the checks"

        /// Where: the large title of the page, one of the following. Longest each: 48.
        /// When: the project is being searched for commands that check it.
        static let looking = "Looking for checks"
        /// When: nothing was found.
        static let nothing = "No checks found"
        /// When: some were found, but nobody has said yet which of them may run.
        static let choose = "No checks chosen yet"
        /// When: the person changes a choice made earlier.
        static let chooseAgain = "Which checks to run"
        /// When: some are chosen, and there is no result for this work.
        static let notRun = "Not checked yet"
        /// When: there is a result, but files were changed after it.
        static let old = "Not checked since the last change"
        /// When: checks of other work run first.
        static let waiting = "Waits for other checks"
        /// When: they run. `name` is a command such as "pytest". Longest without the name: 12.
        static func running(_ name: String) -> String { "Runs \(name)" }
        static let runningSome = "Runs the checks"
        /// When: a person stopped them.
        static let stopped = "The checks were stopped"
        /// When: they are over, with numbers from the output.
        static func numbers(passed: Int, failed: Int) -> String {
            if failed == 0 { return "\(passed) passed" }
            return passed == 0 ? "\(failed) failed" : "\(passed) passed, \(failed) failed"
        }
        /// When: they are over, and the output has no numbers.
        static func passed(_ name: String) -> String { "\(name) passed" }
        static func allPassed(_ count: Int) -> String { "All \(count) passed" }
        static func failed(_ name: String) -> String { "\(name) failed" }
        static func someFailed(_ failed: Int, of count: Int) -> String { "\(failed) of \(count) failed" }

        /// Where: one or two sentences below the title. Longest each: 220.
        /// When: nothing was found. Says what checks are and that the project's files name none.
        static func nothingNote(_ project: String) -> String {
            "Checks are the commands with which \(project) tests or builds itself. Nothing in its files names one. If you know one, write it here."
        }
        /// When: choosing for the first time. It has to say that these are commands of the
        /// project that run its code on the Mac, and that one chooses once for the whole project.
        static func chooseNote(_ project: String) -> String {
            "These commands of \(project) can show whether it still works. Choose which ones Hypergravity may run on your Mac. "
                + "You choose once, for the whole project."
        }
        /// When: changing the choice.
        static func chooseAgainNote(_ project: String) -> String { "They count for all work in \(project)." }
        /// When: chosen, never run for this work.
        static func notRunNote(_ names: [String], _ project: String) -> String {
            names.count == 1 ? "\(names[0]) is chosen for \(project)." : "\(names.count) checks are chosen for \(project)."
        }
        /// When: the result is out of date. `sum` is what came out ("34 passed"), `time` is when.
        static func oldNote(_ sum: String, _ time: String?) -> String { "Before that: \(sum)\(time.map { ", \($0)" } ?? "")." }
        /// When: waiting. Why only one runs at a time.
        static let waitingNote = "Only one project is checked at a time, so that the Mac stays usable."
        /// When: running in a thrown-away copy that holds exactly the files of this work, so
        /// nothing else can influence the result.
        static let inCopy = "In a clean copy of exactly these files."
        /// When: running in the folder itself, because the project needs more than its files.
        static let inFolder = "In the folder itself."
        /// When: the same two, after it is over.
        static let wasInCopy = "Ran in a clean copy of exactly these files."
        static let wasInFolder = "Ran in the folder itself."

        /// Where: a small heading above the first lines of the first failure. Longest: 50.
        static let firstFailure = "The first failure"
        /// When: several checks ran. `name` is the one that failed first.
        static func firstFailure(in name: String) -> String { "The first failure, in \(name)" }

        /// Where: at the right end of the row of one check, before the seconds. Longest each: 14.
        static func rowPassed(_ count: Int) -> String { count > 0 ? "\(count) passed" : "passed" }
        static func rowFailed(_ count: Int) -> String { count > 0 ? "\(count) failed" : "failed" }
        static let rowStopped = "stopped"

        /// Where: below the names of the tests that failed, when there are more than eight.
        /// Longest: 20.
        static func moreFailed(_ count: Int) -> String { "and \(count) more" }

        /// Where: plain words below a check. Opens and closes what it printed. `lines` is "142
        /// lines". Longest: 36.
        static func showOutput(_ lines: String) -> String { "Show the output, \(lines)" }
        static let hideOutput = "Hide the output"

        /// Where: a switch below the checks, with a line below it. When on, the chosen checks run
        /// by themselves after every run that changed files. Longest: 40, the lines 70.
        static let byItself = "Run them after every change"
        static let byItselfOn = "As soon as an agent has changed something here."
        static let byItselfOff = "They run only when you ask for it."

        /// Where: plain words at the end of the page. Leads to the list of all checks. `more` is
        /// how many are not chosen. Longest: 36.
        static func chooseOthers(_ more: Int) -> String { more > 0 ? "Choose checks, \(more) more here" : "Choose checks" }

        /// Where: a small heading above a field for a command, below the checks that were found, or
        /// alone where nothing was found. What is typed there runs together with the ticked ones.
        /// Longest: 50.
        static let own = "Or a command of your own"

        /// Where: at the start of a command that does not run at the top of the project but in
        /// one of its folders. Longest without the folder: 6.
        static func command(_ command: String, in folder: String) -> String { "\(command)  in \(folder)" }

        /// Where: the box with what a running check prints. When: it has printed nothing so far.
        /// Longest: 40.
        static let printsNothing = "Nothing printed yet"
        /// Where: VoiceOver only, the name of that box. Longest: 40.
        static let output = "Output so far"
        /// Where: a small button over the box. When: someone has scrolled up while it runs. Leads
        /// back to the newest line. Longest: 20.
        static let toEnd = "To the end"

        /// Where: the button at the bottom of the page. Longest each: 14.
        /// Saves the ticked checks for the whole project and runs them.
        static let useThese = "Run these"
        /// The same, when nothing was found and a command was typed.
        static let useOwn = "Run it"
        /// The same, when none is ticked any more: from now on none run.
        static let useNone = "Run none"
        static let cancel = "Cancel"
        static let run = "Run checks"
        static let runAgain = "Run again"
        static let stop = "Stop"
        /// When nothing was found.
        static let lookAgain = "Look again"
    }

    // MARK: - The page about the main branch

    /// In all of these `branch` is the real name of the branch the work belongs into, usually
    /// "main". Such a name can be long, so the lengths do not count it.
    enum Main {
        /// Where: the name of the page, on the iPhone at its top, on the Mac as a tab.
        static func name(_ branch: String) -> String { branch }

        /// Where: the large title of the page, one of the following. Longest each: 48.
        /// When: it is being merged right now.
        static func landing(_ branch: String) -> String { "On its way into \(branch)" }
        /// When: nobody has merged it yet, or merging stopped before anything was changed.
        static func open(_ branch: String) -> String { "Not in \(branch) yet" }
        /// When: it was merged, and every line that it added was found there.
        static func isIn(_ lines: Int, _ branch: String) -> String {
            lines > 1 ? "All \(lines) lines are in \(branch)" : "All of it is in \(branch)"
        }
        /// When: it was merged, but these lines are not there. Something went wrong.
        static func lost(_ lines: Int, _ branch: String) -> String { "\(CountWords.lines(lines)) did not arrive in \(branch)" }
        /// When: it was merged, but the files were changed so much afterwards that some lines
        /// cannot be followed. That may be fine.
        static func unclear(_ lines: Int, _ branch: String) -> String { "\(CountWords.lines(lines)) not found in \(branch)" }
        /// When: it was merged a moment ago, and every line is being looked for.
        static func looking(_ branch: String) -> String { "Looks for every line in \(branch)" }

        /// Where: one or two sentences below the title. Longest each: 200.
        /// When: merging stopped, and the reason stands above this in one sentence of the Mac.
        /// Nothing was lost and nothing is half done.
        static func unchangedNote(_ branch: String) -> String { "\(branch) is as it was before." }
        /// When: not merged yet. `commits` and `files` that are not committed would go there.
        static func openNote(commits: Int, files: Int, _ branch: String) -> String {
            let parts = [commits > 0 ? (commits == 1 ? "1 commit" : "\(commits) commits") : nil, files > 0 ? "changes in \(CountWords.files(files))" : nil]
            let what = parts.compactMap { $0 }.joined(separator: " and ")
            return what.isEmpty ? "" : "\(what.prefix(1).uppercased() + what.dropFirst()) would go into \(branch)."
        }
        /// When: the same, and the branch has commits that this work does not know yet.
        static func behindNote(_ commits: Int, _ branch: String) -> String {
            "\(branch) has \(commits == 1 ? "1 new commit" : "\(commits) new commits"), which \(commits == 1 ? "is" : "are") taken in first."
        }
        /// When: lines are missing.
        static let lostNote = "They were part of this work and are not there any more."
        /// The same, when the lines and the commits that took them out follow below.
        static let lostNoteWithLines = "They were part of this work and are not there any more. Below is what took them out."
        /// When: some lines were not found.
        static let unclearNote = "The files were changed a lot afterwards, so this can be fine. Look at them to be sure."

        /// Where: a small heading above the steps. When: not merged yet. The steps say what the
        /// button will do. Longest: 40.
        static let stepsAhead = "What merging does"

        /// Where: the steps of merging, one below the other, each with a mark: done, under way,
        /// still to come. They are read both before ("what it will do") and while it runs.
        /// Longest each: 44.
        /// Commits what is not committed yet.
        static let commit = "Commit the open changes"
        /// Looks whether the branch has changed the same lines in the meantime.
        static func compare(_ branch: String) -> String { "Look at what is new in \(branch)" }
        /// Joins what is new there with this work, in this work's own copy.
        static let takeIn = "Take in what is new"
        /// Runs the chosen checks on the result, before anything is changed in the branch.
        static let check = "Run the checks"
        static func merge(_ branch: String) -> String { "Merge into \(branch)" }
        /// Looks whether every line that this work added is really there afterwards.
        static func prove(_ branch: String) -> String { "Look for every line in \(branch)" }

        /// Where: at the left of short facts, with the value at the right. When: merged.
        /// Longest each: 14, the values 40.
        static let merged = "Merged"
        static let checked = "Checked"
        static let leftOver = "Left over"
        /// When: someone has changed some of its lines in main since then, on purpose. The value is
        /// "3 lines".
        static let changedLater = "Changed later"
        /// The value of `checked`.
        static func checkedValue(_ passed: Int) -> String { passed > 0 ? "\(passed) passed" : "passed" }
        /// The value of `leftOver`. The work had a folder of its own, a copy of the project. It is
        /// still on the disk, and nothing in it is missing in the branch.
        static let copyLeft = "Its own copy. Nothing in it is missing"
        /// The same, after the copy was removed.
        static let nothingLeft = "Nothing"

        /// Where: a small heading above the commits of this work. Longest: 30.
        static let commits = "Commits"

        /// Where: a small line above lines that did not arrive. `path` is a file.
        static func place(_ path: String, line: Int?) -> String { line.map { "\(path), line \($0)" } ?? path }
        /// Where: a small line below them. When: it is known which commit dropped them. `title` is
        /// the commit's, `author` a name or nothing, `time` such as "1:41 PM". Longest without
        /// these: 20.
        static func takenOut(_ title: String, author: String?, time: String?) -> String {
            let by = [author.map { "by \($0)" }, time].compactMap { $0 }.joined(separator: ", ")
            return "Taken out with “\(title)”\(by.isEmpty ? "" : " \(by)")"
        }
        /// The other way round: this work had deleted the lines, and they are there again.
        static func broughtBack(_ title: String, author: String?, time: String?) -> String {
            let by = [author.map { "by \($0)" }, time].compactMap { $0 }.joined(separator: ", ")
            return "Brought back with “\(title)”\(by.isEmpty ? "" : " \(by)")"
        }
        /// The same, when nobody knows with which commit. Longest: 60.
        static let isBack = "This work took them out, and they are there again."
        /// Where: below the lines. When: there are more at this place than can be shown. Longest: 24.
        static func more(_ count: Int) -> String { "and \(count) more \(count == 1 ? "line" : "lines")" }
        /// Where: in place of the lines. When: the Mac could not say which ones. Longest: 80.
        static let linesUnknown = "Which lines these are could not be found out."
    }

    // MARK: - The page about a clash

    enum Clash {
        /// Where: the name of the page, on the iPhone at its top, on the Mac as a tab. Two sides
        /// have changed the same lines. Longest: 12.
        static let name = "Clash"

        /// Where: the large title of the page, one of the following. Longest each: 48, names of
        /// files not counted. When: both sides are being fetched.
        static let looking = "Looking at both sides"
        /// When: by now there is none any more, for example because the other side has changed.
        static let gone = "Nothing clashes any more"
        /// When: the same lines were changed in one or more places of one file.
        static func places(_ count: Int, in file: String) -> String { "\(count == 1 ? "One place" : "\(count) places") in \(file)" }
        /// When: in several files.
        static func places(_ count: Int, files: Int) -> String { "\(count) places in \(files) files" }
        /// When: only whole files clash, see `wholeNote`.
        static func whole(_ file: String) -> String { "\(file) clashes as a whole" }
        static func whole(_ count: Int) -> String { "\(count) files clash as a whole" }
        /// When: both.
        static func both(_ places: String, _ whole: String) -> String { "\(places), and \(whole)" }
        /// When: both changed the same file, but different lines. That is no clash, Git joins it
        /// by itself. `file` is a name, or "3 files".
        static func sameFile(_ file: String) -> String { "Both changed \(file)" }
        /// Where: the sentence below that title. Longest: 160.
        static let sameFileNote = "They changed different lines, so both can go in as they are."

        /// Where: small labels above the lines of a place, one below the other: what both started
        /// from, then this session's lines below its name, then the other side's below its name.
        /// Longest: 20.
        static let before = "Before"
        /// Where: in place of the lines of one side. When: it deleted them. Longest: 40.
        static let removed = "Removed them"
        /// When: it has the lines as they were before. Longest: 40.
        static let unchanged = "Left them as they were"
        /// Where: in place of the lines below `before`. When: there was nothing at this place, and
        /// both sides put something there. Longest: 60.
        static let bothAdded = "Both added something at the same place."
        /// Where: below the path of a file. When: it cannot be shown line by line: one side deleted
        /// it and the other changed it, or it is a picture or the like that both changed.
        /// Longest: 90.
        static let wholeNote = "Both changed it in a way that cannot be shown line by line."
        /// Where: the label of the other side. When: its work is in the main branch already.
        /// Longest without the names: 6.
        static func label(_ title: String, in branch: String) -> String { "\(title), in \(branch)" }
        /// Where: the same. When: its name is not known. Longest: 30.
        static let someone = "Other work"

        /// Where: one quiet sentence at the end. When: the clash is with the main branch, and the
        /// button "Sort it out" stands below. Says what that button does: the agent of this
        /// session gets both versions and what each of them wanted, takes in what is new in the
        /// branch, and changes the lines so that both work. Longest: 180.
        static func fixNote(_ branch: String) -> String {
            "The agent takes in what is new in \(branch), sees both versions and what each wanted, and changes the lines so that both work."
        }
        /// When: the clash is with work that is not in the main branch either. Nobody has to do
        /// anything now: whoever is merged second has to take the other's lines in. Longest: 180.
        static func laterNote(_ branch: String) -> String {
            "Nothing has to be done now. Whichever goes into \(branch) second takes the other in."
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
        static let ask = "Reads and answers. Changes nothing."
        /// The stop "Plan".
        static let plan = "Reads and says first what it would do. Changes nothing."
        /// The stop "Agent".
        static let agent = "Does the work. Asks before it changes a file or runs a command."
        /// The stop "Agent", with `asksForFiles` turned off.
        static let agentWithFiles = "Does the work and changes files. Asks before it runs a command."
        /// The stop "Auto". Choosing it leads to a question of its own.
        static let auto = "Does the work and asks for nothing."

        /// Where: a switch below that line, on for every new session. When: only the stop "Agent"
        /// uses it. While it is off, files are changed without a question, and commands are still
        /// asked for. Longest: 34.
        static let asksForFiles = "Ask before it changes a file"
        /// Where: under the switch. When: another stop than "Agent" is chosen, so the switch rests.
        /// Longest: 60.
        static let asksForFilesRests = "Counts for Agent."
    }

    enum Box {
        /// Where: VoiceOver only, for the small drawing of a picture in the box on the iPhone. It
        /// opens the photo library. Longest: 30.
        static let addPicture = "Add a picture"
        /// Where: the same drawing. When: a picture is being made smaller for sending. Longest: 40.
        static let addingPicture = "Adding a picture"
        /// Where: VoiceOver only, for the choice of who works, in the box on the iPhone. `name` is a
        /// model or an agent. Longest without `name`: 20.
        static func worker(_ name: String) -> String { "Model, \(name)" }
    }

    // MARK: - The list of changes

    enum Changes {
        /// Where: under the name of a file in the list of changes. When: several sessions, or a
        /// person, work in the same folder, and this file was not changed by this session. `how`
        /// is "Changed", "New" or "Deleted". Longest without `how`: 30.
        static func byOthers(_ how: String) -> String { "\(how), not by this session" }

        /// Where: VoiceOver only, for one line of a file, where the eye sees green or red. `line` is
        /// the code itself. Longest without `line`: 20.
        static func added(_ line: String) -> String { "Added: \(line)" }
        static func removed(_ line: String) -> String { "Removed: \(line)" }

        /// Where: a quiet line under the title of the list. When: there are thousands of new files
        /// or very large ones that Git does not know, for example in `node_modules`. They are only
        /// counted, are not in the list, and no commit takes them. Longest: 120.
        static func leftOut(_ files: Int, _ places: [String]) -> String {
            let count = files == 1 ? "1 new file" : "\(files.formatted()) new files"
            return "\(count)\(places.first.map { " in \($0)" } ?? "") \(files == 1 ? "is" : "are") left out, here and in every commit."
        }
    }

    // MARK: - Commit and pull request

    enum Git {
        /// Where: above the button that commits, in the side panel on the Mac and on the page for
        /// it on the iPhone. When: someone wants
        /// to open a pull request while there are changes that are not committed. A pull request
        /// can only hold commits, so they have to be committed first, and the form for the pull
        /// request comes right after. Longest: 120.
        static let commitFirst = "A pull request holds commits. Commit the changes first, then it goes on from here."
        /// Where: above a field for the name of a new branch. When: someone wants to open a pull
        /// request, but the work is on the main branch itself. After this the form goes on.
        /// Longest: 120.
        static func branchFirst(_ branch: String) -> String { "This is \(branch) itself. A pull request needs a branch of its own." }
        /// Where: instead of the form. When: the project is not on GitHub, or the program that
        /// talks to GitHub is missing or not signed in. Longest: 120.
        static let noGitHub = "Pull requests need a repository on GitHub and the program gh, signed in."
        /// Where: instead of the form. When: there is no commit yet that main does not have.
        /// Longest: 80.
        static let nothingToAsk = "There are no commits for a pull request yet."
        /// Where: plain words that put the form away. Longest: 14.
        static let notNow = "Not now"
    }

    // MARK: - What the app asked for the person

    /// A button such as "Fix them" makes Hypergravity write a message to the agent. In the
    /// conversation it is not a bubble like the person's own words but one quiet line, which opens
    /// to the whole message. Longest each: 50, names not counted.
    enum Asked {
        /// When: the button was "Fix them". The agent got the names of the failed checks and what
        /// they printed.
        static let fixChecks = "Asked it to fix the failed checks"
        /// When: the button was "Sort it out". The agent got both versions of the lines. `branch` is
        /// usually "main".
        static func fixClash(_ branch: String) -> String { "Asked it to sort out the clash with \(branch)" }
        /// When: the button was "Go on" or "Try again", after the last run had ended too early.
        static let goOn = "Asked it to go on"
        /// When: another button of a newer helper, which this app does not know.
        static let something = "Asked it for something"
        /// Where: VoiceOver only, as a hint on that line. Longest: 60.
        static let opens = "Shows the whole message"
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
        static let note = "These run on this Mac with your own sign-in and plan. Hypergravity never sees a password."

        /// Where: small, under the name of an agent. When: it is being looked for, which takes a
        /// second or two. Longest: 40.
        static let checking = "Looks for it"
        /// When: it is signed in and can work. Longest: 20.
        static let ready = "Ready"
        /// The same, when its plan is known. `plan` is "Plus", "Pro 100" or "Max". Longest without
        /// it: 20.
        static func ready(_ plan: String) -> String { "Ready, \(plan)" }
        /// Where: after that. When: the program is the one inside another app of its maker. `app`
        /// is "ChatGPT" or "Gemini". Longest without it: 24.
        static func inside(_ app: String) -> String { "the one inside \(app)" }

        /// Where: buttons of one agent, one of the following. Longest each: 18.
        /// When: nobody is signed in, and signing in is possible from this device. Opens the page
        /// of the maker.
        static let signIn = "Sign in"
        /// When: it has to be signed in or updated in Terminal. Copies the command that stands
        /// above the button.
        static let copyCommand = "Copy the command"
        /// The same button and the one for the code, for two seconds after a click.
        static let copied = "Copied"
        /// When: it is not installed. Opens the page of the maker.
        static let get = "Get it"
        /// When: someone is signing in right now. Ends that.
        static let cancel = "Cancel"
        /// When: signing in failed, and the reason stands above. Takes the reason away.
        static let dismiss = "Not now"
        /// When: someone signs in on the iPhone, and a code stands above. Opens the page on which
        /// it has to be typed.
        static let openPage = "Open the page"
        /// When: the same. Copies the code.
        static let copyCode = "Copy the code"
        /// Where: VoiceOver only, before the letters of that code. Longest: 20.
        static let code = "The code"
    }

    // MARK: - An approval in the conversation

    enum Approval {
        /// Where: small, below a command that waits for a yes. When: macOS lets it write only in
        /// the folder of this work and in the places where build tools keep their files. `folder`
        /// is a path such as "~/Developer/relay-app". Longest without the folder: 60.
        static func stays(in folder: String?) -> String {
            "It can only write inside \(folder ?? "the folder") and the usual build caches."
        }
        /// Where: the same place, in red. When: nothing holds it back. Longest: 60.
        static let anywhere = "This command can write anywhere on your Mac."
        /// Where: the same place, in red. When: the command holds characters that cannot be seen,
        /// which could make it look like another command. Longest: 90.
        static let hidden = "This command holds characters that do not show. Read it carefully."

        /// Where: plain words in the box. When: only the beginning is shown. Opens all of it.
        /// Longest: 30.
        static func all(_ lines: Int) -> String { "Show all \(lines) lines" }

        /// Where: plain words below the buttons where a change is shown in full. When: it asks
        /// before it changes a file. Says yes to this one and to every later change of files in
        /// this session. Commands are still asked for. Longest: 50.
        static let allChanges = "Allow all file changes in this session"

        /// Where: plain words on the same page. Says no and ends the run. Longest: 20.
        static let stop = "Stop it"

        /// Where: VoiceOver only, the name of the box in the conversation. Longest: 40.
        static let box = "What it wants to do"
    }
}
