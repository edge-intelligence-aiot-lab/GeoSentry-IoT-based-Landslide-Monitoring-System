# GeoSentry — Sensor Node

Firmware for the GeoSentry edge node: soil moisture, rain, vibration and tilt sensors on a LilyGO T-Beam, sending
LoRaWAN uplinks to the gateway in [`../lorawan-gateway`](../lorawan-gateway).

## Status

Running on the T-Beam v1.2 and tested over the air on the bench (2026-12-09), with no sensors wired yet:

- Joins ChirpStack in about 5 s and sends an uplink every 15 s (RSSI about -55 dBm, SNR about 13.5 dB, node next to
  the gateway). Uplinks arrive decoded in Firebase.
- Four uplinks were compared field by field with the `$GS1` frames printed over USB: each carried exactly the last
  reading before it was sent.
- Readings stay on a steady 1 s cadence (1001-1002 ms over 78 frames) with the IMU and SD card missing.
- Not checked on hardware yet: the tilt and acceleration fields (needs the BNO055) and the SD log.

## What it does

- **Every 1 s:** reads all sensors, sounds the buzzer on a local alarm (wet soil, tilt change over 5 degrees from
  the starting angle, or strong vibration), prints a `$GS1,...` line on USB serial and logs it to the SD card.
- **Every 15 s:** sends a 23-byte LoRaWAN uplink (AS923, OTAA) with the latest reading and a summary of the last
  15 s. The radio runs in its own task on the second CPU core, so the radio's receive windows never delay the
  sensors or the buzzer.
- Detects the radio chip (SX1276 or SX1262) at boot, and keeps its LoRaWAN join counters in flash so ChirpStack
  accepts it again after a reset.
- Keeps running if a sensor or the SD card fails, and sets a fault flag instead. A missing IMU or SD card is retried
  in the background without delaying the 1 s readings, and an IMU that drops off the bus is flagged as a fault
  rather than read as a level slope.

Message formats: [`payload.md`](payload.md).

## Hardware

- LilyGO T-Beam v1.2 (`T-BEAM-AXP2101-V1.2`: ESP32, AXP2101 power chip, 868/915 MHz LoRa radio). **Always keep
  the antenna attached when the board is powered.**
- Capacitive soil moisture sensor v1.2, MH-RD raindrop sensor, SW-420 vibration sensor, GY-BNO055 IMU, buzzer,
  optional SD card module.

### Wiring

| Sensor | T-Beam pin |
|---|---|
| Soil probe AOUT | `VP` (GPIO 36) |
| Raindrop AO | `VN` (GPIO 39) |
| SW-420 DO | 13 |
| Buzzer + | 25 (through a transistor if it draws more than about 20 mA) |
| BNO055 SDA / SCL | 21 / 22 |
| SD module SCK / MISO / MOSI / CS | 14 / 2 / 15 / 4 |
| All sensors' power | `3V3` and `GND` |

- Leave the raindrop sensor's DO pin unconnected: there is no free pin. The firmware derives "raining" from the AO
  reading (`RAIN_WET_RAW` in `node/config.h`).
- Do not connect anything to GPIO 32 or 33. They are wired to the radio.
- GPIO 2 is a boot pin. If uploading fails with the SD module attached, unplug the module while flashing.

## Build and upload

Tested with the ESP32 Arduino core 3.3.8, RadioLib 8.0.0, XPowersLib 0.3.3 and Adafruit BNO055 1.6.4.

1. Install the libraries once:
   `arduino-cli lib install RadioLib XPowersLib "Adafruit BNO055"`
2. Create the keys file: copy `node/lorawan_keys.example.h` to `node/lorawan_keys.h` and fill in the DevEUI and
   AppKey from ChirpStack (Applications > geosentry > the device > OTAA keys). `lorawan_keys.h` is in
   `.gitignore`. **Never commit it: this repository is public.**
3. From this folder, compile and upload (replace `COM6` with the board's port):
   ```
   arduino-cli compile --upload -p COM6 --fqbn esp32:esp32:t-beam --libraries libraries node
   ```
   `arduino-cli` comes with the Arduino IDE 2 (on Windows:
   `%LOCALAPPDATA%\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe`). To use the IDE's
   Upload button instead, first copy `libraries/GeoSentryFrame` into your `Documents/Arduino/libraries` folder.

## Testing

Open a serial monitor at 115200 baud and reset the board. Expected:

```
# GeoSentry node N1 pmu=1 imu=1 sd=0
# lorawan: SX1276 radio, DevEUI ..., nonces fresh
# lorawan: sending join request
# lorawan: joined, DevAddr ..., DR5
$GS1,12,12034,3120,4095,0,0,1.25,-0.50,181.20,0.10,0.00,9.80,4*5C        (every second)
# lorawan: uplink sent, fcnt 1, 15 samples, vib max 0                    (every 15 s)
```

- `pmu=1` means the power chip was found. It must switch the radio on, so nothing radio-related works without it.
- `imu=0` means the BNO055 is not detected; `sd=0` is normal without an SD module.
- The first uplink after a join usually ends with `, downlink received`: ChirpStack sends its radio settings then.
- In ChirpStack, the device's **Events** tab should show a `join`, then an `up` event every 15 s whose `object`
  matches the `$GS1` line printed just before the uplink.
- With nothing wired, the soil and rain readings jump around (floating pins), so the node reports rain and keeps
  the buzzer pin on most of the time. That stops once the sensors are connected.
- Sensor checks: dip the soil probe in water, drip water on the raindrop plate, tap the SW-420, tilt the BNO055
  more than 5 degrees. Each should change its field, and the alarms should switch the buzzer on.
- Fault checks: unplug the BNO055 while it runs (the next frame shows the IMU fault flag and no tilt alarm), then
  plug it back in (it recovers within 2 s). Insert an SD card while it runs: within 10 s it prints
  `# sd: card mounted, logging to /gs_....csv` and the SD fault flag clears.
- Type `ZERO` in the serial monitor to take the current angle as the new level.
- Press RST: it should print `nonces restored` and join again without an error in ChirpStack.

Unit tests:
- Message packing (needs `g++`): `sh tests/run.sh`.
- ChirpStack decoder, with the same byte vector (needs Node.js): `node ../lorawan-gateway/chirpstack/codec.test.js`.
