#!/usr/bin/env python3
"""ChirpStack MQTT uplinks -> Firebase (Realtime Database or Firestore).

Run:   python bridge.py config.json
Test:  python bridge.py config.json --test
       Writes one sample uplink (device "bridge-test") to Firebase and exits.
       Needs no MQTT broker, ChirpStack or node, so it checks the Firebase side alone.
"""
import argparse
import base64
import json
import logging
import time
from datetime import datetime, timezone

log = logging.getLogger("bridge")


def decode_payload(msg, csv_fields=None):
    """Return a dict of sensor fields from a ChirpStack uplink event."""
    obj = msg.get("object")
    if isinstance(obj, dict) and obj:  # decoded by the ChirpStack codec
        return obj
    raw = msg.get("data")
    if not raw:
        return {}
    try:
        text = base64.b64decode(raw).decode("utf-8").strip()
    except Exception:
        return {"raw_hex": base64.b64decode(raw).hex()}
    try:  # JSON text payload
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    parts = [p.strip() for p in text.split(",")]  # CSV text payload, named via config
    if csv_fields and len(parts) == len(csv_fields):
        out = {}
        for k, v in zip(csv_fields, parts):
            try:
                out[k] = float(v)
            except ValueError:
                out[k] = v
        return out
    return {"text": text}


def build_record(msg, csv_fields=None):
    info = msg.get("deviceInfo", {})
    rx = (msg.get("rxInfo") or [{}])[0]
    return {
        "devEui": info.get("devEui"),
        "deviceName": info.get("deviceName"),
        "applicationName": info.get("applicationName"),
        "time": msg.get("time"),
        "received_at": int(time.time() * 1000),
        "fPort": msg.get("fPort"),
        "fCnt": msg.get("fCnt"),
        "gatewayId": rx.get("gatewayId"),
        "rssi": rx.get("rssi"),
        "snr": rx.get("snr"),
        "data": decode_payload(msg, csv_fields),
    }


class FirebaseSink:
    def __init__(self, fb):
        import firebase_admin
        from firebase_admin import credentials

        self.mode = fb.get("mode", "rtdb")  # "rtdb" or "firestore"
        cred = credentials.Certificate(fb["credentials"])
        if self.mode == "rtdb":
            from firebase_admin import db

            firebase_admin.initialize_app(cred, {"databaseURL": fb["database_url"]})
            self.db = db
            self.path = fb.get("path", "telemetry").strip("/")
        else:
            from firebase_admin import firestore

            firebase_admin.initialize_app(cred)
            self.fs = firestore.client()
            self.collection = fb.get("collection", "telemetry")

    def push(self, rec):
        dev = rec.get("devEui") or "unknown"
        if self.mode == "rtdb":
            self.db.reference(f"{self.path}/{dev}/history").push(rec)
            self.db.reference(f"{self.path}/{dev}/latest").set(rec)
        else:
            self.fs.collection(self.collection).add(rec)
            self.fs.collection(self.collection + "_latest").document(dev).set(rec)

    def push_with_retry(self, rec, tries=3):
        for attempt in range(tries):
            try:
                self.push(rec)
                return True
            except Exception as e:  # network blips on a slow link
                log.warning("firebase write failed (%s), retry %d", e, attempt + 1)
                time.sleep(2 ** attempt)
        return False


def sample_uplink():
    """A ChirpStack v4 uplink event with made-up values, clearly marked as a test."""
    return {
        "time": datetime.now(timezone.utc).isoformat(),
        "deviceInfo": {
            "applicationName": "geosentry",
            "deviceName": "bridge-test",
            "devEui": "bridge-test",
        },
        "fCnt": 0,
        "fPort": 1,
        "object": {"note": "bridge test record, not sensor data", "soil_raw": 2310, "vib": 0, "pitch": 0.0},
        "rxInfo": [{"gatewayId": "0016c001ff1e7a0d", "rssi": -60, "snr": 9.5}],
    }


def run_mqtt(cfg, sink):
    import paho.mqtt.client as mqtt

    csv_fields = cfg.get("csv_fields")

    def on_connect(client, userdata, flags, reason_code, properties=None):
        log.info("MQTT connected (%s), subscribing %s", reason_code, cfg["mqtt"]["topic"])
        client.subscribe(cfg["mqtt"]["topic"])

    def on_message(client, userdata, m):
        try:
            rec = build_record(json.loads(m.payload), csv_fields)
            if sink.push_with_retry(rec):
                log.info("uplink %s fCnt=%s -> firebase %s", rec["devEui"], rec["fCnt"], rec["data"])
            else:
                log.error("dropped uplink %s fCnt=%s", rec["devEui"], rec["fCnt"])
        except Exception:
            log.exception("bad message on %s", m.topic)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(cfg["mqtt"].get("host", "localhost"), cfg["mqtt"].get("port", 1883), 60)
    client.loop_forever(retry_first_connection=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", nargs="?", default="config.json")
    ap.add_argument("--test", action="store_true", help="write one sample record to Firebase and exit")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with open(args.config, encoding="utf-8") as f:
        cfg = json.load(f)
    sink = FirebaseSink(cfg["firebase"])

    if args.test:
        rec = build_record(sample_uplink())
        rec["test"] = True
        if not sink.push_with_retry(rec):
            raise SystemExit("TEST FAILED: could not write to Firebase")
        where = cfg["firebase"].get("path", "telemetry") if sink.mode == "rtdb" else cfg["firebase"].get("collection", "telemetry")
        print(f"TEST OK: wrote {where}/bridge-test/latest and one entry under {where}/bridge-test/history")
        return

    run_mqtt(cfg, sink)


if __name__ == "__main__":
    main()
