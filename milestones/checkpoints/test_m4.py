"""Milestone 4 Checkpoint: Hot/cold compaction, crash-safe replay & end-to-end SLA."""

import importlib.util
from pathlib import Path

_TESTS_PATH = Path(__file__).resolve().parents[2] / "tests" / "test_outputs.py"
_SPEC = importlib.util.spec_from_file_location("harbor_test_outputs", _TESTS_PATH)
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


def test_checkpoint_m4_compaction_and_crash(tmp_path: Path):
    _MOD.test_m4_compaction_and_crash_safe_recovery(tmp_path)


def test_checkpoint_m4_sla(tmp_path: Path):
    _MOD.test_end_to_end_capacity_sla_and_dynamic_freshness(tmp_path)
