"""Milestone 1 Checkpoint: WAL storage, covering indexes, unique keys & SQL budget."""

import importlib.util
from pathlib import Path

_TESTS_PATH = Path(__file__).resolve().parents[2] / "tests" / "test_outputs.py"
_SPEC = importlib.util.spec_from_file_location("harbor_test_outputs", _TESTS_PATH)
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


def test_checkpoint_m1(tmp_path: Path):
    _MOD.test_m1_wal_indexes_and_sql_budget(tmp_path)
