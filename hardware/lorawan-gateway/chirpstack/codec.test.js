// Tests the ChirpStack codec with the same byte vector as hardware/sensor-node/tests/test_frame.cpp.
// Run: node hardware/lorawan-gateway/chirpstack/codec.test.js
const fs = require("fs");
const path = require("path");
const assert = require("assert");

const src = fs.readFileSync(path.join(__dirname, "codec.js"), "utf8");
const decodeUplink = new Function(src + "\nreturn decodeUplink;")();
const hex = (h) => Array.from(Buffer.from(h, "hex"));

let n = 0;
function check(name, fn) { fn(); n++; console.log("ok  " + name); }

check("reference vector (same bytes as the C++ test)", () => {
  const out = decodeUplink({ fPort: 1, bytes: hex("01090607080003001100e7ffd846c8000a000003d41a0f") });
  assert.deepStrictEqual(out.data, {
    moisture_analog: 2310, raindrop_analog: 1800, rain_digital: 1,
    vibration_state: 3, vibration_total: 17,
    tilt_roll: 2.31, tilt_pitch: -0.4, yaw: 181.2,
    accel_x: 0.1, accel_y: 0, accel_z: 9.8,
    flags: 2, imu_fault: false, buzzer_on: true, sd_fault: false, baseline_set: true, samples: 15,
  });
});

check("clamped extremes and fault flags", () => {
  const out = decodeUplink({ fPort: 1, bytes: hex("010fff000000000000" + "7fff" + "8000" + "0000" + "000000000000" + "03" + "00") });
  assert.strictEqual(out.data.tilt_roll, 327.67);
  assert.strictEqual(out.data.tilt_pitch, -327.68);
  assert.strictEqual(out.data.moisture_analog, 4095);
  assert.strictEqual(out.data.flags, 3);
  assert.strictEqual(out.data.imu_fault, true);
  assert.strictEqual(out.data.baseline_set, false);
});

check("wrong port, short payload and unknown version are errors, not data", () => {
  const good = hex("01090607080003001100e7ffd846c8000a000003d41a0f");
  assert.ok(decodeUplink({ fPort: 2, bytes: good }).errors);
  assert.ok(decodeUplink({ fPort: 1, bytes: good.slice(0, 22) }).errors);
  const v2 = good.slice(); v2[0] = 2;
  assert.ok(decodeUplink({ fPort: 1, bytes: v2 }).errors);
  assert.ok(!decodeUplink({ fPort: 2, bytes: good }).data);
});

console.log(n + " codec tests passed");
