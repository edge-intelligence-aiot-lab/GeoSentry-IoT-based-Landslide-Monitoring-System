// GeoSentry edge node (LilyGO T-Beam v1.2: ESP32 + AXP2101 power chip + SX1276 or SX1262 radio).
// Reads soil moisture, rain, vibration and BNO055 tilt once per second; raises a local buzzer alarm; logs every
// frame to SD and mirrors it on USB serial. Never blocks on a failed sensor: a missing IMU is probed in well under
// a millisecond, and SD card retries run in their own low-priority task.
// A separate FreeRTOS task (core 0) joins ChirpStack over LoRaWAN (AS923, OTAA) and sends a 23-byte summary every
// UPLINK_INTERVAL_MS, so the radio's receive windows never stall the sensor loop.
//
// Libraries: RadioLib 8, XPowersLib, Adafruit BNO055 + Unified Sensor, SD/Preferences (bundled), GeoSentryFrame
// (this repo). Keys: lorawan_keys.h (private, see lorawan_keys.example.h).
// Serial commands (115200): ZERO = re-capture the slope baseline. Lines starting with '#' are status, '$' are data.

#define XPOWERS_CHIP_AXP2101
#include <XPowersLib.h>
#include <Adafruit_BNO055.h>
#include <Adafruit_Sensor.h>
#include <GeoSentryFrame.h>
#include <Preferences.h>
#include <RadioLib.h>
#include <SD.h>
#include <SPI.h>
#include <Wire.h>
#include <math.h>

#include "config.h"
#include "lorawan_keys.h"

Adafruit_BNO055 bno(55, BNO055_ADDR, &Wire);
SPIClass sdSPI(HSPI);
XPowersPMU pmu;

static volatile uint16_t vibPulses = 0;
static void IRAM_ATTR onVibration() { vibPulses = vibPulses + 1; }

static bool pmuOk = false, imuOk = false;
static volatile bool sdOk = false;   // set true only by initSd(), false only by the loop on a failed write
static uint32_t seq = 0, lastSample = 0, lastImuTry = 0, bootMs = 0;
static bool baselineSet = false;
static float baseRoll = 0, basePitch = 0;
static char logPath[24];

// ---------------------------------------------------------------------------------------------------------------
// Hand-off between the 1 s sensor loop (core 1) and the LoRaWAN task (core 0)

static portMUX_TYPE upMux = portMUX_INITIALIZER_UNLOCKED;
static GsUplink upAcc = {};          // guarded by upMux
static bool upHaveSample = false;    // guarded by upMux

static void addToUplink(const Telemetry &t, bool alarm, bool baseline) {
  portENTER_CRITICAL(&upMux);
  upAcc.last = t;
  if (t.vib > upAcc.vibMax) upAcc.vibMax = t.vib;
  uint32_t total = (uint32_t)upAcc.vibTotal + t.vib;
  upAcc.vibTotal = total > 0xFFFF ? 0xFFFF : (uint16_t)total;
  if (upAcc.samples < 255) upAcc.samples++;
  upAcc.buzzerAny = upAcc.buzzerAny || alarm;
  upAcc.baselineSet = baseline;
  upHaveSample = true;
  portEXIT_CRITICAL(&upMux);
}

// Copies the summary and starts a new interval. False if no sample arrived since the last uplink.
static bool takeUplink(GsUplink &out) {
  portENTER_CRITICAL(&upMux);
  bool ok = upHaveSample;
  if (ok) {
    out = upAcc;
    upAcc.vibMax = 0; upAcc.vibTotal = 0; upAcc.samples = 0; upAcc.buzzerAny = false;
    upHaveSample = false;
  }
  portEXIT_CRITICAL(&upMux);
  return ok;
}

// ---------------------------------------------------------------------------------------------------------------
// LoRaWAN

static PhysicalLayer *radio = nullptr;
static LoRaWANNode *lw = nullptr;
static const char *radioName = "none";
static uint8_t appKey[16] = {LW_APP_KEY};
static Preferences prefs;

// RadioLib asks us to keep its nonces across resets: ChirpStack rejects a join that reuses a DevNonce.
static void storePersistence(uint8_t *buf, size_t len) {
  if (prefs.begin("gs-lorawan", false)) {
    prefs.putBytes("persist", buf, len);
    prefs.end();
  }
}

static void restorePersistence(uint8_t *buf, size_t len) {
  memset(buf, 0, len);   // nothing saved yet -> bad signature -> RadioLib starts with fresh nonces
  if (prefs.begin("gs-lorawan", true)) {
    if (prefs.getBytesLength("persist") == len) prefs.getBytes("persist", buf, len);
    prefs.end();
  }
}

// The T-Beam v1.2 ships with either radio. Try the SX1276 first, then the SX1262 (with, then without, a TCXO).
static bool initRadio() {
  SPI.begin(LORA_SCK, LORA_MISO, LORA_MOSI, LORA_CS);
  ConfigLoRa_t cfg;
  cfg.frequency = RADIOLIB_UNIT_MEGA_FLT(923.2);   // replaced by the LoRaWAN channel plan anyway

  SX1276 *sx1276 = new SX1276(new Module(LORA_CS, LORA_DIO0, LORA_RST, LORA_DIO1));
  int16_t st = sx1276->begin(cfg);
  if (st == RADIOLIB_ERR_NONE) { radio = sx1276; radioName = "SX1276"; return true; }
  Serial.printf("# radio: no SX1276 (%d), trying SX1262\n", st);

  SX1262 *sx1262 = new SX1262(new Module(LORA_CS, LORA_DIO1, LORA_RST, LORA_BUSY));
  sx1262->tcxoVoltage = RadioLibTCXOVoltage_t::Voltage1V8;
  st = sx1262->begin(cfg);
  if (st != RADIOLIB_ERR_NONE) {
    sx1262->tcxoVoltage = RadioLibTCXOVoltage_t::VoltageNone;
    st = sx1262->begin(cfg);
  }
  if (st == RADIOLIB_ERR_NONE) {
    sx1262->setDio2AsRfSwitch(true);
    radio = sx1262; radioName = "SX1262";
    return true;
  }
  Serial.printf("# radio: no SX1262 either (%d). Check the antenna and that the AXP2101 powered ALDO2\n", st);
  return false;
}

static void joinNetwork() {
  uint32_t backoff = JOIN_RETRY_MIN_MS;
  for (;;) {
    Serial.println("# lorawan: sending join request");
    int16_t st = lw->activateOTAA();
    if (st == RADIOLIB_LORAWAN_NEW_SESSION || st == RADIOLIB_LORAWAN_SESSION_RESTORED) break;
    Serial.printf("# lorawan: join failed (%d), retrying in %lu s\n", st, (unsigned long)(backoff / 1000));
    vTaskDelay(pdMS_TO_TICKS(backoff));
    backoff = backoff * 2 > JOIN_RETRY_MAX_MS ? JOIN_RETRY_MAX_MS : backoff * 2;
  }
  lw->setADR(false);
  int16_t st = lw->setDatarate(LORAWAN_DATARATE);
  Serial.printf("# lorawan: joined, DevAddr %08lX, DR%d%s\n", (unsigned long)lw->getDevAddr(), LORAWAN_DATARATE,
                st == RADIOLIB_ERR_NONE ? "" : " (could not set data rate)");
}

static void loraTask(void *) {
  if (!initRadio()) { vTaskDelete(NULL); return; }

  lw = new LoRaWANNode(radio, &AS923);
  lw->setCallbackStorePersistence(storePersistence);
  lw->setCallbackRestorePersistence(restorePersistence);
  int16_t st = lw->beginOTAA(LW_JOIN_EUI, LW_DEV_EUI, NULL, appKey);   // NULL nwkKey = LoRaWAN 1.0.4
  if (st != RADIOLIB_ERR_NONE) {
    Serial.printf("# lorawan: bad keys (%d), check lorawan_keys.h\n", st);
    vTaskDelete(NULL);
    return;
  }
  st = lw->loadBuffers();
  Serial.printf("# lorawan: %s radio, DevEUI %016llX, nonces %s\n", radioName, (unsigned long long)LW_DEV_EUI,
                st == RADIOLIB_ERR_NONE ? "restored" : "fresh");

  for (;;) {
    joinNetwork();
    TickType_t wake = xTaskGetTickCount();
    for (;;) {
      vTaskDelayUntil(&wake, pdMS_TO_TICKS(UPLINK_INTERVAL_MS));
      GsUplink u;
      if (!takeUplink(u)) continue;   // sensor loop has not produced a sample yet
      uint8_t buf[GS_UPLINK_LEN];
      size_t n = gsPackUplink(u, buf, sizeof(buf));
      st = lw->sendReceive(buf, n, LORAWAN_FPORT);
      if (st == RADIOLIB_ERR_NETWORK_NOT_JOINED) break;   // session lost: join again
      if (st < RADIOLIB_ERR_NONE) Serial.printf("# lorawan: uplink failed (%d)\n", st);
      else Serial.printf("# lorawan: uplink sent, fcnt %lu, %u samples, vib max %u%s\n",
                         (unsigned long)lw->getFCntUp(), u.samples, u.vibMax, st > 0 ? ", downlink received" : "");
    }
  }
}

// ---------------------------------------------------------------------------------------------------------------
// Sensors

// The AXP2101 powers the radio from its ALDO2 rail; switch it on before the radio is touched.
static bool initPmu() {
  if (!pmu.begin(Wire, AXP2101_SLAVE_ADDRESS, PIN_SDA, PIN_SCL)) return false;
  pmu.setALDO2Voltage(3300);
  pmu.enableALDO2();
  delay(10);
  return true;
}

// One-byte address probe: answers in well under 1 ms whether or not a device is there.
static bool i2cPresent(uint8_t addr) {
  Wire.beginTransmission(addr);
  return Wire.endTransmission() == 0;
}

// At boot, begin() may wait up to ~850 ms for the BNO055 to finish its own power-up. Retries probe the address
// first: begin() keeps trying for that long when nothing answers, which stalled the sensor loop every IMU_RETRY_MS
// while the BNO055 was unplugged.
static bool initImu(bool atBoot) {
  imuOk = (atBoot || i2cPresent(BNO055_ADDR)) && bno.begin();
  if (imuOk) bno.setExtCrystalUse(true);
  return imuOk;
}

// Mounts the card and opens the log. Takes ~1 s when no card answers, so after boot it only runs in sdTask.
static bool initSd() {
  SD.end();   // a card that failed mid-run must be released before it can be mounted again
  bool ok = SD.begin(SD_CS, sdSPI);
  if (ok && logPath[0] == 0) {
    snprintf(logPath, sizeof(logPath), "/gs_%lu.csv", (unsigned long)(esp_random() % 100000));
    File f = SD.open(logPath, FILE_WRITE);
    if (f) { f.println("seq,ms,soil,rain,rain_d,vib,roll,pitch,yaw,ax,ay,az,flags"); f.close(); }
    else { ok = false; logPath[0] = 0; }
  }
  sdOk = ok;   // publish only once the log file is ready
  return ok;
}

// Background SD retries (core 1, priority 0): the 1 s sensor loop has priority 1, so it always preempts this task
// and never waits for a slow SD.begin(). The loop touches the card only while sdOk is true, this task only while
// it is false, so the two never use the card at the same time.
static void sdTask(void *) {
  for (;;) {
    vTaskDelay(pdMS_TO_TICKS(SD_RETRY_MS));
    if (!sdOk && initSd()) Serial.printf("# sd: card mounted, logging to %s\n", logPath);
  }
}

static uint16_t readSoil() {
  uint32_t sum = 0;
  for (int i = 0; i < SOIL_SAMPLES; i++) sum += analogRead(PIN_SOIL);
  return (uint16_t)(sum / SOIL_SAMPLES);
}

static void handleSerial() {
  static char cmd[16]; static uint8_t n = 0;
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      cmd[n] = 0; n = 0;
      if (strcmp(cmd, "ZERO") == 0) {   // re-capture baseline on the next good sample
        baselineSet = false;
        bootMs = millis() - BASELINE_DELAY_MS;
      }
    } else if (n < sizeof(cmd) - 1) cmd[n++] = c;
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_VIB, INPUT);
  pinMode(PIN_BUZZER, OUTPUT);
  digitalWrite(PIN_BUZZER, LOW);
  analogReadResolution(12);
  attachInterrupt(digitalPinToInterrupt(PIN_VIB), onVibration, VIB_ACTIVE_RISING ? RISING : FALLING);

  Wire.begin(PIN_SDA, PIN_SCL);
  Wire.setTimeOut(50);     // a hung I2C device must not freeze the loop (see 3.5.5)
  pmuOk = initPmu();       // before the radio: ALDO2 is its supply
  initImu(true);

  sdSPI.begin(SD_SCK, SD_MISO, SD_MOSI, SD_CS);
  logPath[0] = 0;
  initSd();                // one blocking try at boot is fine; later retries run in sdTask
  xTaskCreatePinnedToCore(sdTask, "sdcard", 8192, NULL, tskIDLE_PRIORITY, NULL, 1);

  bootMs = millis();
  Serial.printf("# GeoSentry node %s pmu=%d imu=%d sd=%d\n", NODE_ID, pmuOk, imuOk, sdOk);
  // Priority 0 (same as core 0's idle task) on purpose: RadioLib spin-waits up to 6 s for its Rx windows, calling
  // yield(), which only lets tasks of equal or higher priority run. At priority 1 the idle task starved and the task
  // watchdog rebooted the board mid-join; at 0 it gets its turn, and the Rx window timing stays exact.
  // (RadioLib's sleep callback is no fix: it sleeps through TxDone, so the Rx windows would open late.)
  xTaskCreatePinnedToCore(loraTask, "lorawan", 8192, NULL, tskIDLE_PRIORITY, NULL, 0);
}

void loop() {
  handleSerial();
  uint32_t now = millis();

  // Non-blocking recovery of faulted peripherals.
  if (!imuOk && now - lastImuTry >= IMU_RETRY_MS) { lastImuTry = now; initImu(false); }

  if (now - lastSample < SAMPLE_INTERVAL_MS) { delay(5); return; }
  lastSample = now;

  Telemetry t = {};
  t.seq = seq++;
  t.ms = now;
  t.soil_raw = readSoil();
  t.rain_raw = analogRead(PIN_RAIN_A);
  t.rain_d = t.rain_raw < RAIN_WET_RAW ? 1 : 0;   // MH-RD reads lower when wet; DO pin not wired
  noInterrupts(); t.vib = vibPulses; vibPulses = 0; interrupts();

  // A BNO055 that drops off the bus reads as all zeros (a level slope, so a false tilt alarm); the probe catches it.
  if (imuOk && !i2cPresent(BNO055_ADDR)) imuOk = false;
  if (imuOk) {
    imu::Vector<3> e = bno.getVector(Adafruit_BNO055::VECTOR_EULER);          // x=heading y=roll z=pitch
    imu::Vector<3> a = bno.getVector(Adafruit_BNO055::VECTOR_ACCELEROMETER);
    t.yaw = e.x(); t.roll = e.y(); t.pitch = e.z();
    t.ax = a.x(); t.ay = a.y(); t.az = a.z();
    if (!gsValid(t)) imuOk = false;   // garbage or NaN from a dying bus -> fault + retry loop
  }
  if (!imuOk) { t.roll = t.pitch = t.yaw = t.ax = t.ay = t.az = 0; t.flags |= GS_FLAG_IMU_FAULT; }

  // Slope baseline: captured once the node has settled, so TILT_WARN_DEG is a change, not an absolute angle.
  if (!baselineSet && imuOk && now - bootMs >= BASELINE_DELAY_MS) {
    baseRoll = t.roll; basePitch = t.pitch; baselineSet = true;
  }
  bool tiltAlarm = baselineSet && imuOk &&
                   (fabsf(t.roll - baseRoll) > TILT_WARN_DEG || fabsf(t.pitch - basePitch) > TILT_WARN_DEG);
  bool alarm = tiltAlarm || t.soil_raw < SOIL_WET_RAW || t.vib >= VIB_WARN_COUNT;
  digitalWrite(PIN_BUZZER, alarm ? HIGH : LOW);
  if (alarm) t.flags |= GS_FLAG_BUZZER_ON;
  if (!sdOk) t.flags |= GS_FLAG_SD_FAULT;

  addToUplink(t, alarm, baselineSet);

  char frame[200];
  size_t len = gsEncode(t, frame, sizeof(frame));
  if (!len) return;

  Serial.print(frame);

  if (sdOk) {
    File f = SD.open(logPath, FILE_APPEND);
    if (f) {
      // CSV row = frame body without '$GS1,' prefix and '*CC' suffix
      char *star = strchr(frame, '*'); *star = 0;
      f.println(frame + 5);
      f.close();
      *star = '*';
    } else sdOk = false;
  }
}
