# Phase 1A.2.2 measurements

Drivers: the independent review's `profiles.py`, `lockmeasure.py`, `reserve.py` and `deadline.c`, run unchanged against `f49dda9` ("before") and the working tree ("after"). `profiles.py` was limited to the listed cases by replacing its final case list. Single runs on a laptop; small differences are noise, not improvements.

## Two sinks, 60 s, 720p50, 0.5 CPU, 256 MiB

| Video | Build | Mb/s | CPU cores | Peak / anon MiB | Longest wait file / media ms | Lock timeouts | received = written = accepted |
| --- | --- | ---: | ---: | ---: | --- | ---: | --- |
| 8 | before | 8.973 | 0.078 | 80.5 / 4.5 | 1.08 / 1.03 | 0 | yes, 67,117,128 |
| 8 | after | 8.971 | 0.077 | 80.8 / 4.6 | 1.77 / 3.31 | 0 | yes, 67,117,128 |
| 15 | before | 15.956 | 0.097 | 132.9 / 5.1 | 1.95 / 1.29 | 0 | yes, 119,362,516 |
| 15 | after | 15.956 | 0.081 | 132.8 / 3.6 | 1.97 / 2.97 | 0 | yes, 119,325,856 |

The reserve check adds one `fstatvfs` per write. No CPU cost is visible at these rates; it was not measured on a network filesystem.

## R01 lock waits

`deadline.c` (two held mutexes, per-lock budget, so 40 ms is two 20 ms budgets):

| Simulation | Before: total ms / sleeps per lock | After |
| --- | --- | --- |
| no extra delay | 40.3 / 79 | 40.2 / 80 |
| every sleep takes 2 ms | 83.4 / 20 | 41.7 / 10 |
| first sleep takes 30 ms | 70.0 / 20 | 60.2 / 1 |

In the gateway both queues share the budget: the simulated-clock test gives exactly 22 ms for two stuck queues.

Real container throttled to 0.06 CPU, both writers stopped:

| Build | `wait_max_us` file / media | of which past the deadline |
| --- | --- | --- |
| before | 96,605 / 35,173 | not reported |
| after | 20,056 / 96,368 | 56 / 76,368 |

The long wall-clock wait remains: it is one wake-up delayed by throttling, which no user-space deadline removes.

## R02 balances while the gateway runs

| Case | Missing bytes before | Missing after |
| --- | ---: | ---: |
| File limit 200,000 B, optional sink | 783,176 (file) | 0 |
| Media writer stopped, then SIGKILL with backlog | 1,361,496 (media) | 0 |

## R03, private 12 MiB tmpfs, 10 MiB reserve

| Build | Written | Free | File sink |
| --- | ---: | ---: | --- |
| before | 5,268,888 | 7,140 KiB | `Healthy`, `stop_reason=none` |
| after | 2,093,896 | 10,240 KiB | `Error`, `output_reserve` |

On the 8 KiB tmpfs with reserve 0 the sink now stops at 4,228 B instead of 8,192 B: the next block is counted as a whole filesystem block, so up to one block stays unused.
