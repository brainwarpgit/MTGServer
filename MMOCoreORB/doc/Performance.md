# Core3 performance checks

## Running the checks

Configure Core3 with `COMPILE_TESTS=ON`. CMake builds Engine3 from `MMOCoreORB/utils/engine3/MMOEngine` in the same checkout. Regenerate IDL and reconfigure CMake after pulling new test files or updating the engine headers. Rebuild Core3 and Engine3 together. Run the commands from the test server's `MMOCoreORB/bin` directory.

```sh
./core3 runUnitTests --gtest_filter='ServerPerformance.*:MovementInventory.*:WorldSpawnArea.*:PacketQueue.*'
./core3 runUnitTests --gtest_also_run_disabled_tests --gtest_filter='ServerBenchmarks.*:MovementInventory.DISABLED_BenchmarkCount'
```

The first command checks that a burst of 1,000 queued tasks runs in order, repeated ground visibility queries preserve both sides of the relationship, changes in transaction logging leave records complete, and one worker honors changes to its lock timing interval. The lock timing test applies to builds with `TRACE_BLOCK_TIME`.

The regression suite also checks concurrent ordered submissions, nested transfers, inventory exclusions, world-area cache invalidation, packet order, cumulative ACKs across sequence wrap and cleanup.

The second command runs the opt-in benchmarks. Individual operation benchmarks report the median of 11 samples. The planet test prints each paired trial. Use identical compiler settings, allocator, CPU placement and configuration for comparisons. Keep the machine idle and alternate the order of builds. Run the benchmark command separately from the regression tests to avoid interference from other fixtures.

| Output | What one operation measures |
|---|---|
| Ground visibility | One warm `QuadTree::safeInRange` query over 512 nearby entries, including the mover. Base tree entries use empty notification handlers. |
| PendingTasksMap | Construct and destroy one empty map, including its growable ordered queue. |
| Disabled and enabled XP logs | Construct an XP record, offer five state fields and one XP update, then discard it before writing. |
| Worker locks | One uncontended lock and unlock on an Engine3 task worker. Separate measurements cover a mutex, shared read and exclusive write. |
| BaseClient | Dequeue and requeue one prebuilt packet at a fixed backlog, or enqueue and cumulatively acknowledge a window of 50 prebuilt packets. |
| Movement inventory | Check a nested inventory of eight bags containing nine items each. A second case alternately inserts and removes one item before every count. |
| World spawn | Look up the first matching area in sorted order or confirm a cached miss. The hit is at index `count / 2`. |
| Ordered burst | Submit 4,096 prebuilt tasks behind a gated first task, then run them on one worker. The total includes submission and handoff through a final completion task. |
| Planet workers | Compare one and two workers on named Engine3 queues with the same movement and target search workload. |

These timings isolate CPU costs. Validate player impact under a repeatable workload by comparing p95 and p99 movement receipt-to-send time, task queue delays, AI lateness, memory and CPU per completed action. Include quiet periods and bursts above the usual queue depth.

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

In Phase 1 the ordered queue started with 32 reserved nodes and grew as needed. Phase 2 replaces this queue with a deque. The first burst to 1,000 tasks cost an additional 10.83 µs. After draining that burst both maps retained 64,096 heap bytes. The initial savings apply most directly to lightly used maps. They do not predict total resident memory.

### Measurement controls

- Core3 and Engine3 were built together with tests enabled, generated IDL, C++14 and `-O1 -DNDEBUG`. The original Core3 visibility and task-map object files and a separately named copy of the original transaction logger were compared against the updated versions using the same updated Engine3 library. This isolates the Core3 changes from lock timing.
- The queue depth probe used the original Engine3 library for both versions. It measured jemalloc per-thread net allocations, excluding the map's inline storage. Each lifetime includes construction, enqueue, checked FIFO drain and destruction. It used pre-created task objects and isolated queue operations from scheduling. The first fill is a subset of the lifetime. The original and updated implementations each passed the ordered burst check.
- The lock comparison used a dedicated Engine3 worker linked against each version of the engine. The queue depth and worker drivers were compiled with `-O2`. A separate Core3 slow-task log check counted all 6,600,003 measured acquisitions at interval 1 and identified the task as unsampled at interval 0.
- The effect on multiplayer throughput, player latency and total server memory requires a representative server load. These results cannot be added together to estimate a server speedup.

## Phase 2 measurements

On this host, reusing an unchanged 80-item inventory count saved about 24 µs per movement check. Two workers reduced movement p99 by 27% in the queue test. The measurements cover separate operations and do not establish a server-wide speedup.

Baseline `8600b57880` includes Phase 1 and the in-tree Engine3. Both builds ran on the same Linux x86-64 host with Clang 23, C++14, jemalloc and `-O1 -DNDEBUG -march=native`. The paired runs alternated which build ran first. Each column is the median of six processes, each taking the median of 11 timed samples. Negative changes mean less elapsed time per operation.

### Packet queues, movement and task dispatch

| Operation | Before | After | Change |
|---|---:|---:|---:|
| Reliable queue rotation, depth 1 | 6.45 ns | 5.32 ns | -17.5% |
| Reliable queue rotation, depth 8 | 9.73 ns | 5.29 ns | -45.6% |
| Reliable queue rotation, depth 32 | 17.53 ns | 5.60 ns | -68.1% |
| Reliable queue rotation, depth 128 | 39.28 ns | 5.31 ns | -86.5% |
| Reliable queue rotation, depth 512 | 135.57 ns | 5.14 ns | -96.2% |
| Reliable queue rotation, depth 1,000 | 244.97 ns | 5.51 ns | -97.8% |
| Unreliable queue rotation, depth 1 | 5.79 ns | 3.46 ns | -40.1% |
| Unreliable queue rotation, depth 8 | 9.93 ns | 3.50 ns | -64.8% |
| Unreliable queue rotation, depth 32 | 16.59 ns | 3.63 ns | -78.1% |
| Unreliable queue rotation, depth 128 | 38.94 ns | 3.40 ns | -91.3% |
| Unreliable queue rotation, depth 512 | 134.78 ns | 3.48 ns | -97.4% |
| Unreliable queue rotation, depth 1,000 | 241.53 ns | 3.42 ns | -98.6% |
| Enqueue and clear 50 outstanding packets | 1,370.34 ns | 909.14 ns | -33.7% |
| Unchanged 80-item inventory | 24,086.42 ns | 6.01 ns | -99.98% |
| Nested insertion or removal plus inventory count | 24,758.72 ns | 20,957.32 ns | -15.4% |
| World spawn hit, 1 area | 72.98 ns | 37.67 ns | -48.4% |
| World spawn miss, 1 area | 72.19 ns | 24.48 ns | -66.1% |
| World spawn hit, 16 areas | 618.56 ns | 38.73 ns | -93.7% |
| World spawn miss, 16 areas | 1,091.32 ns | 24.58 ns | -97.7% |
| World spawn hit, 64 areas | 2,262.62 ns | 38.47 ns | -98.3% |
| World spawn miss, 64 areas | 4,408.49 ns | 24.18 ns | -99.5% |
| Ordered submission per task | 73.85 ns | 51.41 ns | -30.4% |
| Ordered submission through completion per task | 839.42 ns | 842.43 ns | +0.4% |

To rerun the Phase 2 benchmarks separately from the Phase 1 cases, use the following commands in the test server's `bin` directory.

```sh
./core3 runUnitTests --gtest_also_run_disabled_tests --gtest_filter='MovementInventory.DISABLED_BenchmarkCount:ServerBenchmarks.DISABLED_PacketQueue:ServerBenchmarks.DISABLED_WorldSpawnArea'
./core3 runUnitTests --gtest_also_run_disabled_tests --gtest_filter='ServerBenchmarks.DISABLED_OrderedBurst'
./core3 runUnitTests --gtest_also_run_disabled_tests --gtest_filter='ServerBenchmarks.DISABLED_PlanetWorkers'
```

The baseline reused the Phase 1 Core3 and Engine3 build with the same benchmark cases. The packet driver used the original vector operations, the world-area driver used the original scan from `CreatureManagerImplementation`, and the inventory driver called the original recursive counter. Single-threaded cases ran on CPU 20. The ordered case used CPUs 18–19.

The two outgoing **network queues** and the outstanding reliable-packet window now use deques. The sorted receive buffer and optional lock-free ingress are unchanged. The rotation benchmark uses 100,000 operations per sample. The ACK test runs 10,000 windows with prebuilt packets, including reference acquisition and release. These tests exclude socket I/O, packet creation and client throttling.

The indoor and outdoor **movement checks** reuse the count until a container mutation invalidates it. Transfers invalidate both ancestor chains. The cache skips publication when the parent link cannot be verified, the hierarchy exceeds the supported depth or delayed loading is in use. A generation check prevents a concurrent transfer from publishing an outdated traversal. The movement limit, crafting-tool and factory-crate exclusions are unchanged. Trades, crafting and capacity enforcement retain the original full recount. Each movement sample uses 2,000 checks.

Each **world spawn area** map remembers the first matching area or the absence of a match. A map edit or change to the world spawn flag triggers a fresh scan on the next request. The result stays referenced while callers use it. Samples measure 10,000 warm lookups each, excluding callbacks and map rebuilds.

Publishing the next **ordered task** and choosing the active consumer share a short lock. Dispatch and task execution occur outside it. This removes the empty-queue spin. Submission through completion ranged from 818.52–957.92 ns per task before and 827.16–852.97 ns after. The timing ranges overlap, so the effect on total throughput is inconclusive.

### Memory tradeoffs

| Allocation or object size | Before | After |
|---|---:|---:|
| BaseClient inline size | 896 B | 992 B |
| Empty heap per default packet FIFO | 0 B | 576 B |
| Heap retained by one FIFO after a 1,000-pointer burst and drain | 8,192 B | 832 B |
| PendingTasksMap inline size | 304 B | 288 B |
| Empty PendingTasksMap heap | 2,144 B | 608 B |
| SceneObjectImplementation inline size | 1,584 B | 1,600 B |
| SpawnAreaMap inline size | 432 B | 280 B |

Sizes include compiler alignment. Heap figures use jemalloc thread allocation counters after warm-up. On this platform the three empty packet queues cost an additional 1,824 B per default client including inline storage. Server resident memory depends on the number of clients, objects and queued tasks.

### Planet workers

The opt-in test creates one-worker and two-worker queues using the same Engine3 API as ground zones. Each burst submits 384 ordered visibility checks across 16 sessions, 192 wider scans and 96 narrower scans against the same 128-entry ground quadtree. Each process warms both queues and alternates the order for ten paired bursts. The table shows the median of six process medians, using CPUs 16–19. Movement time runs from submission through the visibility query. Queue wait includes time waiting for earlier tasks from the same owner.

| Metric | One worker | Two workers | Change |
|---|---:|---:|---:|
| Burst duration | 17.84 ms | 13.11 ms | -26.5% |
| Movement p95 | 16.94 ms | 12.38 ms | -26.9% |
| Movement p99 | 17.49 ms | 12.77 ms | -27.0% |
| Movement queue wait p99 | 17.45 ms | 12.73 ms | -27.1% |
| Wider target scan queue wait p99 | 4.51 ms | 3.15 ms | -30.2% |
| Lock acquisition time per job, separate diagnostic run | 6.99 µs | 9.91 µs | +41.7% |

All six process pairs showed lower movement p99 with two workers. The diagnostic row uses three additional processes with `TaskManager.lockTimingSampleEvery = 1`. Lock acquisition time includes instrumentation and uncontended acquisitions. All other planet timings use the default disabled setting. Every measured burst checks session order, worker participation and visibility membership.

This is a saturated queue test with spatial queries. It excludes real client traffic, full AI decisions, combat resolution and database saves. Keep the default worker count at one. To evaluate two workers on a busy test planet, set the corresponding startup property such as `Core3.Zone.ThreadsTatooine` to 2 before the zone is created. Compare movement receipt-to-send p99, AI lateness, save pauses, lock waits and session order under the same player workload before deployment.
