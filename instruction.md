# EdgeTelemetry-IIoT: Industrial IoT Performance & Capacity Engineering

- **Task ID**: `17071` (`#08058`)
- **Domain**: Industrial IoT (IIoT) · Performance & Capacity Engineering
- **Difficulty**: Hard (Ultra Long Horizon — 4 Coupled Engineering Milestones)
- **Format**: Standard Harbor Benchmark Environment

---

## 1. Engineering Background

You are maintaining **EdgeTelemetry-IIoT** (`/app/app/`), an on-premise telemetry ingestion, sliding-window analytics, and anomaly alerting service for an industrial manufacturing campus with **1,200 PLC / Modbus sensors** emitting bursts up to **50,000 events/minute**.

The current implementation in `app/` is **functionally accurate under small smoke tests**, but fails catastrophically under realistic plant capacity bursts due to **four tightly coupled architectural bottlenecks**:

1. **Storage Write Contention & Missing Indexes (`storage.py`)**: Every sensor reading is inserted in an individual rollback-journal transaction (`DELETE`, `synchronous=FULL`) with no composite index on `(device_id, metric, ts_ms)` and an unindexed `SELECT` duplicate check before every write — causing severe SQL overhead (~3 SQL statements per row) and lock thrashing.
2. **Quadratic Sliding-Window Rescan (`rollup.py` & `alerts.py`)**: Every incoming reading and rollup query triggers a full-table scan over raw readings to compute 60-second window statistics (`count`, `mean`, `min_val`, `max_val`, `p95`, `rate_of_change`), causing O(N²) runtime collapse as the history grows.
3. **Unbounded Memory Growth & Missing Backpressure (`ingest.py`)**: `TelemetryPipeline` caches all ingested events in unbounded in-memory lists and queues, causing unbounded RSS growth during high-rate PLC bursts instead of enforcing `max_memory_events` with deterministic disk spillover.
4. **Missing Hot/Cold Compaction & Crash-Safe Recovery (`storage.py` & `ingest.py`)**: `compact(cutoff_ts_ms)` is unimplemented (raw storage grows without bound), and a mid-batch crash after receiving a burst either loses unpersisted events/alerts or emits duplicate rows and duplicate alerts upon replay.

---

## 2. Requirements & Coupled Milestones (M1 → M2 → M3 → M4)

You must refactor the application inside `app/` while preserving all public API signatures (`app.models`, `app.replay_gen`, `app.storage`, `app.rollup`, `app.alerts`, `app.ingest.TelemetryPipeline`, `app.cli`) and **100% of existing alert semantics**:

### Milestone 1 (M1): High-Throughput WAL Storage & Idempotent Batching
- Configure SQLite in `WAL` journal mode (`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA temp_store=MEMORY;`).
- Enforce database-level idempotency via `UNIQUE(device_id, seq_no)` on `readings` and `PRIMARY KEY` / `UNIQUE` on `alerts(alert_id)`.
- Add composite covering index on `readings(device_id, metric, ts_ms, value)`.
- Batch inserts with `executemany` inside explicit transactions so a 250-event batch executes **≤ 10 SQL statements total** (reference executes ~6, instead of ~750+).

### Milestone 2 (M2): Incremental Sliding-Window Rollup & Alert Engine (Depends on M1)
- Replace O(N²) full-table rescans with an incremental per-`(device_id, metric)` sliding-window state machine fed strictly by M1-deduplicated readings.
- `query_window_rollup(device_id, metric, end_ts_ms, window_ms=60_000)` must match brute-force oracle exactness (within `1e-6`) for `count`, `mean`, `min_val`, `max_val`, nearest-rank `p95`, and `rate_of_change = (last_val - first_val) / ((last_ts_ms - first_ts_ms) / 1000.0)` (or `0.0` if `dt == 0`).
- Preserve exact alert semantics:
  - `CRITICAL` alert (`state="OPEN"`) when `value >= rule.crit_high` for `rule.sustained_samples` consecutive deduplicated readings (or immediately if `value >= rule.crit_high * 1.25`).
  - `WARNING` alert (`state="OPEN"`) when `value >= rule.warn_high` for `rule.sustained_samples` consecutive deduplicated readings (while not already in active `WARNING`/`CRITICAL` state).
  - `RECOVERY` alert (`state="RESOLVED"`) when an active alert's metric drops to `<= rule.recovery_high` for 2 consecutive readings.
  - Deterministic deduplicated `alert_id` so identical replays never duplicate alerts.

### Milestone 3 (M3): Bounded-Memory Backpressure & Disk Spillover (Depends on M2)
- Remove all unbounded raw-event in-memory history caches.
- Enforce `max_memory_events` on `TelemetryPipeline`: when incoming bursts exceed `max_memory_events`, spill overflow chunks deterministically to `spillover_dir` (`spill_*.jsonl`), then drain and process them in strict arrival order through M1 + M2 without dropping a single reading or breaking sustained-breach streaks.
- Keep process RSS growth bounded (**peak RSS < 128 MB**, RSS delta under 25,000-event burst **< 64 MB**).

### Milestone 4 (M4): Hot/Cold Tiered Compaction & Crash-Safe Idempotent Replay (Depends on M1 + M3)
- Implement `compact(cutoff_ts_ms)`: atomically aggregate raw `readings` with `ts_ms < cutoff_ts_ms` into 60-second aligned `cold_rollups` summary buckets (`count`, `mean`, `min_val`, `max_val`, `p95`, `rate_of_change`), delete compacted raw rows, and ensure `query_window_rollup` transparently serves historical compacted windows when raw rows have been pruned.
- Implement `recover_from_crash()`: replay any uncommitted spillover files left in `spillover_dir` after a simulated mid-batch crash, recording processed segment markers inside the SQLite transaction so repeated recovery calls are 100% idempotent (**0 lost readings, 0 duplicate readings, 0 lost alerts, 0 duplicate alerts**).

---

## 3. Capacity SLA & Anti-Cheating Constraints

Your solution will be evaluated by `tests/test_outputs.py` on both deterministic and freshly generated dynamic workloads:
1. **Throughput SLA**: Sustained ingestion of 15,000+ readings at **≥ 5,000 events/s** (and **≥ 8× speedup** relative to the initial bottlenecked baseline).
2. **Latency SLA**: P95 latency per 250-event batch **< 25 ms**.
3. **Hardware-Independent Efficiency**: Total SQL statements per 250-event batch **≤ 10**; `query_window_rollup` does **not** perform full-table scans (`EXPLAIN QUERY PLAN` uses index or in-memory O(1) cache).
4. **Memory Cap**: Peak RSS **< 128 MB**; `queue_high_watermark <= max_memory_events`.
5. **Dynamic Correctness**: Verifier injects freshly randomized device readings and verifies real-time rollup & alert accuracy — hardcoded outputs, silent event dropping, skipped alert checks, or stale static caches will fail.
6. **Zero External Services**: Must run completely offline inside `python:3.12-slim` with only Python 3.12 stdlib + `pytest` + `psutil`.
