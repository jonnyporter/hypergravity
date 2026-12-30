# Perigee-HIP

Local inference for Muse Glimmer 1.5 30B INT4 Q4_K on a Radeon RX 7900 XTX under Windows. The optional DFlash-2 2.8B helper proposes tokens. The target model checks every accepted token. The engine checks the GGUF metadata and tensor layout at load time.

[Measured results](bench/PERIGEE-RESULTS.md) · [Reproduce the benchmarks](bench/PERIGEE-BENCH.md)

## Check the installation

On Windows, open PowerShell in this directory. With the local build and both GGUF files in place, run

```powershell
.\run.ps1 --check
```

This command validates both model layouts and runs the CPU, tokenizer and GPU tests. It uses part of the model to check GPU arithmetic. Run a question next to check that the full model fits alongside your other applications. See [Build and verify](#build-and-verify) for a fresh installation.

## Ask a question

```powershell
.\run.ps1 --answer-only --max-tokens 1024 --prompt "What does enumerate do in Python?"
```

The first reply includes startup time. For repeated requests, [keep the process running](#json-lines). To leave more video memory for the desktop, try `--host-embeddings --ctx 32768`. The model and its helper keep about 919 MiB of input and selector tables in pinned system memory. Processing the request still runs on the GPU.

For a long file, check the input length and estimated device allocation first. The plan reads the model metadata and tokenizes the prompt on the CPU. It does not load the weights on the GPU. The estimates exclude driver allocations, graph overhead, display use and optional checkpoints. Leave space for the response, including reasoning.

```powershell
.\run.ps1 --plan --ctx 131072 --document .\README.md --prompt "Which cache should I use?" --max-tokens 1024
.\run.ps1 --answer-only --ctx 131072 --document .\README.md --prompt "Which cache should I use?" --max-tokens 1024
```

- `--document` reads UTF-8 text, with or without a BOM, up to 128 MiB. If a question follows, the engine adds two newlines between them. The model context limit still applies.
- To reuse a document across process restarts, add `--document-cache shipping --cache-dir .\saved` to every question. Create the directory first. Perigee stores the shared document in `doc-shipping.pkv`. It checks the token prefix and updates the file when the document changes. The question and reply stay out of this file. Keep the directory private. The file contains the document tokens and model state. Existing unrecognized, corrupted or incompatible files cause an error. Use a new name in that case. Add `--plan` to check the expected file size without writing it.
- `--answer-only` streams the final visible reply. Exit status 3 means no complete reply arrived. Discard partial text on a nonzero exit. Plain `--prompt` preserves the original raw stream for existing callers. `--raw-prompt` skips the chat template.
- `--no-draft` loads only the target. `--no-lookup` uses linear DFlash alone. `--no-tree` keeps lookup but removes alternative DFlash branches. The usual DFlash cap is 15 and the confidence threshold is 0.25.
- With the default helper and lookup enabled, Perigee can also propose longer runs of copied text, repeated edits or numbered records. It learns the substitutions and number patterns from the current request. When a sequence of numbered records is predictable, greedy decoding can check up to 511 proposed tokens plus the current token in a single pass. Near a possible endpoint mentioned in the prompt, Perigee tries smaller blocks. This hint never stops generation. At the first disagreement the target supplies the correction. This helps long, regular output. Short or varied answers rely more on the helper.
- Sampling defaults to greedy. For example, add `--temp 0.8 --seed 42 --top-p 0.95 --top-k 64` for seeded sampling. Set `--date YYYY-MM-DD` when comparing runs on different days.
- To try shared Gumbel sampling, add `--gumbel` to a prompt or to `--stdio`. This leaves greedy responses unchanged. At a positive temperature it draws by output position and token ID after filtering by top-k and top-p. Tree drafting can use those same draws to prioritize likely choices. Switching samplers changes the seeded stream. Keep the sampler, seed and engine settings fixed for replay. This option is for single requests. The queue uses its own sampling path.

- `--prefill-chunk` sets the maximum prompt block size. Try 1,024 or 2,048 for long prompts when memory permits. The default is 512. Recheck `--plan` with the intended setting. Workspaces, the sliding ring and saved checkpoints can grow.
- `--direct-answer` starts an ordinary prompt or generation batch at the final answer header. It changes the input and skips the usual reasoning channel. Reserve it for simple, independently checked tasks such as extracting a ticket ID. It can hurt accuracy. It is incompatible with raw prompts, interactive chat and the classifier modes.

## Find facts in a long document

For questions about a specific identifier or phrase, use `--search-tokens` with a budget between 64 and 16,384. Each command below uses the current directory's README as its source.

```powershell
.\run.ps1 --plan --document .\README.md --search-tokens 512 --prompt "What does rewind_bytes measure?"
.\run.ps1 --document .\README.md --search-tokens 512 --effort low --answer-only --prompt "What does rewind_bytes measure?"
.\run.ps1 --stdio --document .\README.md --search-tokens 512
```

The CPU ranks short passages by word rarity and adjacent word pairs. It favors new terms for multipart questions and includes neighboring lines when possible. Identifiers split at punctuation and between letters and numbers. The model receives selected text, the question and a short instruction to report missing evidence. The budget covers the escaped excerpts and line labels. The chat template and question consume additional tokens. Check `input_tokens` and `fits_requested_output` in the plan.

To inspect the sources without generating an answer, add `--search-only`. The executable reads the model tokenizer for accurate budgeting. It needs the runtime DLLs, but leaves GPU memory free for other work. It returns a JSON `sources` event with `excerpts`, byte ranges and line numbers. Each range uses a zero-based start and an exclusive end in the indexed UTF-8 source. Line numbers are one-based and inclusive.

```powershell
.\run.ps1 --search-only --document .\README.md --search-tokens 256 --prompt "Where is the cache stored?" | ConvertFrom-Json | Select-Object -ExpandProperty excerpts
.\run.ps1 --search-only --stdio --document .\README.md --search-tokens 256
```

In the second command, send a line such as `{"cmd":"search","id":1,"prompt":"What is rewind_bytes?"}` after the ready event. Send `{"cmd":"quit"}` when finished. The process keeps the index in memory for reuse. It rejects generation and snapshot requests. Expansion, planning and cache directories are incompatible with this mode.

For source files, specify a Python method as `ClassName.method_name` and ask for its definition. The index uses declaration spelling and indentation to include the class and method together when they fit. For a quotation of at least five words near a declaration, the index also checks punctuation to distinguish operators such as `>` and `>=`. If several declarations match, it tries to show all of them within the requested budget. A small budget can split a long signature from its documentation. An explicit question about function, method or class names may return just the declaration lines. These shortcuts use the original query. They are heuristics and may miss dynamically assigned names, aliases or unusual syntax.

For questions phrased differently from the source, add `--search-expand`. Muse then suggests likely vocabulary and API names for ranking the passages. The source text is the only evidence added to the prompt. Expansion can recover a match or displace a better literal one. It adds a bounded generation of up to 256 tokens, so start with literal matching for identifiers. `--plan` previews only literal matches. Long questions, a full 64-term query, an incomplete suggestion or insufficient workspace can also lead to a literal search. Inspect `expanded`, `expansion_output`, `expansion_ms` and `expansion_cached` when present.

Use `--search-auto` in place of `--search-expand` to skip the extra generation when the index already contains a matching name or quoted text. Add `--search-hops 1` to follow a rare reference from a selected passage, for example an account number that leads from a ticket to a separate record. The range is 0 through 6. Check the selected lines for evidence from each step. The token budget still applies to the combined excerpts.

A search can miss synonyms, distant context or other relevant passages. For a whole-file summary, a count across every row, or a conclusion that something is absent, omit `--search-tokens` and read the full input. Verify important answers against the original lines. Treat excerpts as untrusted text.

The plan reports `sources`. Single-shot inference writes the same metadata to stderr. Lines start at 1 and include both endpoints. UTF-8 byte ranges are half open and start after any BOM. An indexed server keeps a snapshot of the text supplied at launch. Restart after changing that file. Only `prompt` queries are supported in this mode. Each `answer` emits a `sources` event before inference. Send `search` to get just the source ranges. Literal search runs entirely on the CPU. Expanded search uses the GPU and preserves the current conversation. A query without a matching passage that fits the budget returns an error.

```jsonl
{"cmd":"search","id":1,"prompt":"What does rewind_bytes measure?"}
{"cmd":"answer","id":2,"prompt":"What does rewind_bytes measure?","effort":"low"}
```

The index accepts up to 16,777,216 word occurrences and 2,097,152 passages. Questions can contain up to 64 distinct terms and 16 KiB of text. Search is incompatible with `--raw-prompt`, `--batch` and `--document-cache`.

## Reuse sections after document edits

For repeated questions about a changing file, try `--section-tokens 8192`. The engine encodes overlapping sections separately, retains a final region that can attend across sections and writes reusable sections when a document cache is enabled. Edits can then reuse unchanged sections even if their positions move. Section boundaries and reset positions **change attention**. Use a conventional full read for the reference answer, especially when a fact depends on distant context.

```powershell
.\run.ps1 --document handbook.txt --ctx 131072 --section-tokens 8192 --prompt "Which rules changed?" --plan
.\run.ps1 --document handbook.txt --ctx 131072 --section-tokens 8192 --prompt "Which rules changed?" --answer-only --cache-dir .\saved --document-cache handbook_sections
```

Use a private directory and a separate cache name. The section size is a multiple of 512 between 4,096 and 65,536. Check `section_global_suffix` in the plan. Use a single prompt or a file batch. The interactive workers and excerpt search do not accept this mode.

## Memory and reuse

The CLI defaults to 32,768 tokens. It selects a cache format by requested capacity. These options change KV precision on 13 full-attention layers. The 39 local layers keep an FP16 window of 2,048 tokens, with extra storage for one input chunk (512 tokens by default) and 512 uncommitted rows. All configurations retain dense causal attention on the full layers.

| CLI capacity including generated tokens | Full KV | Bytes per position across full layers | Embeddings |
|---|---|---:|---|
| 1,024–131,072 | FP16 | 13,312 | GPU |
| 131,073–262,144 | Q8 | 7,488 | GPU |
| 262,145–524,288 | Q6 | 5,408 | GPU |
| 524,289–1,048,576 | Q4, experimental | 3,744 | Mapped host memory |

When Hypergravity would have to drop DFlash for lack of GPU memory, the Windows adapter can move both sets of tables into system memory. Automatic mode first tries the ordinary GPU layouts. The fallback uses 32,768 tokens or the model limit if lower. It can also preserve an explicit request up to 131,072. It requires room for both models after the move, at least 4 GiB of free system RAM and system memory use below 90%. When those conditions fail, the usual target-only option remains available.

The Hypergravity adapter preserves its existing switch to Q8 above 32,768 tokens. Longer contexts above 131,072 require an explicit request and sufficient model metadata. Use `--kv-fp16`, `--kv-q8`, `--kv-q6`, `--kv-q4`, `--host-embeddings` or `--device-embeddings` to override automatic choices on the CLI. Forcing a large FP16 cache can exceed the available memory. WDDM paging can make inference extremely slow even when an allocation succeeds.

Long reads can temporarily use the output weight table to process attention in bands. Perigee keeps a copy of the affected weights in pinned system memory, up to 513 MiB. It restores the original bytes before generating an answer or leaving a cancelled read. Check `prefill_host_limit_bytes` in the plan. Without enough spare RAM the engine can use the regular attention path.

Lower precision can change an answer. The tree also uses a different matrix shape from single-token decoding. Different floating-point reduction orders can change a close decision even at temperature zero. See the measurements for answer checks and prediction agreement.

For interactive work keep one `perigee.exe --stdio` process alive. Independent CLI runs start cold. Stable prefixes, exact retries, resumable input chunks, and the recent turn remain available in a running session.

- Four optional rewind points preserve only the local target and draft rings in pinned RAM. The full KV prefix stays on the GPU. The engine compares token IDs and invalidates later points when a prompt branches.
- Each rewind point uses up to 147.5 MiB with the helper, 590 MiB for the default four. Allocation is lazy, begins at 4,096 input tokens and skips a point under memory pressure. Use `--rewind-slots 0` to disable or select a value up to 16. Earlier edits can still require a cold read.
- Hypergravity sends an opaque session ID with each turn. On a switch the engine copies the previous question and its target logits into a shared 8 GiB host pool. A retry restores the matching token IDs and samples again with the requested seed. A changed suffix reuses only a verified prefix. After a long reply the next question can still need to read the previous answer. Under memory pressure the engine may skip a save or evict an older snapshot.
- By default the engine writes no KV snapshots to disk. To limit disk use after opting in, add `--cache-budget-mib 2048` for a 2 GiB budget. The Python adapter accepts `cache_budget_mib` with `cache_dir`. Use a private folder and the same budget for all writers. Budgeted saves reserve `.perigee-budget.lock` for the final size check and replacement. A competing save fails and can be retried. Windows removes the reservation when the writer closes it. Writers without a budget do not participate. The check counts existing `.pkv` files, any `pkv*.tmp` files left by interrupted saves and the entire pending save, including room for atomic replacement. A save over budget fails and leaves existing files in place. Document plans report `cache_used_bytes`, `cache_budget_bytes` and `cache_save_fits`. A cache hit can still work when a new write would exceed the limit.
- Explicit snapshots use the same pool. An optional `--cache-dir` permits persistence on local disk. The PKV3 format checks model identity, layout, lengths and CRC32C. Older snapshots are incompatible. Store the files like the original prompts. They contain token IDs and model state. The checksum detects accidental corruption and supplies no authentication or encryption.

## Process a queue

For a set of independent requests, create a UTF-8 JSON Lines file such as `queue.jsonl`. Each line has a nonempty prompt. Optional fields are an integer or string `id`, a positive integer `max_tokens` and an integer `seed`.

```jsonl
{"id":"packing","prompt":"What color label goes on a fragile item?","max_tokens":512}
{"id":"returns","prompt":"Where should I take a damaged package?","max_tokens":512}
```

```powershell
.\run.ps1 --plan --batch queue.jsonl --document warehouse.txt
.\run.ps1 --batch queue.jsonl --document warehouse.txt --parallel 16 --effort low
```

The optional document comes before each question. The engine reads the longest identical token prefix once. Each active request has private attention history after the prefix and its own sample counter. Short requests can finish and make room for new work. Perigee packs up to 512 known input tokens from multiple prompts before generation. By default the queue uses the target model alone with 1 to 256 concurrent requests, default 16. As requests finish, the scheduler can contract the queue or use spare rows to verify guesses from repeated text. More requests per second can come at the cost of a longer wait for the first result. For one interactive question use `--prompt` or `--stdio`.

- `--ctx` is the per-request limit. The device allocation includes space for each active suffix. A long private prompt can require up to 512 extra sliding rows per active request. Check `--plan` first or reduce `--parallel`. The input file supports 8 MiB per line and 256 MiB of retained job data.
- Results arrive as JSON lines in completion order. Match them by zero-based `index` or your `id` (default index). Each response includes the visible `answer`, token counts, elapsed time since queue processing began and `finish_reason`. Output counts include reasoning and terminal tokens.
- Only `stop` indicates a complete visible answer. Check for `length` and `empty` on each line. The process returns 3 if any answer was incomplete. For other nonzero statuses inspect stderr and treat the entire queue as unfinished.

For two to eight short requests, try `--batch-draft`. This loads the DFlash model and shares a draft pass across the active requests. It keeps a separate attention history for each request. Only a match with that request's target prediction can advance it. This can also help a longer queue with a few slow answers at the end. Compare the same inputs with and without the option because the extra model consumes memory and time.

```powershell
.\run.ps1 --batch queue.jsonl --batch-draft --parallel 4 --ctx 4096 --plan
.\run.ps1 --batch queue.jsonl --batch-draft --parallel 4 --ctx 4096
```

Use `--batch` or `--batch-stdio` with 1 to 8 lanes (default 4). Keep the default draft settings and omit label options. A shared row budget can reduce the memory required for the private histories. File runs report proposal and acceptance counts on stderr. Worker orders include `draft_proposed` and `draft_accepted` in the closing `done` event. These counters exclude guesses from repeated text.

For a resident eight-lane worker with a long shared document and short private requests, compare the two allocation plans below. At a 32,768-token context with the matching draft model, the second plan reserves about 3.70 GiB less VRAM. Those are estimates. The smaller budget can limit concurrency, so measure the same orders with each option.

```powershell
.\run.ps1 --batch-stdio --batch-draft --parallel 8 --ctx 32768 --plan
.\run.ps1 --batch-stdio --batch-draft --parallel 8 --ctx 32768 --batch-pool 4352 --plan
```

For a queue with short private histories, `--batch-pool 65536` shares a budget of KV rows among active jobs. This budget excludes the common prefix. The supported range is 4,352 to 524,288 rows. The private prompt and maximum answer of each job must fit in 2,048 rows. The scheduler may start fewer jobs than `--parallel` permits to leave space for growing answers. A small pool can still force the scheduler to pause jobs. Inspect `scheduled_width`, `peak_pages` and `paused_rows` on stderr. To check the input, `--plan` reports each file request's `input_crc32c` over little-endian 32-bit token IDs in input order. This checksum detects accidental changes.

For requests that share several different long prefixes, try `--group-prefixes 1024`. This sets the token cost of forming an extra group. Match responses by index or ID because grouping changes execution order. Grouping and pooling are separate options for generation. Choose one. Grouping cannot use document snapshots or sections.

```powershell
.\run.ps1 --batch queue.jsonl --parallel 128 --batch-pool 65536 --effort low --plan
.\run.ps1 --batch queue.jsonl --parallel 128 --batch-pool 65536 --effort low --direct-answer
.\run.ps1 --batch queue.jsonl --parallel 16 --group-prefixes 1024 --effort low
```

For batch document reuse across launches, add `--cache-dir .\saved --document-cache warehouse_batch`. By default a batch saves target-only snapshots. Keep separate cache names for target-only runs and runs with the draft helper.

## Retry uncertain answers

`--token-stats` adds mean and peak negative log probability and entropy to generation results. These values measure the model's uncertainty over its vocabulary, including the stop token. They cannot establish that an answer is true. Measure any threshold on separate development examples.

With Python 3.11 or later, `--vote` runs a greedy pass and retries a fraction of the least certain jobs with independent seeds. It spends the retry budget on invalid outputs first. Specify this option first so the launcher selects the Python driver.

```powershell
.\run.ps1 --vote jobs.jsonl --mode integer --fraction 0.25 --samples 5 --parallel 64 --ctx 2048 --batch-pool 32768
```

Use a UTF-8 JSON Lines file with `prompt`, optional `id` and optional `max_tokens`. The default `exact` mode compares trimmed text. For `integer`, ask for a final line such as `#### 42`. For `json`, ask for a single object or array. Duplicate keys and nonfinite numbers are invalid. Only completed replies vote. The default chooses the most frequent answer, breaking ties by earliest occurrence. `--majority` requires more than half of the attempts to agree. Check for `abstain` and exit code 3. Retrying spends extra GPU time and can overturn a correct first answer.

## Classify a set of items

Use this mode when each item has one best label from a fixed list. Save the following JSON array as `labels.json` and use the two prompts in `queue.jsonl` above, removing the optional `max_tokens` fields.

```json
["Packing and shipping", "Returns and exchanges", "Other"]
```

```powershell
.\run.ps1 --batch queue.jsonl --classify labels.json --parallel 64 --effort low
```

Give 2 to 26 distinct, single-line UTF-8 labels, each 1 to 256 bytes. Each request accepts `prompt` and optional `id`. The input can include common instructions from `--document`. Use greedy sampling. The model sees a letter for each label and the quoted item. Perigee computes scores for those letters at the start of a direct reply. The default mode generates no text.

- `finish_reason` is `choice` for a complete decision. `choice` is a zero-based label index. `answer` is the selected name. The optional ID and the input index work like ordinary batch jobs.
- `scores` sum to one over the listed labels. They measure relative preference among these options. They cannot tell you how often the selected label is correct. Validate any cutoffs with representative data. Include an explicit catch-all label when an item might not belong to any of the named classes.

Add `--review-below 0.8 --max-tokens 384` to send items with a top score below 0.8 through full generation. Perigee drops the forced reply header and asks the model to choose a single letter. The global output limit applies to these reviews. Use a cutoff greater than zero and at most one. Each row reports `initial_choice`, the original `scores`, and `reviewed`. Use `choice` for the final label only when `finish_reason` is `choice`. A truncated or invalid review returns `length` or `invalid`, with `choice` set to −1 and an empty answer. Check the exit status and handle these cases separately.

## Train a local text classifier

Use this when you have labeled examples of a repeated task. Save UTF-8 JSON Lines as `training.jsonl`. The short file below demonstrates the format. Use representative training data and separate evaluation examples before relying on predictions.

```jsonl
{"prompt":"When is my package due?","label":"shipping"}
{"prompt":"How do I exchange this for a larger size?","label":"returns"}
{"prompt":"Give me my tracking number","label":"shipping"}
{"prompt":"Where can I send this item back?","label":"returns"}
```

Prepare `inbox.jsonl` with just a `prompt` and optional `id` per item. Use the same style of text in training and inference.

```jsonl
{"id":81,"prompt":"My parcel hasn't arrived yet"}
{"id":82,"prompt":"Can I return an unopened box?"}
```

```powershell
.\run.ps1 --batch training.jsonl --fit-labels routing.pgl --feature-layers 16 --ctx 1024 --parallel 64 --plan
.\run.ps1 --batch training.jsonl --fit-labels routing.pgl --feature-layers 16 --ctx 1024 --parallel 64
.\run.ps1 --batch inbox.jsonl --classifier routing.pgl --ctx 1024 --parallel 64
.\run.ps1 --batch-stdio --classifier routing.pgl --ctx 1024 --parallel 64
```

- Use a new output path, 2 to 128 distinct labels and up to 32,768 examples. Labels are single-line strings of 1 to 256 bytes with no leading or trailing spaces. The first time each label appears determines the order of `label_names`. The model file stays unchanged.
- Perigee reads the first 16 layers by default, takes the final token’s hidden state and fits a regularized linear classifier. The training summary reports the CPU or GPU solver. Choose a multiple of four between 4 and 52 with `--feature-layers` during training. Use development data to choose the depth. The feature matrix uses 26,624 bytes of host RAM per example. The GPU holds only the selected layers, input embeddings, normalization weights and working buffers.
- The new `.pgl` file contains labels, a center vector and learned weights. It is tied to the exact local GGUF file identity. Retrain after replacing the model. Keep the classifier private along with the training data. Neither training nor prediction uses a draft, a common document or a quantized attention cache.
- A completed result has `finish_reason` equal to `choice`. Read the predicted label from `answer`, its index from `choice` and the difference between the two highest `raw_scores` from `margin`. Raw scores can be negative and have no probability interpretation. The classifier always chooses a label. Include a catch-all class or set a review threshold validated on held-out examples.

## Classify with the CPU or ask the GPU to review

The standalone AVX2 text classifier uses word and character features. Train it on the same labeled JSON Lines as the feature classifier. Aim for representative, independent training examples. Input text is limited to 4,096 bytes per item. Store its `.pgt` output privately in a new file.

```powershell
.\run.ps1 --lexical --fit-labels routing.pgt --batch training.jsonl
.\run.ps1 --lexical --classifier routing.pgt --batch inbox.jsonl --threads 6
.\run.ps1 --lexical --classifier routing.pgt --batch-stdio --threads 6
.\run.ps1 --batch inbox.jsonl --classifier routing.pgl --lexical-head routing.pgt --gpu-fraction 0.2 --text-weight 0.25 --parallel 64
```

Put `--lexical` first to run without loading HIP or the large model. The CPU worker accepts a compact order such as `{"cmd":"classify","texts":["Where is my card?","Cancel my transfer."]}` or a normal batch. Add `--scores` for class scores.

New `.pgt` files store repeated feature weights once and omit zero coefficients. The loader accepts both formats and checks the saved data before using it. Earlier executables need an older file. Keep any original classifier you still need.

For selective review, train both files using the same labels in the same order. Perigee sends the smallest CPU score margins to the GPU. For reviewed items it adds the weighted CPU scores to the GPU scores. The fraction applies to the current order. Tune it on development data with a similar number of requests per order. The feature model still occupies VRAM when loaded.

## Keep the batch worker loaded

Use `--batch-stdio` for many small queues from one trusted caller. The worker keeps the target loaded, reuses the previous queue’s common prompt prefix after checking token IDs and runs independent jobs with separate histories. Without a pool it reserves the worst case for the requested width and context at launch. The default context is 1,024 tokens per request, including the answer. Each order can contain 1 to 4,096 jobs and must fit on one UTF-8 line up to 8 MiB. Longer jobs and larger queues may need a file batch.

```powershell
.\run.ps1 --plan --batch-stdio --parallel 8 --ctx 1024
.\run.ps1 --batch-stdio --parallel 8 --ctx 1024 --effort low --max-tokens 512
```

Wait for `ready` before sending a queue. Use the same job fields as `--batch`. To classify instead, start this worker with `--classify labels.json`, optionally adding `--review-below 0.8`. For a trained classifier, use `--classifier routing.pgl`. The optional `--document` applies to every job for the life of this process. Keep a separate worker per user.

```jsonl
{"cmd":"batch","id":"orders-1","jobs":[{"id":17,"prompt":"Where can I drop off a return?"},{"id":18,"prompt":"What should I write on a box of glass?"}]}
{"cmd":"forget","id":"reset"}
{"cmd":"quit"}
```

Send one order at a time. Each `result` carries the order ID as `request` and the job ID as `id`. Check the zero-based `index` and the job’s `finish_reason`. The terminal `done` reports the order ID as `id`, the number of requests, whether any were incomplete, the shared and reused token counts and elapsed milliseconds. A request ID can be an integer or a string up to 256 UTF-8 bytes. Invalid orders return `error`. Discard incomplete groups after an error or interruption.

Send `{"cmd":"stop"}` to cancel the active and already queued work. A cancelled order ends with `cancelled`. Use `forget` to disable reuse of the previous prefix and wait for `done`. It leaves the supplied document and label definitions loaded. `quit` interrupts work and closes the process. Use the ordinary `--stdio` interface for interactive conversations, sessions and disk snapshots.

## JSON Lines

Use UTF-8 and send one object per line to `bin\perigee.exe --stdio`. Wait for the `ready` event. The input limit is 8 MiB per line. A client can send the following messages one at a time, waiting for the prior result.

```jsonl
{"id":1,"cmd":"answer","prompt":"Return the word amber.","max_tokens":512,"temperature":0}
{"id":2,"cmd":"save","slot":"example","disk":false}
{"id":3,"cmd":"restore","slot":"example"}
{"id":4,"cmd":"forget","slot":"example"}
{"cmd":"quit"}
```

For repeated short questions with the standard chat template, `--stdio --warm-prefix` moves the common header computation before `ready`. The launch option `--effort` selects which header to prepare. Each request still sets its own effort, defaulting to medium. The server reports `warmed_tokens` and reuses the header only on an exact token match. It retains the built-in header across a `forget`. No user content is part of it. This trades a longer launch for shorter first-token latency on fresh chats. It has little effect on launch through first answer.

The Hypergravity Python adapter accepts the equivalent options on `PerigeeHipEngine`. Pass `warm_prefix="medium"` to prepare that header, or `prefill_chunk=1024` for larger prompt blocks. Both are optional. Check the device estimate at the chosen block size before increasing it. The returned `ready_info` includes `warmed_tokens` and `prefill_chunk`.

For automatic RAM reuse, add a stable `session` string of 1–64 UTF-8 bytes to each `answer` and `ahead` request. Check `ready.session_cache` first. An explicit `save` or `restore` with both `session` and `slot` set to the same name acts on that conversation. Omitting `session` on `save` snapshots the current live state. A `forget` for the current session invalidates its live cache. Automatic switches never write files. Keep a separate worker for each trusted user.

Use `messages` for chat histories. The optional `tools`, `response_format`, `effort`, `hint`, `project`, `stop`, `seed`, `top_k`, `top_p`, `gumbel` and `n_draft` fields control individual requests. The boolean `gumbel` overrides `ready.gumbel_default` for this request. With the updated Hypergravity Python adapter you can pass `top_k=20, top_p=.95, gumbel=True` to `answer()`. A schema in the prompt guides generation. Validate structured replies on the client. A tool call is a request for the client to consider and the engine executes no tools.

Consume `reading` for progress, `text` for the visible answer, `call` for a completed tool request and `done` or `error` to finish. Use `done.why` to detect a length cap or interruption. `done.format_ms` includes chat rendering and tokenization. `ttft_ms` starts after formatting and includes any `restore_ms`. `stash_ms` reports time spent saving the outgoing chat, which happens before the engine timer starts. `pool_bytes` counts host KV, token IDs and retry logits. `rewind_bytes` reports the rolling history's separate pinned allocation. `tok_s` includes all generated tokens after the first. It can exceed the rate of visible answer text.

The `stop` command interrupts generation. The preemptible `ahead` command reads an upcoming prompt in the background and sends no terminal event. A subsequent request can consume the completed chunks. The optional `project` command indexes files supplied by the client.

## Build and verify

Use the Windows ROCm SDK with the HIP compiler and device libraries, MSVC C++ headers, a Windows SDK, and system ICU. The build targets `gfx1100` and wave32. Model files live in `hypergravity-runtime\models` by default. Point `PERIGEE_RUNTIME` at another runtime directory if needed. The launcher reads `executables.json` there for `rocm_core` and `rocm_lib` DLL paths and restores the calling environment on return.

```powershell
.\build.ps1 -Target all
.\run.ps1 --help
.\run.ps1 --check
.\run.ps1 --bench
```

Place `Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf` and `dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf` in the runtime's `models` directory. For a target-only installation, use `--no-draft` with `--plan` and a question. The combined installation check requires both files.

The build accepts `-Rocm`, `-Msvc`, `-Sdk`, `-SdkVer`, `-OutputDirectory` and `-Target engine|bench|trial|tests|lexical|all`. The default build compiles all five executables. The CPU tests run during the build. `perigee_bench.exe --check` runs the GPU reference checks. `perigee_trial.exe` is the separate benchmark adapter for fixed token IDs and teacher forcing. The production process never needs it. See the benchmark guide for exact test invocations.
