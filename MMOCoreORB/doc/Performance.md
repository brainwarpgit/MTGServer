# Core3 performance checks

## Running the checks

Configure Core3 with `COMPILE_TESTS=ON`. CMake builds Engine3 from `MMOCoreORB/utils/engine3/MMOEngine` in the same checkout. Reconfigure CMake once so its test source list includes `ServerPerformanceTest.cpp`. Run the commands from the test server's `MMOCoreORB/bin` directory.

```sh
./core3 runUnitTests --gtest_filter='ServerPerformance.*'
./core3 runUnitTests --gtest_also_run_disabled_tests --gtest_filter='ServerBenchmarks.*'
```

The first command checks that a burst of 1,000 queued tasks runs in order, repeated ground visibility queries preserve both sides of the relationship, changes in transaction logging leave records complete, and one worker honors changes to its lock timing interval. The lock timing test applies to builds with `TRACE_BLOCK_TIME`.

The second command runs four opt-in benchmarks. Each measurement reports the median of 11 timed runs after warm-up. Use identical compiler settings, allocator, CPU placement and configuration for comparisons. Keep the machine idle and alternate the order of builds. Run the benchmark command separately from the regression tests to avoid interference from other fixtures.

| Output | What one operation measures |
|---|---|
| Ground visibility | One warm `QuadTree::safeInRange` query over 512 nearby entries, including the mover. Base tree entries use empty notification handlers. |
| PendingTasksMap | Construct and destroy one empty map, including its growable ordered queue. |
| Disabled and enabled XP logs | Construct an XP record, offer five state fields and one XP update, then discard it before writing. |
| Worker locks | One uncontended lock and unlock on an Engine3 task worker. Separate measurements cover a mutex, shared read and exclusive write. |

These timings isolate CPU costs. Validate player impact under a repeatable workload by comparing p95 and p99 movement receipt-to-send time, task queue delays, AI lateness, memory and CPU per completed action. A lower initial queue reserve can shift allocation time to the first burst. Include a burst above 32 tasks in that workload.

## Runtime diagnostics

The Engine3 worker checks for property changes at task boundaries. It reads the settings again only when the property version changes. No configuration lookup occurs inside a lock operation.

| Engine3 property | Default | Behavior |
|---|---:|---|
| `TaskManager.lockTimingSampleEvery` | 0 | Zero disables lock timing. One enables it for every task. A positive N samples every Nth task on each worker. |
| `TaskManager.slowTaskLog` | 0 | Set to 1 to log tasks at or above the duration threshold. |
| `TaskManager.slowTaskLogTimeMs` | 40 | Threshold in milliseconds for logging a slow task. |

For a diagnostic session, the following Lua settings enable slow-task reports and sample one task in 100 per worker. Merge the values into the existing `TaskManager` table in `bin/conf/engine3.lua` or the server-specific `bin/conf/core3engine.lua` on Linux.

```lua
TaskManager = TaskManager or {}
TaskManager.lockTimingSampleEvery = 100
TaskManager.slowTaskLog = 1
TaskManager.slowTaskLogTimeMs = 40
```

Lua files supply startup settings. Live changes use the existing Engine3 property setter, for example `Core::setIntProperty("TaskManager.lockTimingSampleEvery", 1)`. If the configuration API is already enabled, its Engine3 key is `Engine3.TaskManager.lockTimingSampleEvery`. Editing a Lua file alone does not update running workers. Set the interval back to 0 after profiling. Lock ownership tracking and synchronization remain active at every interval.

Sampling selects whole tasks before execution. Only slow tasks that were sampled carry lock counts and timing. With an interval of 1, every slow task includes these details. Acquisition time includes the lock operation itself. The slow-task timer covers task execution and excludes queue wait.

## Transaction logging

`Core3.TransactionLog.Enabled` remains the global control. A transaction begun with logging off skips the JSON objects and stays inactive through its lifetime, including if the setting changes before completion. A transaction begun with logging on can still be muted or discarded. A global disable also suppresses output from pending records. New transactions pick up the updated setting. XP calculations, awards and notifications remain outside the logging guards.

## Phase 1 measurements

Baseline source revisions were Core3 `e9b64bf895` and its pinned Engine3 `4cbf39336e`. The measurements below cover individual operations on Linux x86-64 with Clang 23 and jemalloc. Each column shows the median of six process runs, alternating which version ran first. Each process took the median of 11 timed samples. Percentages compare the column medians. Lower values are better.

| Operation | Before | After | Change |
|---|---:|---:|---:|
| Initial heap per pending task map | 64,096 B | 2,144 B | −96.7% |
| Empty map construction and destruction | 41.19 µs | 0.95 µs | −97.7% |
| Map lifetime with 32 queued tasks | 43.23 µs | 3.81 µs | −91.2% |
| First fill with 1,000 tasks | 37.65 µs | 48.48 µs | +28.8% |
| Map lifetime with 1,000 queued tasks | 131.15 µs | 117.10 µs | −10.7% |
| Uncontended worker mutex pair | 95.13 ns | 30.89 ns | −67.5% |
| Uncontended worker read lock pair | 109.65 ns | 42.04 ns | −61.7% |
| Uncontended worker write lock pair | 104.32 ns | 38.78 ns | −62.8% |
| XP log with logging disabled | 1.375 µs | 0.178 µs | −87.1% |
| XP log with logging enabled, excluding I/O | 3.366 µs | 3.416 µs | +1.5% |
| Ground visibility query with 512 entries | 145.89 µs | 144.49 µs | −1.0% |

The visibility and enabled-log timings overlap across runs. Treat both as inconclusive. A separate instrumented visibility check found two fewer temporary allocations and one fewer read lock per populated query, with matching recipients and notification order. The removed allocation requests totaled 8,192 bytes per query for a list of 512 entries.

The ordered queue starts with 32 reserved nodes and grows as needed. The first burst to 1,000 tasks cost an additional 10.83 µs. After draining that burst both maps retained 64,096 heap bytes. The initial savings apply most directly to lightly used maps. They do not predict total resident memory.

### Measurement controls

- Core3 and Engine3 were built together with tests enabled, generated IDL, C++14 and `-O1 -DNDEBUG`. The original Core3 visibility and task-map object files and a separately named copy of the original transaction logger were compared against the updated versions using the same updated Engine3 library. This isolates the Core3 changes from lock timing.
- The queue depth probe used the original Engine3 library for both versions. It measured jemalloc per-thread net allocations, excluding the map's inline storage. Each lifetime includes construction, enqueue, checked FIFO drain and destruction. It used pre-created task objects and isolated queue operations from scheduling. The first fill is a subset of the lifetime. The original and updated implementations each passed the ordered burst check.
- The lock comparison used a dedicated Engine3 worker linked against each version of the engine. The queue depth and worker drivers were compiled with `-O2`. A separate Core3 slow-task log check counted all 6,600,003 measured acquisitions at interval 1 and identified the task as unsampled at interval 0.
- The effect on multiplayer throughput, player latency and total server memory requires a representative server load. These results cannot be added together to estimate a server speedup.
