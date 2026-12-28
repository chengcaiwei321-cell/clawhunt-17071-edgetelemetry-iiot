#!/usr/bin/env python3
"""Mutation Testing Suite (15 Industrial-IoT Domain Mutants) for Task #17071.

Injects each mutant into an isolated copy of solution/reference_app/, runs tests/test_outputs.py,
and asserts >= 90% mutation kill score. Saves full results to audit/mutation_report.json.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REF_APP = ROOT / "solution" / "reference_app"
TESTS_FILE = ROOT / "tests" / "test_outputs.py"
REPORT_PATH = ROOT / "audit" / "mutation_report.json"

MUTANTS = [
    (
        "MUT-01",
        "storage.py",
        "Revert SQLite journal_mode from WAL back to DELETE",
        'self._exec("PRAGMA journal_mode=WAL;")',
        'self._exec("PRAGMA journal_mode=DELETE;")',
    ),
    (
        "MUT-02",
        "storage.py",
        "Drop DB-level UNIQUE(device_id, seq_no) constraint",
        "                quality INTEGER NOT NULL DEFAULT 0,\n                UNIQUE(device_id, seq_no)",
        "                quality INTEGER NOT NULL DEFAULT 0",
    ),
    (
        "MUT-03",
        "storage.py",
        "Remove covering composite index idx_readings_dev_metric_ts_val",
        "CREATE INDEX IF NOT EXISTS idx_readings_dev_metric_ts_val\n            ON readings(device_id, metric, ts_ms, value);",
        "SELECT 1;",
    ),
    (
        "MUT-04",
        "storage.py",
        "Replace batched executemany with per-row INSERT execute loop",
        """                self._execmany(
                    \"\"\"
                    INSERT OR IGNORE INTO readings
                    (device_id, seq_no, ts_ms, metric, value, quality)
                    VALUES (?, ?, ?, ?, ?, ?)
                    \"\"\",
                    [
                        (r.device_id, r.seq_no, r.ts_ms, r.metric, r.value, r.quality)
                        for r in new_readings
                    ],
                )""",
        """                for r in new_readings:
                    self._exec(
                        "INSERT OR IGNORE INTO readings (device_id, seq_no, ts_ms, metric, value, quality) VALUES (?, ?, ?, ?, ?, ?)",
                        (r.device_id, r.seq_no, r.ts_ms, r.metric, r.value, r.quality),
                    )""",
    ),
    (
        "MUT-05",
        "storage.py",
        "Skip deleting compacted raw rows in compact()",
        'del_cur = self._exec("DELETE FROM readings WHERE ts_ms < ?", (cutoff_ts_ms,))\n            deleted_rows = del_cur.rowcount',
        'deleted_rows = 0',
    ),
    (
        "MUT-06",
        "storage.py",
        "Break cold_rollups historical lookup (always return None)",
        "    def fetch_cold_rollup(\n        self, device_id: str, metric: str, start_ts_ms: int, end_ts_ms: int\n    ) -> RollupStats | None:\n        rows = self._exec(",
        "    def fetch_cold_rollup(\n        self, device_id: str, metric: str, start_ts_ms: int, end_ts_ms: int\n    ) -> RollupStats | None:\n        return None\n        rows = self._exec(",
    ),
    (
        "MUT-07",
        "rollup.py",
        "Off-by-one boundary error on window inclusion (strict > instead of >=)",
        "pts = [(ts, val) for ts, _, val in buf.points if start_ts_ms <= ts <= end_ts_ms]",
        "pts = [(ts, val) for ts, _, val in buf.points if start_ts_ms < ts < end_ts_ms]",
    ),
    (
        "MUT-08",
        "rollup.py",
        "Corrupt P95 percentile calculation (use median 0.50 instead of 0.95)",
        "p95_idx = max(0, min(n - 1, math.ceil(0.95 * n) - 1))",
        "p95_idx = max(0, min(n - 1, math.ceil(0.50 * n) - 1))",
    ),
    (
        "MUT-09",
        "rollup.py",
        "Disable incremental hot cache fast-path (force DB fallback every query)",
        "if buf is not None and buf.points and start_ts_ms > buf.evicted_floor_ms:",
        "if False and buf is not None and buf.points and start_ts_ms > buf.evicted_floor_ms:",
    ),
    (
        "MUT-10",
        "alerts.py",
        "Break sustained warning breach count (trigger on 1 sample instead of sustained_samples)",
        "elif self._warn_streak.get(key, 0) >= rule.sustained_samples and active is None:",
        "elif self._warn_streak.get(key, 0) >= 1 and active is None:",
    ),
    (
        "MUT-11",
        "alerts.py",
        "Disable immediate critical spike rule (1.25x -> 9.99x)",
        "if (val >= rule.crit_high * 1.25 or self._crit_streak.get(key, 0) >= rule.sustained_samples) and active != \"CRITICAL\":",
        "if (val >= rule.crit_high * 9.99 or self._crit_streak.get(key, 0) >= rule.sustained_samples) and active != \"CRITICAL\":",
    ),
    (
        "MUT-12",
        "alerts.py",
        "Break 2-sample hysteresis recovery (resolve immediately on 1 sample)",
        "elif active is not None and self._rec_streak.get(key, 0) >= 2:",
        "elif active is not None and self._rec_streak.get(key, 0) >= 1:",
    ),
    (
        "MUT-13",
        "ingest.py",
        "Disable disk spillover backpressure under burst exceeding max_memory_events",
        "if len(mem_queue) < self.max_memory_events and not spill_paths and not spill_buf:",
        "if True:",
    ),
    (
        "MUT-14",
        "ingest.py",
        "Skip DB existing-key deduplication check before feeding alert/rollup engines",
        "existing_keys = self.storage.find_existing_keys(candidates)",
        "existing_keys = set()",
    ),
    (
        "MUT-15",
        "ingest.py",
        "Disable crash recovery segment replay in recover_from_crash()",
        "        segments = sorted(self.spillover_dir.glob(\"spill_*.jsonl\"))",
        "        segments = []",
    ),
]


def run_one_mutant(mut_id: str, rel_file: str, desc: str, target: str, replacement: str) -> dict:
    with tempfile.TemporaryDirectory(prefix=f"iiot_{mut_id}_") as tmp:
        tmp_path = Path(tmp)
        app_dst = tmp_path / "app"
        shutil.copytree(REF_APP, app_dst)
        fpath = app_dst / rel_file
        src = fpath.read_text(encoding="utf-8")
        if target not in src:
            raise RuntimeError(f"{mut_id}: target snippet not found in {rel_file}")
        fpath.write_text(src.replace(target, replacement, 1), encoding="utf-8")

        env = os.environ.copy()
        env["PYTHONPATH"] = str(tmp_path)
        t0 = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", str(TESTS_FILE), "-q", "--tb=line"],
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        killed = proc.returncode != 0
        failed_tests = re.findall(r"FAILED\s+\S+::(\w+)", proc.stdout + "\n" + proc.stderr)
        return {
            "id": mut_id,
            "file": rel_file,
            "description": desc,
            "killed": killed,
            "exit_code": proc.returncode,
            "elapsed_ms": elapsed_ms,
            "failed_tests": sorted(set(failed_tests)),
        }


def main() -> int:
    results = []
    for m in MUTANTS:
        r = run_one_mutant(*m)
        results.append(r)
        status = "KILLED" if r["killed"] else "SURVIVED"
        print(f"  [{status:8s}] {r['id']} ({r['file']}): {r['description']} -> failed={r['failed_tests']} ({r['elapsed_ms']}ms)")

    total = len(results)
    killed = sum(1 for r in results if r["killed"])
    kill_rate = round((killed / total) * 100.0, 2) if total else 0.0
    report = {
        "task_id": 17071,
        "reproducibility": {
            "run_type": "live_mutation_test_snapshot",
            "byte_reproducible": False,
            "verdict_reproducible": True,
            "note": "elapsed_ms varies by host hardware; mutant kill/survive verdicts and failed_tests are deterministic on clean runs.",
        },
        "total_mutants": total,
        "killed": killed,
        "survived": total - killed,
        "kill_rate_pct": kill_rate,
        "threshold_pct": 90.0,
        "passed": kill_rate >= 90.0,
        "mutants": results,
    }
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"total": total, "killed": killed, "kill_rate_pct": kill_rate, "passed": report["passed"]}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
