"""Telemetry record, input boundary validation and the values computed from each reading (manuscript 3.3.2.1).

Field names follow the Sensor_telemetry table of the ERD (Figure 3.6). The range checks mirror gsValid() in
hardware/sensor-node/libraries/GeoSentryFrame (branch feature/lorawan-gateway), so the backend drops exactly what
the node itself treats as corrupt.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import Calibration

FLAG_IMU_FAULT = 1
FLAG_BUZZER_ON = 2
FLAG_SD_FAULT = 4

ACCEL_LIMIT = 16 * 9.81  # BNO055 +-16 g range, m/s^2
RAINFALL_LIMIT_MM = 10_000.0

# What the dashboard computes from each reading, in one fixed order shared by the database and the pages. The
# first four are the node's sensors as the gauges show them; the model's inputs are taken from these
# (model.INPUTS).
MEASURES = (
    "soil_moisture_pct",
    "rain_intensity_pct",
    "tilt_change_deg",
    "vibration_count",
    "slope_angle_deg",
    "rainfall_mm",
)


def utc_now() -> str:
    """Current time as ISO-8601 UTC with milliseconds, the format stored in every timestamp column."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class Reading:
    node_id: str
    seq: int  # node frame counter
    timestamp: str  # ISO-8601 UTC
    moisture_analog: int  # capacitive soil probe, raw 12-bit ADC (lower = wetter)
    raindrop_analog: int  # FC-37, raw 12-bit ADC (lower = wetter)
    rain_digital: int  # FC-37 comparator output, 1 = rain detected
    vibration_state: int  # SW-420 pulses in the sample interval, 0 = still
    tilt_roll: float  # BNO055 Euler angles, degrees
    tilt_pitch: float
    yaw: float
    accel_x: float  # BNO055 accelerometer, m/s^2
    accel_y: float
    accel_z: float
    flags: int = 0  # FLAG_* bits set by the node
    # Rainfall on the bed since the run started, mm. The node has no rain gauge yet, so live readings have None;
    # the simulator fills it in.
    rainfall_mm: float | None = None
    rssi: float | None = None  # LoRaWAN uplink metadata; None for simulated readings
    snr: float | None = None
    source: str = "simulated"  # "simulated" or "lorawan"; stored on every row


class InvalidReading(ValueError):
    """The reading failed the input boundary check and is dropped before inference."""


def _int_in(value: object, lo: int, hi: int) -> bool:
    return isinstance(value, int) and lo <= value <= hi


def _float_in(value: object, lo: float, hi: float) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(value) and lo <= value <= hi


def validate(r: Reading) -> None:
    checks = (
        (_int_in(r.moisture_analog, 0, 4095), "moisture_analog outside 0..4095"),
        (_int_in(r.raindrop_analog, 0, 4095), "raindrop_analog outside 0..4095"),
        (r.rain_digital in (0, 1), "rain_digital is not 0 or 1"),
        (_int_in(r.vibration_state, 0, 0xFFFF), "vibration_state outside 0..65535"),
        (_float_in(r.tilt_roll, -180, 180) and _float_in(r.tilt_pitch, -180, 180), "roll/pitch outside +-180 deg"),
        (_float_in(r.yaw, 0, 360), "yaw outside 0..360 deg"),
        (all(_float_in(a, -ACCEL_LIMIT, ACCEL_LIMIT) for a in (r.accel_x, r.accel_y, r.accel_z)), "acceleration beyond +-16 g"),
        (_int_in(r.flags, 0, 0xFF), "flags outside 0..255"),
        (r.rainfall_mm is None or _float_in(r.rainfall_mm, 0, RAINFALL_LIMIT_MM), "rainfall_mm outside 0..10000 mm"),
    )
    for ok, reason in checks:
        if not ok:
            raise InvalidReading(reason)


def angle_delta(a: float, b: float) -> float:
    """Signed difference a - b in degrees, wrapped to [-180, 180)."""
    return (a - b + 180.0) % 360.0 - 180.0


def inclination(roll: float, pitch: float) -> float:
    """Angle between the node's z axis and the vertical, degrees, from its roll and pitch.

    For yaw-first Euler angles (the BNO055's), the z axis points up by cos(roll) * cos(pitch), whichever of the
    two is applied first. With the node's box lying on the soil surface, this is the local slope angle.
    """
    up = math.cos(math.radians(roll)) * math.cos(math.radians(pitch))
    return math.degrees(math.acos(max(-1.0, min(1.0, up))))


class FeatureExtractor:
    """Turns a validated reading into the dashboard's measures (MEASURES).

    Tilt change is measured from a per-node baseline, taken from the node's first reading with a healthy IMU,
    with the firmware's buzzer rule (the larger change of roll or pitch, as compared with TILT_WARN_DEG). The slope
    angle is the node's absolute inclination. A reading with an IMU fault has neither (None), instead of a made-up
    zero.
    """

    def __init__(self, calibration: Calibration) -> None:
        self.calibration = calibration
        self._baseline: dict[str, tuple[float, float]] = {}

    def __call__(self, r: Reading) -> dict[str, float | None]:
        tilt = slope = None
        if not r.flags & FLAG_IMU_FAULT:
            roll0, pitch0 = self._baseline.setdefault(r.node_id, (r.tilt_roll, r.tilt_pitch))
            tilt = max(abs(angle_delta(r.tilt_roll, roll0)), abs(angle_delta(r.tilt_pitch, pitch0)))
            slope = inclination(r.tilt_roll, r.tilt_pitch)
        return {
            "soil_moisture_pct": self.calibration.soil_percent(r.moisture_analog),
            "rain_intensity_pct": self.calibration.rain_percent(r.raindrop_analog),
            "tilt_change_deg": tilt,
            "vibration_count": float(r.vibration_state),
            "slope_angle_deg": slope,
            "rainfall_mm": r.rainfall_mm,
        }
