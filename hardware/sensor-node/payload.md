# Telemetry contract

How one sensor reading travels: node (USB serial + SD log, and a LoRaWAN uplink) -> RAK5146 gateway -> ChirpStack
(decoded by the payload codec) -> MQTT -> the Firebase bridge on the Pi.

## 1. USB serial / SD log frame (node)

Once per second the node prints one ASCII line on USB serial (115200 baud) and appends the same values to its SD
log. Newline terminated, XOR checksum over everything between `$` and `*`. Status lines start with `#` instead.

```
$GS1,<seq>,<ms>,<soil>,<rain>,<rain_d>,<vib>,<roll>,<pitch>,<yaw>,<ax>,<ay>,<az>,<flags>*<CC>\n
```

| Field | Type | Meaning |
|-------|------|---------|
| seq | uint32 | frame counter since boot |
| ms | uint32 | node `millis()` |
| soil | 0-4095 | raw 12-bit ADC, capacitive probe (lower = wetter) |
| rain | 0-4095 | raw 12-bit ADC, MH-RD raindrop sensor (lower = wetter) |
| rain_d | 0/1 | 1 when `rain` is below `RAIN_WET_RAW` (computed on the node; the sensor's DO pin is not wired) |
| vib | 0-65535 | SW-420 pulse count in the last 1 s |
| roll, pitch, yaw | deg | BNO055 Euler, 2 decimals |
| ax, ay, az | m/s^2 | BNO055 accelerometer, 2 decimals |
| flags | bitmask | 1 = IMU fault, 2 = buzzer on, 4 = SD fault |
| CC | 2 hex | XOR checksum |

`gsDecode()` and `gsValid()` reject frames that fail the checksum or the range check.

## 2. LoRaWAN uplink (node -> RAK5146 -> ChirpStack)

LoRaWAN 1.0.4 OTAA on AS923, fPort 1, every 15 s (`UPLINK_INTERVAL_MS`), fixed DR5. 23 bytes, big-endian, packed by
`gsPackUplink()` and decoded by `hardware/lorawan-gateway/chirpstack/codec.js` (installed in the ChirpStack device
profile). One uplink carries the latest 1 s sample plus what happened since the previous uplink. The sequence number
is the LoRaWAN frame counter (`fCnt`), so it is not in the payload. Decoded names match the dashboard's `Reading`
fields (`dashboard/geosentry/telemetry.py`).

| Bytes | Type | Decoded field | Meaning |
|-------|------|---------------|---------|
| 0 | uint8 | | payload version, 1 |
| 1-2 | uint16 | `moisture_analog` | soil probe raw ADC, latest sample (lower = wetter) |
| 3-4 | uint16 | `raindrop_analog` | MH-RD raw ADC, latest sample (lower = wetter) |
| 5-6 | uint16 | `vibration_state` | most SW-420 pulses in any 1 s sample since the last uplink |
| 7-8 | uint16 | `vibration_total` | all pulses since the last uplink (saturates) |
| 9-10 | int16 | `tilt_roll` | degrees x 100 |
| 11-12 | int16 | `tilt_pitch` | degrees x 100 |
| 13-14 | uint16 | `yaw` | degrees x 100 |
| 15-20 | 3 x int16 | `accel_x/y/z` | m/s^2 x 100 |
| 21 | bitmask | `flags`, ... | 0x01 IMU fault, 0x02 buzzer sounded since last uplink, 0x04 SD fault (`flags` = these 3 bits), 0x08 `rain_digital`, 0x10 `baseline_set` |
| 22 | uint8 | `samples` | 1 s samples in this uplink |

Reference vector (in both `hardware/sensor-node/tests/test_frame.cpp` and
`hardware/lorawan-gateway/chirpstack/codec.test.js`):
`01090607080003001100e7ffd846c8000a000003d41a0f` -> soil 2310, rain 1800, vib 3/17, roll 2.31, pitch -0.4,
yaw 181.2, accel 0.1/0/9.8, buzzer + rain + baseline flags, 15 samples.

## 3. Firebase Realtime Database record (bridge on the Pi -> RTDB)

`hardware/lorawan-gateway/mqtt-firebase-bridge/bridge.py` subscribes to ChirpStack's
`application/+/device/+/event/up` and, for each uplink, writes the record below twice:
`telemetry/<devEui>/latest` (overwritten) and `telemetry/<devEui>/history/<push id>` (appended).

```json
{"devEui": "0011223344556677", "deviceName": "geosentry-node-n1", "applicationName": "geosentry",
 "time": "2026-12-09T05:10:12.345678+00:00", "received_at": 1796793012400,
 "fPort": 1, "fCnt": 12, "gatewayId": "0016c001ff1e7a0d", "rssi": -42, "snr": 9.8,
 "data": {"moisture_analog": 2310, "raindrop_analog": 1800, "rain_digital": 1, "vibration_state": 3,
          "vibration_total": 17, "tilt_roll": 2.31, "tilt_pitch": -0.4, "yaw": 181.2,
          "accel_x": 0.1, "accel_y": 0, "accel_z": 9.8, "flags": 2, "imu_fault": false, "buzzer_on": true,
          "sd_fault": false, "baseline_set": true, "samples": 15}}
```

`time` is when ChirpStack received the uplink; `received_at` is the bridge's clock (ms since epoch) when it wrote
the record, so the two give the ChirpStack-to-Firebase part of the end-to-end latency (section 3.5.2). `rssi` and
`snr` come from the first gateway that heard the uplink. `data` is exactly the codec's output.
