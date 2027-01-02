# Core3 performance checks

## Running the checks

Configure Core3 with `COMPILE_TESTS=ON`. CMake builds Engine3 from `MMOCoreORB/utils/engine3/MMOEngine` in the same checkout. Regenerate IDL and reconfigure CMake after pulling new test files or updating the engine headers. Rebuild Core3 and Engine3 together. Run the commands from the test server's `MMOCoreORB/bin` directory.

```sh
./core3 runUnitTests --gtest_filter='ServerPerformance.*:MovementInventory.*:WorldSpawnArea.*:PacketQueue.*:PathPerformance.*:AreaCombatTest.*:SpacePerformance.*:SavePerformance.*:SaveRecovery.*'
./core3 runUnitTests --gtest_also_run_disabled_tests --gtest_filter='ServerBenchmarks.*:MovementInventory.DISABLED_BenchmarkCount'
```

The first command checks that a burst of 1,000 queued tasks runs in order, repeated ground visibility queries preserve both sides of the relationship, changes in transaction logging leave records complete, and one worker honors changes to its lock timing interval. The lock timing test applies to builds with `TRACE_BLOCK_TIME`.

The regression suite also checks concurrent ordered submissions, nested transfers, inventory exclusions, world-area cache invalidation, packet order, cumulative ACKs across sequence wrap and cleanup.

The second command runs the opt-in benchmarks. Most individual benchmarks report the median of 11 samples. The commit wait test uses five samples and the garbage collection test runs one sequence per process. The planet test prints each paired trial. Use identical compiler settings, allocator, CPU placement and configuration for comparisons. Keep the machine idle and alternate the order of builds. Run the benchmark command separately from the regression tests to avoid interference from other fixtures.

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

These timings isolate individual operations, including waiting time where indicated. Validate player impact under a repeatable workload by comparing p95 and p99 movement receipt-to-send time, task queue delays, AI lateness, memory and CPU per completed action. Include quiet periods and bursts above the usual queue depth.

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

## Phase 3 measurements

Compared with `292d957fd9` on `Core-rewrite`, the integrated build took **60.2% less time for a full space visibility scan**. The eight-target combat loop took **71.8% less time**. The biggest save improvements removed repeated waits from background work after the task manager had resumed. Full directory scans remain the default.

These are separate measurements on a shared Linux x86-64 host. They cannot be added together or converted to a player capacity estimate. Core3 and the bundled Engine3 used Clang 23, C++14, jemalloc and `-O1 -DNDEBUG -march=native`. Runs alternated build order on the same CPUs. Unless specified otherwise, a value is the median of six process medians, each covering 11 timed samples. Intermediate builds isolate changes. The final integrated binary also ran all nine Phase 3 benchmarks.

### World paths

| Request | Phase 2 | Skip temporary work on open ground | Reuse mesh floor within one request | Final with movement first-hit check |
|---|---:|---:|---:|---:|
| Open ground, 1 endpoint | 341 ns | 222 ns | 226 ns | 227 ns |
| Open ground, 8 endpoints | 1.185 µs | 0.836 µs | 0.841 µs | 0.842 µs |
| Slope, 1 endpoint | 11.50 µs | 10.97 µs | 11.57 µs | 11.51 µs |
| Slope, 8 endpoints | 92.17 µs | 88.34 µs | 30.21 µs | 29.94 µs |
| Movement crossing a mesh boundary | 9.03 µs | 8.71 µs | 9.14 µs | 8.64 µs |

The common single-destination case improved 33.5% on open ground. Timing on the slope stayed flat. Reusing a center floor probe helped when several destinations shared a mesh, reducing the eight-endpoint slope case by 67.5%. Current gameplay callers generally supply one destination. The cache expires when the request returns. Movement can now test whether a boundary exists without allocating collision records that the old caller left behind. The crossing timings overlap.

Each of seven processes per version ran 20,000 open-ground requests or 2,000 slope or crossing requests per sample on CPU 13. The fixture uses a 128-entry ground zone and a sloped Detour mesh around a 16 m square obstruction. There is no planet manager, so the center probe uses the terrain fallback. The original crossing benchmark freed its temporary hits to allow repeated measurements.

### Area and cone attacks

| Operation | Phase 2 | Skip last yield and scope the lock | Add backoff after four stalled passes |
|---|---:|---:|---:|
| 1 target | 1,591 ns | 97 ns | 96 ns |
| 8 targets | 2,098 ns | 601 ns | 592 ns |
| 32 targets | 3,835 ns | 2,295 ns | 2,301 ns |
| Empty passes during a 2 ms conflict | 1,477 | 1,525 | 26 |
| Elapsed time during that conflict | 2,072 µs | 2,064 µs | 2,113 µs |
| Encode a 20-hit packet | 2,303 ns | 2,275 ns | 2,277 ns |

The attacker stays locked after the last target. A prolonged conflict now releases the attacker and requests a 25 µs sleep between failed passes. A separate 12-pair thread CPU check measured 2,075 → 229 µs of attacker CPU time, down 88.9%, with elapsed time increasing by 42 µs. Attacks remain synchronous. A permanently held defender lock can still delay completion. Passing hit lists by reference removed copies, but the packet timing difference was inconclusive.

On CPUs 20 and 21 each sample used 5,000 traversals with real locks and a fixed callback, one contested traversal, or 3,000 packet encodes. This excludes damage calculations, line of sight and network delivery. Tests cover reverse traversal, positive damage per pass, caller-owned locks, exceptions and hit order.

### Space visibility

The original traversal missed all eight nearby visibility pairs in the octant test. The raw and managed range tests counted 7,722 results across the timed queries where the corrected traversal counted 134,057. Local comparisons therefore start with corrected geometry. The original full scan visited the entire tree and is a valid baseline.

| Change measured in isolation | Before | After | Elapsed time |
|---|---:|---:|---:|
| Prune raw range queries against node boxes | 15.50 µs | 13.89 µs | −10.4% |
| Prune managed range queries against node boxes | 15.75 µs | 14.27 µs | −9.4% |
| Reuse the moving ship's pilot during a local scan | 77.28 µs | 32.02 µs | −58.6% |
| Reuse the pilot during a full scan | 2.364 ms | 0.951 ms | −59.8% |
| Return movers to children after 512 divider crossings | 14.56 µs | 6.08 µs | −58.2% |

In a separate six-pair run against the integrated build, the 32,768-unit scan fell from **1.176 ms to 0.468 ms**. The local scan fell from **39.46 µs to 17.12 µs** against corrected geometry. Absolute timings varied with host load, so compare stages within the same run. The fixture used CPU 12, 4,096 entries, one pilot and nine mission IDs, with 512 local queries at radius 2,048 or 16 full queries per sample. It excludes packet delivery and close-object callbacks.

Full scans still visit every entry because either object can extend the visibility range. The pilot is resolved again after callbacks, and each pair still checks current mission membership. Correctness checks compare both query overloads with exhaustive results across octants, dividers, all six zone faces and moving objects. They also verify reciprocal removal and mission changes.

### Database saves

The save fixture has 32,768 resident objects, 2,048 changed objects and four worker lists. Each object appears once or on all four lists. Times include selection, serialization with `ManagedObject::writeObject` and CRC calculation in a single process on CPU 22. They exclude task scheduling, database writes and disk latency.

| Work per batch | Phase 2 | Deduplicate and validate | Reserve table space and check stale stubs first | Overall change |
|---|---:|---:|---:|---:|
| 1 record per change | 554 µs | 939 µs | 819 µs | +47.7% |
| 4 records per change | 2,063 µs | 912 µs | 813 µs | −60.6% |

Validation has a measurable cost when the input already contains one record per object. With four records the worker serializes each change once instead of four times. Measuring **selection only** on the final fixture, a full scan took 1,031 µs versus 230 µs for the single-record lists. With four records per change the comparison was 1,014 µs versus 264 µs. The full-scan comparison excludes garbage collection and reporting.

| Background wait | Phase 2 | Phase 3 |
|---|---:|---:|
| Coordinator observing one simulated 1 ms commit | 500.14 ms | 1.15 ms |
| Cleanup after 99 removals, 40 skips and one removal | 41 sleeps, 1,036.83 ms | 1 sleep, 25.14 ms |

In a separate test with a **private Berkeley DB**, four real Engine3 workers copied 100 managed objects in nine jobs. Each run opened a fresh database on a memory-backed filesystem. The driver used each version's worker coordination loop, committed the parent transaction, ran a checkpoint and checked the saved data. Six alternating pairs gave these medians.

| Four-worker full save stage | Phase 2 | Phase 3 |
|---|---:|---:|
| Full scan and copy | 5.73 ms | 5.66 ms |
| Worker commits, parent commit and checkpoint | 2,001.04 ms | 3.95 ms |

The scan and copy ranges overlapped. The background difference comes from eliminating four 500 ms polling delays. It does not imply two seconds less gameplay pause. Disk latency, SQL character updates and the live broker were outside this test.

The simulated wait test compares the previous polling loop with the production worker signal. It uses three processes per version and five samples per process. Workers still commit serially on their owning threads. An explicitly positive `ObjectManager.databaseWatchThreadThrottle` adds that many milliseconds of delay after each active worker commits. The default is now zero. Cleanup counts successful removals and scanned candidates independently. Nonpositive intervals disable their respective throttle.

#### Checking incremental saves on a test server

1. Leave `ObjectManager.saveMode = 0` and `ObjectManager.saveDeltas = 0` for the normal full-scan path. A full scan writes changed persistent objects and pending deletes. It also identifies memory cleanup candidates.
2. To compare worker records with the directory while continuing full saves, start a test server with `ObjectManager.saveMode = 1` and `ObjectManager.saveDeltas = 0`. Inspect the match and mismatch logs across saves, restarts, moves, trades, character changes and deletions. The comparison includes object identity and the final action. Changes outside participating task workers request a full scan.
3. After a representative reload and recovery check, a positive `ObjectManager.saveDeltas` limits consecutive incremental saves on explicit delta requests. A value of 2 permits up to two between full scans. Startup, mismatches, explicit full saves, dumps and reports require full scans. A dump cannot establish agreement. Restore both properties to zero and restart to return to the default. These settings are read at startup or first use.
4. Compare the logged task-manager stop wait, pause through release, scan and dispatch, per-worker copying, worker commit wait, master commit and checkpoint. Copying can overlap dispatch. Correlate the pause with movement p99 under the same load.

The Linux recovery test writes serialized managed objects to a private Berkeley DB directory. It verifies a committed update, a modify-then-delete and an aborted update after reopening. Three separate process-interruption runs also recovered the last committed state after flushing an uncommitted write. An additional Engine3 integration check saved 100 objects, submitted eight copies of the same records, then ran delete-only and empty batches. A fresh process found the correct 65 updated objects and confirmed all 35 deletions. These checks bypass the live broker, SQL character store and production databases. They do not establish recovery from every storage failure or measure live save pauses.
