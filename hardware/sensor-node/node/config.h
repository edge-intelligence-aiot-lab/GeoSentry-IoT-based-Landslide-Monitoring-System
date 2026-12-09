// GeoSentry edge node configuration for the LilyGO T-Beam v1.2 (AXP2101 power chip, 868/915 MHz radio).
// Board confirmed from photos on 2026-12-09: sticker "T-BEAM-AXP2101-V1.2", radio can "LORA32 868/915MHz".
// The radio chip (SX1276 or SX1262) is detected at boot, so both board variants work with this file.
#pragma once

#define NODE_ID "N1"

// ---- Timing ----
#define SAMPLE_INTERVAL_MS 1000     // sensors, buzzer, SD log and USB frame: once per second
#define SOIL_SAMPLES       16       // ADC averaging
#define IMU_RETRY_MS       2000     // non-blocking BNO055 re-init interval
#define SD_RETRY_MS        10000    // SD re-mount interval after a fault
#define BASELINE_DELAY_MS  5000     // settle time before slope baseline is captured (or send "ZERO")

// ---- LoRaWAN (ChirpStack on the Pi, region AS923, OTAA). Keys live in lorawan_keys.h ----
#define UPLINK_INTERVAL_MS 15000    // one radio uplink every 15 s with the latest sample + what happened since
#define LORAWAN_FPORT      1        // the ChirpStack decoder expects port 1
#define LORAWAN_DATARATE   5        // DR5 = SF7/125 kHz. Fixed (ADR off): the node and gateway share one room
#define JOIN_RETRY_MIN_MS  15000    // join retry back-off: 15 s, doubling ...
#define JOIN_RETRY_MAX_MS  300000   // ... up to 5 min

// ---- Radio pins (fixed on the T-Beam, do not wire anything else to these) ----
#define LORA_SCK   5
#define LORA_MISO  19
#define LORA_MOSI  27
#define LORA_CS    18
#define LORA_RST   23
#define LORA_DIO0  26               // SX1276 only
#define LORA_DIO1  33               // SX1276 DIO1 / SX1262 DIO1
#define LORA_BUSY  32               // SX1262 BUSY (SX1276 DIO2)

// ---- Power chip (AXP2101) and I2C ----
#define PIN_SDA    21
#define PIN_SCL    22               // AXP2101 is at 0x34 on this bus; it must switch on the radio's ALDO2 rail

// ---- Sensors (header pins). GPIO 32/33 are the radio, 34/12 the GPS, 35 the power chip's interrupt ----
#define PIN_SOIL      36            // header "VP", ADC1, input only: capacitive soil probe AOUT
#define PIN_RAIN_A    39            // header "VN", ADC1, input only: MH-RD raindrop AO
#define PIN_VIB       13            // SW-420 DO
#define VIB_ACTIVE_RISING 1         // set 0 if your module idles HIGH and pulses LOW
#define PIN_BUZZER    25            // active buzzer (+) through a transistor if it draws more than ~20 mA
#define BNO055_ADDR   0x28          // shares the I2C bus with the AXP2101 (0x34)

// The raindrop module's DO pin is not wired (no free pin): rain_d is the analog reading compared with this.
// The MH-RD reads LOWER when wetter. Calibrate in M7 (section 3.5.1).
#define RAIN_WET_RAW  3000

// ---- SD card module on a second SPI bus (HSPI). Optional: the node runs and flags SD_FAULT without it ----
// GPIO 2 is a boot pin: if uploading fails with the SD module attached, unplug the module while flashing.
#define SD_SCK   14
#define SD_MISO  2
#define SD_MOSI  15
#define SD_CS    4

// ---- Local alarm thresholds (the on-site buzzer, independent of the ML model) ----
// Capacitive probe: LOWER raw value = WETTER. Calibrate dry/wet values in M7 (section 3.5.1).
#define SOIL_WET_RAW      1500
#define TILT_WARN_DEG     5.0f      // slope change from baseline
#define VIB_WARN_COUNT    5         // pulses per interval
