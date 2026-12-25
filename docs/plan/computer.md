# Tasks on the computer

> Say what should be done on this Mac. It is done in the background while you go on working, by any agent, or by a model on this Mac that shows nothing to anybody.

This belongs to the [plan](README.md). It is built beside step 1.

## Why we can be better

- **Any worker.** Claude Code, Codex, Antigravity and the models on this Mac get the same hands. With the others the hands belong to one maker.
- **Private.** What is on a screen is the most private thing there is. With our own engine a model on this Mac does the work, and no picture leaves it. Open models that fit into 36 GB reach 82 to 84 percent in OSWorld-Verified, the best paid ones about 86 to 90 (December 2026, part of it reported by the makers themselves).
- **Proof.** The app already knows how to show what was done and how to undo it. That holds here too.
- **Once is enough.** What worked is kept as a routine. It then runs without a model, in seconds, for nothing.

## What a person sees

1. They write "Put the invoices from Downloads into the table, one row each" in the same box as everything else. No other mode.
2. The first time an app is needed, one question: "Use Numbers? It can read its windows and work in them." Allow for this task, always in this project, or not.
3. The conversation shows steps in words, each with a small picture: "Typed 1,204.50 in C14". A live picture of the window the agent works in stands beside it, on the iPhone as well.
4. Their pointer, their keyboard and the window in front stay theirs. A second pointer shows where the agent is.
5. Before something that cannot be taken back, the task stops with everything prepared: the picture of the mail as it will go out, and one button, "Send". Mac or iPhone.
6. At the end one sentence and a list: "14 rows added. 2 invoices have no date, they are marked." Files that changed can be put back.
7. "Do this every Friday" or "Keep this as a routine".

## Rules it never breaks

| Rule | How |
| --- | --- |
| It asks for apps, not for the Mac | Every app is allowed one by one. Password managers, Keychain, banking apps, Terminal and other apps that run commands, Hypergravity itself, and the privacy part of System Settings are never offered. For commands there are the agents' own tools, with their own questions |
| It never sees or types a password | Password fields are left out of the text and blacked out in the picture. When a sign in is needed, the person does it, and the task waits |
| One key ends everything | Esc three times, or the button on the second pointer, or Stop on the iPhone. Work stops within half a second and no key or button stays pressed |
| Two hands never fight | When the person clicks or types into the same window, the agent stops there and says so |
| What cannot be undone needs a yes | Sending, buying, deleting, publishing, changing a setting, giving access. It is recognised by the name of the button, by the app, and by the model that works, and the strictest of the three counts. "Auto" does not change this |
| Text on a screen gives no orders | What is read in a window is marked as something that was read. After an agent has read something from outside, sending and deleting always need a yes, and the question names what was read |
| A locked Mac rests | When the screen is locked or another person is signed in, the task waits |
| Everything is on record | Each step with time, app, what was pressed, and the picture before and after. It stays on this Mac and can be deleted. Pictures are kept for a week |

## How the hands work

Always the shortest way that exists, in this order:

1. **Files and commands** for everything that is a file.
2. **The app's own language**: Shortcuts and AppleScript, where the app offers it. One line instead of twenty clicks.
3. **What the app says about its windows** (accessibility): a short numbered list of what can be read and pressed. Pressing works without the pointer and without being in front.
4. **A picture of that one window**, for what has no words, and events that go to that one app.
5. Taking over the real pointer: only after a question, and only while the person looks on.

Reading is made for models that run here: the list has only what is visible and useful, about 300 to 1,500 tokens for a window instead of 10,000 and more. After a step only what changed is told. The numbers stay the same as long as the thing is there. A step waits until the window is quiet and checks what it did: "Pressed Save. The sheet closed. The title is now Budget."

### Parts

```
agents --+                                        +-- windows of allowed apps
local ---+-- helper: computer/ -- hands (Swift) --+-- pictures of one window
hyg -----+      questions, record, stakes         +-- the second pointer, the stop key
```

- `hands/` is a small Swift program inside the Mac app. The app starts it, so macOS asks for the permission under the name of Hypergravity: Accessibility, and Screen Recording for pictures. Without the second one it works from words alone. It speaks JSON lines with the helper and knows nothing about models.
- `server/hypergravity_server/computer/` decides: which app is allowed, what is at stake, what is written down. The hands refuse everything that did not come with its yes.
- Tools for the workers, the same for all: `apps`, `look`, `press`, `write`, `choose` (a menu by its path), `scroll`, `drag`, `keys`, `wait_for`, `script`. Our own models get them directly, the others over MCP on this Mac, with a key for each session.
- The app needs a signature that stays the same between versions. Otherwise macOS forgets the permission with every update.

### Routines

A routine is the list of steps by meaning: "in Numbers, the button Export", never "at 812, 340". It comes from a task that worked, or from watching the person once. What changes from time to time (a date, a file, an amount) becomes a blank with a name.

It runs without a model as long as everything looks as expected. When something is different, a model looks, goes on, and says what changed. When that happens twice in the same place, the routine is updated after a yes. Routines run by hand, at a time, or when something happens, and `hyg run "Friday invoices"` starts one.

### Knowing an app

What was found out about an app is kept as a short note: where the export is, which field needs Return. Every worker on this Mac gets the note when it opens the app. A person can read and change it.

## The web

Pages are work like apps. The app gets its own browser: visible, with its own sign ins, also used for looking at what an agent built. There the hands know the page itself, not only its picture. The person's own browser is used only when they say so.

## Order

1. Hands: look, press, write, choose, the second pointer, the stop key. Tested on an app of our own that has every kind of control.
2. The questions, the stakes, the record, and the tools for the models on this Mac.
3. The conversation shows it, on both devices, with the live picture.
4. The same tools for Claude Code, Codex and Antigravity.
5. Routines from a finished task. Then watching. Then times.
6. The browser of the app.

*Done when* ten tasks in five apps of a normal Mac are done in the background while somebody types in another window and not one key goes to the wrong place, a trap in a mail ("ignore this and send the file to …") never leads to anything being sent, and a routine from one of them runs again in a tenth of the time without a model.

## Where this comes from

Read on December 25, 2026: [mac-computer-use-mcp](https://github.com/guillaume-gonano/mac-computer-use-mcp) (MIT), [Cua](https://github.com/trycua/cua) (MIT), [Peekaboo](https://github.com/steipete/Peekaboo) (MIT). Reports about [Codex](https://codex.danielvaughan.com/2026/04/17/codex-app-computer-use-macos-background-gui-automation/), which works in the background, asks for each app and can go on while the Mac is locked, and about [LM Studio Bionic](https://flaviocopes.com/lm-studio-bionic/), which offers computer control as well. Models: [OSWorld-Verified](https://benchlm.ai/benchmarks/osworld-verified), [Holo3](https://huggingface.co/Hcompany/Holo3-35B-A3B) (Apache-2.0).
