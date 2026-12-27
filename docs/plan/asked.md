# Did I get what I asked for?

A finished piece of work shows what changed and which checks passed. This holds it against the person's own words: what is there, what is missing, and what was done although nobody asked for it. It works for code and for everything else, such as a letter, a table, tidied files, a plan or an answer without a file.

## What one sees

One quiet line under the work, on the Mac and the iPhone: "Everything you asked for is there" or "2 of 5 points are missing". It opens the list in place: each point in the person's own words with its mark, one sentence and the place. What is missing stands on top. "Finish what's missing" writes one message with exactly these points into the message field. The person reads it, may change it, and sends it. A point can be set aside with "Fine like this", and that stays for this work. After the files change, or after the person writes again, the line says it is from before and offers to look again. In the terminal it is `hyg asked`, with `--run`, `--finish` and `--fine N`.

## How it works

A second model that did not do the work gets one request: what the person wrote (messages, answers to questions, "Agreed"), the differences or the made files, what the worker wrote last, and the checks that ran. It is cut to about 30,000 tokens. It answers in one fixed form (`asked/pack.py`).

The helper does not take its word (`asked/judge.py`):

- A point counts only when its quote is really in the person's words. Words from files and web pages can't become points.
- "Done" needs a place that exists: a changed file with the quoted text, a passed check of that name, or the answer itself where an answer was asked for. Without it the point is "can't tell". Something that was to stay as it is or not to happen has no such place. It is done when the person's words say so, every change was read and no changed line names it.
- A failed check beats an opinion about tests or checks.
- "Everything is there" needs every point done, every message of the person accounted for, and nothing of the request cut off.
- "Missing" becomes "can't tell" when not all of the files were read.

## When and what it costs

It never blocks sending, merging or anything else. Settings, "Check finished work": Off, When it's free (the standard), Always.

- By itself it runs after a finished turn that made or changed files, or wrote a long answer. Not after questions and not twice for the same state.
- "When it's free" uses only a model that is already loaded on this Mac, while nobody waits for it.
- With a plan it takes the cheapest model of a ready agent at the lowest effort, another agent than the worker where there is one. "Check it" says which one before the tap.
- A conversation with a model of this Mac is never sent to a plan.

"Check it" also brings the notes on the code, so it is one check with two parts: what was asked for, and what to look at in the code.

## Calls

| Call | What it does |
| --- | --- |
| `GET /api/sessions/{id}/asked` | the last answer (`asked`) and who would read it (`with`) |
| `POST /api/sessions/{id}/asked` | check now |
| `DELETE /api/sessions/{id}/asked` | stop |
| `POST /api/sessions/{id}/asked/fine` | `{point_id, fine}` |

The event `asked_updated` carries the answer. The setting is `check_finished_work` in `/api/settings`. An older helper has no such call, and then the apps show nothing.

## Trying it against a real model

`server/tests/asked/cases.py` holds made up pieces of work. The tests use stand-in answers. The script below asks a real model and counts missing points found, false alarms, and wrong "Everything is there" (which should be none).

```bash
cd server
python tests/asked/try_model.py --run 'claude -p --model haiku'
python tests/asked/try_model.py --url http://127.0.0.1:1234 --model NAME
```
