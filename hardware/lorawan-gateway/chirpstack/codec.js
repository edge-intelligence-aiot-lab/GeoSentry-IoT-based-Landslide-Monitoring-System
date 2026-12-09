// ChirpStack v4 payload codec for the GeoSentry node (device profile "geosentry-node-as923").
// Binary uplink layout: hardware/sensor-node/payload.md section 1b, packed by gsPackUplink() in hardware/sensor-node/libraries/GeoSentryFrame.
// Output names match the dashboard's Reading fields (dashboard/geosentry/telemetry.py).

function decodeUplink(input) {
  var b = input.bytes;
  if (input.fPort !== 1) {
    return { errors: ["unexpected fPort " + input.fPort + " (GeoSentry uses port 1)"] };
  }
  if (b.length < 23) {
    return { errors: ["payload is " + b.length + " bytes, expected 23"] };
  }
  if (b[0] !== 1) {
    return { errors: ["unknown payload version " + b[0]] };
  }
  function u16(i) { return (b[i] << 8) | b[i + 1]; }
  function s16(i) { var v = u16(i); return v & 0x8000 ? v - 0x10000 : v; }
  var f = b[21];
  return {
    data: {
      moisture_analog: u16(1),          // capacitive soil probe, raw 12-bit ADC (lower = wetter)
      raindrop_analog: u16(3),          // MH-RD, raw 12-bit ADC (lower = wetter)
      rain_digital: (f & 0x08) ? 1 : 0, // raindrop reading below RAIN_WET_RAW on the node
      vibration_state: u16(5),          // most SW-420 pulses in any 1 s sample since the last uplink
      vibration_total: u16(7),          // all pulses since the last uplink
      tilt_roll: s16(9) / 100,          // BNO055 Euler angles, degrees
      tilt_pitch: s16(11) / 100,
      yaw: u16(13) / 100,
      accel_x: s16(15) / 100,           // BNO055 accelerometer, m/s^2
      accel_y: s16(17) / 100,
      accel_z: s16(19) / 100,
      flags: f & 0x07,                  // 1 = IMU fault, 2 = buzzer sounded, 4 = SD fault (dashboard FLAG_* bits)
      imu_fault: (f & 0x01) !== 0,
      buzzer_on: (f & 0x02) !== 0,
      sd_fault: (f & 0x04) !== 0,
      baseline_set: (f & 0x10) !== 0,   // tilt alarms active (slope baseline captured)
      samples: b[22]                    // 1 s samples summarised in this uplink
    }
  };
}
