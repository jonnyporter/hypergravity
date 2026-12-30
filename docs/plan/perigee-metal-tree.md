# Perigee on Metal, build 19

## Timings on 29 December 2026

On the 32-core GPU M4 Max with 36 GiB of memory running macOS 27.2.1, Perigee finished the four Glimmer prompts in **10.08 seconds**. Build 18 took **10.38 seconds** and nanoattention v0.3.92 took **11.79 seconds**. That is 2.9% less total time than the previous build and 14.6% less than nanoattention on this particular set. The inventory prompt accounts for 1.45 of the 1.72 seconds saved against nanoattention. Generation alone was close. See the [individual runs](../reviews/perigee-metal-tree.csv) and [previous comparison](perigee-nanoattention.md).

### Pass E

| Glimmer 1.5 30B INT4 | Input | Build 18 s | Build 19 s | nano s | Build 18 tok/s | Build 19 tok/s | nano tok/s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Python | 50 | 2.271 | 2.085 | 2.097 | 65.4 | 72.4 | 71.8 |
| JSON tool calls | 77 | 1.472 | 1.454 | 1.804 | 129.3 | 132.5 | 104.9 |
| Math | 31 | 1.977 | 1.961 | 1.866 | 70.7 | 71.1 | 75.4 |
| Inventory | 898 | 4.657 | 4.579 | 6.028 | 87.9 | 93.3 | 99.6 |
| Four tasks | 1,056 | 10.377 | 10.078 | 11.795 | 82.4 | 86.7 | 85.5 |

| First token and verification activity | Build 18 ms | Build 19 ms | nano ms | Steps, 18 to 19 | Trees in 19 | Nonconsecutive paths in 19 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Python | 330 | 330 | 325 | 28 to 25 | 24 | 7 |
| JSON tool calls | 493 | 486 | 593 | 11 to 10 | 4 | 0 |
| Math | 180 | 175 | 183 | 26 to 26 | 25 | 6 |
| Inventory | 3,213 | 3,150 | 4,754 | 14 to 10 | 3 | 0 |

Each trial ran in its own process, with one warmup and three timed completions, 2,048 context, one request, greedy sampling, 128 tokens, no stop at EOS and no Neural Engine. Time starts with the resident model and ends after synchronization. Tokenization, model loading, HTTP and UI work are excluded. First token, generation time and total time are separate medians. Overall rate divides 508 tokens by the sum of median generation times. The short tasks took 5.50 seconds on build 19 against 5.77 seconds on nanoattention in this pass.

The runner waited for three quiet samples before each trial. No sampled compiler CPU or increase in the swap-out counter occurred in E. Thermal pressure rose from nominal to fair late in the build 19 inventory trial. The computer was in normal use. The three short raw prompts and one long raw prompt measure throughput. They do not establish whether a model correctly completed the task within 128 tokens.

### Pass F, engine order reversed

| Task | Perigee 19 s | nano s | Perigee 19 tok/s | nano tok/s |
| --- | ---: | ---: | ---: | ---: |
| Python | 2.077 | 2.100 | 72.5 | 71.6 |
| Math | 1.981 | 1.944 | 70.3 | 72.1 |
| Inventory | 4.450 | 6.070 | 94.1 | 99.2 |

The direction repeated for each of these three comparisons at nominal thermal pressure. Python was very close, with only 12 and 23 milliseconds between engines. Math still took 26 steps in each engine and nanoattention finished sooner in both orders. The long prompt spent 3.079 seconds on the first token against 4.790 seconds on nanoattention in F. That advantage outweighed slower generation. The JSON prompt only ran in E.

All 512 Glimmer tokens in E matched the standalone target, the previous worker and the final stream reported by nanoattention. The three F comparisons also matched throughout. Between E and F, the eligibility check became stricter to exclude attention sinks, which inherit the same cache class. The Glimmer model used here has ordinary caches and reached the same number of tree steps and path compactions in both passes.

### Nanbeige4.3 3B oQ8e

This separate control uses identical weights in both engines, its own tokenizer and no draft or history proposals. It cannot demonstrate a gain from tree decoding.

| Control | Matching tokens | Perigee 19 s | nano s | Perigee 19 tok/s | nano tok/s |
| --- | ---: | ---: | ---: | ---: | ---: |
| E, original 128 tokens | 108/128 | 2.869 | 3.126 | 45.8 | 43.6 |
| G, 96 tokens | 96/96 | 2.161 | 2.377 | 46.0 | 43.9 |

The Perigee stream matched its previous 128-token result. The same difference at token 109 across engines was already present in build 18. G deliberately shortened the budget after observing the split in E and reversed the order so the engines generated identical tokens. Perigee reached fair thermal pressure in G. Interpret G as a matching-prefix check, alongside the original full comparison.

### Accuracy

The new draft logic agreed with the target running one token at a time on all 1,338 positions across 12 prompts. This tests whether speculation changed outputs on these inputs. It does not prove general model quality or guarantee bitwise equivalence on unseen prompts. Very close scores can still change order with different matrix shapes.

| Check | Compared tokens | Result |
| --- | ---: | --- |
| Four timed Glimmer inputs | 512 | All four 128-token streams matched |
| Arithmetic, tool arguments, clamp function and stock total | 314 | Matched the greedy model and the archived nanoattention chat responses through the first stop, 49, 100, 102 and 63 tokens |
| Four new raw prompts | 512 | All 128 tokens on Swift, Spanish and French translation, CSV formatting and log diagnosis matched |

The chat checks used the Glimmer template and stopped at token 200008. They retained the product 703, the requested JSON move arguments, the inclusive clamp function and the stock total 244. No tool call was executed. The four new raw prompts were held out of tuning. They used 18, 27, 14 and 24 tree steps respectively, with 2, 9, 5 and 4 nonconsecutive path commits. Target and helper cache offsets matched the committed length after each response.

To repeat, run the harness with and without `--draft` on `code tools math long swift spanish data log`. Compare the `output_ids` arrays in full. For `product call function stock`, compare up to and including the first stop in each array. The timing harness continues past that boundary by design.

### Other checkpoints

The installed 4-bit Flint v1.1 model produced the same 24 tokens as the earlier Perigee check on two consecutive runs. The nanoattention Flint CLI mapped the same five shards, then returned `NonFiniteLogits` in both default and fast decode. No relative speed is reported for Flint. The unsupported Inkling conversion from the earlier investigation was excluded again.

## What changed

The greedy verifier runs two Metal kernels. The first splits a vocabulary row into 32 reductions. Each keeps the best score and the smallest token ID on ties. The second reduces those partial winners, checks the target's choices against the draft and stops at the first missing child, stop token or invalid winner. The CPU receives the selected row indices and output tokens in one read. A failed choice on the selected path cannot enter the embedding table. The target still computes all logits using its original weights and precision.

On the optimized Glimmer path, DFlash2 gives 16 candidates per position, a score for each and a learned transition score for each adjacent pair. A third Metal kernel uses one SIMD group to extend the most likely remaining path until the anchor and seven guesses fill eight rows. Scores are scaled by 0.6 before normalizing each set of siblings. That gives alternatives more room in the draft. It does not rescale the target's scores. The trained helper, input and target all remain the same.

Each row sees the committed history and its own ancestors. Sibling tokens can have the same rotary position and never see each other. Short sliding windows count positions along the branch. A consecutive path only needs trimming. Other paths gather the accepted key and value rows and the matching hidden states for the helper. The final correction belongs to the next step. An exception restores the pre-step mark and clears the active tree.

The automatic policy tries 15 guesses when the previous three helper blocks each had at least seven guesses and missed at most one, there is room, and the estimated 16-row cost is under 1.8 times the eight-row cost. Missing two or more guesses resets this promotion. The existing cost model can still choose a long block on its own. Short blocks, copies and longer runs use linear verification. Sampling, grammar-constrained output, mixture models and CPU execution retain the previous selection path. Families without the corresponding helper and caches cannot branch. Compressed long-context caches continue on their linear path.

## Experiments

With the unscaled assistant scores, tree decoding changed which rows were read but took the same 28 target steps for Python and 26 for math in the first full run. A small sweep of draft score multipliers (1.0, 0.85, 0.7, 0.6) reduced Python to 25 steps at 0.6 and math to 25 at 0.7. Math took 26 at 0.6. Long, predictable stretches benefited more from increasing the block size. Promoting a draft after only two strong blocks also produced expensive misses. Reweighting later guesses by depth did not improve the replayed math result. These tuning runs inform the policy. They are excluded from the timing table.

A separate offline replay tried replacing the lowest-ranked leaves with continuations of matching two-, three- or four-token suffixes from the prompt and answer. The fixed eight-row tree took 26 math passes with and without this change. Replacing up to two leaves after a two-token match saved one Python pass but increased the fixed-width tool and inventory counts from 16 and 17 to 19 and 21. This policy was rejected. These are replay estimates without the adaptive widening policy.

An early real-model check caught a missing cache import. A window of one exposed an indexing error for a deeply nested sibling. Both now have regression coverage. A separate direct comparison follows a nonconsecutive path with a fresh decode and checks its logits, target caches and the hidden activations used by the assistant at multiple prefix lengths.

## Reproduction

Use the [pinned checkpoints, tokenizer and CLI commands](perigee-nanoattention.md#reproduction) from the previous pass. This comparison used the original build 18 worker from commit `ba06e30f` in a separate directory and the current worker with the same Python environment and MLX libraries. The two nanoattention executables ran with network access denied and read access to the model files. The Glimmer check matched all 1,463 language tensors, including 418 packed matrices. Both engines used the same DFlash2 assistant file.

The benchmark in [bench/nanoattention.py](../../bench/nanoattention.py) accepts the following Perigee modes. Omit `--draft` for the separate one-token-at-a-time greedy control.

| `--verification` | Behavior with a draft |
| --- | --- |
| `auto` | Use trees on eligible seven-guess steps and consider widening reliable blocks. This is the app default. |
| `tree` | Use trees on eligible seven-guess steps with the existing block scheduler. |
| `metal` | Follow one chain with the native verifier. |
| `reference` | Follow one chain with the original selection and acceptance code. |

The `steps` column counts model steps after the first token. `metal_steps` counts steps handled by native verification. `tree_steps` is the subset using the tree and `compactions` counts accepted paths requiring a gather. A gather can happen on the most likely branch if a sibling occupies an earlier row. Each SHA-256 digest covers an integer ID array encoded as compact JSON. Activity measurements refer to the whole trial including warmup. Each set of nano-glimmer repeats has one reported output stream.


## Validation and rollback

With the installed MLX packages on `PYTHONPATH`, the five tokenizer fixtures and a local engine, the following passed 906 tests without skips, including 28 focused Metal checks. There was one Starlette test-client deprecation warning.

```sh
cd server
.venv/bin/python -m pytest -q -rs tests/test_mlx*.py tests/test_bench*.py tests/test_local_*.py tests/test_levels_local.py
```

The focused tests cover greedy decisions across vocabulary sizes and numeric formats, tied scores, infinities and NaNs, wrong siblings, stop tokens, prefix visibility, cache rollover, post-branch continuation, failure rollback, grammar and sampling fallbacks and whether a draft can widen. They also cover a cache with an attention sink that must stay on the linear path.

The controlled measurements did not overlap with the app build or the regression suite. The full suite ran after timing. The reference comparison uses the previous worker in its own directory. For diagnosis, first compare `--verification reference`, then `metal`, then `tree`, then `auto` against the same greedy token IDs. The app selects `auto` in `Machine`. Setting that field to `reference` when investigating disables both the native verifier and the new widening rule.

### Signed Mac candidate

`.build/verified-19/Hypergravity.app` is Hypergravity 0.1.0 build 19. It passed deep, strict signature verification with Apple Development signing. The seven packaged worker modules matched the tested source after normalizing a trailing blank line in `verification.py`. The focused tests passed again after whitespace cleanup. The installed application in /Applications remains 0.1.0 build 17.

Each packaged check used the signed helper's isolated Python environment, production loader, fresh cache, warmup and one measured generation. The Glimmer check used the real assistant and recorded 13 native verification steps including 12 trees. Its output matched the 49-token arithmetic response through 703 and the stop token. Nanbeige matched its first 32 previous Perigee tokens and Flint matched its first 24. The UI, Windows, iPhone and cross-device performance were outside this Mac worker comparison.

After the checks, all six temporary weight files were reverified by digest and removed, reclaiming 22,201,254,530 bytes. The external model library and app settings were unchanged.
