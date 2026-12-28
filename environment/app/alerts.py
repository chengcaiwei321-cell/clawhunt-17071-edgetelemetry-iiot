"""Industrial anomaly alert engine defining exact baseline alert semantics."""

from .models import AlertEvent, DeviceRule, SensorReading


class AlertEngine:
    """Tracks per-(device_id, metric) breach streaks, hysteresis recovery, and deduplicated IDs."""

    def __init__(self, rules: dict[tuple[str, str], DeviceRule]):
        self.rules = rules
        self._warn_streak: dict[tuple[str, str], int] = {}
        self._crit_streak: dict[tuple[str, str], int] = {}
        self._rec_streak: dict[tuple[str, str], int] = {}
        self._active_severity: dict[tuple[str, str], str] = {}

    def evaluate(self, reading: SensorReading) -> list[AlertEvent]:
        key = (reading.device_id, reading.metric)
        rule = self.rules.get(key)
        if rule is None:
            return []

        val = reading.value
        emitted: list[AlertEvent] = []
        active = self._active_severity.get(key)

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
            # Hysteresis deadband between recovery_high and warn_high
            self._crit_streak[key] = 0
            self._warn_streak[key] = 0
            self._rec_streak[key] = 0

        # Immediate critical spike (>= 1.25x crit_high) OR sustained critical breach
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
