"""Shared immutable data models for EdgeTelemetry-IIoT."""

from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class SensorReading:
    device_id: str
    seq_no: int
    ts_ms: int
    metric: str
    value: float
    quality: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "SensorReading":
        return cls(
            device_id=str(data["device_id"]),
            seq_no=int(data["seq_no"]),
            ts_ms=int(data["ts_ms"]),
            metric=str(data["metric"]),
            value=float(data["value"]),
            quality=int(data.get("quality", 0)),
        )


@dataclass(frozen=True, slots=True)
class DeviceRule:
    device_id: str
    metric: str
    warn_high: float
    crit_high: float
    recovery_high: float
    sustained_samples: int = 3


@dataclass(frozen=True, slots=True)
class AlertEvent:
    alert_id: str
    device_id: str
    metric: str
    severity: str   # "WARNING" | "CRITICAL" | "INFO"
    state: str      # "OPEN" | "RESOLVED"
    ts_ms: int
    value: float
    threshold: float
    reason: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class RollupStats:
    device_id: str
    metric: str
    window_start_ms: int
    window_end_ms: int
    count: int
    mean: float
    min_val: float
    max_val: float
    p95: float
    rate_of_change: float

    def to_dict(self) -> dict:
        return asdict(self)
