"""M2: O(1)-amortized incremental sliding-window rollup state machine with hot/cold fallback."""

import bisect
import math
from collections import deque
from .models import RollupStats, SensorReading
from .storage import TelemetryStorage


def compute_rollup_from_points(
    device_id: str,
    metric: str,
    window_start_ms: int,
    window_end_ms: int,
    points: list[tuple[int, float]],
) -> RollupStats | None:
    """Exact nearest-rank P95 and sliding-window statistics."""
    if not points:
        return None
    n = len(points)
    vals = [v for _, v in points]
    mean_v = sum(vals) / n
    min_v = min(vals)
    max_v = max(vals)
    sorted_vals = sorted(vals)
    p95_idx = max(0, min(n - 1, math.ceil(0.95 * n) - 1))
    p95_v = sorted_vals[p95_idx]

    first_ts, first_val = points[0]
    last_ts, last_val = points[-1]
    dt_sec = (last_ts - first_ts) / 1000.0
    roc = (last_val - first_val) / dt_sec if dt_sec > 0.0 else 0.0

    return RollupStats(
        device_id=device_id,
        metric=metric,
        window_start_ms=window_start_ms,
        window_end_ms=window_end_ms,
        count=n,
        mean=round(mean_v, 6),
        min_val=round(min_v, 6),
        max_val=round(max_v, 6),
        p95=round(p95_v, 6),
        rate_of_change=round(roc, 6),
    )


class _SeriesRingBuffer:
    """Bounded per-(device_id, metric) sliding-window buffer with O(1) append/eviction."""

    __slots__ = ("points", "max_ts_ms", "evicted_floor_ms", "hot_window_ms")

    def __init__(self, hot_window_ms: int):
        self.points: deque[tuple[int, int, float]] = deque()
        self.max_ts_ms: int = -1
        self.evicted_floor_ms: int = -1
        self.hot_window_ms: int = hot_window_ms

    def add(self, ts_ms: int, seq_no: int, value: float) -> None:
        item = (ts_ms, seq_no, value)
        if not self.points or (ts_ms, seq_no) >= (self.points[-1][0], self.points[-1][1]):
            self.points.append(item)
        else:
            # Rare out-of-order insertion while preserving exact (ts_ms, seq_no) ordering
            tmp = list(self.points)
            bisect.insort(tmp, item)
            self.points = deque(tmp)

        if ts_ms > self.max_ts_ms:
            self.max_ts_ms = ts_ms

        cutoff = self.max_ts_ms - self.hot_window_ms
        while self.points and self.points[0][0] < cutoff:
            evicted = self.points.popleft()
            if evicted[0] > self.evicted_floor_ms:
                self.evicted_floor_ms = evicted[0]

    def evict_before(self, cutoff_ts_ms: int) -> None:
        while self.points and self.points[0][0] < cutoff_ts_ms:
            evicted = self.points.popleft()
            if evicted[0] > self.evicted_floor_ms:
                self.evicted_floor_ms = evicted[0]


class RollupEngine:
    def __init__(self, storage: TelemetryStorage, hot_window_ms: int = 300_000):
        self.storage = storage
        self.hot_window_ms = max(120_000, int(hot_window_ms))
        self._series: dict[tuple[str, str], _SeriesRingBuffer] = {}
        self.cache_hits = 0
        self.db_fallbacks = 0

    def update(self, reading: SensorReading) -> None:
        key = (reading.device_id, reading.metric)
        buf = self._series.get(key)
        if buf is None:
            buf = _SeriesRingBuffer(self.hot_window_ms)
            self._series[key] = buf
        buf.add(reading.ts_ms, reading.seq_no, reading.value)

    def evict_compacted(self, cutoff_ts_ms: int) -> None:
        for buf in self._series.values():
            buf.evict_before(cutoff_ts_ms)

    def query_window(
        self,
        device_id: str,
        metric: str,
        end_ts_ms: int,
        window_ms: int = 60_000,
    ) -> RollupStats | None:
        start_ts_ms = end_ts_ms - window_ms
        buf = self._series.get((device_id, metric))

        # Fast O(k) in-memory path when the requested window is completely covered by hot ring buffer
        if buf is not None and buf.points and start_ts_ms > buf.evicted_floor_ms:
            pts = [(ts, val) for ts, _, val in buf.points if start_ts_ms <= ts <= end_ts_ms]
            if pts:
                self.cache_hits += 1
                return compute_rollup_from_points(device_id, metric, start_ts_ms, end_ts_ms, pts)

        # Indexed hot-storage fallback (uses covering index idx_readings_dev_metric_ts_val)
        self.db_fallbacks += 1
        pts = self.storage.fetch_window(device_id, metric, start_ts_ms, end_ts_ms)
        if pts:
            return compute_rollup_from_points(device_id, metric, start_ts_ms, end_ts_ms, pts)

        # Cold compacted bucket fallback (M4)
        return self.storage.fetch_cold_rollup(device_id, metric, start_ts_ms, end_ts_ms)
