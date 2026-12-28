"""M1-M4: Bounded-memory backpressure ingestion pipeline with WAL batching,
incremental sliding-window rollups, disk spillover, compaction, and crash recovery.
"""

import json
import os
import time
from collections import deque
from collections.abc import Iterable
from pathlib import Path
from .alerts import AlertEngine
from .models import AlertEvent, DeviceRule, RollupStats, SensorReading
from .rollup import RollupEngine
from .storage import TelemetryStorage


class TelemetryPipeline:
    def __init__(
        self,
        db_path: str | Path,
        rules: dict[tuple[str, str], DeviceRule],
        max_memory_events: int = 4096,
        spillover_dir: str | Path | None = None,
        batch_size: int = 250,
        hot_window_ms: int = 300_000,
    ):
        self.db_path = Path(db_path)
        self.rules = rules
        self.max_memory_events = max(1, int(max_memory_events))
        self.spillover_dir = Path(spillover_dir) if spillover_dir else self.db_path.parent / "spillover"
        self.batch_size = max(1, int(batch_size))
        self.hot_window_ms = max(120_000, int(hot_window_ms))

        self.storage = TelemetryStorage(self.db_path)
        self.rollup_engine = RollupEngine(self.storage, hot_window_ms=self.hot_window_ms)
        self.alert_engine = AlertEngine(self.rules)
        self.alert_engine.hydrate(self.storage)

        self._queue_high_watermark = 0
        self._spillover_flushes = 0
        self._spill_seq = 0

    def _next_spill_path(self) -> Path:
        self.spillover_dir.mkdir(parents=True, exist_ok=True)
        self._spill_seq += 1
        ts = int(time.time() * 1000)
        return self.spillover_dir / f"spill_{ts}_{self._spill_seq:06d}.jsonl"

    def _write_spill_segment(self, readings: list[SensorReading]) -> Path:
        """Atomically persist overflow readings to a spillover segment (.tmp -> rename)."""
        target = self._next_spill_path()
        tmp = target.with_suffix(".jsonl.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            for r in readings:
                fh.write(json.dumps(r.to_dict(), separators=(",", ":")) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
        self._spillover_flushes += 1
        return target

    def _commit_chunk(
        self,
        chunk: list[SensorReading],
        segment_name: str | None = None,
    ) -> tuple[int, int, int]:
        """Deduplicate, update M2 rollup/alert engines, and persist atomically via M1."""
        if not chunk:
            return 0, 0, 0

        # 1. Intra-chunk deduplication preserving arrival order
        seen_in_chunk: set[tuple[str, int]] = set()
        candidates: list[SensorReading] = []
        dup_count = 0
        for r in chunk:
            key = (r.device_id, r.seq_no)
            if key in seen_in_chunk:
                dup_count += 1
            else:
                seen_in_chunk.add(key)
                candidates.append(r)

        # 2. Single indexed DB batch check against previously persisted keys (restart/crash safe!)
        existing_keys = self.storage.find_existing_keys(candidates)
        new_readings: list[SensorReading] = []
        for r in candidates:
            if (r.device_id, r.seq_no) in existing_keys:
                dup_count += 1
            else:
                new_readings.append(r)

        # 3. Feed strictly deduplicated readings through M2 incremental rollup & alert engines
        emitted_alerts: list[AlertEvent] = []
        for r in new_readings:
            self.rollup_engine.update(r)
            emitted_alerts.extend(self.alert_engine.evaluate(r))

        state_updates = self.alert_engine.pop_dirty_checkpoints()

        # 4. Atomic single-transaction WAL commit (readings + alerts + alert checkpoints + spill marker)
        inserted_rows, inserted_alerts = self.storage.commit_batch(
            new_readings=new_readings,
            new_alerts=emitted_alerts,
            alert_state_updates=state_updates,
            segment_name=segment_name,
            segment_event_count=len(chunk),
        )
        return inserted_rows, dup_count, inserted_alerts

    def ingest_event(self, reading: SensorReading) -> list[AlertEvent]:
        self._queue_high_watermark = max(self._queue_high_watermark, 1)
        existing = self.storage.find_existing_keys([reading])
        if (reading.device_id, reading.seq_no) in existing:
            return []
        self.rollup_engine.update(reading)
        alerts = self.alert_engine.evaluate(reading)
        state_updates = self.alert_engine.pop_dirty_checkpoints()
        self.storage.commit_batch([reading], alerts, alert_state_updates=state_updates)
        return alerts

    def ingest_batch(self, readings: Iterable[SensorReading]) -> dict:
        t0 = time.perf_counter()
        mem_queue: deque[SensorReading] = deque()
        spill_paths: list[Path] = []
        spill_buf: list[SensorReading] = []
        spilled_count = 0

        # M3: Hard-enforce max_memory_events while streaming incoming burst
        for reading in readings:
            if len(mem_queue) < self.max_memory_events and not spill_paths and not spill_buf:
                mem_queue.append(reading)
                if len(mem_queue) > self._queue_high_watermark:
                    self._queue_high_watermark = len(mem_queue)
            else:
                spill_buf.append(reading)
                spilled_count += 1
                if len(spill_buf) >= self.batch_size:
                    spill_paths.append(self._write_spill_segment(spill_buf))
                    spill_buf.clear()

        if spill_buf:
            spill_paths.append(self._write_spill_segment(spill_buf))
            spill_buf.clear()

        total_ingested = 0
        total_dups = 0
        total_alerts = 0

        # Drain in-memory bounded queue in batch_size chunks
        while mem_queue:
            chunk = [mem_queue.popleft() for _ in range(min(self.batch_size, len(mem_queue)))]
            ing, dup, alr = self._commit_chunk(chunk)
            total_ingested += ing
            total_dups += dup
            total_alerts += alr

        # Drain spilled segments in exact FIFO arrival order, recording checkpoint before unlink
        for seg_path in spill_paths:
            seg_readings = self._read_spill_segment(seg_path)
            ing, dup, alr = self._commit_chunk(seg_readings, segment_name=seg_path.name)
            total_ingested += ing
            total_dups += dup
            total_alerts += alr
            if seg_path.exists():
                seg_path.unlink()

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ingested": total_ingested,
            "duplicates_skipped": total_dups,
            "alerts_emitted": total_alerts,
            "spilled_to_disk": spilled_count,
            "batch_latency_ms": round(elapsed_ms, 3),
        }

    def _read_spill_segment(self, seg_path: Path) -> list[SensorReading]:
        items: list[SensorReading] = []
        with seg_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                items.append(SensorReading.from_dict(json.loads(line)))
        return items

    def query_window_rollup(
        self,
        device_id: str,
        metric: str,
        end_ts_ms: int,
        window_ms: int = 60_000,
    ) -> RollupStats | None:
        return self.rollup_engine.query_window(device_id, metric, end_ts_ms, window_ms)

    def query_alerts(
        self,
        device_id: str | None = None,
        state: str | None = None,
        limit: int = 500,
    ) -> list[AlertEvent]:
        return self.storage.query_alerts(device_id=device_id, state=state, limit=limit)

    def compact(self, cutoff_ts_ms: int) -> dict:
        res = self.storage.compact(cutoff_ts_ms)
        self.rollup_engine.evict_compacted(cutoff_ts_ms)
        return res

    def recover_from_crash(self) -> dict:
        """M4: Idempotently replay any uncommitted spillover segments left after a crash."""
        if not self.spillover_dir.exists():
            return {"recovered_segments": 0, "recovered_events": 0, "duplicates_skipped": 0, "alerts_emitted": 0}

        # Clean up incomplete .tmp writes from interrupted crash
        for tmp in self.spillover_dir.glob("*.tmp"):
            tmp.unlink(missing_ok=True)

        segments = sorted(self.spillover_dir.glob("spill_*.jsonl"))
        rec_segments = 0
        rec_events = 0
        dup_skipped = 0
        alerts_emitted = 0

        for seg in segments:
            if self.storage.is_segment_processed(seg.name):
                seg.unlink(missing_ok=True)
                continue
            readings = self._read_spill_segment(seg)
            ing, dup, alr = self._commit_chunk(readings, segment_name=seg.name)
            rec_segments += 1
            rec_events += ing
            dup_skipped += dup
            alerts_emitted += alr
            seg.unlink(missing_ok=True)

        return {
            "recovered_segments": rec_segments,
            "recovered_events": rec_events,
            "duplicates_skipped": dup_skipped,
            "alerts_emitted": alerts_emitted,
        }

    def get_metrics(self) -> dict:
        base = self.storage.get_counts()
        base["queue_high_watermark"] = self._queue_high_watermark
        base["spillover_flushes"] = self._spillover_flushes
        base["rollup_cache_hits"] = self.rollup_engine.cache_hits
        base["rollup_db_fallbacks"] = self.rollup_engine.db_fallbacks
        return base

    def close(self) -> None:
        self.storage.close()
