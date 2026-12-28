"""Milestone 2 Checkpoint: Incremental sliding-window oracle exactness & alert semantics."""

import importlib.util
from pathlib import Path

_TESTS_PATH = Path(__file__).resolve().parents[2] / "tests" / "test_outputs.py"
_SPEC = importlib.util.spec_from_file_location("harbor_test_outputs", _TESTS_PATH)
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


def test_checkpoint_m2_alerts(tmp_path: Path):
    _MOD.test_functional_alert_semantics_and_dedup(tmp_path)


def test_checkpoint_m2_rollup(tmp_path: Path):
    _MOD.test_m2_incremental_rollup_oracle_and_speed(tmp_path)
