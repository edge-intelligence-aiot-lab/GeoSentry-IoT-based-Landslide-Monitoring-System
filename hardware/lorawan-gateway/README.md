# GeoSentry — LoRaWAN Gateway

## Overview

This directory documents the LoRaWAN gateway of the GeoSentry landslide monitoring and early warning system, and
holds the code that runs on it: the ChirpStack setup scripts, the payload codec and the MQTT-to-Firebase bridge.
The sensor node firmware is in [`../sensor-node`](../sensor-node), and the payload format shared by both is in
[`../sensor-node/payload.md`](../sensor-node/payload.md).

```
T-Beam node --LoRaWAN AS923--> RAK5146 --> packet forwarder --> ChirpStack v4 --> MQTT (Mosquitto)
                                                                                    |--> mqtt-firebase-bridge --> Firebase RTDB
                                                                                    '--> GeoSentry dashboard (Flask, port 5000)
```

## Current Status

**End-to-end path verified (2026-12-09).** Sensor node N1 joins through the RAK5146 and sends an uplink every 15 s.
On the bench the gateway hears it at about -55 to -60 dBm, SNR about 13.5 dB. ChirpStack decodes each uplink, then:

- the bridge writes it to Firebase;
- the dashboard on port 5000 shows it live and scores it with the risk model. That model is still a placeholder
  until XGBoost is trained.

## Hardware

- Raspberry Pi 4 Model B (Rev 1.5)
- RAK5146 SPI LoRa concentrator (SX1303 + SX1250), gateway EUI `0016C001FF1E7A0D`
- LoRaWAN gateway antenna
- MicroSD card

## Software (on the Pi)

| Part | Details | systemd service |
|---|---|---|
| OS | Raspberry Pi OS based on Debian 13 (trixie), 64-bit | |
| Concentrator HAL + packet forwarder | Semtech `sx1302_hal` in `~/sx1302_hal`, config `global_conf.json.sx1250.AS923.SPI`. `loragw_hal.c` is patched because the board has no temperature sensor; `reset_lgw.sh` uses `pinctrl` for the reset line | `lora-pkt-fwd` |
| Network server | ChirpStack v4.20 + ChirpStack Gateway Bridge, region `as923` (MQTT topic prefix `as923/`), web UI on port 8080 | `chirpstack`, `chirpstack-gateway-bridge` |
| Supporting services | Mosquitto (MQTT), Redis, PostgreSQL | `mosquitto`, `redis-server`, `postgresql` |
| Firebase bridge | [`mqtt-firebase-bridge/`](mqtt-firebase-bridge) in `~/mqtt-firebase-bridge` | `mqtt-firebase-bridge` |
| Dashboard | Flask app from `dashboard/` (branch `feature/dashboard`) in `~/geosentry-dashboard`, port 5000. It subscribes to ChirpStack's uplink events on Mosquitto | `geosentry-dashboard` |

Check everything at once: `systemctl is-active lora-pkt-fwd chirpstack chirpstack-gateway-bridge mosquitto mqtt-firebase-bridge geosentry-dashboard`

In the lab the Pi joins the laptop's Windows hotspot and is reached at `192.168.137.22`
(ChirpStack: `http://192.168.137.22:8080`, dashboard: `http://192.168.137.22:5000`). It auto-joins only the hotspot
(`autoconnect-priority 100`, `autoconnect-retries 0` = keep retrying) and rejoins about a minute after the hotspot
comes back. Other saved Wi-Fi networks are manual only: `sudo nmcli connection up <name>`. On the laptop, turn off
the hotspot's **Power saving**, or Windows switches the hotspot off after 5 minutes with no device connected.

## ChirpStack configuration

| Object | Name | Notes |
|---|---|---|
| Tenant | ChirpStack | default tenant |
| Gateway | `geosentry-rak5146` | EUI `0016c001ff1e7a0d`, stats every 30 s |
| Application | `geosentry` | |
| Device profile | `geosentry-node-as923` | AS923, LoRaWAN 1.0.4, RP002-1.0.4, OTAA, class A, JS codec ([`chirpstack/codec.js`](chirpstack/codec.js)), uplink interval 15 s |
| Device | `geosentry-node-n1` | LilyGO T-Beam v1.2 sensor node N1 |

The scripts in [`chirpstack/`](chirpstack) recreate all of this through the ChirpStack API. Each one checks first
and only creates what is missing, so they are safe to run again. On the Pi:

```
mkdir -p ~/chirpstack-admin && cd ~/chirpstack-admin      # copy the chirpstack/ files here
python3 -m venv venv && venv/bin/pip install -r requirements.txt

# one-time: a global API key for the scripts (keep only the "id:" and "token:" lines in the file)
sudo -u chirpstack chirpstack -c /etc/chirpstack create-api-key --name geosentry-setup > ~/.chirpstack_api_key

venv/bin/python setup.py            # checks the admin login, creates gateway, application, device profile
venv/bin/python register_node.py    # creates node N1 and its OTAA keys (~/.geosentry_node_n1.keys)
venv/bin/python update_profile.py codec.js   # installs the payload codec into the device profile
node codec.test.js                  # codec unit tests (on any machine with Node.js)
```

Change the default `admin/admin` web login before anything else. `chirpstack set-password` needs
`--password-file` when run over SSH (`--stdin` expects a keyboard):
`sudo -u chirpstack chirpstack -c /etc/chirpstack set-password --email admin --password-file <file readable by chirpstack>`.

## MQTT-to-Firebase bridge

[`mqtt-firebase-bridge/bridge.py`](mqtt-firebase-bridge/bridge.py) subscribes to
`application/+/device/+/event/up` and writes each decoded uplink to the Realtime Database under
`telemetry/<devEui>/latest` and `telemetry/<devEui>/history` (record format: `../sensor-node/payload.md` section 3).

```
cd ~/mqtt-firebase-bridge                    # bridge.py, requirements.txt, config.pi.json saved as config.json
python3 -m venv venv && venv/bin/pip install -r requirements.txt
# put the Firebase service-account key here as serviceAccount.json (chmod 600), never in the repo
venv/bin/python bridge.py config.json --test         # writes one test record and exits
sudo install -m 644 mqtt-firebase-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now mqtt-firebase-bridge
journalctl -u mqtt-firebase-bridge -f                # expect "MQTT connected (Success)"
```

## Secrets

Kept on the Pi only, readable by the `thesis` user only, and excluded by `.gitignore`. They are never committed,
because this repository is public:

| File on the Pi | What |
|---|---|
| `~/.chirpstack_admin_pw` | ChirpStack web login password for `admin` |
| `~/.chirpstack_api_key` | ChirpStack global API key used by the scripts |
| `~/.chirpstack_db_pw` | PostgreSQL password used by ChirpStack |
| `~/.geosentry_node_n1.keys` | Node N1 DevEUI, JoinEUI and AppKey |
| `~/mqtt-firebase-bridge/serviceAccount.json` | Firebase service-account key |

Backup images and the Pi's own configuration files are also stored separately.

## Development Progress

### Completed
- Prepared Raspberry Pi operating system and gateway software environment.
- Configured and tested SPI-related software.
- Conducted gateway startup and reset troubleshooting.
- Identified EXT4 filesystem errors on the Raspberry Pi SD card.
- Used Ubuntu Live USB to access gateway files.
- Created gateway and system configuration backups.
- Verified the gateway files archive.
- Resolved the SPI concentrator initialization (HAL patch for the missing temperature sensor, `pinctrl` reset).
- Installed ChirpStack v4.20 for AS923 with the gateway bridge, Mosquitto, Redis and PostgreSQL.
- Registered the gateway in ChirpStack; it reports ONLINE (2026-12-09).
- Replaced the default ChirpStack login; created the application, device profile and node N1.
- Wrote and installed the payload codec; unit tests pass.
- Deployed the MQTT-to-Firebase bridge as a service; test write verified in Firebase.
- Deployed the Flask dashboard on the Pi as a service (still on simulated data).
- Flashed the sensor node; its join and decoded uplinks reach ChirpStack and Firebase (2026-12-09).
- Fed the uplinks into the Flask dashboard over MQTT in place of its simulator (2026-12-09). Each prediction is
  stored 0.23 to 0.26 s after ChirpStack receives the uplink. Most of that is ChirpStack's 200 ms deduplication
  wait.

### Pending
- Measure end-to-end latency (target < 5 s, section 3.5.2). The node sends every 15 s, so a change can wait up to
  one uplink interval before it leaves the node.
