"""LoRaWAN source (milestone M2): ChirpStack uplink events from MQTT -> Reading -> the pipeline.

ChirpStack on the Pi decodes each 23-byte uplink from the T-Beam with the device profile's codec
(hardware/lorawan-gateway/chirpstack/codec.js on the feature/lorawan-gateway branch) and publishes it as JSON on
application/<application id>/device/<DevEUI>/event/up. This module turns one of those events into the same
Reading the simulator produces, so validation, features, inference, SHAP and storage run unchanged.

An uplink carries the node's last 1 s reading before it was sent, plus a summary of the 15 s since the previous
uplink (hardware/sensor-node/payload.md). Its vibration_state is the most SW-420 pulses in any one 1 s sample of
those 15 s, which is the count the node's own VIB_WARN_COUNT is compared with.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable, Mapping
from datetime import datetime, timezone

import paho.mqtt.client as mqtt

from .config import Settings
from .telemetry import Reading, utc_now

log = logging.getLogger(__name__)

FPORT = 1  # LORAWAN_FPORT in the node's config.h; the codec decodes this port only

_FRACTION = re.compile(r"(\.\d{1,6})\d+")  # ChirpStack writes nanoseconds; datetime keeps microseconds
_NODE_NAME = re.compile(r"node[-_]?(\w+)$", re.IGNORECASE)  # geosentry-node-n1 -> N1


class SkippedUplink(ValueError):
    """An uplink event that holds no GeoSentry reading: another port, no decoded object or a malformed field."""


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _whole(obj: Mapping, key: str) -> int:
    """An integer field. ChirpStack's JSON writes every decoded number as a float (827.0), so whole floats pass."""
    value = obj.get(key)
    if not _is_number(value):
        raise SkippedUplink(f"{key} is missing or not a number")
    if isinstance(value, float) and not value.is_integer():
        raise SkippedUplink(f"{key} = {value} is not a whole number")
    return int(value)


def _number(obj: Mapping, key: str) -> float:
    value = obj.get(key)
    if not _is_number(value):
        raise SkippedUplink(f"{key} is missing or not a number")
    return float(value)


def _utc_iso(text: object) -> str | None:
    """ChirpStack's RFC 3339 time -> the dashboard's ISO-8601 UTC with milliseconds, or None if unreadable."""
    if not isinstance(text, str):
        return None
    try:
        t = datetime.fromisoformat(_FRACTION.sub(r"\1", text.strip().replace("Z", "+00:00"), count=1))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _node_id(info: Mapping) -> str:
    """The node's short name: the ChirpStack device tag node_id, else the end of the device name, else the DevEUI."""
    tag = (info.get("tags") or {}).get("node_id")
    if tag:
        return str(tag)
    match = _NODE_NAME.search(str(info.get("deviceName") or ""))
    if match:
        return match.group(1).upper()
    return str(info.get("devEui") or "unknown")


def _best_reception(rx_info: object) -> Mapping:
    """The gateway that heard the uplink best; ChirpStack lists every gateway that received it."""
    receptions = [r for r in rx_info if isinstance(r, Mapping)] if isinstance(rx_info, list) else []
    return max(receptions, key=lambda r: r["rssi"] if _is_number(r.get("rssi")) else float("-inf"), default={})


def reading_from_uplink(event: Mapping) -> Reading:
    """One ChirpStack 'up' event (parsed JSON) -> Reading. Raises SkippedUplink when it carries no reading."""
    if event.get("fPort") != FPORT:
        raise SkippedUplink(f"fPort {event.get('fPort')} is not the GeoSentry port {FPORT}")
    obj = event.get("object")
    if not isinstance(obj, Mapping):
        raise SkippedUplink("no decoded object: ChirpStack's codec failed or is not installed")
    rx = _best_reception(event.get("rxInfo"))
    # ChirpStack's JSON leaves out values that are exactly 0, such as the first frame counter or an SNR of 0 dB.
    rssi = rx.get("rssi")
    snr = rx.get("snr", 0.0 if rx else None)
    return Reading(
        node_id=_node_id(event.get("deviceInfo") or {}),
        seq=_whole(event, "fCnt") if "fCnt" in event else 0,
        # When the network server received the uplink. The event's own "time" is about 0.2 s later (ChirpStack
        # waits for copies from other gateways). The node took the reading at most about 1 s before sending it.
        timestamp=_utc_iso(rx.get("nsTime")) or _utc_iso(event.get("time")) or utc_now(),
        moisture_analog=_whole(obj, "moisture_analog"),
        raindrop_analog=_whole(obj, "raindrop_analog"),
        rain_digital=_whole(obj, "rain_digital"),
        vibration_state=_whole(obj, "vibration_state"),
        tilt_roll=_number(obj, "tilt_roll"),
        tilt_pitch=_number(obj, "tilt_pitch"),
        yaw=_number(obj, "yaw"),
        accel_x=_number(obj, "accel_x"),
        accel_y=_number(obj, "accel_y"),
        accel_z=_number(obj, "accel_z"),
        flags=_whole(obj, "flags"),
        rssi=float(rssi) if _is_number(rssi) else None,
        snr=float(snr) if _is_number(snr) else None,
        source="lorawan",
    )


class MqttSource:
    """Feeds the pipeline from ChirpStack's uplink events. paho-mqtt reconnects by itself after a broker restart
    or a network drop, so the dashboard can start before Mosquitto does."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.connected = False
        self.uplinks = 0  # readings passed to the pipeline
        self.skipped = 0  # events that held no usable reading
        self.last_uplink_at: str | None = None

    @property
    def broker(self) -> str:
        return f"{self.settings.mqtt_host}:{self.settings.mqtt_port}"

    def status(self) -> dict:
        return {
            "broker": self.broker,
            "topic": self.settings.mqtt_topic,
            "connected": self.connected,
            "uplinks": self.uplinks,
            "skipped": self.skipped,
            "last_uplink_at": self.last_uplink_at,
        }

    def handle(self, payload: bytes, sink: Callable[[Reading], object]) -> None:
        """Process one MQTT message body. Kept apart from the network code so the tests can call it directly."""
        try:
            event = json.loads(payload)
            if not isinstance(event, Mapping):
                raise SkippedUplink("the message is not a JSON object")
            reading = reading_from_uplink(event)
        except ValueError as exc:  # unreadable JSON (JSONDecodeError, UnicodeDecodeError) or SkippedUplink
            self.skipped += 1
            log.warning("skipped an uplink event: %s", exc)
            return
        self.uplinks += 1
        self.last_uplink_at = utc_now()
        result = sink(reading)
        if isinstance(result, Mapping):  # None: the pipeline dropped it and has logged why
            log.info(
                "uplink %s fCnt %s (RSSI %s dBm, SNR %s dB): %s %.1f %%",
                reading.node_id, reading.seq, reading.rssi, reading.snr,
                result["risk_status"], result["risk_probability"] * 100,
            )

    def run(self, sink: Callable[[Reading], object], stop: threading.Event) -> None:
        """Receive uplinks and pass them to sink until stop is set (the same contract as FlumeSimulator.run)."""
        s = self.settings
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        if s.mqtt_username:
            client.username_pw_set(s.mqtt_username, s.mqtt_password)
        client.reconnect_delay_set(min_delay=1, max_delay=30)

        def on_connect(client, userdata, flags, reason_code, properties):
            if reason_code.is_failure:
                log.error("MQTT broker %s refused the connection: %s", self.broker, reason_code)
                return
            self.connected = True
            client.subscribe(s.mqtt_topic)  # after every reconnect too: the broker does not keep the session
            log.info("MQTT connected to %s, waiting for uplinks on %s", self.broker, s.mqtt_topic)

        def on_connect_fail(client, userdata):
            log.warning("cannot reach the MQTT broker %s; retrying", self.broker)

        def on_disconnect(client, userdata, flags, reason_code, properties):
            self.connected = False
            if not stop.is_set():
                log.warning("MQTT connection to %s lost (%s); reconnecting", self.broker, reason_code)

        def on_message(client, userdata, message):
            try:
                self.handle(message.payload, sink)
            except Exception:  # one bad uplink must not stop the network thread
                log.exception("uplink on %s failed", message.topic)

        client.on_connect = on_connect
        client.on_connect_fail = on_connect_fail
        client.on_disconnect = on_disconnect
        client.on_message = on_message
        client.connect_async(s.mqtt_host, s.mqtt_port, keepalive=30)
        client.loop_start()
        try:
            stop.wait()
        finally:
            client.disconnect()
            client.loop_stop()
