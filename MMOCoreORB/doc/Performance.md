# Core3 performance checks

## Running the checks

Configure Core3 with `COMPILE_TESTS=ON`. CMake builds Engine3 from `MMOCoreORB/utils/engine3/MMOEngine` in the same checkout. Regenerate IDL and reconfigure CMake after pulling new test files or updating the engine headers. Rebuild Core3 and Engine3 together. Run the commands from the test server's `MMOCoreORB/bin` directory.

```sh
./core3 runUnitTests --gtest_filter='ReferencePerformance.*:ServerPerformance.*:MovementInventory.*:WorldSpawnArea.*:PacketQueue.*:PathPerformance.*:AreaCombatTest.*:SpacePerformance.*:SavePerformance.*:SaveRecovery.*:ReceiverPerformance.*:CombatMessaging.*:OrderedMemory.*:WorkerQueue.*:GroundSearch.*:VisibilityCleanup.*:PacketAssembly.*'
./core3 runUnitTests --gtest_also_run_disabled_tests --gtest_filter='ServerBenchmarks.*:MovementInventory.DISABLED_BenchmarkCount'
```

The first command checks that a burst of 1,000 queued tasks runs in order, repeated ground visibility queries preserve both sides of the relationship, changes in transaction logging leave records complete, and one worker honors changes to its lock timing interval. The lock timing test applies to builds with `TRACE_BLOCK_TIME`.

The regression suite also checks concurrent ordered submissions, nested transfers, inventory exclusions, world-area cache invalidation, packet order, cumulative ACKs across sequence wrap and cleanup.

Ground search and cleanup tests cover result ordering, lifetime during notifications, both sides of a departure and extended visibility distances. The packet assembly tests check payloads, fragmentation, clones and cleanup of unsent messages.

The second command runs the opt-in benchmarks. Most individual benchmarks report the median of 11 samples. The commit wait test uses five samples and the garbage collection test runs one sequence per process. The planet test prints each paired trial. The post-burst worker test reports percentiles over 128 trials. Use identical compiler settings, allocator, CPU placement and configuration for comparisons. Keep the machine idle and alternate the order of builds. Run the benchmark command separately from the regression tests to avoid interference from other fixtures.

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
| Receiver registration | Query 512 neighbors, repeat a registration or remove and reinsert a neighbor. |
| Combat broadcast | Build and deliver messages to a test audience with different proportions of players in range. |
| Named timer map lifetime | Create a pending task map, add a named timer, remove it and destroy the map. |
| Task queue | Time enqueue and dequeue at fixed depths, batch delivery and waiting for work to finish. Count empty returns after a burst. |
| Engine worker follow-up | Time the first dispatch after a named worker finishes a burst of 128 callbacks. |
| Ground search | Run a radius query, populate an empty sorted result vector, then release raw pointers or managed references. |
| Visibility cleanup | Check a creature's existing neighbors for departures. |
| Indoor waypoint | Choose the nearest reachable waypoint on a connected or divided test floor. |
| Detour route | Build a path over two or 32 navigation mesh crossings. |
| Space neighbors and missions | Refresh an existing neighborhood and check pilot mission visibility. |
| Space radius | Fill and release an empty sorted vector of raw or managed results from an octree. |
| Space mission churn | Add an entire set of targets with distinct owners, read its size, then remove the set with notifications off. |
| Receiver churn | Remove a chosen number of registrations, then refresh the mover's visibility. |
| Combat encoding and finalization | Construct one packet or process eight state-only hits with and without shield absorption. |
| Save report | Scan a directory and select updates with optional class counts. No serialization or commit is timed here. |
| Packet assembly | Batch messages, clone and close a packet or split and close fragments. |
| Packet construction | Build and close an acknowledgement, a movement update or a batch of eight movement updates. |
| Weak references | Copy or cast an empty or live weak handle, resolve it to a strong reference and release the temporaries. |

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

## Phase 4 measurements

Phase 4 covers work that repeats as nearby objects move, combat messages fan out and worker queues fill and empty. The baseline was `0cb5932cee` on `Core-rewrite`. The tests used the in-tree Engine3 and Core3 together on Linux x86-64, Clang 23, jemalloc, C++14 and `-O1 -DNDEBUG -march=native`. The intermediate columns show successive changes. Each timing is the median of process medians, with build order reversed between runs. Absolute times varied on the shared host. Compare results within the same experiment.

### Ground visibility and receiver lists

| Operation | Phase 3 | Search by pointer | Track registered flags | Lock the list directly |
|---|---:|---:|---:|---:|
| Visibility query, mixed receivers | 212.52 µs | 183.70 µs | 118.83 µs | 113.90 µs |
| Visibility query, untyped neighbors | 141.20 µs | 118.28 µs | 117.06 µs | 112.42 µs |
| Repeat registration, mixed receivers | 241 ns | 176 ns | 74 ns | 71 ns |
| Repeat registration, player | 320 ns | 267 ns | 87 ns | 80 ns |
| Remove and reinsert | 786 ns | 709 ns | 769 ns | 775 ns |

The mixed query took **46.4% less time**. When registration flags stay the same, the receiver lists need no further work. Existing neighbors still receive position notifications. Changed flags update only the affected lists. Removing a neighbor uses its previous registration, even if the object's flags have already changed. Removal and reinsertion time was essentially unchanged.

An empty lock owner and an unregistered native thread can both have a null Engine3 thread pointer. The receiver list now takes its private lock directly to avoid treating these as the same owner. The change is local to receiver lists. The list grew from 280 to 304 bytes inline. A list with typed neighbors uses another byte per allocated flag slot. An entirely untyped list needs no flag allocation.

CPU 18 ran six processes per build with 11 samples each. Each sample used 96 queries over 512 entries at radius 192, 65,536 repeated registrations or 4,096 remove and reinsert pairs. The mixed case used equal shares of player and creature, creature only, collision only and untyped entries.

### Combat messages

| Players in range / candidates | Phase 3 | Remove redundant reservation | Serialize shared fields once |
|---|---:|---:|---:|
| 1 / 1 | 0.866 µs | 0.857 µs | 0.876 µs |
| 4 / 4 | 3.04 µs | 3.04 µs | 1.86 µs |
| 32 / 32 | 23.03 µs | 23.38 µs | 10.94 µs |
| 128 / 128 | 94.85 µs | 95.17 µs | 44.68 µs |
| 1 / 32 | 6.21 µs | 6.27 µs | 6.30 µs |
| 1 / 128 | 22.77 µs | 23.06 µs | 22.95 µs |

With 32 recipients, broadcast time fell **52.5%** and allocator traffic fell from 12,288 to 8,560 bytes per broadcast. Single-recipient and sparse results overlapped. Only the message body is reused within one broadcast. Each recipient has its own packet and identifier, and eligibility is checked immediately before sending. Tests compare complete packet bytes, ownership, ordering and a range change during delivery.

CPU 21 ran six processes per build with 11 samples of `max(100, 12000 / candidates)` broadcasts. This measures audience lookup, range checks, packet creation and a test delivery callback. It excludes damage calculations and network I/O. A separate allocation probe counted 1,000 broadcasts after 100 warmups.

### Per-owner ordered tasks

| Per pending task map | Phase 3 | Phase 4 |
|---|---:|---:|
| Inline storage | 288 B | 224 B |
| Heap when new or after one waiting task | 608 B | 0 B |
| Heap with two waiting tasks | 608 B | 656 B |
| Heap with 32 named timers | 1,600 B | 1,024 B |
| Heap after a 1,000-task backlog drains | 864 B | 912 B |
| Idle construction and destruction | 129.89 ns | 83.80 ns |
| One named timer over the map lifetime | 250.37 ns | 211.35 ns |
| One waiting task over the map lifetime | 202.56 ns | 161.74 ns |
| One task on an already warm map | 74.90 ns | 77.03 ns |

A new session or scene object with an idle map saves **672 bytes** including the inline storage. The first waiting task fits in the map. A second allocates the overflow deque, which stays allocated for reuse. Later arrivals stay behind queued work, including tasks posted by the current callback. Named timers grow separately from zero. The initial implementation allocated 2,048 bytes for 32 timers. Restoring geometric growth reduced this to 1,024 bytes.

Six processes on CPU 19 timed 11 samples of prebuilt tasks with a checked FIFO drain. Separate isolated Engine3 runs on CPUs 19 and 20 compared 4,096-task bursts across 30 process pairs. Submission through execution measured 1.595 µs per task before and 1.642 µs after. The ranges overlapped substantially. The measured benefit is concentrated in lightly used maps. The 1,000-task construct, fill and drain case cost 66.98 µs versus 64.90 µs before.

### Shared Engine3 worker queues

| Enqueue and dequeue per task | Phase 3 | Deque | Signal waiting workers | Track completion | Skip redundant scheduler exchange |
|---|---:|---:|---:|---:|---:|
| Depth 1 | 114.19 ns | 97.74 ns | 96.34 ns | 94.32 ns | 87.35 ns |
| Depth 64 | 110.05 ns | 92.99 ns | 90.97 ns | 93.70 ns | 85.89 ns |
| Depth 1,024 | 119.32 ns | 93.33 ns | 91.64 ns | 93.30 ns | 84.91 ns |
| Batch of 256 | 90.53 ns | 56.52 ns | 56.30 ns | 58.11 ns | 50.00 ns |

CPUs 22 and 23 ran eight processes per stage, 11 samples per process and 65,536 operations per sample with prebuilt tasks. Direct queue timings include task references, synchronization and FIFO removal. At depth 1,024, the time fell **28.8%**. The batch caller transfers one acquired reference per task. Rejection during shutdown releases those references. A queue also accepts priority and random insertion when empty.

A shared worker queue costs 1,080 bytes idle versus 360 bytes before, counting inline and heap storage. This is per queue, separate from each owner's pending task map. At 4,096 tasks, total storage fell from 65,896 to 35,064 bytes. The deque retained 1,792 heap bytes after that burst. Allocated bytes per enqueue and dequeue pair fell from 16 to 8 in the jemalloc probe.

The earlier queue recorded signals even when all workers were busy. After 128 queued tasks had drained, the test saw four empty pops during a short idle interval. Signaling only waiting workers reduced that count to zero. Explicit wakeups for pauses, database initialization and shutdown remain available. The isolated drain test with a 1 ms delayed consumer fell from 5.09 ms to 1.16 ms. Named workers now count claimed tasks through completion. Call `waitForQueueToFinish` from outside the queue being drained.

### Integrated worker and planet workloads

Eight pairs of processes on CPUs 16–19 compared the complete Phase 4 build with Phase 3. Each pair used the same tests and reversed the build order from the previous pair.

| Named worker workload | Phase 3 | Phase 4 | Time saved |
|---|---:|---:|---:|
| First task after a burst, p50 | 612.71 µs | 70.30 µs | 88.5% |
| First task after a burst, p95 | 1,058.26 µs | 107.09 µs | 89.9% |
| First task after a burst, p99 | 1,113.28 µs | 118.31 µs | 89.4% |
| Movement completion p99, one worker | 18.06 ms | 13.52 ms | 25.2% |
| Movement completion p99, two workers | 12.22 ms | 9.09 ms | 25.6% |
| Full planet burst, one worker | 18.45 ms | 13.90 ms | 24.7% |
| Full planet burst, two workers | 12.52 ms | 9.44 ms | 24.6% |

The first test uses a single Engine3 worker. It checks delivery of 128 callbacks in order, waits 2–3 ms and measures the time from submitting the next task until its callback starts. Each process reports percentiles over 128 trials after warmup. This workload exposes delays from leftover wakeups. It does not predict latency for a continuously busy queue.

The planet test mixes 384 ordered visibility updates across 16 sessions with 288 target searches in a quadtree of 128 objects. It checks session order, worker participation and visibility. Movement times include both queueing and processing. Each process takes the median of ten bursts at each worker count after warmup. Movement p99 fell in all eight pairs at both worker counts. Worker settings on the server were unchanged.

A second comparison on CPUs 16–19 ran 12 alternating pairs using the existing Phase 3 benchmarks and both complete builds. Each process reported the median of 11 samples.

| Workload | Phase 3 | Phase 4 | Pairs with lower time |
|---|---:|---:|---:|
| Submit one task in a 4,096-task burst | 50.48 ns | 51.36 ns | 3 of 12 |
| Submit and execute, per ordered task | 841.38 ns | 609.55 ns | 11 of 12 |
| Visibility query, 512 untyped entries | 144.65 µs | 110.97 µs | 11 of 12 |
| Construct and destroy an idle task map | 123.42 ns | 82.64 ns | 12 of 12 |

The submission-only ranges overlapped. With the shared queue changes included, the whole ordered burst took 27.6% less time per task. The isolated map experiment above kept the original shared queue and used a different CPU allocation, so its absolute timings are separate.

The integrated build passed 290 selected tests across 39 suites. The 57 focused tests passed ten consecutive runs, and all 24 opt-in benchmarks passed. These measurements cover server code in an isolated test environment. They exclude live players, client rendering, network transit and production database load.

## Phase 5 measurements

The baseline was Phase 4 at `7440a4def6` on `Core-rewrite`. Core3 and its bundled Engine3 ran in a separate Linux x86-64 test directory with Clang 23, jemalloc, C++14 and `-O1 -DNDEBUG -march=native`. The stages below isolate one subsystem at a time. Each row uses the median of process medians from alternating builds, normally eight pairs and 11 samples per process. The machine was shared. Compare values within each experiment. The integrated workloads below measure interactions between changes.

### Ground searches and visibility

| Radius query | Phase 4 | Collect and sort once | Also size the output once |
|---|---:|---:|---:|
| 8 managed results | 0.830 µs | 0.732 µs | 0.577 µs |
| 128 managed results | 12.27 µs | 7.70 µs | 7.22 µs |
| 512 managed results | 98.67 µs | 39.27 µs | 37.44 µs |
| 1,024 managed results | 272.74 µs | 95.75 µs | 91.58 µs |
| 128 raw results | 9.31 µs | 4.98 µs | 4.52 µs |
| 512 raw results | 77.61 µs | 24.92 µs | 23.77 µs |
| 1,024 raw results | 201.52 µs | 62.70 µs | 59.90 µs |

An empty standard vector now receives results in object ID order. The tree read lock protects candidates while sorting. A short list fits in 32 inline records. Larger queries spend temporary memory on the records to avoid shifting partially filled result vectors. Existing entries and custom vector classes still use ordinary insertion. If IDs coincide, the results replay in traversal order so duplicate, overwrite and first-match policies keep their original behavior.

CPU 18 ran `max(24, 12288 / count)` queries per sample at radius 192. The grid has permuted 64-bit IDs, and every object is inside the radius. Tests also exercise empty results, exact boundaries and custom ordering.

| Ground visibility cleanup | Phase 4 | Skip nearby mission checks | Also retain the snapshot |
|---|---:|---:|---:|
| 8 nearby creatures | 1.81 µs | 1.04 µs | 1.11 µs |
| 128 nearby creatures | 27.14 µs | 13.74 µs | 15.28 µs |
| 512 nearby creatures | 111.09 µs | 56.60 µs | 61.71 µs |

Creature cleanup no longer checks both mission lists for neighbors strictly inside the minimum visibility range. At or beyond the threshold it still checks both extended ranges. Each sample ran `16384 / count` complete scans with no departures. Tests separately check exact departures, a large object, a distant mission object and a height difference on the ground.

Repeated player registration fell from 80.06 to 66.49 ns after removing a temporary reference on duplicate inserts. Holding the whole candidate list alive through callbacks put the mixed 512-entry visibility update at 111.73 µs versus 113.30 µs before. A separate run measured 101.26 µs with the mover retained through unlock and 100.19 µs after checking base distance first. This last difference was small. Two new tests reproduced a missing target reference during notification and skipped consecutive departures on Phase 4. Both now pass.

### Indoor waypoints and Detour paths

| Nearest reachable waypoint | Phase 4 | Prune by distance | Nearest first | One reachability search |
|---|---:|---:|---:|---:|
| Connected floor, 32 nodes | 157.53 µs | 55.54 µs | 4.93 µs | 2.58 µs |
| Split floor, 32 nodes | 102.85 µs | 50.76 µs | 45.12 µs | 4.07 µs |

The original lookup built a route to every waypoint and discarded the routes. A single search now follows outgoing triangle edges until it reaches the nearest waypoint. If that waypoint is disconnected, the search uses the set of reachable triangles to select the nearest accessible alternative. The original 16,000 squared-distance cutoff and first-node tie break still apply. No state survives the query.

CPU 19 ran `4096 / count` lookups per sample, rotating targets along a parsed, synthetic corridor with two triangles per square. Tests include a one-way connection and disconnected rooms. The result applies to waypoint selection only. A large branching floor could visit more triangles than a single goal-directed route search.

Detour routes with 32 crossings took 12.25 µs before, 11.01 µs after constructing points in place and 10.53 µs after sizing empty output buffers once. Paths with a prefix keep that prefix. Deferring another buffer allocation made no clear difference and was dropped. The fixture ran `16000 / crossings` full path requests per sample over a sloping mesh. Tests checked all 34 points on the longer route, both with and without a prefix.

A separate comparison with both path changes enabled measured 156.36 → 2.57 µs for the connected 32-waypoint floor, 103.16 → 4.05 µs on the split floor and 13.43 → 11.11 µs on the 32-crossing Detour route.

### Space visibility and missions

| Space visibility operation | Phase 4 | Phase 5 | Change in time |
|---|---:|---:|---:|
| 8 known entries | 591 ns | 323 ns | −45.4% |
| 64 known entries | 2.99 µs | 0.69 µs | −76.9% |
| 512 known entries | 26.83 µs | 2.73 µs | −89.8% |
| Local scan, no close list | 15.90 µs | 18.06 µs | +13.6% |
| Full scan, no close list | 445.78 µs | 492.72 µs | +10.5% |
| Local scan, 32 listed | 45.16 µs | 47.49 µs | +5.2% |
| Full scan, 32 listed | 402.80 µs | 477.89 µs | +18.6% |
| Lookup among 64 mission targets | 62.5 ns | 45.7 ns | −26.9% |
| Add and remove a mission target, 64 targets | 191.70 ns | 213.35 ns | +11.3% |

The mover's existing neighbors and each node's contents share the same pointer ordering. Walking those lists together skips known neighbors without building a hash set. The tree now retains the remaining candidates before releasing its lock. A notification can remove the current candidate or a later one. Holding only the active pair left the later entries unprotected.

In six-pair trials, replacing the hash set with a sorted snapshot reduced the 512-known scan from 26.76 to 15.22 µs. Retaining every entry took 22.33 µs. Merging lists and retaining only new entries took 2.78 µs in a separate comparison. The cost shows up when most entries are new. The full scans above visit all 4,096 objects. No scan frequency, range or mission eligibility rules were changed.

Mission IDs stay sorted on insertion. Removing the wrong owner's target leaves visibility intact. Clearing missions removes the range entries and sends the update when requested. A direct mutex guard protects reads and writes even on native threads without an Engine3 thread identity. Binary search lowered the 64-target lookup from 60.9 to 44.95 ns in the isolated comparison.

CPU 21 ran six alternating pairs per stage and eight for the final comparison. Each sample used `65536 / count` repeated neighbor scans, 512 local or 16 full scans, or 65,536 mission lookups. The 4,096-object grid used a pilot with nine mission targets and no close list, or a pilot at the center with 32 listed entries and no mission targets. The update probe added and removed targets for distinct owners without notifications.

### Engine3 packet assembly

| Operation | Phase 4 | Phase 5 | Change in time |
|---|---:|---:|---:|
| Two 24-byte payloads | 956 ns | 756 ns | −20.9% |
| Eight 24-byte payloads | 2.90 µs | 2.63 µs | −9.1% |
| Clone and close a 128-byte payload | 239 ns | 155 ns | −35.0% |
| Split and close a 4 KiB payload | 4.06 µs | 2.31 µs | −43.1% |
| Split and close a 32 KiB payload | 29.78 µs | 15.41 µs | −48.2% |

| Successive stages on CPU 20 | Two messages | Clone 128 B | Fragment 4 KiB |
|---|---:|---:|---:|
| Phase 4 | 894 ns | 233 ns | 3.82 µs |
| Reserve a buffer when the second message arrives | 710 ns | 230 ns | 3.87 µs |
| Size each fragment to include the trailer | 710 ns | 225 ns | 2.30 µs |
| Allow room for the trailer in cloned datagrams | 708 ns | 161 ns | 2.30 µs |
| Write the three trailer bytes together | 695 ns | 144 ns | 2.16 µs |
| Transfer or release each pending message once | 692 ns | 145 ns | 2.18 µs |

The final paired run above includes the empty-clone boundary check. A single message still passes through directly and showed no clear speedup. Disconnects release a pending batch even on error. A rejected message remains with its caller. Tests cover singleton ownership, exact size boundaries, the end offset, clone flags and fragment reassembly. A separate comparison of 103,554 bytes of framed output matched in three runs.

The samples ran `16000 / messages` batches, 16,000 clones or `4096000 / payloadBytes` fragmentations. The clone source was prepared before timing. The other tests include creating and freeing inputs. A separate jemalloc probe ran 1,000 operations after 100 warmups, three processes per version. Allocated bytes per clone fell from 640 to 320 for the 128-byte payload. Allocated bytes per 4 KiB fragmentation fell from 19,752 to 11,056. The measurements exclude compression processing, encryption and socket I/O.

The default build uses the normal client buffers. The optional lock-free client buffer configuration passed a syntax check only. Forcing `WITH_STM` on either revision produced the same existing `MemoryManager` declaration errors in `Object.h`. Neither optional configuration received runtime coverage.

### Integrated comparison

The final comparison used an isolated Phase 4 executable linked with the same benchmark fixtures and a fresh Phase 5 build. Each pair ran 14 opt-in benchmarks on CPUs 16–19. Eight pairs alternated build order. The fixtures exercise search, visibility cleanup, pathfinding, packets, combat broadcasts and the same one-worker and two-worker planet workloads used for Phase 4. Planet movement p99 is the time from submission through completion of a visibility update. For each worker count, each process takes the median of ten burst percentiles after warmup.

| Workload | Phase 4 | Phase 5 | Change in time | Faster pairs |
|---|---:|---:|---:|---:|
| Movement p99, one worker | 13.71 ms | 11.82 ms | −13.8% | 7/8 |
| Movement p99, two workers | 9.58 ms | 8.24 ms | −13.9% | 8/8 |
| Wide target search queue wait p99, two workers | 2.34 ms | 1.64 ms | −29.8% | 8/8 |
| Complete burst, two workers | 9.995 ms | 8.700 ms | −12.9% | 8/8 |
| Ground search, 512 managed results | 101.76 µs | 37.63 µs | −63.0% | 8/8 |
| Cleanup, 512 nearby creatures | 106.33 µs | 63.63 µs | −40.2% | 8/8 |
| Mixed ground visibility, 512 entries | 113.13 µs | 107.37 µs | −5.1% | 8/8 |
| Indoor waypoint, 32 connected nodes | 158.36 µs | 2.69 µs | −98.3% | 8/8 |
| Indoor waypoint, 32 nodes on a split floor | 104.53 µs | 4.14 µs | −96.0% | 8/8 |
| Detour route, 32 crossings | 12.82 µs | 11.02 µs | −14.0% | 8/8 |
| Sloped world path, one target | 12.14 µs | 7.35 µs | −39.5% | 8/8 |
| Sloped world path, eight targets | 31.40 µs | 24.77 µs | −21.1% | 8/8 |
| Two 24-byte messages | 930 ns | 731 ns | −21.3% | 8/8 |
| Clone and close a 128-byte payload | 242 ns | 151 ns | −37.5% | 8/8 |
| Fragment and close a 4 KiB payload | 4.02 µs | 2.20 µs | −45.3% | 8/8 |
| Space scan, 512 already known | 26.18 µs | 2.81 µs | −89.3% | 8/8 |
| Space local scan, no close list | 16.51 µs | 18.59 µs | +12.6% | 0/8 |
| Space full scan, no close list | 459.75 µs | 505.34 µs | +9.9% | 0/8 |
| Space local scan, 32 of 4,096 listed | 44.91 µs | 48.40 µs | +7.8% | 0/8 |
| Space full scan, 32 of 4,096 listed | 414.49 µs | 487.20 µs | +17.5% | 0/8 |

The gains on ground searches carry over into sloped world paths and the planet workload. Open world paths and sparse combat broadcasts showed little change. The space results depend on how many candidates are already known. Profile full scans separately from neighborhood refreshes on a populated zone before estimating overall space performance.

The final build passed 312 selected tests across 42 suites, all 79 focused tests in ten consecutive runs and all 31 opt-in benchmarks. The tests used isolated server processes. They do not measure connected players, live databases, network latency or rendering. No server configuration or worker counts changed.

## Phase 6 measurements

Phase 6 uses Phase 5 at `f55eb3d9c6` on `Core-rewrite` as its baseline. The priorities were to recover the sparse space scans that slowed down in Phase 5 and reduce repeated work during ground movement, combat and full saves. Regenerate IDL and rebuild Core3 with the bundled Engine3 before using the changes. Mission membership is transient. No database migration, server settings or worker count changes are required.

Both builds used Linux x86-64, Clang 23, C++14, jemalloc and `-O1 -DNDEBUG -march=native` in isolated test directories. Times are medians across eight processes per stage, with forward and reverse order alternating. Most processes measured 11 samples and reported the median. The host was shared during the isolated experiments. Compare results within each experiment. Negative percentages mean less elapsed time.

### Space visibility and queries

A read of the pilot's mission list previously marked the pilot as updated. The generated read accessor keeps a clean pilot clean. With nine targets the accessor change alone reduced lookup time from 40.8 ns to 39.6 ns. Mission additions and removals now update visibility before calling the notification handler. A test that clears the missions inside that handler left a target behind on Phase 5. The fix took 1.239 µs per nine-target add/remove cycle with notifications off, versus 1.238 µs before.

The mission index uses an atomic 64-bit mask of the low six bits of target IDs. A clear bit proves absence. A set bit still requires a locked lookup of the complete ID, including when several owners registered the same target. Dropping one registration rebuilds the mask from the remaining IDs. The table isolates the index on CPU 18, excluding pilot calls and the replicated mission list.

| Index operation | Phase 5 | Sorted IDs and standard mutex | Add negative filter |
|---|---:|---:|---:|
| Lookup, empty | 29.62 ns | 22.30 ns | 2.20 ns |
| Lookup, nine targets | 33.86 ns | 25.16 ns | 4.84 ns |
| Guaranteed hit, nine targets | 37.97 ns | 28.23 ns | 28.50 ns |
| Add and drop, nine existing targets | 98.68 ns | 60.82 ns | 67.96 ns |
| Lookup, 64 targets | 38.21 ns | 28.23 ns | 29.11 ns |
| Add and drop, 64 existing targets | 152.73 ns | 107.04 ns | 158.89 ns |
| Inline storage for these fields | 136 B | 64 B | 72 B |

The probe used 65,536 lookups cycling through 32,768 IDs or only registered targets. Each update sample added and removed about 16,384 interleaved IDs in batches equal to the initial count. All 64 bits are set for the 64-target fixture. Filtering then saves no locks and maintaining the mask added 4.0% to the Phase 5 update time. Tests cover concurrent changes, collisions, multiple owners of one target, cleanup and reads through a ship. A separate index stress test compared 30,000 randomized operations against a multiset and exercised two readers and two writers. It passed ThreadSanitizer and a separate AddressSanitizer and UndefinedBehaviorSanitizer run.

Radius queries now share the ground search's sort-once path. Entries with duplicate IDs replay the original insertion order. Populated or customized vectors still use their own insertion behavior. On CPU 18, 512 managed results fell from 92.97 to 34.63 µs and 4,096 from 2.474 ms to 0.443 ms. Each sample covered 16,384 returned entries. Rotating local queries dropped from 6.39 to 5.14 µs for managed results. Radius results and visibility scans are separate operations.

### Ground movement

A mover snapshots registered object pointers and receiver flags once for sufficiently dense queries. A removal, reset or flag change invalidates the snapshot, including changes inside callbacks. The other side still receives its normal notifications. A 512-entry mixed snapshot uses about 4.5 KiB of temporary storage. The receiver list stayed at 304 bytes inline on this build.

In separate CPU 19 trials, tracking changes alone took 107.98 µs versus 108.85 µs for Phase 5. Snapshotting pointers and flags together cut another trial from 109.04 to 91.16 µs. Aligning flags with every candidate increased time from 85.25 to 92.15 µs, so that version was discarded. Keeping pointers and flags in separate arrays took 83.79 µs versus 88.19 µs together. The final version checks the revision both before and after lookup.

The direct comparison used 96 stable queries per sample or 24 rounds of removing entries with stride 79 and refreshing visibility. For 512 mixed registrations the stable case fell from 103.73 to 86.32 µs. Removing 16 registrations per query fell from 116.58 to 98.19 µs. Removing all 512 took 384.23 µs versus 371.95 µs, a 3.3% increase with overlapping ranges.

### Combat messages and callbacks

| Stage on CPU 21 | Encode 20 distinct hits | Finalize eight hits without shield absorption |
|---|---:|---:|
| Phase 5 | 2.458 µs | 1.886 µs |
| Reserve packet storage | 2.025 µs | |
| Retain defender during encoding | 2.119 µs | |
| Append each hit in one write | 1.277 µs | 1.896 µs |
| Retain defender through callbacks | | 1.911 µs |
| Skip unused shield lookups | | 1.289 µs |

The columns are separate trials. A sample encoded `24000 / hitCount` lists or ran 1,500 finalizations. Holding the defender alive added some cost to encoding. Writing each 15-byte record at once more than recovered it. A separate jemalloc thread allocation probe measured 784 to 384 bytes allocated per 20-hit packet and 208 to 96 per ASCII combat message. The probe counted allocation traffic. It did not measure resident memory. An independent comparison of 9,000 deterministic packets matched all 2,506,910 bytes including length prefixes. Delivery used simulated recipients.

### Engine3 full saves

| Stage on CPU 20 | 32,768 objects | 262,144 objects | 32,768 with class report |
|---|---:|---:|---:|
| Phase 5 | 1.270 ms | 28.148 ms | 54.014 ms |
| Allocate deletion storage on demand | 1.255 ms | 28.065 ms | 54.446 ms |
| Count by concrete type | 1.254 ms | 27.168 ms | 5.462 ms |
| Gather 64 object pointers at a time | 1.023 ms | 25.092 ms | 3.794 ms |
| Final build with worker range fix | 1.016 ms | 25.297 ms | 2.848 ms |

The fixture had one managed object type, 75% persistent objects and one updated object in 16. The optional class report resolves each type name once per scan and retains complete short names. Report timings varied, especially after grouping. The worker range fix does no work in this scan fixture. The empty deletion list avoids a reservation of 100,000 pointers, or 800,000 bytes on this platform. In a separate 32,768-object test, selection with 32 deletes took 1.033 ms before and 0.876 ms after. With every object marked for deletion it took 1.058 and 0.847 ms respectively.

The producer checks each job's bounds before dispatch. Workers can then read their assigned entries without reading the changing size of the preallocated list. In a separate 2,048-object serialization and CRC test, time rose from 950 to 977 µs with one change record per object and from 888 to 907 µs with four. The change addresses a concurrent read, with a 2–3% cost in this isolated test. Selection preserves iteration order, update batches and final deletion dispatch. Neither database writes nor worker pauses are included in the scan timings.

### Integrated comparison

The integrated comparison used 17 benchmarks from the two commands above. To run that subset after rebuilding, use the following command in the isolated test server directory.

```sh
./core3 runUnitTests --gtest_also_run_disabled_tests \
    --gtest_filter='ServerBenchmarks.DISABLED_GroundSearch:ServerBenchmarks.DISABLED_GroundVisibility:ServerBenchmarks.DISABLED_ReceiverRegistration:ServerBenchmarks.DISABLED_ReceiverChurn:ServerBenchmarks.DISABLED_PlanetWorkers:ServerBenchmarks.DISABLED_CombatBroadcast:ServerBenchmarks.DISABLED_CombatActionPacket:ServerBenchmarks.DISABLED_CombatEncoding:ServerBenchmarks.DISABLED_CombatFinalization:ServerBenchmarks.DISABLED_AreaCombat:ServerBenchmarks.DISABLED_SpaceQueries:ServerBenchmarks.DISABLED_SpaceNeighbors:ServerBenchmarks.DISABLED_SpaceMissionLookup:ServerBenchmarks.DISABLED_SpaceMissionChurn:ServerBenchmarks.DISABLED_SpaceRadius:ServerBenchmarks.DISABLED_SaveReport:ServerBenchmarks.DISABLED_IncrementalSave'
```

The Phase 5 control used the same benchmark fixtures, with the previous full scan loop in the save fixture. The first comparison used different test registration orders. The table uses a second set of eight alternating pairs after matching the link order and checking the test sequence. Both builds ran on CPUs 16–19 with normal database handles disabled.

Each planet burst ran 384 ordered movements from 16 simulated sessions and 288 target queries over 128 entries. Movement p99 measures submission through completion. Each process reported ten trials per worker count after warmup. The comparison uses the median of those ten p99 values per process. Space visibility used a 4,096-object grid with nine mission targets and no close list, or a pilot with no mission targets and 32 listed neighbors. The separate 512-known fixture measures a stable neighborhood.

| Workload | Phase 5 | Phase 6 | Change in time | Faster pairs |
|---|---:|---:|---:|---:|
| Movement p99, one worker | 11.63 ms | 9.80 ms | −15.7% | 7/8 |
| Movement p99, two workers | 8.36 ms | 6.91 ms | −17.3% | 5/8 |
| Wide search queue wait p99, two workers | 1.65 ms | 1.62 ms | −1.9% | 4/8 |
| Complete burst, two workers | 8.77 ms | 7.45 ms | −15.1% | 5/8 |
| Ground radius, eight raw results | 437 ns | 458 ns | +4.9% | 1/8 |
| Ground radius, 32 managed results | 1.928 µs | 2.045 µs | +6.1% | 1/8 |
| One ground registration removed and reinserted | 765 ns | 793 ns | +3.6% | 2/8 |
| Ground visibility, 512 mixed neighbors | 107.41 µs | 84.11 µs | −21.7% | 8/8 |
| Ground visibility, 16 of 512 removed | 120.11 µs | 98.14 µs | −18.3% | 8/8 |
| Ground visibility, all 512 removed | 391.12 µs | 380.44 µs | −2.7% | 6/8 |
| Space local scan, no close list | 18.58 µs | 13.19 µs | −29.0% | 8/8 |
| Space full scan, no close list | 532.52 µs | 330.30 µs | −38.0% | 8/8 |
| Space local scan, 32 of 4,096 listed | 48.87 µs | 32.43 µs | −33.6% | 8/8 |
| Space full scan, 32 of 4,096 listed | 497.96 µs | 329.38 µs | −33.9% | 8/8 |
| Space scan, 512 already known | 2.79 µs | 2.85 µs | +2.1% | 2/8 |
| Space radius, 512 managed results | 93.72 µs | 36.41 µs | −61.1% | 8/8 |
| Space radius, 4,096 managed results | 2.537 ms | 0.458 ms | −82.0% | 8/8 |
| Pilot lookup, nine targets | 41.0 ns | 10.2 ns | −75.0% | 8/8 |
| Pilot lookup, 64 targets | 46.6 ns | 35.1 ns | −24.7% | 8/8 |
| Add and remove nine targets | 1.27 µs | 0.97 µs | −23.9% | 8/8 |
| Add and remove 64 targets | 13.50 µs | 12.20 µs | −9.6% | 8/8 |
| Encode 20 distinct hits | 2.540 µs | 1.352 µs | −46.8% | 8/8 |
| Finalize eight hits, no shield damage | 1.986 µs | 1.357 µs | −31.7% | 8/8 |
| Finalize eight hits with shield damage | 6.979 µs | 4.753 µs | −31.9% | 8/8 |
| Broadcast to one player | 885 ns | 592 ns | −33.1% | 8/8 |
| Broadcast to 128 players | 47.47 µs | 45.52 µs | −4.1% | 6/8 |
| Full selection, 32,768 objects | 1.275 ms | 1.024 ms | −19.7% | 8/8 |
| Full selection, 262,144 objects | 27.18 ms | 24.28 ms | −10.6% | 7/8 |
| Full selection and report, 32,768 objects | 45.23 ms | 2.33 ms | −94.8% | 8/8 |
| Serialize and CRC, 2,048 updates | 1.033 ms | 0.988 ms | −4.4% | 5/8 |

The sparse local and full space scans improved in all eight pairs. The 512-known refresh rose by 2.1%. The two-worker movement p99 improved in five pairs, so the size of that gain is less certain than the ground visibility result. The two-worker search queue wait split evenly. There is no clear queue wait gain.

Small ground radius searches and individual re-registrations took more time. To isolate the shared radius helper, eight further pairs on CPU 18 compared Phase 6 with the original ground query body against the same build with the shared helper. The 32-result managed case rose from 1.937 to 2.009 µs, with four faster pairs. The 512-result case changed by less than 1%. This check leaves the exact cause of the small-query slowdown uncertain. The 512-entry reset and serialization timings also changed direction between isolated and combined runs. Treat these as variable costs.

The final build passed 324 selected tests across 42 suites, ten consecutive runs of all 91 focused tests and all 37 opt-in benchmarks. Recovery tests used a temporary Berkeley DB. The timing runs used simulated sessions without a live world, network traffic, client rendering or production database writes. They measure time for the listed operations and cannot predict player capacity or overall save pause duration.

## Phase 7 measurements

Phase 7 starts from `c18675efc2` on `Core-rewrite`. The priorities were small ground searches, registration changes and already-known space neighbors that cost more time in Phase 6. The same work exposed repeated allocation and reference counting in Engine3 packets and Core3 broadcasts. Rebuild Core3 and its bundled Engine3 together because the weak reference implementation is a shared header. No configuration, database schema or worker count changes are required.

Both builds used Clang 23, C++14, jemalloc and `-O1 -DNDEBUG -march=native` on Linux x86-64. Each experiment alternated the stage order across eight processes per version. Times are medians of the eight process medians, normally with 11 samples per process. Isolated comparisons changed one part of the code at a time. The host also compiled the full server during these comparisons. Compare stages within each experiment and use the integrated table for the final effect. A negative percentage means less elapsed time.

### Ground and space radius searches

| Ground change on CPU 19 | Time for 32 managed results |
|---|---:|
| Phase 6 | 1.893 µs |
| Skip the redundant child check | 1.864 µs |
| Test signed distances to the four outer faces | 1.832 µs |
| Read the current node pointer once under the tree lock | 1.800 µs |
| Share one result sorter across ground and space | 1.796 µs |

At 1,024 or more results, the shared sorter uses Boost integer spreadsort on the full unsigned object ID. Smaller sets keep the comparison sort. Duplicate IDs still replay the original insertion sequence. Tests include all three insertion policies, scattered 64-bit IDs and node boundaries. An independent randomized comparison matched the old 2D filter on eight million cases. Negative and NaN radii retain the earlier half-open containment check.

A separate comparison with the final search code reduced the time for 1,024 managed ground results from 93.03 to 80.48 µs. With widely scattered IDs the time fell from 100.02 to 84.90 µs. Space searches with 4,096 managed results fell from 453.18 to 312.99 µs. The 64-result space case rose 1.0%. A separate sorter for each template instantiation increased time for 512 raw space results by 9.9% in one trial. Sharing the implementation removed most of that cost.

### Neighbor registration and visibility

In the first CPU 20 experiment, removing and reinserting a neighbor took 767 ns before changes, 738 ns with a direct pointer search and 699 ns after resolving each target ID once for all its receiver lists. In a second trial, visiting only registered receiver types reduced 677 ns to 665 ns. Releasing the removed reference directly after unlocking reduced it to 645 ns. A preliminary shared lock and a fixed-iteration search both made common cases slower and were discarded.

A raw snapshot now allocates exactly enough slots under the receiver read lock and loads each pointer once from its owning reference. Derived containers retain their custom reset behavior. The isolated 512-entry copy fell from 1.683 µs to 0.305 µs. Each process ran 4,096 copies or remove/reinsert pairs per sample. This optimization alone reduced the 512-known space scan from 2.80 to 1.39 µs. Mixed ground queries and duplicate registration changed less than 1% in that comparison.

| Space scan on CPU 18, original receiver code | Eight known | 512 known | Full scan, 4,096 objects |
|---|---:|---:|---:|
| Phase 6 | 311 ns | 2.786 µs | 318.97 µs |
| Allocate the candidate deque on the first new neighbor | 245 ns | 2.804 µs | 297.47 µs |
| Also check equality before searching past known entries | 234 ns | 2.204 µs | 298.71 µs |
| Also reuse the node pointer and avoid repeated child checks | 231 ns | 2.200 µs | 292.76 µs |

A scan with no new candidates can finish before resolving ship or pilot state. A scan with new neighbors retains them through callbacks and grows storage in blocks. The former 1,024-slot reservation cost 8 KiB per scan on this build. An early return alone saved 10.8% at eight known neighbors. A deque allocated on every call made 512-known scans 3.9% slower in the initial comparison. The retained version delays allocation. Tests cover a scan with over 1,024 new neighbors and a second pass over the same set.

### Engine3 weak references and combat delivery

| Copy or cast, resolve and release on CPU 18 | Phase 6 | Direct construction | Direct construction and release |
|---|---:|---:|---:|
| Empty copy | 30.63 ns | 17.23 ns | 2.15 ns |
| Empty cast | 28.83 ns | 17.58 ns | 2.15 ns |
| Live copy | 106.00 ns | 79.98 ns | 42.57 ns |
| Live cast | 105.88 ns | 99.40 ns | 61.23 ns |

A copy takes ownership of the weak count already acquired by the source read. Destruction releases that count directly. Assignment to an existing handle keeps its previous synchronization. The test performed 65,536 operations per sample. Four threads also completed 200,000 copy, cast, move and assignment cycles with balanced counts under ThreadSanitizer and a separate AddressSanitizer and UndefinedBehaviorSanitizer run. Readers shared a stable source and changed their own copies. Reassigning the same weak handle concurrently remains outside this test.

Combat broadcasts now hold references to the recipients until delivery finishes. A regression test removes the second player during the first delivery and checks ownership, range handling and the next broadcast. Phase 6 lost the reference during the callback. The fix alone increased broadcast time from 572 to 609 ns for one player and from 23.02 to 25.84 µs for one eligible player among 128 candidates. The integrated rows include both this cost and the Engine3 changes.

### Engine3 packet construction

| Stage on CPU 21 | One movement update | Eight updates batched |
|---|---:|---:|
| Phase 6 | 488 ns | 4.079 µs |
| Initialize the timeout from the creation timestamp | 470 ns | 3.899 µs |
| Start unsized buffers at 32 bytes on first write | 279 ns | 2.227 µs |
| Respect existing size hints in derived packets | 214 ns | 2.234 µs |

Each sample constructed and closed 16,000 individual messages or 2,000 batches. Actual send deadlines are still set separately. In a second experiment, writing the batch header together and extending the buffer once per body reduced eight 24-byte messages from 1.444 to 1.360 µs. A single write for the fixed fragment prefix reduced 4 KiB fragmentation from 1.854 to 1.795 µs. Incomplete headers are rejected before either input is consumed.

A jemalloc probe measured cumulative allocation per operation after 100 warmups. Movement messages fell from 136 to 64 bytes, acknowledgements from 24 to 8 bytes and default 24-byte payloads from 112 to 32 bytes. Default messages with no payload rose from 24 to 32 bytes and those with a 128-byte payload rose from 496 to 512 bytes. Untouched empty packets still allocated zero bytes. These figures measure allocation traffic. They do not measure resident memory.

An independent check compared 9,182 deterministic packet outputs byte for byte. A second check matched 11,122 closed packets with metadata and 10,000 batch acceptance decisions, including mixed payload lengths and fragmentation.

### Integrated comparison

The comparison runs the same 20 benchmark fixtures in the same order in both executables. The control links the new benchmark fixtures to Phase 6 production code. Both executables ran in isolated processes on CPUs 16–19, with eight pairs alternating which build went first. The runner verifies the order, benchmark status and the space checksums for each run. The commands at the top of this file run the wider checks. Use this subset from an isolated test server directory to repeat the comparison.

```sh
filter='ServerBenchmarks.DISABLED_GroundSearch:ServerBenchmarks.DISABLED_GroundVisibility'
filter="$filter:ServerBenchmarks.DISABLED_ReceiverRegistration:ServerBenchmarks.DISABLED_ReceiverChurn"
filter="$filter:ServerBenchmarks.DISABLED_PlanetWorkers:ServerBenchmarks.DISABLED_VisibilityCleanup"
filter="$filter:ServerBenchmarks.DISABLED_CombatBroadcast:ServerBenchmarks.DISABLED_CombatActionPacket"
filter="$filter:ServerBenchmarks.DISABLED_CombatEncoding:ServerBenchmarks.DISABLED_CombatFinalization"
filter="$filter:ServerBenchmarks.DISABLED_AreaCombat:ServerBenchmarks.DISABLED_PacketConstruction"
filter="$filter:ServerBenchmarks.DISABLED_PacketAssembly:ServerBenchmarks.DISABLED_SpaceQueries"
filter="$filter:ServerBenchmarks.DISABLED_SpaceNeighbors:ServerBenchmarks.DISABLED_SpaceMissionLookup"
filter="$filter:ServerBenchmarks.DISABLED_SpaceMissionChurn:ServerBenchmarks.DISABLED_SpaceRadius"
filter="$filter:ServerBenchmarks.DISABLED_WeakReferences:ServerBenchmarks.DISABLED_WorldPath"
./core3 runUnitTests --gtest_also_run_disabled_tests --gtest_filter="$filter"
```

Each planet trial submitted 384 ordered movements for 16 simulated sessions and 288 target searches over a 128-entry area. Each process measured ten trials per worker count after warmup. Movement p99 is the 99th percentile of the time from submission to completion in each trial. The table uses the median of the trial percentiles within each process. Packet timings cover construction and closing. Broadcast callbacks use simulated recipients.

| Workload | Phase 6 | Phase 7 | Change in time | Faster pairs |
|---|---:|---:|---:|---:|
| Movement p99, one worker | 9.55 ms | 9.32 ms | −2.4% | 6/8 |
| Movement p99, two workers | 10.22 ms | 9.61 ms | −6.0% | 6/8 |
| Wide search queue wait p99, two workers | 2.13 ms | 2.07 ms | −2.8% | 4/8 |
| Complete burst, two workers | 10.68 ms | 10.11 ms | −5.3% | 6/8 |
| Ground radius, eight raw results | 439 ns | 421 ns | −4.1% | 6/8 |
| Ground radius, 32 managed results | 1.968 µs | 1.909 µs | −3.0% | 4/8 |
| Ground radius, 512 managed results | 39.36 µs | 37.61 µs | −4.4% | 8/8 |
| Ground radius, 1,024 managed results | 96.38 µs | 84.12 µs | −12.7% | 8/8 |
| Ground radius, 1,024 scattered IDs, managed | 99.38 µs | 88.50 µs | −10.9% | 8/8 |
| Ground visibility, 512 mixed neighbors | 85.69 µs | 84.78 µs | −1.1% | 7/8 |
| Repeat one registration | 74.1 ns | 75.2 ns | +1.4% | 4/8 |
| Remove and reinsert one neighbor | 781 ns | 669 ns | −14.3% | 8/8 |
| Copy 512 neighbor pointers | 1701 ns | 310 ns | −81.8% | 8/8 |
| Ground visibility, 16 of 512 removed | 99.53 µs | 97.35 µs | −2.2% | 4/8 |
| Ground visibility, all 512 removed | 391.34 µs | 344.69 µs | −11.9% | 8/8 |
| Check 512 neighbors for departures | 62.59 µs | 44.59 µs | −28.8% | 8/8 |
| Space local scan, no close list | 13.00 µs | 12.03 µs | −7.5% | 8/8 |
| Space full scan, no close list | 333.93 µs | 310.95 µs | −6.9% | 8/8 |
| Space local scan, 32 of 4,096 listed | 32.74 µs | 30.37 µs | −7.2% | 8/8 |
| Space full scan, 32 of 4,096 listed | 330.04 µs | 310.77 µs | −5.8% | 7/8 |
| Space scan, eight already known | 329 ns | 224 ns | −31.8% | 8/8 |
| Space scan, 512 already known | 2.876 µs | 0.847 µs | −70.6% | 8/8 |
| Rotating local space search, raw results | 4.68 µs | 4.82 µs | +3.0% | 2/8 |
| Pilot lookup, empty mission list | 6.20 ns | 6.75 ns | +8.9% | 0/8 |
| Pilot lookup, nine targets | 10.20 ns | 10.45 ns | +2.5% | 1/8 |
| Add and remove nine targets | 0.959 µs | 1.015 µs | +5.8% | 2/8 |
| Add and remove 64 targets | 11.834 µs | 12.363 µs | +4.5% | 1/8 |
| Space radius, 64 managed results | 3.37 µs | 3.42 µs | +1.5% | 3/8 |
| Space radius, 512 managed results | 36.33 µs | 36.62 µs | +0.8% | 3/8 |
| Space radius, 4,096 managed results | 459.16 µs | 329.81 µs | −28.2% | 8/8 |
| Copy and resolve a live weak reference | 110.3 ns | 44.3 ns | −59.8% | 8/8 |
| Acknowledgement packet | 231 ns | 116 ns | −49.6% | 8/8 |
| Movement update | 490 ns | 217 ns | −55.8% | 8/8 |
| Batch eight movement updates | 4.204 µs | 2.174 µs | −48.3% | 8/8 |
| Batch eight 24-byte messages | 2.536 µs | 1.403 µs | −44.7% | 8/8 |
| Fragment 4 KiB | 2.261 µs | 1.841 µs | −18.6% | 8/8 |
| Encode 20 distinct hits | 1.315 µs | 1.288 µs | −2.1% | 4/8 |
| Broadcast to one player | 586 ns | 483 ns | −17.6% | 7/8 |
| Broadcast to 128 players | 44.68 µs | 32.45 µs | −27.4% | 8/8 |
| Broadcast to one eligible player among 128 | 23.50 µs | 15.57 µs | −33.7% | 8/8 |

The clearest gains were in packet construction, neighbor snapshots, stable space neighborhoods, large searches and combat broadcasts. The combined build retained the safer broadcast ownership and still reduced the 128-recipient time in all eight pairs. Repeating a registration without a removal was essentially unchanged. The small ground search moved in the right direction, but the 32-result comparison split four pairs each way.

A separate eight-pair repeat ran only the planet benchmark on CPUs 16–19. Single-worker movement p99 fell 2.3% in that repeat, with seven faster pairs. Two-worker p99 varied from about 5.8 to 11.4 ms across both builds. Its median fell 16.8% but only four pairs improved. The data supports a small single-worker gain. It does not establish a reliable two-worker improvement or justify changing worker counts.

Mission membership code did not change in this phase. A repeat of the mission fixtures alone on CPU 18 still showed a 0.35 ns increase for empty lookups and a 4.1% increase for adding and removing nine targets. The 64-target cycle rose 2.5%. These rates are distinct from complete visibility scans, which took less time with both sparse and populated neighborhoods.

The final build passed 338 selected tests across 43 suites, all 105 focused tests ten consecutive times and all 39 opt-in benchmarks. The tests exercised isolated processes, simulated sessions and a temporary recovery database. They do not measure live player capacity, internet latency, client rendering or production database performance.
