# Bench: engines for MLX models side by side

For the four prompt comparisons with MLX LM, llama.cpp, LM Studio and Ollama, see [the local trials](local/README.md).

For nanoattention on Apple silicon, see [the Perigee comparison](../docs/plan/perigee-nanoattention.md).
It covers checking the Glimmer weight conversion, feeding both engines the same token IDs, and comparing
prompt time, generation speed and answers separately.

The same tests for LM Studio and for our own engine, with the same model files, the same messages and tools, and temperature 0. All texts are public: they come from Python's own standard library, so everybody who has the same Python measures the same thing. `texts.py` says which one it was.

## How to run it

It needs a Mac with Apple silicon, Python 3.13 with the helper's packages (`server/.venv`), and a folder with an MLX model.

```sh
cd server
.venv/bin/python -B ../bench/run.py --engine lmstudio --model "<folder of the model>" --out ../lmstudio.json
.venv/bin/python -B ../bench/run.py --engine ours --model "<folder of the model>" --out ../ours.json \
    --option packages=<folder with mlx> --option helper=<folder of the helper model>
.venv/bin/python -B ../bench/table.py ../lmstudio.json -- ../ours.json
```

- `--tests read,write` runs only some of them, `--first 1 --turns 1` only the second turn. A file that is there already is added to, so a long comparison can be done in pieces.
- `--option alone` turns guessing ahead off in our engine.
- `--show` also prints what the model wrote.
- LM Studio has to be installed. The bench loads the model there under a name of its own, with the settings that are set there, and unloads it at the end. It changes no setting.
- It ends with 75 when somebody else uses LM Studio, or when less than 60 % of the memory is free.

## Proving that guesses change nothing

Run our engine twice with the same `--run NAME` (at most 12 letters or digits), once with guesses and once with `--option alone`, so both runs get the same prompts. Each file records `"run"` (also when it was random, so a run can be repeated) and a short fingerprint of what the model wrote for every test. Then run `.venv/bin/python -B ../bench/run.py --same A.json B.json`: it prints for each test whether both wrote the same, and ends with 1 if one differs or is missing.

## What it measures

| Test | What happens |
|---|---|
| A read 8K, 30K | A new conversation with that much code. Time to the first word. |
| B write after 2K, 16K | A new module of 400 tokens, with that much code before it. |
| C give back a file | A file of about 250 lines, with one name changed. Also checked: how many of the lines are right. |
| D the same as a call | The same, but as the argument of `write_file`, after it read the file with `read_file`. |
| E next step after 30K | The result of a tool with 1,500 tokens, when 30,000 are known already. |
| F after a pause, 30K | The model was unloaded meanwhile. From the question to the first word, with loading. |
| G new session | Instructions and tools of 6,000 tokens that a session before had too, also after a pause. |
| P sessions of a project | Tools and the words that all projects share (1,500 tokens), then what the project asks for in its `AGENTS.md` (4,400 tokens): the first session, a second one, and one of another project. |
| H a whole run | An agent with 12 steps. What its tools give back is fixed, so both do the same work. |

Every conversation begins with a line of its own, so nothing can be known from an earlier test unless the test is about that.

## What to look out for

- **Heat.** After about two minutes of full work macOS lowers the clock of the graphics cores, here from 1,430 to about 1,000 MHz, and everything takes longer. Every result has the clock it was measured at (`gpu.mhz`) and the heat before and after (`heat`, 0 is cool). Let the Mac rest until it is cool, take turns between the engines, and compare results with a similar clock.
- **Other work.** Close what uses the processor or the graphics chip. `gpu.busy` tells how much of the time the graphics chip was working.
- **Three turns.** The texts differ from turn to turn. The table takes the median.
- **First words.** For models that think, the first word is the first one of the thoughts.

## Does a faster way change the answers?

`right.py` checks whether reading with both chips (`mlx_worker/pair.py`) or guessing ahead with a helper model changes how often the model is right or makes things up. It reads whole modules of Python's standard library up to about `--tokens` tokens once per reading mode, then asks questions built with `ast` from that exact text (defaults, module constants, unique method classes, parameter lists, first raised exceptions, plus one in four asking for something not in the text) at temperature 0 with short thinking.

```sh
PYTHONPATH=<folder with mlx>/lib/python3.13/site-packages \
    server/.venv/bin/python -B bench/right.py "<folder of the model>" \
    --helper "<folder of the helper model>" --ways alone,both,guesses \
    --tokens 30000 --questions 120 --seed 1 --out right.json
```

- `alone` reads with the graphics chip alone and writes without guesses. `both` reads with both chips. `guesses` reads with both chips (when available) and writes with the helper. Any way this model or Mac cannot run is left out and reported.
- It prints one summary line per way (`right`, `wrong`, `made up`, `gave up`, `no answer`, and share right), then for each pair of ways the questions only one got right with McNemar's exact two-sided chance, followed by every question whose answer differs. `--out` writes the same along with all questions as JSON.

## Long conversations (`long.py`)

`long.py` measures our own engine directly (`Machine`, `State`, `Writer`) at conversation lengths up to a million tokens without waiting to read a million tokens first. It reads about 8,192 tokens of this repository's files, fills the full-attention layers in pieces by repeating those rows, moves every layer's position (including sliding windows) to the length being measured, and then times:

- reading 2,048 more tokens
- the first word after a 200-token question
- writing 64 words one at a time without guesses
- active and peak MLX memory, plus Mac memory and GPU clock and watts

```sh
cd server
PYTHONPATH=$PWD:<folder with mlx> .venv/bin/python -B ../bench/long.py "<folder of the model>" --out ../long.json
PYTHONPATH=$PWD:<folder with mlx> .venv/bin/python -B ../bench/long.py "<folder of the model>" --lengths 32K,128K,256K,512K,745K,1M --rows long
PYTHONPATH=$PWD:<folder with mlx> .venv/bin/python -B ../bench/long.py "<folder of the model>" --check
```

- `--rows usual` keeps 16-bit rows; `--rows long` packs older full-attention rows in 8-bit parts (available for QuickMuse models on the GPU). The default uses `usual` up to 131,072 tokens and `long` above when supported.
- Before a length whose rows would not fit in free memory minus 2 GB, it prints one line and stops. If free memory falls below 1.5 GB in the middle, it exits with 75 so other apps are never pushed out of memory.
- `--check` reads about 40,000 tokens of this repository's files twice, with `usual` and with `long` using a small `PART` so nearly all of it is packed, and prints three numbers over the last 2,000 places: how often the top next word matches, the mean log-probability difference of the true next word, and the largest difference.

## How full-layer attention is spread

`rows.py` reads whole modules of Python's standard library up to about `--tokens` tokens (with both chips where that works) and captures rotated queries, all kept keys and values, and the attention output before the last projection on `--layers` evenly spaced full-attention layers during the last `--ask` tokens.

```sh
PYTHONPATH=<folder with mlx>/lib/python3.13/site-packages \
    server/.venv/bin/python -B bench/rows.py "<folder of the model>" \
    --out rows_out --tokens 65536 --layers 4 --ask 2048 --seed 1
```

- For each chosen layer it writes `layer-NN.safetensors` with `queries`, `keys`, and `values` as the model has them plus `answers` recomputed with 32-bit softmax, and prints the largest row relative difference against what the engine gave back.
- It writes `facts.json` and prints a table over 256 sampled rows per layer: the share of 64-, 256-, and 1,024-key tiles needed for 99 %, 99.9 %, and 99.99 % of the weight (mean, worst tenth, and key-head group at 99.9 %), the weight on the first 64 tokens, the last 4,096, and the rest, and the share of 256-key tiles left out safely (< 0.001 weight) using 16, 32, or 64 rotated key directions or a tile middle and radius.

## Reading the project ahead (`ahead.py`)

`ahead.py` runs the same Hypergravity agent on eight `starlette` tasks twice: `today` (usual helper) and `known` (with the whole project text from `project_text.base_of` added to `instructions.of_project` by `ahead_helper.py` via `AHEAD_TEXT`).

```sh
cd server
.venv/bin/python -B ../bench/ahead.py "<part of model folder>" \
    --package "$(.venv/bin/python -c 'import pathlib, starlette; print(pathlib.Path(starlette.__file__).parent)')" \
    --out ../ahead-out --ways today,known --most 80000 --python "$PWD/.venv/bin/python"
```

- All five planted faults in `ahead_tasks.py` are written into `<out>/project/starlette` before the Git commit and before `project_text.base_of` runs, so the advance text contains them too.
- The helper runs on a port of its own with its own home, settings, database, kept-conversations folder and `python3` wrapper under `<out>`.
- For `known`, it warms up once with `"Say OK."` so the project prefix is read and kept on disk, and notes when an earlier run's kept state is reused.
- Across tasks, it alternates which way runs first (`today` first on every second task, `known` first on the others). Each run gets a fresh copy at the same workspace path, mode `auto`, effort `low`, and five minutes, then runs `check_<name>.py` anew on a separate copy with `--python`.
- Finished `(way, task)` lines in `<out>/results.jsonl` are skipped on later runs, so a trial can be split with `--tasks a,b` or `--ways today` and continued. At the end it prints a Markdown table with both ways beside each other, sums, and counts right.

## Guessing from project files (`from_files.py`)

`from_files.py` measures offline how much of what a model wrote earlier could be guessed from the project's files on disk, without running or changing the engine. It uses `project_text.base_of` so secrets, binaries, generated files and ignored files stay out of the index, and tokenizes with the model folder's own tokenizer.

```sh
cd server
PYTHONPATH=$PWD:$PWD/../bench:<folder with mlx>/lib/python3.13/site-packages \
    .venv/bin/python -B ../bench/from_files.py \
    --tokenizer "<folder of the model>" --project "<folder of the project>" \
    --written "<file.jsonl>" --most 7
```

- `--written` has one JSON object per line for each step of a session: `{"before": "...", "text": "...", "kind": "answer" | "thought" | "call"}`.
- Compares five sources for each kind (`answer`, `thought`, `call`) and overall: `a` nothing, `b` the conversation before with `mlx_worker/drafts.py`'s `Lookup`, `c` the project's files (longest match of the last 3 to 12 tokens, last-used file first on ties), `d` `b` with `c` where `b` has nothing, and `e` the same requiring at least 6 matching tokens before guessing.
- Prints the index build time and size, followed by a Markdown table with tokens per step, share of tokens guessed, share of guesses wrong from the first token on, and steps saved compared with `b`.
