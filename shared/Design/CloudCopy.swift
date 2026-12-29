extension Copy {
    enum Cloud {
        static var mac: String { tr("Cloud.mac", "This computer") } // words: draft
        static var cloud: String { tr("Cloud.cloud", "Claude’s cloud") } // words: draft
        static var title: String { tr("Cloud.title", "Use Claude’s cloud for this project?") } // words: draft
        static var action: String { tr("Cloud.action", "Start in cloud") } // words: draft
        static var privacy: String { tr("Cloud.privacy", "Anthropic receives your messages and repository and branch names. Claude can read pushed code and uses your plan and cloud permissions.") } // words: draft
        static var stay: String { tr("Cloud.stay", "Local edits and unpushed commits stay on this computer.") } // words: draft
        static var history: String { tr("Cloud.history", "Its history holds a file that may contain keys.") } // words: draft
        static var missing: String { tr("Cloud.missing", "Push this branch to GitHub first.") } // words: draft
        static var check: String { tr("Cloud.check", "Couldn’t check this branch. Check GitHub access on the computer.") } // words: draft
        static var checking: String { tr("Cloud.checking", "Checking GitHub…") } // words: draft
        static var starting: String { tr("Cloud.starting", "Starting in Claude’s cloud…") } // words: draft
        static var textOnly: String { tr("Cloud.textOnly", "Claude’s cloud takes text only. Remove attachments or choose This computer.") } // words: draft
        static var unavailable: String { tr("Cloud.unavailable", "Check the project and your Claude sign-in.") } // words: draft
        static var offline: String { tr("Cloud.offline", "Can’t refresh cloud sessions. Trying again.") } // words: draft
        static var uncertain: String { tr("Cloud.uncertain", "Claude may have started. Check its page before sending again.") } // words: draft
        static var unknown: String { tr("Cloud.unknown", "Check GitHub") } // words: draft
        static var home: String { tr("Cloud.home", "Brought home") } // words: draft
        static var none: String { tr("Cloud.none", "Nothing pushed yet") } // words: draft
        static var active: String { tr("Cloud.active", "In Claude’s cloud") } // words: draft
        static var another: String { tr("Cloud.another", "Another branch") } // words: draft
        static var branch: String { tr("Cloud.branch", "Pushed branch") } // words: draft
        static var bring: String { tr("Cloud.bring", "Bring home") } // words: draft
        static var opened: String { tr("Cloud.opened", "Open local copy") } // words: draft
        static var web: String { tr("Cloud.web", "Open Claude") } // words: draft
        static var progress: String { tr("Cloud.progress", "See replies or stop the session on Claude’s page.") } // words: draft
        static var choose: String { tr("Cloud.choose", "Check the branch on Claude’s page before bringing it home.") } // words: draft
        static var failed: String { tr("Cloud.failed", "Couldn’t open the copy. Check the branch and GitHub access.") } // words: draft
        static var forget: String { tr("Cloud.forget", "Forget here") } // words: draft
        static var forgetTitle: String { tr("Cloud.forgetTitle", "Forget this session here?") } // words: draft
        static var forgetDetail: String { tr("Cloud.forgetDetail", "This only removes the row on this device. The session stays in Claude’s cloud.") } // words: draft
        static var delivery: String { tr("Cloud.delivery", "Delivery is uncertain. Check Claude’s page before sending again.") } // words: draft
        static var countFailed: String { tr("Cloud.countFailed", "Couldn’t count local changes.") } // words: draft
        static var follow: String { tr("Cloud.follow", "Send a follow-up") } // words: draft

        static func commit(_ name: String, _ when: String) -> String {
            tr("Cloud.commit", "{1} · last commit {2}", name, when) // words: draft
        }

        static func branches(_ count: Int) -> String {
            tr("Cloud.branches", "{1} branches changed", CountWords.number(count)) // words: draft
        }

        static func remaining(_ commits: Int, _ files: Int) -> String {
            let history = trPlural("Cloud.commits", commits, "{1} commit", "{1} commits", CountWords.number(commits)) // words: draft
            let changes = trPlural("Cloud.files", files, "{1} file", "{1} files", CountWords.number(files)) // words: draft
            if commits > 0 && files > 0 {
                return tr("Cloud.both", "{1} and {2} stay on this computer", history, changes) // words: draft
            }
            if commits == 0 && files == 0 { return "" }
            return trPlural("Cloud.stays", commits + files, "{1} stays on this computer", "{1} stay on this computer", commits > 0 ? history : changes) // words: draft
        }
    }
}
