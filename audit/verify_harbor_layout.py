#!/usr/bin/env python3
"""Verify Harbor task directory completeness, schema validity, and SHA-256 provenance manifest."""

import hashlib
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "audit" / "provenance_manifest.json"

REQUIRED_FILES = [
    "README.md",
    "VERIFICATION_REPORT.md",
    ".gitignore",
    ".gitattributes",
    "task.toml",
    "instruction.md",
    "LICENSE_AND_PROVENANCE.md",
    "environment/Dockerfile",
    "environment/requirements.txt",
    "environment/app/__init__.py",
    "environment/app/models.py",
    "environment/app/replay_gen.py",
    "environment/app/storage.py",
    "environment/app/rollup.py",
    "environment/app/alerts.py",
    "environment/app/ingest.py",
    "environment/app/cli.py",
    "solution/solve.sh",
    "solution/reference_app/__init__.py",
    "solution/reference_app/models.py",
    "solution/reference_app/replay_gen.py",
    "solution/reference_app/storage.py",
    "solution/reference_app/rollup.py",
    "solution/reference_app/alerts.py",
    "solution/reference_app/ingest.py",
    "solution/reference_app/cli.py",
    "tests/__init__.py",
    "tests/test.sh",
    "tests/test_outputs.py",
    "milestones/MILESTONES.md",
    "milestones/dag.json",
    "milestones/checkpoints/test_m1.py",
    "milestones/checkpoints/test_m2.py",
    "milestones/checkpoints/test_m3.py",
    "milestones/checkpoints/test_m4.py",
    "audit/verify_harbor_layout.py",
    "audit/run_mutation_test.py",
    "audit/run_anti_cheat_audit.py",
    "audit/run_model_trial.py",
]

AUDIT_ARTIFACTS = [
    "audit/mutation_report.json",
    "audit/model_trial_trace.jsonl",
    "audit/anti_cheat_audit.md",
    "audit/reference_metrics.json",
    "audit/logs/empty_fail.log",
    "audit/logs/ref_pass.log",
    "audit/logs/checkpoints.log",
]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    write_manifest = "--write" in sys.argv
    errors = []

    # Validate task.toml
    toml_path = ROOT / "task.toml"
    if not toml_path.exists():
        errors.append("Missing task.toml")
    else:
        cfg = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        if cfg.get("metadata", {}).get("task_id") != "17071":
            errors.append("task.toml metadata.task_id != '17071'")
        if not cfg.get("verifier", {}).get("command"):
            errors.append("task.toml missing verifier.command")

    # Validate milestones/dag.json
    dag_path = ROOT / "milestones" / "dag.json"
    if dag_path.exists():
        dag = json.loads(dag_path.read_text(encoding="utf-8"))
        ids = {m["id"] for m in dag.get("milestones", [])}
        if ids != {"M1", "M2", "M3", "M4"}:
            errors.append(f"Unexpected milestone IDs: {ids}")
    else:
        errors.append("Missing milestones/dag.json")

    # Validate LICENSE_AND_PROVENANCE.md clauses
    lic_path = ROOT / "LICENSE_AND_PROVENANCE.md"
    if lic_path.exists():
        lic = lic_path.read_text(encoding="utf-8")
        for clause in ("AI 模型训练", "评测", "改写加工", "100% 原创"):
            if clause not in lic:
                errors.append(f"LICENSE_AND_PROVENANCE.md missing clause: {clause}")
    else:
        errors.append("Missing LICENSE_AND_PROVENANCE.md")

    all_targets = REQUIRED_FILES + AUDIT_ARTIFACTS
    files_meta = {}
    for rel in all_targets:
        fp = ROOT / rel
        if not fp.exists() or fp.stat().st_size == 0:
            errors.append(f"Missing or empty deliverable: {rel}")
        else:
            files_meta[rel] = {"bytes": fp.stat().st_size, "sha256": sha256_file(fp)}

    if errors:
        print("HARBOR LAYOUT VERIFICATION FAILED:", json.dumps(errors, ensure_ascii=False, indent=2))
        return 1

    bundle_sha = hashlib.sha256(
        "\n".join(f"{k}:{v['sha256']}" for k, v in sorted(files_meta.items())).encode("utf-8")
    ).hexdigest()

    manifest = {
        "task_id": 17071,
        "sub_id": "#08058",
        "domain": "industrial-iot",
        "task_type": "performance-and-capacity-engineering",
        "difficulty": "hard",
        "files_count": len(files_meta),
        "bundle_sha256": bundle_sha,
        "files": files_meta,
    }

    if write_manifest:
        MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Wrote provenance_manifest.json ({len(files_meta)} files, bundle={bundle_sha[:16]}...)")
        return 0

    if not MANIFEST_PATH.exists():
        print("Missing audit/provenance_manifest.json (run with --write first)")
        return 1

    saved = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if saved.get("bundle_sha256") != bundle_sha:
        print("Manifest bundle_sha256 mismatch! Re-run with --write after intentional edits.")
        return 1

    print(json.dumps({
        "harbor_layout_valid": True,
        "task_id": 17071,
        "files_verified": len(files_meta),
        "bundle_sha256": bundle_sha,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
