"""Initial bottlenecked sliding-window rollup engine (Pre-M2 baseline).

Re-queries the raw SQLite table on every rollup calculation, creating O(N^2) overhead.
"""

import math
from .models import RollupStats
from .storage import TelemetryStorage


def compute_rollup_from_points(
    device_id: str,
    metric: str,
    window_start_ms: int,
    window_end_ms: int,
    points: list[tuple[int, float]],
) -> RollupStats | None:
    """Exact reference formula for nearest-rank P95 and window statistics."""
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


class RollupEngine:
    def __init__(self, storage: TelemetryStorage):
        self.storage = storage

    def query_window(
        self,
        device_id: str,
        metric: str,
        end_ts_ms: int,
        window_ms: int = 60_000,
    ) -> RollupStats | None:
        start_ts_ms = end_ts_ms - window_ms
        points = self.storage.fetch_window(device_id, metric, start_ts_ms, end_ts_ms)
        return compute_rollup_from_points(device_id, metric, start_ts_ms, end_ts_ms, points)
