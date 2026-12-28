"""M2 + M4: Alert engine preserving exact semantics with crash-recovery state hydration."""

from .models import AlertEvent, DeviceRule, SensorReading
from .storage import TelemetryStorage


class AlertEngine:
    def __init__(self, rules: dict[tuple[str, str], DeviceRule]):
        self.rules = rules
        self._warn_streak: dict[tuple[str, str], int] = {}
        self._crit_streak: dict[tuple[str, str], int] = {}
        self._rec_streak: dict[tuple[str, str], int] = {}
        self._active_severity: dict[tuple[str, str], str] = {}
        self._dirty_keys: set[tuple[str, str]] = set()

    def hydrate(self, storage: TelemetryStorage) -> None:
        for dev, met, ws, cs, rs, active in storage.load_alert_checkpoints():
            key = (dev, met)
            self._warn_streak[key] = ws
            self._crit_streak[key] = cs
            self._rec_streak[key] = rs
            if active:
                self._active_severity[key] = active

    def pop_dirty_checkpoints(self) -> list[tuple[str, str, int, int, int, str | None]]:
        if not self._dirty_keys:
            return []
        updates = [
            (
                dev,
                met,
                self._warn_streak.get((dev, met), 0),
                self._crit_streak.get((dev, met), 0),
                self._rec_streak.get((dev, met), 0),
                self._active_severity.get((dev, met)),
            )
            for (dev, met) in self._dirty_keys
        ]
        self._dirty_keys.clear()
        return updates

    def evaluate(self, reading: SensorReading) -> list[AlertEvent]:
        key = (reading.device_id, reading.metric)
        rule = self.rules.get(key)
        if rule is None:
            return []

        val = reading.value
        emitted: list[AlertEvent] = []
        active = self._active_severity.get(key)
        self._dirty_keys.add(key)

        if val >= rule.crit_high:
            self._crit_streak[key] = self._crit_streak.get(key, 0) + 1
            self._warn_streak[key] = self._warn_streak.get(key, 0) + 1
            self._rec_streak[key] = 0
        elif val >= rule.warn_high:
            self._crit_streak[key] = 0
            self._warn_streak[key] = self._warn_streak.get(key, 0) + 1
            self._rec_streak[key] = 0
        elif val <= rule.recovery_high:
            self._crit_streak[key] = 0
            self._warn_streak[key] = 0
            self._rec_streak[key] = self._rec_streak.get(key, 0) + 1
        else:
            self._crit_streak[key] = 0
            self._warn_streak[key] = 0
            self._rec_streak[key] = 0

        if (val >= rule.crit_high * 1.25 or self._crit_streak.get(key, 0) >= rule.sustained_samples) and active != "CRITICAL":
            reason = "immediate_spike" if val >= rule.crit_high * 1.25 else f"sustained_crit_{rule.sustained_samples}"
            alert = AlertEvent(
                alert_id=f"{reading.device_id}:{reading.metric}:CRITICAL:{reading.seq_no}",
                device_id=reading.device_id,
                metric=reading.metric,
                severity="CRITICAL",
                state="OPEN",
                ts_ms=reading.ts_ms,
                value=val,
                threshold=rule.crit_high,
                reason=reason,
            )
            self._active_severity[key] = "CRITICAL"
            emitted.append(alert)
        elif self._warn_streak.get(key, 0) >= rule.sustained_samples and active is None:
            alert = AlertEvent(
                alert_id=f"{reading.device_id}:{reading.metric}:WARNING:{reading.seq_no}",
                device_id=reading.device_id,
                metric=reading.metric,
                severity="WARNING",
                state="OPEN",
                ts_ms=reading.ts_ms,
                value=val,
                threshold=rule.warn_high,
                reason=f"sustained_warn_{rule.sustained_samples}",
            )
            self._active_severity[key] = "WARNING"
            emitted.append(alert)
        elif active is not None and self._rec_streak.get(key, 0) >= 2:
            alert = AlertEvent(
                alert_id=f"{reading.device_id}:{reading.metric}:RESOLVED:{reading.seq_no}",
                device_id=reading.device_id,
                metric=reading.metric,
                severity="INFO",
                state="RESOLVED",
                ts_ms=reading.ts_ms,
                value=val,
                threshold=rule.recovery_high,
                reason="hysteresis_recovery_2",
            )
            self._active_severity.pop(key, None)
            emitted.append(alert)

        return emitted
