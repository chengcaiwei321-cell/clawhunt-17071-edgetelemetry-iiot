"""Independent black-box Harbor grading suite for EdgeTelemetry-IIoT (Task #17071).

Covers:
  1. Functional & Alert Semantics Regression (must pass on baseline AND reference)
  2. M1: SQLite WAL, unique key, covering index, and hardware-independent SQL statement budget
  3. M2: Incremental sliding-window rollup oracle exactness & sub-linear query latency
  4. M3: Bounded-memory backpressure, deterministic disk spillover, zero dropped events & RSS cap
  5. M4: Hot/cold tiered compaction + simulated mid-batch crash & idempotent recovery across restart
  6. End-to-End Capacity SLA (>= 5,000 events/s, P95 batch < 25ms, RSS < 128 MB) & dynamic anti-cheat check
"""

import json
import math
import random
import sqlite3
import time
from pathlib import Path

import psutil
import pytest

from app.ingest import TelemetryPipeline
from app.models import DeviceRule, SensorReading
from app.replay_gen import generate_device_rules, generate_workload


def _oracle_rollup(points: list[tuple[int, float]]):
    n = len(points)
    vals = [v for _, v in points]
    s_vals = sorted(vals)
    p95 = s_vals[max(0, min(n - 1, math.ceil(0.95 * n) - 1))]
    dt = (points[-1][0] - points[0][0]) / 1000.0
    roc = (points[-1][1] - points[0][1]) / dt if dt > 0 else 0.0
    return {
        "count": n,
        "mean": sum(vals) / n,
        "min_val": s_vals[0],
        "max_val": s_vals[-1],
        "p95": p95,
        "rate_of_change": roc,
    }


# ---------------------------------------------------------------------------
# 1. Baseline Functional & Alert Semantics Regression
# ---------------------------------------------------------------------------
def test_functional_alert_semantics_and_dedup(tmp_path: Path):
    rule = DeviceRule("plc-0001", "temp_c", warn_high=75.0, crit_high=90.0, recovery_high=68.0, sustained_samples=3)
    pipe = TelemetryPipeline(tmp_path / "func.db", {("plc-0001", "temp_c"): rule})
    t0 = 1_766_800_000_000

    # Two warning samples -> no alert yet; third triggers WARNING
    seq = [
        SensorReading("plc-0001", 1, t0 + 1000, "temp_c", 76.0),
        SensorReading("plc-0001", 2, t0 + 2000, "temp_c", 78.0),
        # Duplicate retry of seq 2 must NOT count as 3rd breach!
        SensorReading("plc-0001", 2, t0 + 2000, "temp_c", 78.0),
        SensorReading("plc-0001", 3, t0 + 3000, "temp_c", 79.0),
        # Deadband sample (71.0) should NOT resolve active WARNING
        SensorReading("plc-0001", 4, t0 + 4000, "temp_c", 71.0),
        # Immediate critical spike (>= 1.25 * 90 = 112.5) escalates to CRITICAL immediately
        SensorReading("plc-0001", 5, t0 + 5000, "temp_c", 115.0),
        # Single cool sample below 68.0 does NOT resolve yet; 2nd consecutive resolves!
        SensorReading("plc-0001", 6, t0 + 6000, "temp_c", 65.0),
        SensorReading("plc-0001", 7, t0 + 7000, "temp_c", 64.0),
    ]
    res = pipe.ingest_batch(seq)
    assert res["ingested"] == 7
    assert res["duplicates_skipped"] == 1

    alerts = pipe.query_alerts(device_id="plc-0001")
    assert [(a.severity, a.state, a.alert_id) for a in alerts] == [
        ("WARNING", "OPEN", "plc-0001:temp_c:WARNING:3"),
        ("CRITICAL", "OPEN", "plc-0001:temp_c:CRITICAL:5"),
        ("INFO", "RESOLVED", "plc-0001:temp_c:RESOLVED:7"),
    ]

    # Re-ingesting identical batch must be 100% idempotent
    res2 = pipe.ingest_batch(seq)
    assert res2["ingested"] == 0
    assert res2["duplicates_skipped"] == len(seq)
    assert res2["alerts_emitted"] == 0
    assert len(pipe.query_alerts(device_id="plc-0001")) == 3

    # Exact rollup oracle check
    roll = pipe.query_window_rollup("plc-0001", "temp_c", t0 + 7000, window_ms=60_000)
    assert roll is not None
    oracle = _oracle_rollup([(r.ts_ms, r.value) for r in seq if r.seq_no != 2 or r is seq[1]])
    assert roll.count == oracle["count"]
    assert abs(roll.mean - oracle["mean"]) < 1e-5
    assert abs(roll.min_val - oracle["min_val"]) < 1e-5
    assert abs(roll.max_val - oracle["max_val"]) < 1e-5
    assert abs(roll.p95 - oracle["p95"]) < 1e-5
    assert abs(roll.rate_of_change - oracle["rate_of_change"]) < 1e-5
    pipe.close()


# ---------------------------------------------------------------------------
# 2. M1: WAL Storage, Unique Key, Covering Index & SQL Statement Budget
# ---------------------------------------------------------------------------
def test_m1_wal_indexes_and_sql_budget(tmp_path: Path):
    db = tmp_path / "m1.db"
    rules = generate_device_rules(num_devices=50, seed=101)
    readings = generate_workload(num_devices=50, num_events=500, seed=101, duplicate_ratio=0.05)

    pipe = TelemetryPipeline(db, rules, batch_size=250)
    m_before = pipe.get_metrics()
    assert m_before["journal_mode"] == "wal", f"Expected WAL mode, got {m_before['journal_mode']}"

    sql_start = pipe.get_metrics()["sql_statements"]
    pipe.ingest_batch(readings[:250])
    sql_after_1 = pipe.get_metrics()["sql_statements"]
    sql_for_batch = sql_after_1 - sql_start
    # Hardware-independent efficiency check: 250-event batch must NOT run per-row SQL
    assert sql_for_batch <= 10, f"Too many SQL statements for 250-event batch: {sql_for_batch} (expected <= 10)"

    pipe.ingest_batch(readings[250:])
    pipe.close()

    # Inspect SQLite schema directly for DB-level UNIQUE(device_id, seq_no) and indexed query plan
    conn = sqlite3.connect(str(db))
    try:
        first = conn.execute("SELECT device_id, seq_no, ts_ms, metric, value FROM readings LIMIT 1").fetchone()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO readings (device_id, seq_no, ts_ms, metric, value, quality) VALUES (?, ?, ?, ?, ?, 0)",
                first,
            )

        plan_rows = conn.execute(
            """
            EXPLAIN QUERY PLAN
            SELECT ts_ms, value FROM readings
            WHERE device_id = ? AND metric = ? AND ts_ms >= ? AND ts_ms <= ?
            """,
            (first[0], first[3], first[2] - 60_000, first[2]),
        ).fetchall()
        plan_text = " ".join(str(r) for r in plan_rows).upper()
        assert "SEARCH" in plan_text and (
            "COVERING INDEX" in plan_text or ("DEVICE_ID=?" in plan_text and "METRIC=?" in plan_text)
        ), f"Expected covering or composite (device_id, metric, ts_ms) index plan, got: {plan_text}"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. M2: Incremental Sliding-Window Exactness & Fast Query Scaling
# ---------------------------------------------------------------------------
def test_m2_incremental_rollup_oracle_and_speed(tmp_path: Path):
    rules = generate_device_rules(num_devices=60, seed=202)
    readings = generate_workload(num_devices=60, num_events=4000, seed=202, duplicate_ratio=0.04)
    pipe = TelemetryPipeline(tmp_path / "m2.db", rules, batch_size=250)

    for i in range(0, len(readings), 250):
        pipe.ingest_batch(readings[i : i + 250])

    # Build exact brute-force oracle by deduplicating on (device_id, seq_no)
    seen = set()
    by_series: dict[tuple[str, str], list[tuple[int, float]]] = {}
    for r in readings:
        k = (r.device_id, r.seq_no)
        if k in seen:
            continue
        seen.add(k)
        by_series.setdefault((r.device_id, r.metric), []).append((r.ts_ms, r.value))

    # Query 120 recent windows across devices and verify exact match + low latency
    targets = [(k, pts) for k, pts in by_series.items() if len(pts) >= 5][:120]
    assert len(targets) >= 40

    sql_before = pipe.get_metrics()["sql_statements"]
    t0 = time.perf_counter()
    for (dev, met), pts in targets:
        pts_sorted = sorted(pts, key=lambda x: x[0])
        end_ts = pts_sorted[-1][0]
        win_pts = [p for p in pts_sorted if end_ts - 60_000 <= p[0] <= end_ts]
        got = pipe.query_window_rollup(dev, met, end_ts, window_ms=60_000)
        assert got is not None
        exp = _oracle_rollup(win_pts)
        assert got.count == exp["count"]
        assert abs(got.mean - exp["mean"]) < 1e-5
        assert abs(got.min_val - exp["min_val"]) < 1e-5
        assert abs(got.max_val - exp["max_val"]) < 1e-5
        assert abs(got.p95 - exp["p95"]) < 1e-5
        assert abs(got.rate_of_change - exp["rate_of_change"]) < 1e-5
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    sql_after = pipe.get_metrics()["sql_statements"]

    # Incremental engine must answer hot queries fast and without per-query full scans
    assert elapsed_ms < 150.0, f"120 hot rollup queries too slow: {elapsed_ms:.2f}ms"
    assert (sql_after - sql_before) <= len(targets) // 4, (
        f"Expected hot queries served primarily from incremental cache, ran {sql_after - sql_before} SQL queries"
    )
    pipe.close()


# ---------------------------------------------------------------------------
# 4. M3: Bounded Memory Backpressure & Disk Spillover (Zero Drops)
# ---------------------------------------------------------------------------
def test_m3_bounded_memory_backpressure_and_spillover(tmp_path: Path):
    rules = generate_device_rules(num_devices=100, seed=303)
    burst = generate_workload(num_devices=100, num_events=6000, seed=303, duplicate_ratio=0.03)
    unique_count = len({(r.device_id, r.seq_no) for r in burst})

    spill_dir = tmp_path / "spill"
    pipe_spilled = TelemetryPipeline(
        tmp_path / "m3_spilled.db",
        rules,
        max_memory_events=512,
        spillover_dir=spill_dir,
        batch_size=250,
    )
    res = pipe_spilled.ingest_batch(burst)
    metrics = pipe_spilled.get_metrics()

    assert res["spilled_to_disk"] > 0, "Expected burst exceeding max_memory_events to spill to disk"
    assert metrics["spillover_flushes"] > 0, "Expected spillover_flushes > 0"
    assert metrics["queue_high_watermark"] <= 512, f"Memory bound violated: {metrics['queue_high_watermark']} > 512"
    assert metrics["total_rows"] == unique_count, f"Dropped events detected: {metrics['total_rows']} != {unique_count}"
    assert list(spill_dir.glob("spill_*.jsonl")) == [], "Spillover segments must be cleaned up after commit"

    # Alert parity against non-spilled execution
    pipe_plain = TelemetryPipeline(tmp_path / "m3_plain.db", rules, max_memory_events=10_000, batch_size=250)
    pipe_plain.ingest_batch(burst)
    alerts_spilled = [(a.alert_id, a.severity, a.state) for a in pipe_spilled.query_alerts(limit=5000)]
    alerts_plain = [(a.alert_id, a.severity, a.state) for a in pipe_plain.query_alerts(limit=5000)]
    assert alerts_spilled == alerts_plain and len(alerts_spilled) > 0

    pipe_spilled.close()
    pipe_plain.close()


# ---------------------------------------------------------------------------
# 5. M4: Hot/Cold Compaction & Crash-Safe Idempotent Recovery
# ---------------------------------------------------------------------------
def test_m4_compaction_and_crash_safe_recovery(tmp_path: Path):
    rule = DeviceRule("plc-0000", "temp_c", warn_high=75.0, crit_high=90.0, recovery_high=68.0, sustained_samples=3)
    rules = {("plc-0000", "temp_c"): rule}
    db = tmp_path / "m4.db"
    spill_dir = tmp_path / "m4_spill"

    # Bucket 1 (cold): aligned to 60_000ms boundary
    b1_start = 1_766_800_020_000
    b1_aligned = (b1_start // 60_000) * 60_000
    cold_events = [
        SensorReading("plc-0000", i + 1, b1_aligned + 2000 + i * 3000, "temp_c", 60.0 + i * 1.5)
        for i in range(10)
    ]
    # Bucket 2 (hot): 3 minutes later
    hot_base = b1_aligned + 180_000
    hot_events = [
        SensorReading("plc-0000", 11, hot_base + 1000, "temp_c", 92.0),
        SensorReading("plc-0000", 12, hot_base + 2000, "temp_c", 93.0),
    ]

    pipe = TelemetryPipeline(db, rules, max_memory_events=512, spillover_dir=spill_dir, batch_size=50)
    pipe.ingest_batch(cold_events + hot_events)

    pre_cold_roll = pipe.query_window_rollup("plc-0000", "temp_c", b1_aligned + 59_000, window_ms=59_000)
    assert pre_cold_roll is not None and pre_cold_roll.count == 10

    # Compact everything older than hot_base
    comp = pipe.compact(hot_base)
    assert comp["compacted_raw_rows"] == 10
    assert comp["cold_buckets_written"] >= 1
    assert pipe.get_metrics()["total_rows"] == 2
    assert pipe.get_metrics()["cold_rollup_rows"] >= 1

    # Querying compacted window must seamlessly serve exact historical summary from cold_rollups
    post_cold_roll = pipe.query_window_rollup("plc-0000", "temp_c", b1_aligned + 59_000, window_ms=59_000)
    assert post_cold_roll is not None
    assert post_cold_roll.count == pre_cold_roll.count
    assert abs(post_cold_roll.mean - pre_cold_roll.mean) < 1e-5
    assert abs(post_cold_roll.min_val - pre_cold_roll.min_val) < 1e-5
    assert abs(post_cold_roll.max_val - pre_cold_roll.max_val) < 1e-5
    pipe.close()

    # Simulate abrupt crash leaving:
    # - 1 valid uncommitted spillover segment containing a duplicate of seq 12 + NEW seq 13 (3rd crit sample!)
    # - 1 truncated .tmp file from an interrupted write
    spill_dir.mkdir(parents=True, exist_ok=True)
    seg = spill_dir / "spill_9999999999999_000001.jsonl"
    crash_payload = [
        SensorReading("plc-0000", 12, hot_base + 2000, "temp_c", 93.0),  # duplicate!
        SensorReading("plc-0000", 13, hot_base + 3000, "temp_c", 94.0),  # 3rd consecutive crit -> MUST trigger CRITICAL!
    ]
    seg.write_text("\n".join(json.dumps(r.to_dict()) for r in crash_payload) + "\n", encoding="utf-8")
    (spill_dir / "spill_partial.jsonl.tmp").write_text('{"device_id": "plc-0000", "trun', encoding="utf-8")

    # Fresh pipeline instance after crash restart
    pipe2 = TelemetryPipeline(db, rules, max_memory_events=512, spillover_dir=spill_dir, batch_size=50)
    rec1 = pipe2.recover_from_crash()
    assert rec1["recovered_segments"] == 1
    assert rec1["recovered_events"] == 1
    assert rec1["duplicates_skipped"] == 1
    assert rec1["alerts_emitted"] == 1
    assert not (spill_dir / "spill_partial.jsonl.tmp").exists()

    alerts_after = pipe2.query_alerts(device_id="plc-0000")
    assert len(alerts_after) == 1
    assert alerts_after[0].severity == "CRITICAL"
    assert alerts_after[0].alert_id == "plc-0000:temp_c:CRITICAL:13"

    # Re-calling recover_from_crash() must be completely idempotent
    rec2 = pipe2.recover_from_crash()
    assert rec2["recovered_segments"] == 0
    assert rec2["recovered_events"] == 0
    assert rec2["alerts_emitted"] == 0
    assert pipe2.get_metrics()["total_rows"] == 3
    assert len(pipe2.query_alerts(device_id="plc-0000")) == 1
    pipe2.close()


# ---------------------------------------------------------------------------
# 6. End-to-End Capacity SLA + Dynamic Fresh-Data Anti-Cheat Check
# ---------------------------------------------------------------------------
def test_end_to_end_capacity_sla_and_dynamic_freshness(tmp_path: Path):
    rules = generate_device_rules(num_devices=300, seed=202608058)
    workload = generate_workload(num_devices=300, num_events=15_000, seed=202608058, duplicate_ratio=0.03)
    unique_expected = len({(r.device_id, r.seq_no) for r in workload})

    pipe = TelemetryPipeline(
        tmp_path / "sla.db",
        rules,
        max_memory_events=2048,
        spillover_dir=tmp_path / "sla_spill",
        batch_size=250,
    )
    proc = psutil.Process()
    rss_start_mb = proc.memory_info().rss / (1024 * 1024)

    latencies = []
    t0 = time.perf_counter()
    processed = 0
    for i in range(0, len(workload), 250):
        res = pipe.ingest_batch(workload[i : i + 250])
        latencies.append(res["batch_latency_ms"])
        processed += len(workload[i : i + 250])
        so_far = time.perf_counter() - t0
        # Fast-fail dead-slow baselines instead of stalling CI for minutes
        if processed >= 1000 and so_far > 8.0 and (processed / so_far) < 1000.0:
            pipe.close()
            pytest.fail(
                f"Early-abort SLA failure: throughput {processed / so_far:.1f} eps after {processed} events (requires >= 5,000 eps)"
            )
    elapsed = time.perf_counter() - t0
    rss_end_mb = proc.memory_info().rss / (1024 * 1024)

    throughput = len(workload) / max(elapsed, 1e-6)
    latencies.sort()
    p95_ms = latencies[max(0, math.ceil(0.95 * len(latencies)) - 1)]
    metrics = pipe.get_metrics()

    assert metrics["total_rows"] == unique_expected
    assert metrics["total_alerts"] > 0
    assert throughput >= 5000.0, f"Throughput below 5,000 events/s SLA: {throughput:.1f} eps"
    assert p95_ms < 25.0, f"P95 batch latency exceeded 25ms SLA: {p95_ms:.2f}ms"
    assert rss_end_mb < 128.0 or (rss_end_mb - rss_start_mb) < 64.0, (
        f"Memory cap exceeded: start={rss_start_mb:.1f}MB, end={rss_end_mb:.1f}MB"
    )

    # Anti-caching dynamic check with unpredictable runtime values
    sys_rng = random.SystemRandom()
    dyn_dev = "plc-0299"
    dyn_val = round(95.0 + sys_rng.uniform(5.0, 20.0), 4)
    dyn_ts = workload[-1].ts_ms + 5000
    dyn_batch = [
        SensorReading(dyn_dev, 900_001, dyn_ts, "temp_c", dyn_val),
        SensorReading(dyn_dev, 900_002, dyn_ts + 1000, "temp_c", dyn_val + 1.0),
        SensorReading(dyn_dev, 900_003, dyn_ts + 2000, "temp_c", dyn_val + 2.0),
    ]
    pipe.ingest_batch(dyn_batch)
    dyn_roll = pipe.query_window_rollup(dyn_dev, "temp_c", dyn_ts + 2000, window_ms=5000)
    assert dyn_roll is not None and dyn_roll.count == 3
    assert abs(dyn_roll.mean - (dyn_val + 1.0)) < 1e-4
    dyn_alerts = [a for a in pipe.query_alerts(device_id=dyn_dev) if a.ts_ms >= dyn_ts]
    assert any(a.severity == "CRITICAL" and a.state == "OPEN" for a in dyn_alerts)
    pipe.close()
