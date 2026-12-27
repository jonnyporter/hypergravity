# Asking first

A change to a shared branch, work sent elsewhere, lost or replaced data, a change of access and work started for later each need one deliberate decision. The same rule applies to a menu, key, swipe, link or command. A notification or shortcut opens the decision. Voice reads it back and waits for a second yes. A normal answer to an agent is already a decision. A lasting permission gets its own question. A message form names its destination. Pinning, archiving, filing and marking as reviewed keep Undo.

## Contract for the apps and hyg

The helper gives the facts for a write. Send `X-Hypergravity-Sure: 1` on **every** write, including through the channel. Before a serious action call `POST /api/sure` with the exact method, relative API path including any encoded query, and the JSON body of the proposed write. Omit body if absent. This only looks. It has the same rights as the proposed action.

```json
{"method":"POST","path":"/api/sessions/abc/land","body":{"message":"Fix spacing"}}
```

```json
{"required":true,"code":"opaque","title":"Merge into main?","action":"Merge","facts":["Fix spacing","Calendar into main on this Mac","2 files, 7 lines added, 1 removed"],"checks":{"state":"passed","text":"3 checks passed","at":"2026-12-26T12:00:00Z"},"warning":null,"undo":"You can undo this until main changes again.","reversible":true,"destructive":false}
```

For display in columns the preview can also contain an ordered `tasks` list and an `afterwards` line. A task has `id`, `title` and `project`. Optional fields are `branch`, `files`, `added`, `removed`, `summary` and `multi`. The flat facts still work on their own. Show the changes for that task without closing the question. Undo merge requires an unchanged, clean, unpushed target. For a session in one repository the helper includes `landing_id` and `undo_tips` (target branch to merge commit) in Work while Undo is available. Send these as `landing_id` and `expected_tips` to the same undo-merge route as for several repositories. For a direct merge, the helper checks its own entry in the Git reflog. Without proof, or when merging into a different branch, use Git.

The first model Trash call with confirmed=false returns the size and shared owners. Only confirmed=true can move files. Clearing a tracker token also needs review.

Only `required` is present for a step with no question. `checks`, its time `at`, and `warning` can be missing or null. After the title and any warning, show what happens in the main ink. In a flat question the last detail is the consequence. Put it first and keep the other details in order. In a structured question lead each task with its changes and keep the link to the files. Show the project and session in quiet ink. Give a long name two lines and let the person reveal it in full. Keep checks and destinations visible, then say whether the action can be undone. Use the checks state for colour and the timestamp for age. Show one warning first. Red means permanent loss. Return is allowed only when reversible. Wait half a second and until the facts are ready. Keep local form fields, selections and messages. Refresh the preview when they change.

Only after confirmation, repeat the proposed request with `X-Hypergravity-Code` set to the code, keeping `X-Hypergravity-Sure: 1`. Never put a code in a URL. No or stale code on a serious step returns HTTP 409 with `{"detail":"…","sure":{…}}`. Nothing was done. Replace the facts, show the warning and ask again. A different 409 is a normal refusal. The code is opaque, single use and short lived. It binds the caller, verb, path, query, JSON including all choices, and the state seen by the helper. Changes of key order in an object do not count.

Earlier clients without either header keep their existing behaviour. An older helper may have no preview route. Still ask locally before sending anything to it. A failure to load facts on a helper that supports the route must never count as approval. Lasting decisions use the HTTP approval route, including when the conversation uses a socket.

## Decisions

The table records the starting points on the common branch. “Some” means that the form, one entry point or a second attempt asked, but another path could go straight through. A form can be the question if it has the facts, the warning, Cancel and the final verb. “Ask” includes the second spoken yes. The same action can arrive through WorkSteps on a row, card, project, changes, menu, keyboard or search. A slash command, notification, widget, intent or deep link leading to it has the same rule.

| Step | Where today | Asked before | Now |
| --- | --- | --- | --- |
| Merge one session, including land through do | Work on both, project, hyg land | No | Ask with session, target and checks |
| Merge straight from Git | GitBox, CommitScreen, hyg | No | Ask with the actual project branch |
| Merge a group or accept a merge from another agent | Group detail, external requests, hyg | Some | Ask with the parts or session |
| Merge several repositories | MultiRepoViews, MultiRepoScreens, hyg | Yes | Ask with messages and selections |
| Merge all ready | ProjectMergeView, project, hyg | Yes | Ask with the exact list, order and target |
| Undo the last merge | Work on both, hyg land --undo | Yes | Ask with the target tips |
| Commit on the shared target branch | Work and Git on both, hyg | No | Ask, skip a branch of its own |
| Push, commit and push | GitBox, CommitScreen, Work, hyg | No | Ask with the destination |
| Push all | Multi-repository work, hyg | Yes | Ask with the selected repositories |
| Open one pull request or several | RequestView, RequestScreen, Git, multi-repository work, hyg | Form | Ask with the branch and selected titles |
| Merge or squash, close or reopen, mark ready, set automatic merge, change base, invite reviewers | Request detail on both | Some | Ask with the request |
| Link a pull request or change an issue | Issues in project | Some | Ask |
| Publish a project | Project on Mac | Form | Ask with visibility and name |
| Move, recover a session | Places on both, hyg | Some | Ask with the computer and files |
| Restore a session or checkpoint, including restore over current files | Changes, project history on both, hyg | Some | Ask with the affected files |
| Discard part, delete a comment, restore or discard saved lines | Changes, file editor on both | Some | Ask |
| Move file or folder to Trash | Files on both | Some | Ask, keep Undo |
| Remove or replace environment keys, copy everywhere, restore old values | Keys in Files, hyg | Some | Ask without showing values |
| Remove copy or its merged branch, discard other run in a race | Work, project, race comparison on both, hyg | Some | Ask with the copy that goes |
| Delete session now or after Undo expires | Lists and session menus on both | Some | Ask, keep Undo when offered |
| Remove a project from the list | Projects come from the sessions | No separate command | Ask before deleting a session, including its project’s last one |
| Clear generated folders, remove import index or widget | Storage, widgets on both, import on Mac, hyg | Some | Ask with the affected items |
| Delete model, remove model folder, discard download | Model settings on both, hyg | Some | Ask, keep the Trash and any other owners visible |
| Remove server, skill folder, account, adapter, endpoint or place, sign out | Settings, tools and places on both, hyg | Some | Ask |
| Stop program or tool server, end terminal | Project, tools, terminal on both, hyg | Some | Ask with name or process |
| Start or stop a night, remove a queued task | Night plan, hyg | Some | Ask with the plan or task |
| Enable, resume, edit, run or delete a rule, accept suggestion, rotate hook | Rules, hyg | Some | Ask with rule or project |
| Pair with all rights | Pairing window on the Mac | Some | The window is the question: it names the rights, nothing happens before a device uses the code, and the code ends with the window |
| Pair with all rights or replace pairing key | Mac settings, places, hyg | Some | Ask before making the invitation |
| Change device access or terminal rights, remove device, disconnect | Device settings on Mac, connection on phone | Some | Ask with device |
| Start or end guest link | Guest share, places, hyg | Some | Ask with session or link |
| Restore session mode after reading outside text | Conversation on both, hyg | Some | Ask with the sources |
| Replace or clear an endpoint key | Settings, hyg | Some | Ask with the endpoint name and keep the value private |
| Trust hook, allow all file changes in a session, always allow, allow site or remove lasting permission | Approval card, Work, project permissions, hyg | Some | Ask with permission |
| Turn on use of other apps, add or remove allowed app or site | Computer controls, Mac Settings, hyg | Some | Ask |
| Stop an agent working in other apps | Mac menu, badge, Control and Escape | Immediate | Keep Stop immediate |
| Trust project checks, setup or actions, enable actions on creation or completion | Checks, project actions, terminal, hyg | Some | Ask |
| Install or remove helper elsewhere, pair Macs or forward port | Places, hyg | Some | Ask with computer |
| Enable agent access, replace its key, add or change server, web or skill permissions | Agent and tool settings on both, hyg | Some | Ask |
| Archive, pin, file, mark reviewed, mute, snooze, pause, read, cancel pending work | Both, hyg | Undo or immediate | Keep immediate |
| Allow once, deny, answer a question, approve a suggested edit | Decisions on both, hyg | Already the question | Answer once |
| Write and send a message, issue, reply, comment or terminal input | Composer, Issues, Changes, terminal, hyg | Form | Keep destination on form |
| Save edits, create a file, create a branch, commit on own branch, start a check, run a trusted action | Files, Git, project, Work, hyg | Immediate | No extra question |
| Start a draft, plan, rule switched off or session, change a filter | Both, hyg | Immediate | No extra question |

## When adding a write

Classify the method and path in `sure/actions.py` or record why it can stay immediate in `server/tests/immediate_writes.txt`. For a question, add the matching draft in `shared/Models/Sure.swift` and a concrete example in `server/tests/sure_writes.json`. Use `one` for parameters and `merge` for the request action. Use a body that needs a decision. The regular calls check reads both clients and exercises the terminal with a transport that refuses to do the deed. SureTests cancels each example in both Swift send methods and checks that only the preview went out.

Voice reads the same facts before the second yes. Widgets only pin and snooze. The preview proxy carries page traffic. The Mac preview reports its local state, and asks locally before it clears a sign-in. The phone's own model connection and the terminal MCP bridge have separate destinations. The inventory tests list those transports and check for new ones.

## Changes while a question is open

The route table in `server/hypergravity_server/sure/actions.py` distinguishes unconditional writes from choices such as a plain local commit versus commit and push. It matches the helper's registered route after authentication. Guest links do not give access. The helper checks the rights of the real route, including the stronger right for a lasting approval.

The code is 18 random bytes encoded for a header. It refers to keyed digests in memory for at most five minutes and 1,024 questions per helper. No body, secret or code goes to disk. Matching includes the paired device, method, path parameters, query, choices, session and live Git facts including destination, changed files and checks, or the applicable record and file identity. File deletion looks at the children of a folder without reading their contents or following links. A restart or an evicted code asks again. A response never grants a standing permission. Landings that have to queue keep the approved source tree and target. The queue must refuse a changed session even after the screen has closed.

## Commands from agents

Before this change, the following paths could run a serious command without a question.
The same limits apply to moving another branch, pushing, changing a pull request,
publishing, deploying, losing files and stopping a process.

| Agent | Ask | Plan | Agent | Auto |
| --- | --- | --- | --- | --- |
| Local | Execution blocked | Execution blocked | Exact saved commands | Any command within the sandbox |
| Claude Code | Bash disabled | Provider planning rules, helper denies requests | Provider grants or saved commands | Sandboxed Bash and unrestricted callbacks |
| Codex | Read-only sandbox | Read-only sandbox | Provider trusted commands or saved commands | Workspace sandbox or unrestricted execution |
| Antigravity | Provider controls execution, helper denies requests | Provider planning rules, helper denies requests | Provider grants or saved commands | Provider Auto or accept-edits, unrestricted callbacks |

The helper now checks local commands and all command permission requests it receives
before Auto or a saved permission can apply. A serious command gets a single decision.
Codex also uses the untrusted command policy in unrestricted Auto. A provider's own
sandbox, trusted commands and pre-existing grants can still skip the callback.
These checks inspect commands without executing them. They cannot predict arbitrary
program behavior, generated code or changes to a script after inspection.
