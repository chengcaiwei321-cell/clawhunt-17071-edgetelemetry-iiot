"""M1 + M4: High-throughput SQLite WAL storage with batching, covering indexes,
hot/cold tiered compaction, and transactional crash-recovery checkpoints.
"""

import json
import math
import sqlite3
import time
from pathlib import Path
from .models import AlertEvent, RollupStats, SensorReading

BUCKET_MS = 60_000


class TelemetryStorage:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.sql_statements = 0
        self._init_schema()

    def _exec(self, sql: str, params=()):
        self.sql_statements += 1
        return self.conn.execute(sql, params)

    def _execmany(self, sql: str, seq_params):
        self.sql_statements += 1
        return self.conn.executemany(sql, seq_params)

    def _init_schema(self) -> None:
        self._exec("PRAGMA journal_mode=WAL;")
        self._exec("PRAGMA synchronous=NORMAL;")
        self._exec("PRAGMA temp_store=MEMORY;")
        self._exec("PRAGMA cache_size=-32000;")
        self._exec("PRAGMA busy_timeout=5000;")

        self._exec(
            """
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                seq_no INTEGER NOT NULL,
                ts_ms INTEGER NOT NULL,
                metric TEXT NOT NULL,
                value REAL NOT NULL,
                quality INTEGER NOT NULL DEFAULT 0,
                UNIQUE(device_id, seq_no)
            );
            """
        )
        self._exec(
            """
            CREATE INDEX IF NOT EXISTS idx_readings_dev_metric_ts_val
            ON readings(device_id, metric, ts_ms, value);
            """
        )
        self._exec(
            """
            CREATE INDEX IF NOT EXISTS idx_readings_ts
            ON readings(ts_ms);
            """
        )
        self._exec(
            """
            CREATE TABLE IF NOT EXISTS alerts (
                alert_id TEXT PRIMARY KEY,
                device_id TEXT NOT NULL,
                metric TEXT NOT NULL,
                severity TEXT NOT NULL,
                state TEXT NOT NULL,
                ts_ms INTEGER NOT NULL,
                value REAL NOT NULL,
                threshold REAL NOT NULL,
                reason TEXT NOT NULL
            );
            """
        )
        self._exec(
            """
            CREATE INDEX IF NOT EXISTS idx_alerts_dev_ts
            ON alerts(device_id, ts_ms);
            """
        )
        self._exec(
            """
            CREATE TABLE IF NOT EXISTS cold_rollups (
                device_id TEXT NOT NULL,
                metric TEXT NOT NULL,
                bucket_start_ms INTEGER NOT NULL,
                bucket_end_ms INTEGER NOT NULL,
                count INTEGER NOT NULL,
                sum_val REAL NOT NULL,
                min_val REAL NOT NULL,
                max_val REAL NOT NULL,
                p95 REAL NOT NULL,
                first_ts_ms INTEGER NOT NULL,
                first_val REAL NOT NULL,
                last_ts_ms INTEGER NOT NULL,
                last_val REAL NOT NULL,
                PRIMARY KEY (device_id, metric, bucket_start_ms)
            );
            """
        )
        self._exec(
            """
            CREATE TABLE IF NOT EXISTS processed_spills (
                segment_name TEXT PRIMARY KEY,
                event_count INTEGER NOT NULL,
                processed_at_ms INTEGER NOT NULL
            );
            """
        )
        self._exec(
            """
            CREATE TABLE IF NOT EXISTS alert_checkpoints (
                device_id TEXT NOT NULL,
                metric TEXT NOT NULL,
                warn_streak INTEGER NOT NULL,
                crit_streak INTEGER NOT NULL,
                rec_streak INTEGER NOT NULL,
                active_severity TEXT,
                PRIMARY KEY (device_id, metric)
            );
            """
        )

    def find_existing_keys(self, candidates: list[SensorReading]) -> set[tuple[str, int]]:
        """Batch-check which (device_id, seq_no) keys already exist using 1 indexed SQL query."""
        if not candidates:
            return set()
        payload = json.dumps([[r.device_id, r.seq_no] for r in candidates])
        rows = self._exec(
            """
            SELECT r.device_id, r.seq_no
            FROM readings r
            JOIN json_each(?) j
              ON r.device_id = json_extract(j.value, '$[0]')
             AND r.seq_no = json_extract(j.value, '$[1]')
            """,
            (payload,),
        ).fetchall()
        return {(str(row[0]), int(row[1])) for row in rows}

    def commit_batch(
        self,
        new_readings: list[SensorReading],
        new_alerts: list[AlertEvent],
        alert_state_updates: list[tuple[str, str, int, int, int, str | None]] | None = None,
        segment_name: str | None = None,
        segment_event_count: int = 0,
    ) -> tuple[int, int]:
        """Atomically persist deduplicated readings, alerts, alert state, and spill marker."""
        inserted_readings = 0
        inserted_alerts = 0
        self._exec("BEGIN IMMEDIATE;")
        try:
            if new_readings:
                before = self.conn.total_changes
                self._execmany(
                    """
                    INSERT OR IGNORE INTO readings
                    (device_id, seq_no, ts_ms, metric, value, quality)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (r.device_id, r.seq_no, r.ts_ms, r.metric, r.value, r.quality)
                        for r in new_readings
                    ],
                )
                inserted_readings = self.conn.total_changes - before

            if new_alerts:
                before_a = self.conn.total_changes
                self._execmany(
                    """
                    INSERT OR IGNORE INTO alerts
                    (alert_id, device_id, metric, severity, state, ts_ms, value, threshold, reason)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            a.alert_id,
                            a.device_id,
                            a.metric,
                            a.severity,
                            a.state,
                            a.ts_ms,
                            a.value,
                            a.threshold,
                            a.reason,
                        )
                        for a in new_alerts
                    ],
                )
                inserted_alerts = self.conn.total_changes - before_a

            if alert_state_updates:
                self._execmany(
                    """
                    INSERT INTO alert_checkpoints
                    (device_id, metric, warn_streak, crit_streak, rec_streak, active_severity)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(device_id, metric) DO UPDATE SET
                        warn_streak = excluded.warn_streak,
                        crit_streak = excluded.crit_streak,
                        rec_streak = excluded.rec_streak,
                        active_severity = excluded.active_severity
                    """,
                    alert_state_updates,
                )

            if segment_name is not None:
                self._exec(
                    """
                    INSERT OR IGNORE INTO processed_spills
                    (segment_name, event_count, processed_at_ms)
                    VALUES (?, ?, ?)
                    """,
                    (segment_name, segment_event_count, int(time.time() * 1000)),
                )

            self._exec("COMMIT;")
        except Exception:
            self._exec("ROLLBACK;")
            raise

        return inserted_readings, inserted_alerts

    def is_segment_processed(self, segment_name: str) -> bool:
        row = self._exec(
            "SELECT 1 FROM processed_spills WHERE segment_name = ? LIMIT 1",
            (segment_name,),
        ).fetchone()
        return row is not None

    def load_alert_checkpoints(self) -> list[tuple[str, str, int, int, int, str | None]]:
        rows = self._exec(
            "SELECT device_id, metric, warn_streak, crit_streak, rec_streak, active_severity FROM alert_checkpoints"
        ).fetchall()
        return [
            (str(r[0]), str(r[1]), int(r[2]), int(r[3]), int(r[4]), r[5])
            for r in rows
        ]

    def fetch_window(
        self, device_id: str, metric: str, start_ts_ms: int, end_ts_ms: int
    ) -> list[tuple[int, float]]:
        rows = self._exec(
            """
            SELECT ts_ms, value FROM readings
            WHERE device_id = ? AND metric = ? AND ts_ms >= ? AND ts_ms <= ?
            ORDER BY ts_ms ASC, seq_no ASC
            """,
            (device_id, metric, start_ts_ms, end_ts_ms),
        ).fetchall()
        return [(int(r[0]), float(r[1])) for r in rows]

    def fetch_cold_rollup(
        self, device_id: str, metric: str, start_ts_ms: int, end_ts_ms: int
    ) -> RollupStats | None:
        rows = self._exec(
            """
            SELECT bucket_start_ms, bucket_end_ms, count, sum_val, min_val, max_val, p95,
                   first_ts_ms, first_val, last_ts_ms, last_val
            FROM cold_rollups
            WHERE device_id = ? AND metric = ?
              AND bucket_end_ms >= ? AND bucket_start_ms <= ?
            ORDER BY bucket_start_ms ASC
            """,
            (device_id, metric, start_ts_ms, end_ts_ms),
        ).fetchall()
        if not rows:
            return None

        total_count = sum(int(r["count"]) for r in rows)
        if total_count <= 0:
            return None
        total_sum = sum(float(r["sum_val"]) for r in rows)
        min_v = min(float(r["min_val"]) for r in rows)
        max_v = max(float(r["max_val"]) for r in rows)
        # Single-bucket exact p95; multi-bucket conservative upper-envelope p95
        p95_v = float(rows[0]["p95"]) if len(rows) == 1 else max(float(r["p95"]) for r in rows)
        first_ts = int(rows[0]["first_ts_ms"])
        first_val = float(rows[0]["first_val"])
        last_ts = int(rows[-1]["last_ts_ms"])
        last_val = float(rows[-1]["last_val"])
        dt_sec = (last_ts - first_ts) / 1000.0
        roc = (last_val - first_val) / dt_sec if dt_sec > 0.0 else 0.0

        return RollupStats(
            device_id=device_id,
            metric=metric,
            window_start_ms=start_ts_ms,
            window_end_ms=end_ts_ms,
            count=total_count,
            mean=round(total_sum / total_count, 6),
            min_val=round(min_v, 6),
            max_val=round(max_v, 6),
            p95=round(p95_v, 6),
            rate_of_change=round(roc, 6),
        )

    def compact(self, cutoff_ts_ms: int) -> dict:
        """Atomically compact raw readings with ts_ms < cutoff_ts_ms into 60s cold_rollups."""
        self._exec("BEGIN IMMEDIATE;")
        try:
            rows = self._exec(
                """
                SELECT device_id, metric, ts_ms, value
                FROM readings
                WHERE ts_ms < ?
                ORDER BY device_id ASC, metric ASC, ts_ms ASC, seq_no ASC
                """,
                (cutoff_ts_ms,),
            ).fetchall()

            if not rows:
                self._exec("COMMIT;")
                return {"compacted_raw_rows": 0, "cold_buckets_written": 0}

            buckets: dict[tuple[str, str, int], list[tuple[int, float]]] = {}
            for r in rows:
                dev = str(r["device_id"])
                met = str(r["metric"])
                ts = int(r["ts_ms"])
                val = float(r["value"])
                b_start = (ts // BUCKET_MS) * BUCKET_MS
                buckets.setdefault((dev, met, b_start), []).append((ts, val))

            # Merge with any previously compacted cold bucket for the same aligned key
            cold_records = []
            for (dev, met, b_start), pts in buckets.items():
                existing = self._exec(
                    """
                    SELECT count, sum_val, min_val, max_val, p95,
                           first_ts_ms, first_val, last_ts_ms, last_val
                    FROM cold_rollups
                    WHERE device_id = ? AND metric = ? AND bucket_start_ms = ?
                    """,
                    (dev, met, b_start),
                ).fetchone()

                vals = [v for _, v in pts]
                s_vals = sorted(vals)
                n_new = len(vals)
                p95_new = s_vals[max(0, min(n_new - 1, math.ceil(0.95 * n_new) - 1))]
                sum_new = sum(vals)
                min_new = s_vals[0]
                max_new = s_vals[-1]
                f_ts, f_val = pts[0]
                l_ts, l_val = pts[-1]

                if existing is not None:
                    n_tot = int(existing["count"]) + n_new
                    sum_tot = float(existing["sum_val"]) + sum_new
                    min_tot = min(float(existing["min_val"]), min_new)
                    max_tot = max(float(existing["max_val"]), max_new)
                    p95_tot = max(float(existing["p95"]), p95_new)
                    if int(existing["first_ts_ms"]) <= f_ts:
                        f_ts, f_val = int(existing["first_ts_ms"]), float(existing["first_val"])
                    if int(existing["last_ts_ms"]) >= l_ts:
                        l_ts, l_val = int(existing["last_ts_ms"]), float(existing["last_val"])
                else:
                    n_tot, sum_tot, min_tot, max_tot, p95_tot = n_new, sum_new, min_new, max_new, p95_new

                cold_records.append(
                    (
                        dev,
                        met,
                        b_start,
                        b_start + BUCKET_MS - 1,
                        n_tot,
                        sum_tot,
                        min_tot,
                        max_tot,
                        p95_tot,
                        f_ts,
                        f_val,
                        l_ts,
                        l_val,
                    )
                )

            self._execmany(
                """
                INSERT INTO cold_rollups (
                    device_id, metric, bucket_start_ms, bucket_end_ms,
                    count, sum_val, min_val, max_val, p95,
                    first_ts_ms, first_val, last_ts_ms, last_val
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id, metric, bucket_start_ms) DO UPDATE SET
                    count = excluded.count,
                    sum_val = excluded.sum_val,
                    min_val = excluded.min_val,
                    max_val = excluded.max_val,
                    p95 = excluded.p95,
                    first_ts_ms = excluded.first_ts_ms,
                    first_val = excluded.first_val,
                    last_ts_ms = excluded.last_ts_ms,
                    last_val = excluded.last_val
                """,
                cold_records,
            )

            del_cur = self._exec("DELETE FROM readings WHERE ts_ms < ?", (cutoff_ts_ms,))
            deleted_rows = del_cur.rowcount
            self._exec("COMMIT;")
            return {
                "compacted_raw_rows": deleted_rows,
                "cold_buckets_written": len(cold_records),
            }
        except Exception:
            self._exec("ROLLBACK;")
            raise

    def query_alerts(
        self,
        device_id: str | None = None,
        state: str | None = None,
        limit: int = 500,
    ) -> list[AlertEvent]:
        clauses = []
        params = []
        if device_id is not None:
            clauses.append("device_id = ?")
            params.append(device_id)
        if state is not None:
            clauses.append("state = ?")
            params.append(state)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        rows = self._exec(
            f"""
            SELECT alert_id, device_id, metric, severity, state, ts_ms, value, threshold, reason
            FROM alerts {where}
            ORDER BY ts_ms ASC, alert_id ASC
            LIMIT ?
            """,
            tuple(params),
        ).fetchall()
        return [
            AlertEvent(
                alert_id=r["alert_id"],
                device_id=r["device_id"],
                metric=r["metric"],
                severity=r["severity"],
                state=r["state"],
                ts_ms=int(r["ts_ms"]),
                value=float(r["value"]),
                threshold=float(r["threshold"]),
                reason=r["reason"],
            )
            for r in rows
        ]

    def get_counts(self) -> dict:
        raw_cnt = int(self._exec("SELECT COUNT(*) FROM readings").fetchone()[0])
        cold_cnt = int(self._exec("SELECT COUNT(*) FROM cold_rollups").fetchone()[0])
        alert_cnt = int(self._exec("SELECT COUNT(*) FROM alerts").fetchone()[0])
        jm = str(self._exec("PRAGMA journal_mode;").fetchone()[0]).lower()
        return {
            "total_rows": raw_cnt,
            "cold_rollup_rows": cold_cnt,
            "total_alerts": alert_cnt,
            "sql_statements": self.sql_statements,
            "journal_mode": jm,
        }

    def close(self) -> None:
        self.conn.close()
