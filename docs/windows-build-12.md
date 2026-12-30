# Windows handoff for Hypergravity 0.1.0

Use this supplement with the [Windows specification](FEATURES.md). [Version.xcconfig](../Version.xcconfig) records the source build. The reference implementation runs on macOS. This checklist began with build 12. See the [current package checks](releases/0.1.0/README.md) for the Windows and Linux results.

## Agent selection and handoffs

The server owns team creation, model selection, peer messages, reviews and Git copies. A client sends one ordinary session message. Creating a provider swarm a second time would duplicate work and usage.

1. Read the ready provider and model catalog from `GET /api/agents`. Keep the model ID, provider ID and supported effort values. The lead has its own effort. Show the helper selection before sending. If the provider or effort is unavailable, show that problem and wait for a selection.
2. In the composer, offer one helper or a swarm of two or three. On a new swarm, inherit the lead's effort only for a matching model that supports it. Let the person change the effort, remove the group without losing the task, and choose between reviewing together or editing separate copies. Keep Send disabled for an empty team task.
3. Store the team selection in the first line. Display it as controls above the editable task. The following example uses one model for three helpers. Roles in square brackets are optional. Dependencies refer to earlier numbers. A single mention without a swarm header still selects one helper.

```text
@gpt-6.3-astra:codex Swarm of 3 at Max
Work in copies: Reject negative miles and rider counts. Preserve valid fares.
1: [Distance] Edit only total in fare.py. Tell 3 the boundary.
2: [Riders] Edit only group in fare.py. Tell 3 the boundary.
3 after 1, 2: [Verification] Test both changes together. Report the results to 1.
```

Ask and Plan sessions stay read-only. Editing requires a clean Git project root with a starting commit. Two independent changes to separate ranges in the same text file can be combined. A third helper can inherit that result. Conflicting lines, ambiguous paths or a failed prerequisite require intervention. Keep the original checkout unchanged. Opening the combined review navigates to its session.

[Composer](look/pages/swarm-composer.png) · [Mac controls](../mac/Hypergravity/Views/MessageBox.swift) · [Routing](../server/hypergravity_server/agents/delegation.py) · [Model checks](../server/hypergravity_server/agents/helping.py) · [Room lifecycle](../server/hypergravity_server/agents/teams.py) · [Git copies](../server/hypergravity_server/agents/team_copies.py)

## Agents panel

Read the `helper` tool calls on the parent transcript, including updates to an existing call and restored history. Group by `team_id`. Keep legacy single helpers and provider-native swarm entries readable.

| Fields | Display and behavior |
| --- | --- |
| `owner`, `role`, `team_size`, `session` | Use the one-based owner number as identity within a team. Different helpers may share a model. Open an individual session by its ID. |
| `assignment`, `after`, `phase`, `problem` | Show the specific job, prerequisites, status and failures. Waiting and completed helpers do not count as working. |
| `provider`, `model_name`, `effort`, `reported` | Distinguish selected settings from the provider report. Show available usage counts. |
| `messages` | Each endpoint stores a copy of the note. Deduplicate within the team by `seq`, order by sequence, and resolve `from` and `to` by owner. Keep repeated text with different sequences. Highlight `kind=challenge`. Older histories may only have `exchange`. |
| `separate_copy`, `read_only`, `files`, `overlap` | Preserve copy history when access becomes read-only during cross-checking. Show the affected files and any clashes. |
| `contribution`, `review`, `reply`, `decision`, `combined` | Keep the evidence and final decision accessible. Offer the combined copy action only when there is a combined session ID. |

Team tools are scoped to the active team. `team_board` lists the assignments, `team_message` addresses a teammate by number and `team_inbox` reads new notes. Check that cancellation stops the children and closes routing. A challenge and response must remain visible even when both helpers use the same model.

[Working and waiting](look/pages/team-active.png) · [Disagreement](look/pages/team-review.png) · [Combined review](look/pages/team-complete.png) · [Panel implementation](../mac/Hypergravity/Views/SidePanel.swift) · [Panel tests](../mac/Tests/AgentBoardTests.swift)

## Slingshot

- Send optional `strict` on `POST /api/slingshot` or live takeover through `POST /api/sessions/{id}/computer/front`. Use `PATCH /api/sessions/{id}/computer` to change it during a session. Only an explicit false in a live session enables proactive access. Return to strict by revoking earlier grants. Preserve blocked apps, confirmation requirements and emergency stop.
- Recognize complete short viewport commands, spoken corrections and up to two linked viewport movements. Hold unfinished speech and suppress a late duplicate final segment. Match the server parser. Keep longer or unsupported requests out of the direct action path.
- Bind the Windows foreground check to the application, process and window. Validate the prior window mark before a second movement. Stop on an ownership change, blocked app, modal dialog, changed permissions, cancellation or unconfirmed result. If one step already moved, report it once. A retry must never replay the first movement.
- Confirm motion from the scroll position when the control exposes one. Distinguish a boundary from a successful movement. Measure submission to verified motion separately from microphone capture, recognition and model latency.

[Requests](../shared/Networking/ComputerCalls.swift) · [Speech segmentation](../mac/Hypergravity/App/SlingshotEar.swift) · [Command parser](../server/hypergravity_server/computer/reflex.py) · [Hands request](../hands/Sources/HandsKit/Question.swift) · [Native validation](../hands/Sources/HandsKit/Steps.swift)

## Acceptance checks

Run the server regressions with the project's Python test environment from the server directory.

```sh
python -m pytest -q tests/test_astra_swarm.py tests/test_teams.py tests/test_team_copies.py tests/test_helping.py
python -m pytest -q tests/test_computer_reflex.py tests/test_computer_live.py tests/test_computer_slingshot.py
```

1. In a disposable Git project, run the three-helper example. Confirm two writers work concurrently, the verifier sees both edits, direct messages appear once and all peer reviews are visible after reopening. Verify the original checkout with `git status --porcelain`. Repeat with conflicting edits and cancellation.
2. In a disposable long document, try “Scroll down 2 pages, no, up a little” from the middle. Verify only the correction moves. Try “Scroll to the top then down half a page”. Change windows between steps and check that the new window stays untouched.
3. Check offline queue order on reconnect. A document upload can finish after leaving a conversation. Verify that a held message can be cancelled on another connected device without duplicate delivery.
4. Test narrow and wide windows, large text, keyboard navigation and screen-reader labels. Use the synthetic [picture book](../mac/Tests/PictureBookTests.swift) for visual comparisons. Keep real accounts and live test logs out of fixtures.

## Earlier Windows checks on build 13

The two server commands above pass on Windows 11. The page layouts were checked in a narrow and a wide window, and every control has a name for a screen reader. The live runs of steps 1 to 3 with real agents, a real microphone and a phone are still open. That earlier check only compiled the Linux client. The current DEB, RPM and AppImage have since been launched in a virtual Ubuntu display. See [Hypergravity for Windows and Linux](../windows/README.md).
