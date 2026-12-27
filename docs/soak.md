# A year in a temporary home

From the repository root on a Mac with Xcode and Git, use the helper test
environment and a built Git engine. Rebuild Swift when the client changes.

```sh
export PY="$PWD/server/.venv/bin/python"
export HYPERGRAVITY_ENGINE="$PWD/engine/.build/debug/hypergravity-engine"
nice -n 10 bench/soak-phone.sh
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

With the fixed grep, the short mix took 19.43 s and the full mix 478.20 s
from setup through verification. All 2,000 messages were present once with
their replies. All 17,384 observed child PIDs were gone after shutdown.
The 25 ms poll can miss short-lived children. Every 200 turns the engine
was the only child left and TMPDIR held no files. Slopes fit all nine
samples from turn 400. MiB is physical footprint. CPU is time used at rest.

| At rest | Start | Turn 400 | Turn 2,000 | Slope per 100 |
| --- | ---: | ---: | ---: | ---: |
| Helper MiB | 131.92 | 132.99 | 133.28 | -0.058 |
| Engine MiB | 5.08 | 5.75 | 6.30 | +0.026 |
| Helper files / threads | 17 / 7 | 21 / 10 | 21 / 10 | 0 / 0 |
| Engine files / threads | 6 / 7 | 6 / 5 | 6 / 5 | 0 / -0.008 |
| Helper / engine CPU ms/s | 2.83 / 0 | 4.73 / 0 | 5.86 / 0 | -0.31 / 0 |
| Helper db bytes | 712704 | 1802240 | 5840896 | +253542 |
| Engine WAL bytes | 107152 | 168952 | 387312 | +12944 |

Helper output stayed at 41 bytes, its WAL at zero, the engine db at 4096 bytes.
Both WALs were empty on exit. Eight checks left eight empty logs. In a separate
250 runs of one check the engine kept 20 results and its WAL shrank three times.
History files reached 12 at turn 1,200. Before idle histories were closed, open
files grew by 0.175 per 100 turns. Earlier helper memory slopes were +0.171
and +0.286 MiB. These runs cannot establish flat memory use.

| Busiest five | Median / p95 ms | Next five | Median / p95 ms |
| --- | ---: | --- | ---: |
| Send through idle | 153 / 412 | Create session | 11 / 129 |
| Session detail | 16 / 64 | Read checks | 51 / 81 |
| Outbox | 10 / 85 | Close terminal | 5 / 10 |
| Sessions | 13 / 51 | Line history | 147 / 280 |
| Night | 10 / 32 | Delete session | 58 / 312 |

The SQLite quota and APFS cases both recovered. At 200,052,736 bytes free
a turn completed. A one-byte append failed with 7,192,576 still reported
free. Both messages survived and the database passed its integrity check.
The mirror had no release tags or ship commits. The four upgrades include
the installed helper `fcc08aeb` and the previous phone revision `9cccfa71`.
