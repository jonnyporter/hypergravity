# Slingshot, live

What the owner asked for on 2026-12-27: "when you speak and it notices you are done speaking then it should begin taking action", "a separate mouse should appear and glow and start doing what you tell it to do and should be able to talk to you with a little side chat", "the corners of the floating chat window should be clean", "it should remain active in slingshot mode until you click the stop button, it should just be going and reading your screen and doing whatever you tell it to do".

This replaces what `computer.md` says about Slingshot where the two differ. Everything else in `computer.md` stays: which apps are always closed, that text on a screen gives no orders, what is asked first, that every step is on record.

## From opening to Stop

1. The button or the shortcut opens the side chat and the mode is on. It listens at once. Nobody presses anything to speak or to send.
2. While somebody speaks, their words appear in the side chat. When they have finished, the words go out by themselves and the agent begins.
3. The agent's own pointer appears, glows, and goes to each thing before it presses, writes or drags there. The person's pointer never moves and stays theirs.
4. The agent says short things in the side chat and aloud: what it is about to do when it takes longer, a question when something is unclear, and the result.
5. Then it listens again. It is one conversation, so "now make it blue" works. New words while it works reach the agent at once and correct what it does.
6. The mode ends by voice (“Stop”, “End” or “Close Slingshot”), with Stop (in the side chat, on the mark of the window or in the menu bar), with the shortcut again, with Control and Escape or Escape three times. Moving the mouse, typing, a finished task, an error or a long silence do not end it.

Between two tasks nothing is asked of a model, so waiting costs nothing of anybody's plan. The screen is read when somebody has spoken and with every step. Nothing is recorded or kept of what the microphone hears except the words that were sent. Speech is recognised on this Mac only.

## Noticing that somebody has finished

- A pause of about 0.7 s after a sentence that sounds complete, about 1.5 s after one that does not ("and", "then", "in the", a comma). A pause counts from the last word heard and the level of the microphone, not from a clock alone.
- “Wait”, “Cancel” and “Stop this task” interrupt the current task locally. “Stop” on its own ends the mode. A request to go back to Hypergravity returns to its window and releases the prior target. An explicit request for a browser tab still goes to the agent.
- Noise, a cough or an empty transcript send nothing.
- What Hypergravity says itself never comes back as words of the person: the microphone runs through Apple's voice processing (`setVoiceProcessingEnabled`), and words that only repeat what is being read aloud are dropped. When somebody begins to speak, it stops talking at once.
- The microphone has a button in the side chat. Off means off: the indicator of macOS goes out. Then one types.

## The pointer

- `hypergravity-hands` draws it: a clear window over everything that lets every click through and is not in pictures for models. The arrow has the accent colour #9297ff with a soft glow that breathes slowly. A press sends out one ring. While the agent thinks, the glow is calm. It is drawn by Core Animation and costs nothing while it rests.
- It moves in a smooth curve, 120 to 280 ms by distance, and the step begins when it arrives. The work is never slower than the hands can be: when several steps wait, the way is cut short.
- With Reduce Motion it appears in the new place without a way. On several screens it is on the one where the step is.
- In this mode no step warps or uses the person's pointer. Presses, keys and drags reach the app the way they do when it works in the background. What only the real pointer can do is not done; the agent says so.
- If the person types or clicks in the same window at the same moment, the step waits until they pause and goes on by itself.

## The side chat

- A small floating window at the lower right, about 340 points wide, movable, remembers its place. It never takes the focus from the app that is used, except when somebody clicks into its field to type.
- Round corners of 26 points on every size, nothing behind them, a soft shadow that follows them.
- From the top: the black hole small as the sign of the state (listening, thinking, working), the words of both sides, one line with what it does now, then the field, the microphone and Stop. Stop is always in the same place, red and large enough to hit without looking.
- Questions of `computer.md` (an app for the first time, before it sends, buys, deletes or publishes) appear in it as a card and are read aloud. A spoken "yes" or "no" answers the question about an app. Before something is sent, bought, deleted or published, a click or Return is needed, because a voice in the room or in a video could say yes.

## What goes over the wire

`POST /api/sessions/{id}/computer/front` with `{"app": "<id or empty>", "live": true}` turns the mode on for a session. It stays on over any number of messages until the same call with `{"app": null}`, until somebody stops everything, or until the session ends. Without `live` everything is as before: for one message. `GET /api/sessions/{id}/computer` says `"live": true|false`, and so does the state that goes to the apps.

Slingshot never asks which app, site, folder or clipboard it may use, nor before it types. The person said so by opening it, and macOS asked for its own permissions once at the first start. It only asks before it sends, buys, deletes, publishes or gives access, as if "serious" was chosen for this Mac (`_AskInConversation.decide`). "Never" stays the person's own choice in Settings. Apps that are always closed stay closed. The owner on 2026-12-28: "Slingshot can't be constantly asking for permissions to use things. It should be one time when I start the app".

In a live session the app that is in front when a message arrives counts as pointed at, for that message, as today for the shortcut. The helper asks the hands which one it is, so the app has to send nothing again.

Only while live, an unfamiliar control in that app can be used without asking if nothing else is at stake. See [what the judge gets](computer.md#what-the-judge-gets). A photo preset is an edit. Sending, buying, deleting, publishing and giving access still follow the person's choice of when to ask. Passwords stay with the person.

The task concerns the app in front. Leave the session files alone. Use the opening look as soon as it arrives.
Live mode gives the hands up to 2.5 seconds, excluding time spent waiting for the program. The one-message shortcut keeps 700 ms.
If the window cannot be read, give the model the verified app name as data when available and tell it to call `app_look` first.

With `starts_live` the Mac can start a session without a project, give it live control and submit a plain first message with one `POST /api/slingshot`. It sends a UUID `ticket`, normal session options in `session`, `content` and optional `live_times`. Only Auto in the workspace sandbox is accepted. The reply is the session. Stop during startup uses `DELETE /api/slingshot/{ticket}`, even if it arrives first. Both calls are Mac only. Older helpers and a first message with attachments use separate calls. Corrections interrupt the current run.

Opening Slingshot can send `live` on `POST /api/models/ready` to start a program with no prompt or tool access. A local model prepares its fixed instructions and app tools only once someone begins speaking or typing. The first look starts with a submitted message. After successful live work a fresh program can wait up to two minutes to resume the same conversation. Its bridge and widget keys belong to the next run alone. Releasing the Mac or a different preparation closes it.

The hands get `live` with `watch`. Then they draw the pointer and don't use the real one.

## Measuring a live message

Run `python3 server/tools/live_times.py path/to/computer/SESSION/timing.jsonl` on this Mac. Each completed or interrupted message has one row of milliseconds since the last detected speech activity, or Submit for typing, or receipt for older clients. A dot means the event was not observed. Corrections in one prompt share its times.

The file holds only timestamps in Unix seconds. The Mac can add `live_times` to `send_message` and `steer` with `speech`, `submitted` and the first session creation reply (`session`). The helper records `received`, `session` when available, `ready` when the driver opens or the local runner is ready, `look` when the opening observation is ready, `prompt` at dispatch, `word` for the first visible reply including a checked result, `tool` for the first tool call, `first` and `last` for successful steps other than looks, and `end`. A program can still have a thread to open after it starts. A model loaded by its engine after dispatch spends that time after `prompt`. The file stays beside the steps and goes with the session.

## Who builds what

- `live-hands`: the pointer, the steps without the real pointer, `live` in the helper, the words for the agent (`TAKES_OVER` when live: it is a conversation, speak in one short sentence, act first, ask only when it can't go on), tests.
- `live-voice`: listening without buttons, noticing the end, speaking and being interrupted, the side chat, the mode in the Mac app, settings, tests.
