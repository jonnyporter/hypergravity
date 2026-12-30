# Models: how Hypergravity finds, runs and gets them

This is the technical part of the plan for models that run on this Mac. The first half is the contract for the screens. The second half says how it is built.

## What it does for a person

- A person without any model installs Hypergravity, picks one that fits this Mac, and works.
- A person with models from LM Studio, Hugging Face tools, Ollama or llama.cpp sees them at once. They are used where they are. Nothing is copied, moved or changed.
- LM Studio is one possible source. It is never needed.

## Finding and managing a model

The computer overview has two full-width links. **Downloaded models** opens the local library, active downloads, controls and folder information. **Search models** opens suggestions and Hugging Face search. In the composer, an explicit catalog action sends a search. Typing in the local chooser alone stays local. Both the catalog field and the chooser discard query parameters on pasted links. An iPhone controls downloads on its paired computer.

The count covers distinct model offers returned by the helper. It excludes separate files in the same offer. The helper examines up to 16 candidate groups from the available engines. One format can still supply results when the other is offline. Relevance preserves the helper's order. The other sorts use reported download count, file size or estimated context. Unknown values sort last. File selection updates the summary and the download request together. A selected file with unknown context does not inherit another file’s estimate.

Open a result to compare size, memory fit, publisher, architecture, features, license and repository. The file picker starts with the default choice and keeps a stable order while the selection changes. With more than eight files, the filter matches file names and precision. The action below the details uses the same live transfer state and unload confirmation as the library. Gated models lead to their repository.

## The parts

```
iPhone  --+                                  +-- llama-server, for GGUF files
Mac app --+-- HTTP and WebSocket -- helper --+-- our MLX worker, for MLX folders
hyg     --+                                  +-- LM Studio, only when a person wants that
```

The helper starts one process for the model that is loaded and ends it when the model is unloaded. So a model that is not loaded takes no memory at all, a crash of an engine does not hurt the helper, and the memory of a model is known exactly.

## A model

`GET /api/models` answers `{"models": [...], "places": [...], "engines": {...}, "looking": false}`. Older helpers send only `models` with the first ten fields.

| Field | Means |
| --- | --- |
| `id` | Its name for all other calls and in sessions. Where LM Studio knows the model it is LM Studio's name, so old sessions keep working. It never changes while the files stay where they are |
| `display_name` | Its name for people |
| `architecture`, `params_label`, `quant_format`, `size_bytes` | Family, `30B`, `4-bit`, bytes on the disk |
| `loaded`, `is_vision`, `is_abliterated`, `fits_in_memory` | As before. `fits_in_memory` is false only for `fit` = `no` |
| `state` | One of the states below |
| `line` | The state in words, ready to show |
| `notes` | More short words for the second line, for example "Can read images", "From LM Studio" |
| `progress` | 0 to 1 while `loading` or `downloading`, otherwise null |
| `engine` | `mlx`, `llama`, `lmstudio`, or null where nothing here can run it |
| `uses_tools`, `thinks` | Whether it can work as an agent, whether it thinks before it answers |
| `efforts` | The thinking levels its template takes, from least to most (`["none", "on"]` for a switch alone). Empty when nobody can choose, or when LM Studio's files can't be read |
| `context_max` | The longest conversation it was made for, in tokens, or null when the model names none. Also taken from LM Studio's `maxContextLength` |
| `context_auto` | Expected length for the next default load, accounting for the model, helper, computer setting and available memory. Null when it does not fit or nothing is known |
| `context_possible` | The longest conversation that fits into this Mac at all, in tokens, with its helper model where one is used. Null when it does not fit at all or nothing is known |
| `context_length` | What it has now, while loaded. Otherwise null |
| `context_memory` | List of `{"tokens": …, "bytes": …}`: what the model needs in memory with a full conversation of that length, by the same count that decides about loading, with its helper model where one is used. For 8,192 tokens, each doubling below `context_max` (or up to 1,048,576 when no limit is named), and that limit itself. Empty when nothing is known |
| `memory_bytes` | What it needs in memory with `context_auto`, or what it uses while loaded: the program's own memory, and what of the model's files is in memory. The Activity Monitor leaves out the files |
| `fit` | `yes`, `tight` (only when other apps give memory back) or `no` |
| `folder` | Where it is |
| `owners` | Which apps keep it there: `["LM Studio"]`, empty for a folder of the person or our own |
| `publisher` | Where known |
| `repo` | Its name on huggingface.co, only for `incomplete` and `downloading`. The rest can be fetched with `POST /api/models/downloads` |
| `download_id` | Only while `downloading`: the download it belongs to |
| `helper` | What makes it write faster, see below. Null when there is nothing for this model |

### States

| `state` | Means | What the row offers |
| --- | --- | --- |
| `loaded` | In memory, answers at once | Unload |
| `loading` | Going into memory, `progress` | Cancel |
| `ready` | On the disk, can be loaded | Load, or just write to it |
| `too_large` | Does not fit into this Mac, not even with a short conversation | nothing |
| `downloading` | Being fetched, waiting or paused. `line` says which, `download_id` is for the buttons. Its `id` is not the name of a model yet | Pause or Resume, Cancel |
| `incomplete` | Files are missing, a download was stopped | Download the rest, where the source is known |
| `drive_missing` | It is on a drive that is not connected, or that does not answer. `line` says which | nothing |
| `no_access` | macOS does not let Hypergravity read the folder | Open the setting |
| `unsupported` | No engine here can run it. `line` says why | nothing |

There are two honest states for memory: a model is loaded and in memory, or it is not loaded. There is no model that is "loaded" but somewhere else.

What is no chat model (speech, pictures, search, helper files) is not in the list. `places` says how many were left out.

### Helper models

Writing is the slow part of a large model. A second, small one guesses the next words, and the large one checks them all at once. Its answers stay the same, they only come sooner.

`helper` is `{"state": …, "used": false, "size_bytes": 1143006816, "line": …, "download_id": null}`:

| `state` | Means | What the row offers |
| --- | --- | --- |
| `there` | On this Mac. `used` says whether it is at work, or will be when the model is loaded. It stays out when the memory is needed for the model itself, `line` says so | nothing |
| `built_in` | A part of the model itself. `used` as above | nothing |
| `missing` | It can be fetched, `size_bytes` says how large it is | Get it, with `POST /api/models/helper` |
| `downloading` | `line` and `download_id` are those of its download | Pause or Resume, Cancel |

A helper is no row of its own. It is fetched along with a new model where the memory of this Mac is enough for both, and goes to the Trash with the last model that uses it.

### Places

`places` lists where models were looked for: `path`, `name` (`LM Studio`, `Hugging Face`, `Ollama`, a folder name), `kind` (`app`, `own`, `added`), `state` (`there`, `drive_missing`, `no_access`), `line`, `models`, `left_out`.

### Engines

`engines` is `{"llama": {"there": true, "line": null}, "mlx": {"there": false, "line": "MLX models need macOS 26.2 or newer"}}`.

## Routes

| Route | Does |
| --- | --- |
| `GET /api/models` | The list. `?again=1` looks again. The first call answers from what was kept, and `looking` is true while it looks |
| `POST /api/models/load` | `{"model_id": …, "context_length": 0}`. 0 or nothing means automatic. Answers when it is loaded, with the `context_length` it has now |
| `GET /api/models/loading`, `POST /api/models/load/cancel` | As before |
| `POST /api/models/ready` | Somebody types, and nothing is sent yet: `{"session_id": …}`, or for a new session `{"model_id", "workspace_path", "agent_mode", "reasoning_effort", "context_length"}`. The model of this Mac that will get the message goes into memory and reads what stands before it. Answers at once with `state`: `loading`, `reading`, or empty. Empty when there is nothing to do, and always when it would disturb something: another model that works or was used in the last two minutes, a model that LM Studio holds and that would have to go, too little memory, or ten minutes after a person took a model out of memory. The message itself goes on with what was begun |
| `POST /api/models/unload` | Ends the engine. What was read is kept |
| `POST /api/models/trash` | `{"model_id": …, "confirmed": false}`. Without `confirmed` it answers 409 with `question` to ask and `apps` that use it too. A 409 without `question` says in `detail` why it can't go: it is loaded, or it belongs to Ollama |
| `POST /api/models/reveal` | `{"model_id": …}`. Shows it in the Finder. Only from this Mac |
| `GET /api/models/settings`, `PATCH` | See below. Changing them works only from this Mac |
| `POST /api/models/places`, `DELETE` | `{"path": …}` adds or forgets a folder. Files are never touched. Only from this Mac |
| `GET /api/models/suggested` | One to four that work well on this Mac, each for another use, the most capable first. Answers at once, also without internet |
| `GET /api/models/search?q=` | Models on huggingface.co that this Mac can run. `q` can also be a name (`publisher/model`) or the address of a page. Without `q` the same as `suggested`. Takes about a second, up to ten with a slow connection |
| `POST /api/models/downloads` | `{"repo": …, "variant": null}` starts one and answers with it. Null takes the variant that suits this Mac. For one that was stopped it goes on with it. 507 when the disk has too little room, 503 without internet, 409 for all other reasons, each with the line for the person in `detail` |
| `POST /api/models/helper` | `{"model_id": …}` fetches the helper of a model that is here. Answers with the download. 409 when there is none, or it is here already, otherwise as above |
| `GET /api/models/downloads` | `{"downloads": [...]}`: all that are not finished, and those finished since the helper started |
| `POST /api/models/downloads/{id}` | `{"do": "pause"}`, `"resume"` or `"cancel"`. Cancel removes the part that was fetched. Answers with the download |

### Something on offer

`suggested` and `search` answer `{"models": [...], "line": …}`. `line` is set when there is nothing to show, or no internet. Each entry:

| Field | Means |
| --- | --- |
| `repo` | Its name on huggingface.co |
| `display_name`, `publisher`, `architecture`, `params_label` | |
| `download_count` | Optional Hub download count summed across the distinct repositories in the result. Omit the label if the figure is unavailable. |
| `engine`, `variant`, `quant_format`, `size_bytes` | Of the variant that was chosen for this Mac |
| `variants` | All there are, also the chosen one: `repo`, `variant`, `quant_format`, `size_bytes`, `fit`, `context_auto`. For MLX each has a `repo` of its own, so start a download with the `repo` of the variant |
| `fit`, `context_auto`, `is_vision`, `uses_tools`, `thinks` | |
| `licence`, `licence_line` | |
| `gated`, `gated_line`, `page` | It asks for an account and a yes to its terms there. The app opens `page` |
| `have` | `no`, `yes` (`model_id` says which), or `downloading` (`download_id`) |
| `helper_bytes`, `helper_line` | Set when a helper model comes along. Its size is not in `size_bytes` |
| `room_line` | Set when the disk has too little room for the model and its helper |
| `note` | Only for suggestions: one sentence on what it is good at |

### A download

`id`, `repo`, `variant`, `display_name`, `state`, `line`, `done_bytes`, `total_bytes`, `progress`, `bytes_per_second`, `seconds_left`, `left_line`, `folder`, `model_id` (when it is done), `why` (when it failed), `helper_of` (the model, when only its helper is fetched, otherwise null).

`state` is `waiting` (another one goes first), `running`, `paused`, `offline` (goes on by itself), `checking`, `done`, `failed` (Resume tries again) or `cancelled` (only in the event, the row goes).

It goes on after a break, after the helper was away and after the Mac was off. The Mac does not go to sleep by itself while one runs, unless it is on its battery.

### Settings for models

`idle_minutes` (15; 0 is never), `folder` (where new models go, empty for the one that Hypergravity chooses), `folder_for_new` (the folder that is used now, only to show), `keep_read_gb` (8; room on the disk for what models have read), `run_with` (`own` or `lmstudio`), `default_context_length` (0 for Automatic, otherwise a token count from 1,024 through 1,048,576).

## What is going on

`GET /api/status` gets one more field, `model`. It is null when no model is loaded.

```json
{
  "model_id": "qwen3.5-27b", "display_name": "Qwen3.5 27B", "engine": "mlx",
  "state": "loaded", "line": "Loaded",
  "memory_bytes": 17850000000, "memory_note": "Activity Monitor counts this full amount in Wired Memory. …",
  "context_length": 65536, "context_used": 41200,
  "doing": null, "session_id": null,
  "read_per_second": 210.0, "write_per_second": 18.4,
  "unloads_at": "2026-12-25T18:12:00Z"
}
```

`state` is `loaded` or `loading`. While loading there is only `model_id`, `display_name`, `engine`, `state`, `progress` and `line`.

`memory_note` says where a person finds the same number in the Activity Monitor. It belongs to the figure, as help when the pointer rests on it, or below it after a tap. LM Studio's models have none.

`doing` is `reading`, `writing`, `preparing` (it reads the conversation in advance, so that the next message is answered sooner; a new message ends that at once) or null.

`last_model` is there when no model is loaded and one was: `model_id`, `display_name` and `line`, which says why it went ("Unloaded after 15 minutes without use"). The next message loads it again by itself.

`loaded_models` and `model_memory_gb` stay as they are, and `model_memory_gb` is now exact. `model_moved_out_gb` is always null for our own engines, since their memory is locked. `lm_studio_online` stays true as long as models can run, so that older apps don't warn.

Events on the WebSocket of a session:

| Event | When |
| --- | --- |
| `model_load_progress` | As before: `model_id`, `progress`, `detail` |
| `model_reading` | While it reads the conversation: `progress` 0 to 1, `tokens`, `total`, `seconds_left`. All that is read for one answer counts together, also what other sessions begin with. The status text says the same |
| `tool_draft` | While it writes a tool call: `message_id`, `call` (its place in the message, from 0), `tool_name`, `path`, `field` (which part of the call grows, `content` or `command` for example) and `text` (what is new of it). The file can be shown as it grows |
| `model_speed` | After each answer: `message_id`, `kept` (tokens it knew already), `read`, `read_seconds`, `written`, `write_seconds`, `guessed` (tokens that were guessed ahead and right) |
| `download_updated` | `{"download": {...}}`: a download changed. At most twice a second. Goes to every open session |

Two more things can take a moment before the first word, and the status text of the session names both: another session is answered first, and a long conversation comes back from the disk.

A screen without a session asks `GET /api/models/downloads` once a second while it is open.

## Context

New sessions have `context_length` 0. A local model loaded with that value uses the computer’s `default_context_length` from Settings > Models. Changing the default does not unload a running model. A specific length requested for the model or session still takes priority.

Automatic starts at the model’s declared limit, up to 1,048,576 tokens. Models without a known limit start at 131,072. The loader considers smaller sizes based on free memory, the cache format, helper costs and working space. A fixed default is capped to the model and falls back to a size that fits when it exceeds the hardware budget. Existing memory checks still apply, including warnings under pressure. Older helpers omit the setting and the desktop hides the control.

`context_possible` is the longest conversation that fits into this Mac at all, up to the model's own limit or 1,048,576 tokens when it names none. `context_memory` gives what the model needs in memory with a full conversation at 8,192 tokens, each doubling below that limit, and the limit itself, using the same count as loading (including its helper model where one is used). Models that come only from LM Studio carry `context_max` from LM Studio's `maxContextLength`, with `context_possible` null and `context_memory` empty.

In `hyg load NAME --context …`, K is 1,024 tokens and M is 1,048,576. A bare number below 4,096 counts in thousands (`64` is 64K), and `64K`, `1M`, `0.5M`, `300000`, `300,000` and `auto` (0) are accepted.

---

# How it is built

Everything is in `server/hypergravity_server/localmodels/`.

| File | Does |
| --- | --- |
| `gguf.py`, `find.py`, `families.py` | Read what files say about themselves, look for models, know which engine runs which family |
| `library.py`, `listing.py` | Keeps what was found, names, places and settings, in `models.json` beside the configuration. Makes the rows for the apps |
| `fit.py` | How much memory a model needs with a context, and how much there is |
| `service.py` | `LocalModels`: the one class the rest of the helper uses. It has the methods of `LMStudioClient` |
| `turns.py` | Whose answer is next, when several sessions share the loaded model |
| `keep.py` | Keeps what a model has read on the disk, within limits |
| `process.py`, `sandbox.py`, `finish.py` | Start, watch and end an engine, what it may touch, and steps that must not stop half way |
| `thinking.py` | How each family is told how hard it should think |
| `llama.py` | Talks to `llama-server` |
| `mlx.py`, `mlx_worker/` | Talks to our own worker for MLX, and the worker |
| `getting.py` | What a person does to get a model or to get rid of one: offers, downloads, Trash |
| `helpers.py`, `helpers.json` | Which helper model belongs to which model: one inside of it, one that its maker put beside it, or one of the list, which we have measured |
| `hub.py`, `downloads.py` | Search huggingface.co and choose a variant, fetch files |
| `suggested.json` | The models we suggest. `tools/suggested.py` writes it |
| `mac.py` | What only macOS can do with files: the Trash, room on the disk |
| `words.py` | Every text a person can see |
| `routes.py` | The routes above |

## Finding

1. Known folders: LM Studio (the folder chosen in its settings, `~/.lmstudio/models`, `~/.cache/lm-studio/models`), Hugging Face (`$HF_HUB_CACHE`, `$HF_HOME/hub`, `~/.cache/huggingface/hub`), Ollama (`$OLLAMA_MODELS`, `~/.ollama/models`), llama.cpp (`$LLAMA_CACHE`, `~/Library/Caches/llama.cpp`), Jan, GPT4All, Msty, our own, and folders the person adds.
2. Spotlight for all other `.gguf` and `.safetensors` files. No disk is searched through.
3. Of each file only the beginning is read. The result is kept by path, size and time of change.
4. A model is listed as usable only when one of our engines can chat with it, or LM Studio, where a person has it. Speech, pictures, search and helper models are left out. Unknown kinds and stopped downloads are listed with the reason.
5. One file that is reached in two ways is one model.

## Running

- One process for each loaded model, one model at a time. The engine runs in a sandbox: no network, reading only the folder of its model and its own program, writing only its private folder and what macOS builds for the graphics chip and the Neural Engine. The engine for MLX has folders of its own for that, `net.oovra.hypergravity.engine` among the caches and the temporary files of the user. `trust_remote_code` is never on.
- `llama-server` listens on a socket file in a folder that only this user can open, with a random key.
- The MLX worker talks in JSON lines over its input and output.
- When the helper ends, for whatever reason, the engine notices and ends too.
- Several sessions can share the loaded model. They take turns, one answer each. While a session runs a tool the others wait 4 seconds for it, and 45 when another model would have to be loaded or a conversation would have to go to the disk.
- The model holds one to four conversations at once, as many as there is memory for. What it has read of each stays, so a next step reads only what is new.

## What the MLX worker is told, and what it says

Every line is one JSON object. Orders have a number `id`, and each event carries the number of its order.

| Order | Does |
| --- | --- |
| `answer` | Reads what is new in `messages`, then writes. `begins` holds the beginnings that other conversations share, from `conversation.beginnings()`: at the end of each it keeps a mark |
| `ahead` | Reads what is sure to come while nobody waits: the instructions, the project's rules, a file as far as it is there. Any other order ends it |
| `hint` | The text of a file that the answer is about to write again. Guesses come from there first |
| `save`, `restore`, `forget` | One conversation, to and from a file in the engine's own folder. The file holds nothing of the helper model, so it is good with and without one |
| `stop` | Ends the order with this number, also while it reads |

| Event | Says |
| --- | --- |
| `loading`, `ready` | How much of the model is there, and at the end its chat template |
| `reading` | `kept`, `done` and `total` in tokens, a few times a second |
| `thought`, `text` | More of the thoughts or of the answer |
| `call`, `arguments` | A call begins, and more of its arguments, while they are written |
| `end` | `why`, the exact numbers, and in `held` the size of every conversation in memory |

## Writing faster

- What was in the conversation already is guessed from there. An agent that changes a file writes most of it again: 272 tokens a second instead of 68 with a model of 35B, without a second model and without more memory.
- New text is guessed by a helper model, where one is there and fits. A long conversation matters less than words that come twice as fast, so automatic lengths are shortened for it, but not below 32K tokens.
- The large model checks every word. At temperature 0 the text is the same with and without guesses.
- A model that does not start with its helper is started without it.

## Memory

- The weights are locked in memory while the model is loaded. macOS can't move them to the disk.
- After `idle_minutes` without use the model is unloaded. What it had read is saved and read back with the next message. Measured with 9,200 tokens and a model of 16.5 GB: 5.3 seconds to the first word after a pause, loading included, instead of 50.
- Saved is only what would take more than 12 seconds to read again, or 3 for the beginning that all sessions share, at most `keep_read_gb`, for 14 days, and never when less than 20 GB of the disk are free. All models together write at most 60 GB a day, which an SSD does not mind.
- Count the weights, conversation and working space against the limit of the graphics chip. For models with tools, automatic keeps at least 32K whenever the chip and model can hold it. A helper stays out when memory is tight.
- Before loading, ask macOS whether memory is short. When it reports critical pressure, offer to close apps or choose a smaller model before starting, and keep the current model in place. What other apps can give back is only a guess, so it decides the length and never whether a model is tried.
- When they can't give enough, macOS takes parts of the model's files out of memory and reads them from the drive again for every word. That is a hundred times slower, and slows down the whole Mac, while macOS still says that memory is free. So it is looked every 15 seconds whether parts of the model went out of memory. After three times in a row an answer ends with "The model ran out of memory", and a model that nobody uses is unloaded.
- What a loaded model takes (`memory_bytes`) is counted, not estimated: the own memory of its program, and as much of the model's files as is in memory, those of the helper model included. That is what macOS keeps locked for it, within 0.4 GB, and it is the same whether the files were in memory before or not. Gemma 4 31B with weights of 18.7 GB: 22.3 GB after loading and 22.4 GB after an answer, while the locked memory of the Mac grew by 21.9 and 22.3 GB. An MLX model copies its weights, so all of it is the program's own: 8.2 GB, and 8.0 GB locked.
- The Activity Monitor and `footprint` leave out files that are used where they are. For the same Gemma 4 they show 3.6 GB.
- Models of the Inkling 2 family look at the distance of each two words. llama.cpp writes that into a table for each step, 7.1 GB with 65,536 tokens and twice as much with 131,072. With our change the graphics chip looks the distance up while it reads: 0.8 GB, for any length.

## Safety

- Nothing from a file is executed. Headers with impossible sizes are refused.
- Files are fetched only from huggingface.co and hf.co, whose hosts it sends to, over HTTPS, and checked against the sum that the site gives.
- Requests contain the search words and the name of a model, nothing about this Mac or the person.
- Nothing that was there is written over. A file that is there already is used only when its sum is right, otherwise the model goes into a folder of its own.
- Models go to the Trash. They are never deleted for good. A link goes itself, not what it leads to, and files that another model needs stay.
