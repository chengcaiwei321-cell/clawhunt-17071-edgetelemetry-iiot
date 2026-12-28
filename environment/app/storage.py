"""Initial bottlenecked SQLite storage layer (Pre-M1 baseline).

Intentional baseline bottlenecks (representing legacy unoptimized IIoT code):
- Uses rollback journal mode (DELETE) + synchronous=FULL.
- Performs an unindexed SELECT before every single INSERT to check duplicates.
- Commits each row individually without batching or covering composite indexes.
- Does not implement hot/cold compaction.
"""

import sqlite3
from pathlib import Path
from .models import AlertEvent, SensorReading


class TelemetryStorage:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.sql_statements = 0
        self._init_schema()

    def _exec(self, sql: str, params=()):
        self.sql_statements += 1
        return self.conn.execute(sql, params)

    def _init_schema(self) -> None:
        self._exec("PRAGMA journal_mode=DELETE;")
        self._exec("PRAGMA synchronous=FULL;")
        self._exec(
            """
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT NOT NULL,
                seq_no INTEGER NOT NULL,
                ts_ms INTEGER NOT NULL,
                metric TEXT NOT NULL,
                value REAL NOT NULL,
                quality INTEGER NOT NULL DEFAULT 0
            );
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
        self.conn.commit()

    def insert_reading(self, reading: SensorReading) -> bool:
        """Insert a single reading; returns True if inserted, False if duplicate."""
        # Bottleneck: unindexed full-table scan per row!
        row = self._exec(
            "SELECT 1 FROM readings WHERE device_id = ? AND seq_no = ? LIMIT 1",
            (reading.device_id, reading.seq_no),
        ).fetchone()
        if row is not None:
            return False

        self._exec(
            """
            INSERT INTO readings (device_id, seq_no, ts_ms, metric, value, quality)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                reading.device_id,
                reading.seq_no,
                reading.ts_ms,
                reading.metric,
                reading.value,
                reading.quality,
            ),
        )
        # Bottleneck: synchronous fsync commit per single row!
        self.conn.commit()
        return True

    def insert_alert(self, alert: AlertEvent) -> bool:
        cur = self._exec(
            """
            INSERT OR IGNORE INTO alerts
            (alert_id, device_id, metric, severity, state, ts_ms, value, threshold, reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                alert.alert_id,
                alert.device_id,
                alert.metric,
                alert.severity,
                alert.state,
                alert.ts_ms,
                alert.value,
                alert.threshold,
                alert.reason,
            ),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def fetch_window(
        self, device_id: str, metric: str, start_ts_ms: int, end_ts_ms: int
    ) -> list[tuple[int, float]]:
        # Bottleneck: unindexed full scan over readings table
        rows = self._exec(
            """
            SELECT ts_ms, value FROM readings
            WHERE device_id = ? AND metric = ? AND ts_ms >= ? AND ts_ms <= ?
            ORDER BY ts_ms ASC, seq_no ASC
            """,
            (device_id, metric, start_ts_ms, end_ts_ms),
        ).fetchall()
        return [(int(r["ts_ms"]), float(r["value"])) for r in rows]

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
        alert_cnt = int(self._exec("SELECT COUNT(*) FROM alerts").fetchone()[0])
        jm = str(self._exec("PRAGMA journal_mode;").fetchone()[0]).lower()
        return {
            "total_rows": raw_cnt,
            "cold_rollup_rows": 0,
            "total_alerts": alert_cnt,
            "sql_statements": self.sql_statements,
            "journal_mode": jm,
        }

    def close(self) -> None:
        self.conn.close()
