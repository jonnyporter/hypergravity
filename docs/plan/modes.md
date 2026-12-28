# Modes: Auto like the agents' own, and Bypass

The owner on December 26, 2026: "auto mode shouldn't be annoying on hypergravity. You acted like blocking actions over t3 code was a perk but that's actually bad in my opinion. It shouldn't be different from auto modes of today. A bypass mode might also be necessary if t3 code also offers it."

T3 Code offers Supervised, Auto-accept edits, Auto and Full access, and starts new threads in Full access. This contract replaces every older line in `docs/plan/` that lets Hypergravity ask in Auto (`computer.md` keeps its rules for the app tools, `asking-first.md` for buttons that a person presses).

## 1. The five stops

| Stop | What it does |
| --- | --- |
| Ask | Reads and answers. As today. |
| Plan | Reads and plans. As today. |
| Confirm | Asks before edits and commands. As today, with its switch for edits. The value is still `agent` in the protocol, and `hyg --mode` takes both words. |
| Auto | Works by itself. The agent's own automatic review decides. A question appears only when that review itself hands the decision to the person. |
| Bypass | Never asks, except before it uses another app and before it sends, buys or deletes something there. |

Tried on December 26 with the real programs on their smallest models, in a project with a remote: run a script, read a web address, delete a tracked and an untracked file, commit, push, write beside the folder. In their own auto modes Claude Code, Codex and Antigravity handed us **not one question**. That is the bar: for everyday work in Auto, zero questions.

## 2. Rules

1. In Auto, Hypergravity adds no question and no block of its own to what an agent with its own review does. That something from outside was read, that a command is unclear, that it pushes, deletes or loads something: all of that is for the agent's review.
2. What the agent's own review hands on goes to the person as it is, with its reason. We don't answer it in their place.
3. Where an agent has no review of its own, or can't use it now, ours answers (section 4). It asks only about the short list there.
4. In Bypass the answer to every request of an agent is yes. Only the steps in section 5 stay closed, and work in other apps keeps two questions, unless somebody chose fewer for the whole Mac (`computer.md`, "Who may").
5. Ask, Plan and Confirm stay as they are, also after outside text. `sandbox_policy` `read_only` stays closed for writing in Auto too.
6. Rules, night plans and other work that nobody watches use Auto, never Bypass, and Auto asks there what it asks anywhere. Their walls stay as they are (own copy, the command sandbox without network, no "Always here"). One difference: a rule that outside text has reached asks before every change and command.
7. The guards that stop a run that goes nowhere (`guards.py`: the same error again and again, no progress, an emptied file, a full disk) stay. They are no questions. In Bypass an emptied file no longer stops the run, because a person asked for no limits, and "Go back" has the file.
8. The guard for tests (`tests_guard`) never stops a step. It shows its findings when the work is ready, as today, in every mode.

## 3. How it travels

- `SessionSummary.bypass: bool = False` beside `agent_mode`, stored in a new column. Bypass is `agent_mode == "auto"` with `bypass`. The wire keeps its four words for `agent_mode`, so an older app shows Auto. Setting `agent_mode` to another word sets `bypass` to false. Everything that treats Auto as working alone counts for Bypass too.
- Create and update (`POST /api/sessions`, `PATCH /api/sessions/{id}` and the socket message that changes the mode) take `bypass`. `bypass: true` with another mode than `auto` is a 422.
- Switching it on gives access, so it is a serious step: kind `bypass` in `POST /api/sure` (`asking-first.md`), decided on the screen of the device or, for `hyg`, in a real terminal. Facts: the name of the session, the agent, the folder, the name of the Mac. Scope `all`. A guest, an agent through any of our tools, a rule, a night plan, an App Intent and a handed-over session can't switch it on: 403. Switching it off or to any other stop never asks.
- `GET /api/status` (or where the apps already learn what a helper can do) says `bypass_modes: true`. Without it the apps leave the stop away.
- It counts at once, also in the middle of a run: in Bypass a waiting question is answered with yes, in Auto it is judged anew by section 2. A program that takes its mode only at its start is started again with its conversation (`--resume`, `thread/resume`) before the next prompt, never in the middle of a step.
- A fork inherits Auto. From Bypass it gets Auto.
- New sessions begin with the stop the person chose last on this device, Auto included, and with Auto when they never chose. Today Auto falls back to Confirm each time (`Preferences.lastMode`), which makes people choose it again and again. Bypass is not remembered, unless Settings, "New sessions start in", says Bypass; choosing it there asks once with the same screen, and then no new session on this device asks. `hyg` without `--mode` takes the same setting.
- The sheet that asks before Auto (`AutoSheet`, `window.ask = .auto`) goes away.

## 4. What each agent gets

**Claude Code**
- Auto: `--permission-mode auto`. No `sandbox` in our settings. Our deny rules for private files and the allow rules for our own tools stay. What still comes to the permission tool has been through Claude's review: our own tools and `AskUserQuestion` as today, everything else to the person.
- The `system` `init` message names the mode it really runs in. When that isn't `auto` (a model without it, `disableAutoMode`, an older version), our own review answers.
- Bypass: `--permission-mode bypassPermissions` with `--allow-dangerously-skip-permissions`. What Claude itself still asks there (removing a critical folder) goes to the person. When it is switched off on this Mac (`disableBypassPermissionsMode`), run in Auto and say so once.

**Codex**
- Auto: `approvalPolicy: "on-request"`, `approvalsReviewer: "auto_review"`, sandbox `workspaceWrite`, also after outside text and with `unrestricted`. The new start after outside text falls away. What still arrives goes to the person.
- `item/autoApprovalReview/completed` with a review that isn't `approved`: the step shows that Codex's own review stopped it, with `rationale`. `approved` is shown nowhere. `guardianWarning` is no message for the person.
- Bypass: `dangerFullAccess` with the granular policy that T3 Code uses (`given-t3/CodexAdapter.ts`, `codexRuntimeModeTurnDefaults`), because `never` also swallows the questions of its app tools.

**Antigravity and other ACP agents**
- Seen on December 26 in its own `auto`: its sandbox first stopped a commit and `curl`, it then ran both again outside of it, and nothing of that was handed to us.
- Auto: their mode `auto` when they offer it. This version of Antigravity offers `accept-edits`, `auto`, `default` and `plan`. What still arrives goes to the person, except a request that its review had no opinion about (`_meta.antigravity.autoReview.trigger` is `{"type": "default_fallback"}`): our own review answers that.
- It calls the tools of every connected server through one of its own: `call_mcp_tool`, kind `execute`, with `ServerName`, `ToolName` and `Arguments`. We take that apart first, so that our own tools are known as ours and another server's tool never passes for a command.
- Without `auto`: `accept-edits` or `default`, and our own review answers.
- Bypass: the first they offer of `yolo`, `full-access`, `always-proceed`, `full`; otherwise their Auto, and we answer every request with yes.
- fx: `auto` in Auto and `full-access` in Bypass from the version that has it, as in `given-t3`. Muse Code as in `given-t3`. Pi has no permissions; say so where its limits are shown.

**Our own engine (models on this Mac and endpoints)**
- Auto: the wall the person chose ("Where commands can write"), no question besides section 4a. A command that fails at the wall says so to the model.
- Bypass: no wall, no question.

### 4a. Our own review

It runs without a question whatever stays in the project or can be put back: edits, deletions in the project (a copy is kept for "Go back"), scripts, builds, tests, installing packages, reading the web, commits, branches, a push to a branch, a pull request, stopping its own programs. Unclear is no reason to ask.

It asks before:
1. deleting or overwriting outside the project, temporary folders and caches,
2. a forced push, deleting a remote branch, a push straight onto the remote's main branch,
3. merging a pull request, publishing a package or a release, deploying, changing cloud resources or a shared database,
4. running what was loaded in the same command (`curl … | sh`),
5. stopping programs that it didn't start,
6. changing the Mac itself (`sudo`, disks, login items, other apps' settings),
7. after outside text was read: sending a file, an environment variable or a key to an address.

One function holds the list: `stakes/alone.py`, `asks_first(step: Step, outside: Collection[str] = (), main: str = "") -> str | None`. It gives the reason in one short sentence, or nothing. `AgentTurn.may` and `agent.py` both use it, and nothing else decides in Auto.

"Always here" keeps working for all of them.

## 5. What stays closed in every mode

The helper's own key and settings, the folders of the updater, and our tools that are switched off. Those are refused with a reason, never asked. A program without a wall can still read what the person can read; the screen before Bypass says that plainly.

## 6. The apps and `hyg`

- `ReachPicker` gets its fifth stop. On an iPhone of 320 points all five names stay readable. Bypass has its own colour (`HG.bad`), in the picker, in the message box and in the head of the session, so that nobody forgets it.
- "Where commands can write" shows only where it counts: in Confirm, and in Auto for our own engine. For the others one line says whose review decides.
- Settings, General: "New sessions start in", with all five stops.
- `hyg --mode bypass` and `hyg mode bypass` work in a real terminal and ask there once ("Type yes"). Called by a program they answer with an error and change nothing. The line at the start of a session no longer says "still asks about risky steps".
- `docs/plan/capabilities.md` and `README.md` say what is true now, and nothing sells a question as an advantage.

## 7. Proof

- Stand-ins record how each agent was started and what was asked. One table: every stop x every agent x before and after outside text, with the everyday list of section 1, the short list of section 4a and a removal outside the project. Auto: zero questions for the everyday list. Bypass: zero for everything.
- Switching while a question waits, while a command runs, after a restart of the helper, from an older app, by a guest, by an agent.
- Bypass is tried with stand-ins only. The real programs in Auto are tried by the reviewer.
