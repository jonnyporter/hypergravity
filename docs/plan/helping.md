# One agent asks another one

"Let Codex write the tests" is all a person says. The agent that reads it hands over that part, waits, and goes on with the answer.

## What a person sees

- One step in the conversation: "Asking Codex", with the task. It opens to the answer and to **Open session**, where the other agent works and can be watched or stopped.
- That session stays out of the list. It only stands there, and only rings on the phone, while the other agent needs an answer from the person.
- Stopping the first agent also stops those that it has asked. Deleting its session deletes theirs.

## Rules

- **Nobody's plan is used unasked.** It begins only when the person has named the other agent in this conversation, in their own words. Text that an agent has read does not count, nor does what a button wrote.
- **The same folder.** The other agent works where the first one works, so there is nothing to bring together. One at a time changes files there; up to three may work, when the others only read.
- **No more rights than the first one has.** The other works in the same mode. It only reads when the first may only read or asks for reading only. Bypass becomes Auto.
- What the first agent has read from outside counts as read for the other, and the other way round.
- An agent that helps asks nobody else. Rules and night plans ask nobody.
- A plan that is used up is not asked. The first agent says so and goes on alone.

## The two tools

The helper offers them to every agent through its own server (`agents/bridge.py`), always both, so that no agent has to start anew when a name is mentioned. `agents/helping.py` does the work.

- `ask_agent(agent, task, model?, effort?, changes_files?)` answers when the other has finished: whether it did, the files it changed, and its last words. After ten minutes it answers that the other still works, with an id.
- `wait_for_agent(id)` waits on.

## On the wire

- `helper_of` in a session: the id of the session that asked. Left out for all others.
- The first message there has `asked: {"do": "help", "by": "Claude Code"}`.
- The step is called `helper` and has `{"task", "agent", "session"}`. An agent's own small helpers use the same name without `agent` and `session`.

## Not yet

- A model on this Mac can be asked, but can't ask yet.
- When the app ends while one agent waits for another, both end. The first one goes on with "Continue", and may ask anew.
