"""Initial bottlenecked ingestion pipeline (Pre-M1..M4 baseline).

Intentional baseline bottlenecks:
- Caches every raw reading forever in an unbounded list (`_raw_history`) -> memory growth.
- Ignores `max_memory_events` and never spills overflow to disk.
- Triggers an unindexed full-table rollup scan on every single ingested reading (O(N^2)).
- `compact()` and `recover_from_crash()` are unimplemented no-ops.
"""

import time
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
        self.max_memory_events = max_memory_events
        self.spillover_dir = Path(spillover_dir) if spillover_dir else self.db_path.parent / "spillover"
        self.batch_size = batch_size
        self.hot_window_ms = hot_window_ms

        self.storage = TelemetryStorage(self.db_path)
        self.rollup_engine = RollupEngine(self.storage)
        self.alert_engine = AlertEngine(self.rules)

        # Bottleneck: unbounded raw history cache in RAM
        self._raw_history: list[dict] = []
        self._queue_high_watermark = 0
        self._spillover_flushes = 0

    def ingest_event(self, reading: SensorReading) -> list[AlertEvent]:
        inserted = self.storage.insert_reading(reading)
        if not inserted:
            return []

        # Bottleneck: unbounded RAM retention + O(N^2) DB scan per event
        self._raw_history.append(reading.to_dict())
        self._queue_high_watermark = max(self._queue_high_watermark, len(self._raw_history))
        self.rollup_engine.query_window(reading.device_id, reading.metric, reading.ts_ms, 60_000)

        alerts = self.alert_engine.evaluate(reading)
        for alert in alerts:
            self.storage.insert_alert(alert)
        return alerts

    def ingest_batch(self, readings: Iterable[SensorReading]) -> dict:
        t0 = time.perf_counter()
        batch = list(readings)
        self._queue_high_watermark = max(self._queue_high_watermark, len(batch))
        ingested = 0
        duplicates = 0
        alerts_emitted = 0

        for reading in batch:
            inserted = self.storage.insert_reading(reading)
            if not inserted:
                duplicates += 1
                continue
            ingested += 1
            self._raw_history.append(reading.to_dict())
            self._queue_high_watermark = max(self._queue_high_watermark, len(self._raw_history))
            self.rollup_engine.query_window(reading.device_id, reading.metric, reading.ts_ms, 60_000)
            alerts = self.alert_engine.evaluate(reading)
            for alert in alerts:
                if self.storage.insert_alert(alert):
                    alerts_emitted += 1

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ingested": ingested,
            "duplicates_skipped": duplicates,
            "alerts_emitted": alerts_emitted,
            "spilled_to_disk": 0,
            "batch_latency_ms": round(elapsed_ms, 3),
        }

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
        # Unimplemented in baseline
        return {"compacted_raw_rows": 0, "cold_buckets_written": 0}

    def recover_from_crash(self) -> dict:
        # Unimplemented in baseline
        return {"recovered_segments": 0, "recovered_events": 0, "duplicates_skipped": 0, "alerts_emitted": 0}

    def get_metrics(self) -> dict:
        base = self.storage.get_counts()
        base["queue_high_watermark"] = self._queue_high_watermark
        base["spillover_flushes"] = self._spillover_flushes
        return base

    def close(self) -> None:
        self.storage.close()
