"""Deterministic synthetic Industrial IoT PLC/Modbus sensor workload generator."""

import math
import random
from .models import DeviceRule, SensorReading

METRICS = ("temp_c", "vibration_mms", "pressure_bar")

_METRIC_SPECS = {
    "temp_c":        {"base": 58.0, "amp": 6.0,  "warn": 78.0, "crit": 90.0, "rec": 70.0},
    "vibration_mms": {"base": 2.4,  "amp": 0.6,  "warn": 5.0,  "crit": 7.5,  "rec": 4.0},
    "pressure_bar":  {"base": 12.0, "amp": 1.2,  "warn": 16.5, "crit": 19.5, "rec": 15.0},
}


def generate_device_rules(
    num_devices: int = 1200,
    seed: int = 202608058,
) -> dict[tuple[str, str], DeviceRule]:
    """Generate deterministic alerting rules for all simulated industrial PLC devices."""
    rng = random.Random(seed)
    rules: dict[tuple[str, str], DeviceRule] = {}
    for d in range(num_devices):
        dev_id = f"plc-{d:04d}"
        for metric in METRICS:
            sp = _METRIC_SPECS[metric]
            jitter = rng.uniform(-0.02, 0.02)
            warn = round(sp["warn"] * (1.0 + jitter), 3)
            crit = round(sp["crit"] * (1.0 + jitter), 3)
            rec = round(sp["rec"] * (1.0 + jitter), 3)
            rules[(dev_id, metric)] = DeviceRule(
                device_id=dev_id,
                metric=metric,
                warn_high=warn,
                crit_high=crit,
                recovery_high=rec,
                sustained_samples=3,
            )
    return rules


def generate_workload(
    num_devices: int = 1200,
    num_events: int = 25000,
    seed: int = 202608058,
    start_ts_ms: int = 1_766_800_000_000,
    duplicate_ratio: float = 0.03,
) -> list[SensorReading]:
    """Generate deterministic realistic telemetry with sustained anomalies, recoveries, and retries."""
    rng = random.Random(seed + 17)
    seq_by_dev: dict[str, int] = {f"plc-{d:04d}": 0 for d in range(num_devices)}
    readings: list[SensorReading] = []

    # Designate 5% of devices as anomaly-prone to trigger deterministic sustained alerts & recoveries
    hot_devices = {f"plc-{d:04d}" for d in range(max(1, num_devices // 20))}

    ts = start_ts_ms
    for idx in range(num_events):
        if idx > 0 and duplicate_ratio > 0 and rng.random() < duplicate_ratio:
            # Simulate realistic PLC Modbus retry of a recent packet
            back = rng.randint(1, min(20, len(readings)))
            readings.append(readings[-back])
            continue

        dev_idx = idx % num_devices if idx < num_devices * 2 else rng.randrange(num_devices)
        dev_id = f"plc-{dev_idx:04d}"
        metric = METRICS[(idx // max(1, num_devices)) % len(METRICS)] if dev_idx in hot_devices else rng.choice(METRICS)
        seq_by_dev[dev_id] += 1
        seq_no = seq_by_dev[dev_id]
        ts += rng.randint(5, 35)

        sp = _METRIC_SPECS[metric]
        wave = math.sin(seq_no * 0.35 + dev_idx) * sp["amp"]
        val = sp["base"] + wave + rng.gauss(0.0, sp["amp"] * 0.15)

        # Inject structured sustained thermal/vibration surge followed by cool-down recovery
        if dev_id in hot_devices:
            cycle = seq_no % 14
            if 4 <= cycle <= 7:
                val = sp["crit"] + 2.5 + (cycle - 4) * 0.8
            elif 8 <= cycle <= 10:
                val = sp["rec"] - 2.0

        readings.append(
            SensorReading(
                device_id=dev_id,
                seq_no=seq_no,
                ts_ms=ts,
                metric=metric,
                value=round(val, 4),
                quality=0,
            )
        )

    return readings
