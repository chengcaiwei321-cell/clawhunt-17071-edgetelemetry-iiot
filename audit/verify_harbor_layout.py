#!/usr/bin/env python3
"""Verify Harbor task directory completeness, static source SHA-256 integrity, and audit artifact verdicts.

Reproducibility Design:
  - Static source files (`STATIC_SOURCE_FILES`, 39 files) are byte-reproducible deliverables:
    their exact SHA-256 digests and `static_bundle_sha256` are strictly verified.
  - Recorded live-run evidence snapshots (`LIVE_RUN_SNAPSHOTS`, 7 files) contain live wall-clock
    timestamps, host timings, and temp paths; they are NOT claimed to be byte-reproducible across
    machines or re-runs. Instead, this verifier validates their presence, JSON/JSONL schema,
    honest `byte_reproducible: false` labeling, and pass/fail verdicts so re-running the audit
    scripts in any clean environment keeps this verifier passing cleanly.
"""

import hashlib
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "audit" / "provenance_manifest.json"

STATIC_SOURCE_FILES = [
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

LIVE_RUN_SNAPSHOTS = [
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


def validate_live_snapshots(errors: list[str]) -> dict:
    meta = {}
    for rel in LIVE_RUN_SNAPSHOTS:
        fp = ROOT / rel
        if not fp.exists() or fp.stat().st_size == 0:
            errors.append(f"Missing or empty live-run snapshot: {rel}")
            continue
        meta[rel] = {
            "bytes": fp.stat().st_size,
            "recorded_snapshot_sha256": sha256_file(fp),
            "reproducibility": "non_byte_reproducible_live_run_snapshot",
        }

    # Semantic verdict checks (reproducible regardless of timestamps/timings)
    mut_path = ROOT / "audit" / "mutation_report.json"
    if mut_path.exists():
        mut = json.loads(mut_path.read_text(encoding="utf-8"))
        if not mut.get("passed") or mut.get("kill_rate_pct", 0) < 90.0:
            errors.append("audit/mutation_report.json did not pass >=90% mutation kill threshold")

    trace_path = ROOT / "audit" / "model_trial_trace.jsonl"
    if trace_path.exists():
        lines = [ln for ln in trace_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if len(lines) < 6:
            errors.append("audit/model_trial_trace.jsonl has fewer than 6 milestone steps")
        for idx, ln in enumerate(lines, 1):
            rec = json.loads(ln)
            for req_key in ("timestamp_iso", "wait_ms", "input_tokens", "output_tokens", "code_loaded", "trial_kind"):
                if req_key not in rec:
                    errors.append(f"audit/model_trial_trace.jsonl line {idx} missing key '{req_key}'")
            if rec.get("byte_reproducible") is not False:
                errors.append(f"audit/model_trial_trace.jsonl line {idx} must explicitly set byte_reproducible=false")
            if rec.get("checkpoint_passed") is not True:
                errors.append(f"audit/model_trial_trace.jsonl line {idx} checkpoint_passed != true")

    metrics_path = ROOT / "audit" / "reference_metrics.json"
    if metrics_path.exists():
        met = json.loads(metrics_path.read_text(encoding="utf-8"))
        if not all(met.get("sla_checks", {}).values()):
            errors.append("audit/reference_metrics.json has failing SLA check(s)")
        if met.get("reproducibility", {}).get("byte_reproducible") is not False:
            errors.append("audit/reference_metrics.json must label byte_reproducible=false")

    empty_log = ROOT / "audit" / "logs" / "empty_fail.log"
    if empty_log.exists():
        txt = empty_log.read_text(encoding="utf-8")
        if "FAILED" not in txt:
            errors.append("audit/logs/empty_fail.log does not record baseline failures")

    ref_log = ROOT / "audit" / "logs" / "ref_pass.log"
    if ref_log.exists():
        txt = ref_log.read_text(encoding="utf-8")
        if "6 passed" not in txt or "FAILED" in txt:
            errors.append("audit/logs/ref_pass.log does not record clean 6 passed verdict")

    anti_md = ROOT / "audit" / "anti_cheat_audit.md"
    if anti_md.exists():
        txt = anti_md.read_text(encoding="utf-8")
        if "6/6" not in txt or "reward=0" not in txt:
            errors.append("audit/anti_cheat_audit.md does not record 6/6 reward=0 interception")

    return meta


def main() -> int:
    write_manifest = "--write" in sys.argv
    errors: list[str] = []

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

    static_meta = {}
    for rel in STATIC_SOURCE_FILES:
        fp = ROOT / rel
        if not fp.exists() or fp.stat().st_size == 0:
            errors.append(f"Missing or empty static deliverable: {rel}")
        else:
            static_meta[rel] = {"bytes": fp.stat().st_size, "sha256": sha256_file(fp)}

    live_meta = validate_live_snapshots(errors)

    if errors:
        print("HARBOR LAYOUT VERIFICATION FAILED:", json.dumps(errors, ensure_ascii=False, indent=2))
        return 1

    static_bundle_sha = hashlib.sha256(
        "\n".join(f"{k}:{v['sha256']}" for k, v in sorted(static_meta.items())).encode("utf-8")
    ).hexdigest()

    manifest = {
        "task_id": 17071,
        "sub_id": "#08058",
        "domain": "industrial-iot",
        "task_type": "performance-and-capacity-engineering",
        "difficulty": "hard",
        "static_files_count": len(static_meta),
        "static_bundle_sha256": static_bundle_sha,
        "live_snapshots_count": len(live_meta),
        "reproducibility_policy": {
            "static_source_files": "strict_byte_sha256_verified",
            "recorded_live_run_snapshots": "non_byte_reproducible_live_run_verdict_and_schema_verified",
        },
        "static_source_files": static_meta,
        "recorded_live_run_snapshots": live_meta,
    }

    if write_manifest:
        MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            f"Wrote provenance_manifest.json ({len(static_meta)} static files [bundle={static_bundle_sha[:16]}...], "
            f"{len(live_meta)} live-run snapshots)"
        )
        return 0

    if not MANIFEST_PATH.exists():
        print("Missing audit/provenance_manifest.json (run with --write first)")
        return 1

    saved = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if saved.get("static_bundle_sha256") != static_bundle_sha:
        print("Static source static_bundle_sha256 mismatch! Re-run with --write after intentional source edits.")
        return 1

    print(json.dumps({
        "harbor_layout_valid": True,
        "task_id": 17071,
        "static_files_verified": len(static_meta),
        "static_bundle_sha256": static_bundle_sha,
        "live_run_snapshots_verified": len(live_meta),
        "live_snapshots_byte_reproducible": False,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
