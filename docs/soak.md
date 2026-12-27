# A year in a temporary home

From the repository root on a Mac with Xcode and Git, use the helper test
environment and a built Git engine. Rebuild Swift when the client changes.

```sh
export PY="$PWD/server/.venv/bin/python"
export HYPERGRAVITY_ENGINE="$PWD/engine/.build/debug/hypergravity-engine"
bench/soak-phone.sh
nice -n 10 "$PY" -u bench/soak.py --short
nice -n 10 "$PY" -u bench/soak.py
nice -n 10 "$PY" -u bench/soak.py --case all
```

The short mix sends 12 messages. The full mix sends ten batches of 200
(seed 20261226) across 12 repositories and 60 initial sessions, plus copy
changes, repairs and night work. Three phones and a second Mac use the Swift
client from tests/Phone, four outboxes and encrypted loopback connections.
Agent programs, model replies, power and idle readings are synthetic. In
nested build sandboxes only, `SOAK_FIXED_CHECK=1` permits the fixture grep
in place of starting another sandbox.

Use `--case write --at 2` for the second SQL write or commit. Use `--case receipt`
to kill the helper after saving but before replying, and `--case before` or
`--case after` to kill both programs around a merge. See `--help` for names.
Sleep stops the processes and offsets the helper clock. Drive removal hides a
model directory. Network interrupts a live Swift delivery before its receipt.
The test confirms day-old drafts, reviews a pre-merge interruption and selects
Go on after storage returns. Disk limits SQLite pages and injects free space.
Only the separate `--case apfs` mounts a private 320 MiB image. Upgrade executes
older helpers from local Git archives. Use a trusted clone.

## December 26 on the shared Mac

The short mix took 20.05 s and the full mix 510.25 s from setup through
verification, with the fixed grep. All 19,864 observed child PIDs were gone
after shutdown. Only the engine remained at rest. TMPDIR had no files.
The 25 ms poll can miss short-lived children. Slopes fit all nine samples
from turn 400. MiB measures physical footprint and CPU measures idle time
used per second. Requests include client wall time through the reply.

| At rest | Start | Turn 400 | Turn 2,000 | Slope per 100 |
| --- | ---: | ---: | ---: | ---: |
| Helper MiB | 146.92 | 131.91 | 136.25 | +0.286 |
| Engine MiB | 5.05 | 5.45 | 5.63 | +0.018 |
| Helper files / threads | 17 / 6 | 21 / 10 | 21 / 10 | 0 / 0 |
| Engine files / threads | 6 / 7 | 6 / 5 | 6 / 5 | 0 / -0.042 |
| Helper / engine CPU ms/s | 0.95 / 0 | 6.17 / 0 | 5.86 / 0 | -0.29 / 0 |
| Helper db bytes | 712704 | 1798144 | 5849088 | +253235 |
| Engine WAL bytes | 107152 | 168952 | 387312 | +12944 |

The helper WAL stayed empty, output stayed at 41 bytes, and the engine db stayed
at 4096 bytes. Eight checks left eight empty logs. History files reached 12
at turn 1,200 and stayed there. Before idle history eviction, open helper files
grew by 0.175 per 100 turns. These runs do not establish flat memory or WAL use.

| Busiest five | Median / p95 ms | Next five | Median / p95 ms |
| --- | ---: | --- | ---: |
| Send through idle | 158 / 432 | Create session | 27 / 138 |
| Session detail | 16 / 62 | Read checks | 55 / 79 |
| Outbox | 13 / 148 | Close terminal | 5 / 13 |
| Sessions | 14 / 41 | Line history | 146 / 360 |
| Night | 8 / 21 | Delete session | 41 / 215 |

The SQLite quota and APFS cases both recovered. At 200,052,736 bytes free
a turn completed. A one-byte append failed with 7,233,536 still reported
free. Both messages survived and the database passed its integrity check.
The mirror had no release tags or ship commits. The four upgrades include
the installed helper `fcc08aeb` and the previous phone revision `9cccfa71`.
