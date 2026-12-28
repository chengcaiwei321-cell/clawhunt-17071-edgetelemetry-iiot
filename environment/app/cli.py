"""Command-line entrypoint for EdgeTelemetry-IIoT benchmark and inspection."""

import argparse
import json
import math
import time
import psutil
from .ingest import TelemetryPipeline
from .replay_gen import generate_device_rules, generate_workload


def cmd_benchmark(args: argparse.Namespace) -> None:
    rules = generate_device_rules(num_devices=args.devices, seed=args.seed)
    readings = generate_workload(num_devices=args.devices, num_events=args.events, seed=args.seed)
    pipe = TelemetryPipeline(
        db_path=args.db,
        rules=rules,
        max_memory_events=args.max_mem,
        batch_size=args.batch_size,
    )
    proc = psutil.Process()
    rss_start = proc.memory_info().rss / (1024 * 1024)
    latencies = []
    t0 = time.perf_counter()
    for i in range(0, len(readings), args.batch_size):
        res = pipe.ingest_batch(readings[i : i + args.batch_size])
        latencies.append(res["batch_latency_ms"])
    elapsed = time.perf_counter() - t0
    rss_end = proc.memory_info().rss / (1024 * 1024)
    metrics = pipe.get_metrics()
    pipe.close()

    latencies.sort()
    p95 = latencies[max(0, math.ceil(0.95 * len(latencies)) - 1)] if latencies else 0.0
    out = {
        "events_submitted": len(readings),
        "elapsed_sec": round(elapsed, 4),
        "throughput_eps": round(len(readings) / max(elapsed, 1e-6), 2),
        "p95_batch_ms": round(p95, 3),
        "rss_start_mb": round(rss_start, 2),
        "rss_end_mb": round(rss_end, 2),
        "metrics": metrics,
    }
    print(json.dumps(out, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.cli", description="EdgeTelemetry-IIoT CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    bm = sub.add_parser("benchmark", help="Run synthetic IIoT workload benchmark")
    bm.add_argument("--db", required=True)
    bm.add_argument("--devices", type=int, default=200)
    bm.add_argument("--events", type=int, default=5000)
    bm.add_argument("--batch-size", type=int, default=250)
    bm.add_argument("--max-mem", type=int, default=4096)
    bm.add_argument("--seed", type=int, default=202608058)
    bm.set_defaults(func=cmd_benchmark)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
