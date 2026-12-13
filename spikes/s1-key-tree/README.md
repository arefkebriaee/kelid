# S1: Key tree at 1M to 5M rows (THROWAWAY spike, feeds ADR-0001, ADR-0003, ADR-0010, plan 1.7)

Status: run, numbers below are measured, not estimated. Raw JSON of every run is in `results/` (`summarize.py` prints the digest).

## Question
Can PySide6 Widgets show and incrementally load 1M to 5M keys in a delimiter tree within the budgets
(NFR-PERF-005 to -008, plan section 3 row S1)?

## Setup
| | |
|---|---|
| Machine (the "reference machine for now") | Intel i5-10400 (6C/12T, 2.9 GHz), 46 GB RAM, Ubuntu 24.04.5, Wayland session (1920x1080 @ 60 Hz) |
| Stack | Python 3.12.3, PySide6/Qt 6.12.1, redis-py 8.2.0 + hiredis 3.5.0, local `redis-server` 7.0.15 (`--save "" --appendonly no`, random port, 127.0.0.1) |
| Data | `keygen.py`: deterministic, unique, mean 32.7 bytes. 40% `user:<10 digits>:<field>` (about 2 leaves per folder), 15% `session:<32 hex>` (one huge flat folder: 135k at 1M, 735k at 5M), 20% `cache/region-N/shard-M/object-K` (`/` delimiter), 10% `order.<id>.item.metadata` (`.` delimiter, flat under the `:` `/` tree delimiters), 10% deep `app:envN:svc:metric:instance-K`, 5% odd (Persian names, `\x00\xff` binary, `a::b` empty segments, trailing `:`, spaces), plus exactly one 100k-child folder `bulk:<8 digits>` |
| Real DBs | `fill_redis.py`: pipelined `SET` (db1 = 1M keys in 8 s, db0 = 5M keys in 40 s) |
| Platforms | `offscreen` = automated numbers (all runs). `wayland` = real platform, 1M run + paced run only (windows shown briefly). Each row below says which |
| Load noise | `uptime` load average during runs was 2.5 to 9 (a concurrent agent runs S3/S5 and the owner's desktop). Key runs were repeated; spread is shown |

Code: `trees.py` (Qt-free back-ends `MemTree` = chunked-blob `KeyStore` + folder trie, and `SqliteTree`), `keymodel.py` (`KeyTreeModel` for QTreeView, `FlatTreeModel` for QTableView; neither imports widget classes), `ui.py` (design-system row delegate: selection bar, folder count, TYPE badge, TTL, disclosure triangle; app-level QSS), `bench_s1.py` (harness), `qml_probe.py` (optional QML leg).

Reproduce (needs a throwaway redis on PORT with db1 = 1M and db0 = 5M keys: `redis-server --port PORT --save "" --appendonly no --databases 4`, then `fill_redis.py PORT 1 1000000`, `fill_redis.py PORT 0 5000000`):
```
PY=../.venv/bin/python
S1_GC=freeze $PY bench_s1.py --view flat --backend mem    --n 1000000 --source redis --redis-port PORT --db 1 --scenarios expand,scroll,paced,refresh --out results/x.json
S1_GC=freeze $PY bench_s1.py --view flat --backend mem    --n 5000000 --source redis --redis-port PORT --db 0 --scenarios expand,scroll,paced,refresh
$PY bench_s1.py --view flat --backend sqlite --n 5000000 --source redis --redis-port PORT --db 0
$PY bench_s1.py --view tree --backend mem    --n 1000000 --source redis --redis-port PORT --db 1        # QTreeView baseline
QT_QPA_PLATFORM=wayland ... (real platform)      S1_SWITCH=0.001 ... (GIL switch interval)    --layout flat (no delimiter: 1M/5M root rows)
```
`--source synthetic` needs no server (use `S1_PREGEN=1` to pre-generate keys so the generator thread does not compete for the GIL, see surprise 3).

## Method (what each number means)
* **Ingest**: a worker thread runs `SCAN COUNT 10000` against the real Redis and emits 10k-key chunks through a queued Qt signal. The UI thread inserts them into the trie in **time-sliced batches (8 ms budget)** and announces row growth to the view every 100 ms. While ingesting, a "user" scrolls to a random position every 400 ms.
* **Max UI block** = watchdog: a 5 ms `QTimer` on the UI thread; block = gap between firings minus 5 ms (max over the whole ingest). GC pauses are recorded with a `gc` callback.
* **Scroll fps**: the scrollbar moves N rows per frame and each frame does `setValue` plus a synchronous `viewport().repaint()`; frame cost is the wall time of that pair (this includes every `data()` call and the delegate paint). `fps_from_max_cost` = 1000 / worst frame. 3, 25 and 2000 to 5000 rows per frame (slow wheel, fast flick, scrollbar drag). A second "paced" run sleeps to 60 Hz and reports the inter-frame interval.
* **Memory** = RSS after ingest and `gc.collect()` minus RSS of the empty window (psutil).
* **Expand/collapse** = `expand()` + `processEvents()` + synchronous repaint, median of 5.
* **Refresh**: expand 5 folders, select a leaf, scroll it to the top; re-scan into a **new** tree, swap it in, restore expansion, selection and scroll by *path/key identity* (never by row index).

## Candidates compared
1. **V1 `QTreeView` + lazy `KeyTreeModel`** (the plan's recommendation as written).
2. **V3 `QTableView` + `FlatTreeModel`** ("virtual tree"): the model exposes only the *visible* rows; expansion state is a short list of "segments" (runs of consecutive child rows of one folder), so expanding a 100k-child folder is one `beginInsertRows(100k)` and no per-row callbacks. Indentation, disclosure triangle, selection bar are drawn by the delegate.
3. **QML `TreeView`** over the same model (optional leg, `qml_probe.py`).
Each with two stores: in-memory `KeyStore` (one `bytes` blob + `array('I')` offsets per 64k keys, folder = small `__slots__` object with an `array('i')` of child refs) versus SQLite (`nodes(id,parent,r,kind,name,n)`, indexes `(parent,r)` and partial-unique `(parent,name) WHERE kind=1`, WAL, 64 MB page cache, reader-side page cache of 256-row pages).

## Results versus the success criteria
(`flat` below = V3 QTableView; `tree` = V1 QTreeView.) Ranges are across repeated runs.

| Criterion (plan S1 / NFR) | Result | Verdict |
|---|---|---|
| Scroll at least 30 fps at 1M and 5M (NFR-PERF-006) | V3, flat 1M rows and 5M rows (no delimiter): worst frame **7.9 ms (1M)** and **4.8 ms (5M)**, p99 4.6 to 4.8 ms. V3 on tree data (1M and 5M, expanded 100k and 735k folders, drag): worst frame 6.5 to 10 ms (offscreen), 7.1 ms (wayland). Paced 60 Hz: p50/max interval 16.75/16.8 ms on both platforms. V1 QTreeView also scrolls fine once attached (worst 7 to 10 ms) | **PASS** (about 100 fps-equivalent headroom) |
| No UI block over 100 ms while ingesting (NFR-PERF-005) | **V3 + mem, real Redis SCAN, 1M**: max block 51, 38, 49 ms (3 runs, default GC); 24.5, 25.5 ms (`gc.freeze`). **5M, default GC: 156 and 158 ms = FAIL** (a gen-2 GC pass over millions of objects: `gc_gen2_max_ms` 148); **5M with `gc.freeze()` after each batch: 21, 23, 31, 45 ms = PASS**. V3 + SQLite: 1M 34 ms, 5M 78 ms (one 46 ms insert-signal publish). **V1 QTreeView: 848 ms, ingest takes 77 s instead of 2 s (relayout of the whole root on every insert) = FAIL** | **PASS** for V3 with `gc.freeze` (or SQLite); **FAIL** for QTreeView |
| Memory growth under 200 MB at 1M (NFR-PERF-007) | mem: **163 to 170 MB** with the real SCAN source (103 to 120 MB with in-process synthetic keys; the 50 MB difference is redis-py/hiredis buffers, SCAN chunk churn and allocator fragmentation). SQLite: 168 MB (dominated by the 64+16 MB SQLite caches and Python caches, not by keys) | **PASS**, thin margin (82 to 85% of budget) |
| Memory growth under 1 GB at 5M (NFR-PERF-008) | mem: **637 to 663 MB**. SQLite: **277 MB** | **PASS** (mem), SQLite has headroom |
| Expand/collapse of a 100k-child folder under 100 ms | **V3: 4 to 5 ms expand, 4 to 6 ms collapse** (also the 135k and 735k `session:` folders: 4 to 6 ms). **V1 QTreeView: 1,000 ms for 100k, 1,345 ms for 135k, collapse 11 ms = FAIL.** QTreeView's floor with a *trivial* Python model (`probe_floor.py`, constant-time callbacks): 516 ms for 100k, 4.7 s for 1M rows. **QML TreeView over the same model: about 2,950 ms for 100k = FAIL** (`qml_probe.py`, 300k keys) | **PASS** for V3; FAIL for QTreeView and QML |
| Refresh preserves state | expansion (5/5), selection and top-visible row restored by path/key in all runs; restore **8.7 to 13 ms** (mem, V3), 61 to 116 ms (SQLite V3). QTreeView restore blocks 1.8 s. Caveat: refresh builds a second tree, so RSS peaks at **about 1.17 GB total at 5M mem (+460 MB over the loaded tree)**, +180 MB for SQLite | **PASS** (state), see caveat for refresh memory |
| `KeyStore` in-memory vs SQLite, record the winner | See next table | **winner: in-memory** (SQLite = proven fallback) |
| Design-system row with custom delegate + QSS at app level | Delegate (selection bar, name elide, folder count, TYPE badge, TTL, disclosure triangle) + `QApplication.setStyleSheet`: frame cost **p50 about 3.9 to 4.5 ms vs 1.7 ms for the default delegate without QSS (about +2.3 ms)**, worst frame still under 10 ms | **PASS** |
| Optional second leg: QML `TreeView` | Only the expand probe was run (Widgets V3 meets every criterion, so the plan's trigger for a full QML leg did not fire). 100k expand = 2.95 s | not needed |

Related budgets observed on the way: first page (first 100 keys in the model after starting the SCAN) 125 to 157 ms at 1M and 125 to 134 ms at 5M (NFR-PERF-003/-004 want under 500/800 ms: **PASS**, loopback, so add the LAN RTT); end-to-end load 400k to 450k keys/s (mem) and 62k to 96k keys/s (SQLite), i.e. 1M in 2.2 to 2.5 s and 5M in 11 to 13 s against NFR-PERF-013 (at most 20 s per 1M): **PASS**.

### Store comparison (V3, real Redis SCAN source, offscreen)
| | in-memory KeyStore + trie | SQLite (temp file, WAL) |
|---|---|---|
| 1M: ingest time / keys per s | 2.2 to 2.5 s / 400 to 458k | 10.4 s / 96k |
| 5M: ingest time / keys per s | 11 to 13 s / 380 to 443k (one run 21 s under load 8) | 80 s / 62k |
| RSS growth 1M / 5M | 163 to 170 MB / 637 to 663 MB | 168 MB / 277 MB (bounded by cache sizes, grows slowly with the page/lookup caches) |
| Max UI block during ingest 1M / 5M | 25 to 51 ms / 21 to 45 ms (`gc.freeze`) | 34 ms / 78 ms |
| Expand 100k, scroll | identical (4 to 5 ms, worst frame under 10 ms) | identical |
| Refresh restore / peak RSS over loaded | 9 ms / +460 MB at 5M | 61 to 116 ms / +180 MB at 5M, a 125 ms swap block at 5M |
| Complexity | low, Qt-free, easy to test | extra schema, writer/reader threads, cache invalidation, a disk file per session |
| Extrapolated memory ceiling (1 GB budget) | about 7.5M keys (about 128 B/key incl. folders) | not memory-bound |
Winner: **in-memory** for the MVP (4 to 5x faster ingest, simpler, passes every criterion). SQLite is the documented fallback for tens of millions of keys.

## Surprises (these matter more than the pass/fail)
1. **`QTreeView` is O(visible rows) in Python callbacks, so it cannot meet the 100 ms expand criterion with any Python model.** Expanding N children makes Qt call `index`, `hasChildren` and `flags` (twice) for every child: 400k Python callbacks for 100k rows, about 3 to 13 us each. Even a model returning constants costs 516 ms for 100k and 4.7 s for 1M rows (setModel of a 1M-row flat root: 9.8 s UI block). `QListView` has the same problem; `QTableView` is O(1) (6 ms for 1M rows). This is not fixable with model micro-optimization; the fix is the flattened model (V3). QML `TreeView` is worse (2.95 s).
2. **Python's cyclic GC is the hidden UI blocker at 5M.** Gen-2 collections traverse every live folder object: 148 ms pauses at 5M. `gc.freeze()` after each ingest batch (O(1)) removes them (max block 21 to 45 ms). The model objects contain no cycles, so freezing is safe; document it as a required ingest rule.
3. **GIL convoy effect (also see S2).** With an in-process, CPU-bound key generator thread and the default 5 ms switch interval, the UI thread saw 150 to 380 ms blocks even though each of its own steps is tiny: every C++ to Python callback (each `data()` of a painted row) has to wait for the GIL. `sys.setswitchinterval(0.001)` cut the max block to about 110 to 115 ms and `0.0002` to at most 61 ms (no block over 100 ms in 2 runs); the real SCAN worker (I/O bound, hiredis) does not trigger it (blocks stay under 51 ms). This is why `--source synthetic` numbers need `S1_PREGEN=1` and why the real-Redis numbers are the authoritative ones.
4. SQLite did **not** save memory at 1M (168 MB, same as in-memory) because its own caches and my Python lookup caches dominate; it only wins at 5M and beyond.

## Caveats and honest limits
* Children are kept in **arrival order** (SCAN order), not sorted: sorting would need `layoutChanged` or an insert-at-position protocol. Measured cost of sorting only: 34 ms for 100k names, **450 ms for 735k** (needs a worker or lazy/progressive sort; the 100k folder is fine). A real product also needs sort-on-first-expand plus append for later arrivals.
* Ingest runs on the UI thread in 8 ms slices (so no locking), the worker only does SCAN. Moving trie building to the worker needs a publish/snapshot protocol; not tried. SQLite is the opposite: the worker writes, the UI reads through a second connection.
* TYPE and TTL are synthetic (derived from the key id); no viewport-driven `TYPE`/`PTTL` pipeline was built (that is S2/T3.x territory). No SCAN de-duplication set (plan 1.5 says it costs memory; not included in the memory numbers; there were no concurrent writers).
* Folder counts shown in rows are live for the in-memory store; with SQLite, cached pages keep the old count until the page is re-read.
* Frame numbers are **CPU render cost** (software raster in both `offscreen` and `wayland` shm backing store) plus a software 60 Hz pacing; compositor/GPU presentation latency and vsync were not measured. The wayland run has real windows and a real 60 Hz output but its frame cost is not meaningfully different from offscreen. Only 1M was run on wayland (5M offscreen only).
* Offscreen and wayland were run with the plan's 900x700 window; a 4K window would paint more rows per frame (linear in visible rows).
* Accessibility: V3 is a table styled as a tree. It loses `QTreeView`'s native tree semantics for AT-SPI/Orca; this is the main price of the recommendation and **must be checked in the S3/WP0 Orca smoke** (not done here). Keyboard nav (arrows, Left/Right expand/collapse, Enter) is minimally implemented in `FlatTableView`; type-ahead, Home/End, multi-select are not.
* One machine, loopback Redis, noisy neighbors (load 2.5 to 9). Single-run numbers for 5M SQLite and the QTreeView baseline (the effect sizes are 10x to 1000x, far outside the noise).
* A stray `results/` JSON per run is kept for traceability. Throwaway code: do not import it from product code.

## Recommendation (decision rule "after spikes")
* **ADR-0001: Widgets (keep), but the key browser is a `QTableView` over a flattened "virtual tree" model, not `QTreeView`.** The plan's rule "if S1 fails on frame time with Widgets but passes with QML: hybrid" does not apply: frame time never failed; the *expand/ingest layout cost of QTreeView* failed, and QML fails it worse. No QML island needed. Models stay Qt-widget-free, so the QML door stays open. Price: custom tree semantics and a11y work (see caveats); make "Orca smoke on the key browser" an explicit WP3 exit item.
* **ADR-0003 / plan 1.7: in-memory chunked `KeyStore` + trie is the default; SQLite store is the proven fallback** (switch trigger: more than about 7M keys or a RAM-constrained profile). Required rules: `gc.freeze()` after each ingest batch, UI-thread time-sliced ingest (8 ms budget) or a worker with snapshot publication, children sorted lazily per folder (worker for folders over about 300k), refresh must be in place or SQLite-backed at 5M+ to stay under the 1 GB budget (double-tree peak is +460 MB).
* **ADR-0010: app-level QSS + custom delegate costs about 2.3 ms per frame**, acceptable; keep painting in a single delegate (one `data()` call returning a tuple per row).
* Budget note for the owner: 1M keys costs about 165 MB (budget 200 MB), i.e. only about 18% headroom on typical 33-byte keys; keys of 60 bytes (about +27 B per key) would leave almost none (about 195 MB), so the stretch limit of NFR-PERF-007 (400 MB) is the realistic one for long keys.
