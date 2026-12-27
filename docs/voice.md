# Hypergravity voice

## 1. The voice

Hypergravity speaks like a calm, exact colleague who reports what is true and gets out of the way. Put the most important word first, keep lines short and concrete, and never sound cute or proud of the work. On an error, state what happened, what stayed safe, and what to do next without blame or apology. On good news, state the verified result plainly and stop. On a warning, name the concrete consequence before asking for a decision, and reserve alarm for real risk to files or work.

## 2. Names across Mac, iPhone, and `hyg`

| Name | Stands for | Never use |
|---|---|---|
| session | One task thread and conversation | piece of work, chat, thread, job |
| agent | Coding assistant (Claude Code, Codex, Antigravity, model on this Mac) | worker, bot, AI, provider |
| model | Language model for replies (*image* for visual input) | LLM, weights, engine, picture |
| model on this Mac | Model run locally (*load*, *unload* for memory) | local LLM, on-device, mount, evict |
| copy | Isolated folder and branch per session | worktree, clone, checkout, sandbox |
| `main` (real name) | Target branch; show real name | base branch, trunk, HEAD |
| merge | Join into target branch, verify lines | land, rebase, integrate |
| clash | Both sides edited same lines | conflict, collision |
| checks | Project commands verifying changes | test suite, CI, hooks |
| commit | Saved Git snapshot | revision, changeset, checkpoint |
| changes | Changed files (*uncommitted changes* before commit) | diff, patch, open changes |
| project | Codebase folder in Hypergravity | repo, workspace |
| Hypergravity on your Mac | Mac app and service for phone, `hyg` | helper, server, daemon, Git engine |
| pairing | Connect iPhone to Mac (*relay* when remote) | linking, syncing, wormhole |
| plan, limit | Subscription tier and usage allowance | quota, rate limit, cap, credits |
| Needs you, Ready, Working, Done | Waiting on you; awaiting action; active; complete | Blocked, Pending, Active, Idle |
| Ask, Plan, Confirm, Auto, Bypass | Answer, plan, ask before changes, review automatically, work without approval | Chat, Safe, Autonomous |
| approval | Pause asking to edit or run | permission prompt, wish |
| memory, disk space | Working RAM versus storage, separate | RAM, VRAM, swap (*moved to disk*) |
| conversation length | Conversation a model holds | context, context window, token budget |

## 3. Forms

- **Style**: US English, sentence case, curly apostrophes (`’`) and quotes (`“ ”`). No em dashes, exclamation marks, emoji, hype, “please”, “oops”, or “successfully”. Join parts with commas or new sentences, never `·`, `/`, or `|`. No period on status lines, headings, facts, or buttons; use one on notes and errors. Obey character limits. Avoid “token”, “context”, “quantization”, “swap”, “rebase”, “worktree”, “HEAD”. Never name competitors or the writer. Say *Agent mode* beside an agent.
- **Under way**: `-ing` everywhere, no subject (`Running pytest`, `Loading, 45%`). Never `Runs` or `Writes`.
- **Over**: Simple past (`Changed levels.py`) or state (`All 17 lines in main`, `Loaded`).
- **Waiting**: `-ing` naming blocker (`Waiting for you`, `Waiting to run npm test`).
- **Failed**: Lead with failure and count or cause (`1 of 12 checks failed`, `pytest timed out`).
- **Buttons**: Imperative, 1 to 3 words (exception: `Resume at 4:00 PM`): `Merge into main`, `Fix checks`, `Resolve clash`, `Allow`, `Deny`, `Always here`. Never `OK`, `Open it`, `Go on`.
- **Irreversible questions**: Verb question, concrete effect, matching button (`Move Qwen 32B to the Trash?` → `Move to Trash`).
- **Errors**: What happened, what stayed safe, next step; verified facts only.
- **Numbers, times, files, lists**: Digits (`1 file`, `1,200 files`), singular for 1. GB: `17.4 GB`, whole at 100+. Times: `4:00 PM`, `Dec 3`; durations: `2 min 10 s`, `0:48`. Basenames (`levels.py`) unless paths collide; commands in backticks. Lists: `levels.py and 2 more`.
- **VoiceOver**: Natural labels; speak symbols and clocks (`Added: …`, `took 2 minutes 10 seconds`); hints name the result (`Shows both versions`).
- **Agent messages**: Second-person instructions with boundaries (keep tests, do not commit, ask if goals clash). Summarize in past tense (`Asked agent to fix failed checks`).

## 4. Thirty texts, before and after

1. Clash, long name: “12 checks passed. Clashes with Write heights with a comma…” → “12 checks passed, clashes with Write heights…”
2. Clash button: “Sort it out” → “Resolve clash”
3. Lines missing in main: “3 lines did not arrive in main” → “3 lines missing from main”
4. Fact strip: “looks for clashes” → “checking clashes”
5. Model too large: “Qwen 72B needs 46.0 GB of memory. This Mac can give a model 27.0 GB at most.” → “Qwen 72B needs 46.0 GB of memory. This Mac gives models at most 27.0 GB.”
6. Limit used up: “Claude Code starts again at 4:00 PM. Codex has 80% left” → “Claude Code limit resets at 4:00 PM, Codex has 80% left”
7. Scheduled resume: “Goes on tomorrow at 9:00 AM” → “Resuming tomorrow at 9:00 AM”
8. Phone lost Mac: “It was working when the Mac stopped answering” → “Lost connection to Mac while working”
9. Check failed: “pytest and 2 more failed” → “pytest failed, and 2 more”
10. Check timed out: “pytest took too long” → “pytest timed out”
11. Command approval: “Wants to run `npm test`” → “Waiting to run `npm test`”
12. Destructive command: “Throws away what is not committed” → “Discards uncommitted changes”
13. Hidden characters: “This command holds characters that do not show. Read it carefully.” → “Command contains invisible characters. Review carefully before allowing.”
14. Empty model list: “There is no model yet. Get one in LM Studio on your Mac.” → “No models on this Mac. Download one or add a model folder.”
15. Missing Git support: “The part of Hypergravity that reads Git is not there.” → “Hypergravity can’t read Git. A required component is missing or damaged.”
16. Delete model: “Move Qwen 32B to the Trash? It takes 19.4 GB.” → “Move Qwen 32B to the Trash? It uses 19.4 GB of disk space.”
17. Settings row: “Stay in the menu bar” (“Close the window and it keeps working there while you use your phone.”) → “Stay in menu bar” (“Keeps working in the menu bar for your phone when the window closes.”)
18. Low memory: “Memory is short. 4 GB of it is on the disk.” → “Low memory. macOS moved 4 GB to disk.”
19. `hyg` help: “hyg land  check it, merge it into main, look for every line there” → “hyg land  run checks, merge into main, verify every added line”
20. `hyg project` heading: “Lies around” → “To clean up”
21. `hyg` empty run: “It stopped without an answer” → “Stopped without an answer”
22. Running checks: “Runs pytest and 2 more” → “Running pytest and 2 more”
23. Verifying lines: “Looks for every line in main” → “Verifying lines in main”
24. Merge blocked: “Not in main yet: open changes in levels.py” → “Not merged into main, uncommitted changes in levels.py”
25. Interrupted merge: “Landing was interrupted. Check the files before retrying” → “Merge interrupted, check files before retrying”
26. Transcript step: “You said no to npm test” → “Denied `npm test`”
27. Length picker: “How much it can keep in mind” → “Conversation length”
28. Incomplete download: “Download stopped · Missing files” → “Download stopped, missing files”
29. Agent summary: “Asked it to sort out the clash with main” → “Asked agent to resolve the clash with main”
30. Sign-in status: “Asks OpenAI for the page.” → “Requesting OpenAI sign-in page.”
