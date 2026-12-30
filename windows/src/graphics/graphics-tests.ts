import { BlackHoleWorld, Companion, DiskGas, UNIFORM_BYTES, packUniforms } from "./world";
import { BlackHoleDynamics, BlackHolePace } from "./dynamics";
import { HoleSwarm, SWARM_BYTES } from "./swarm";
import { HolePhotograph, NightPhotographPalette } from "./photograph";

function expect(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(message);
  }
}

function close(a: number, b: number, tolerance = 1e-9): boolean {
  return Math.abs(a - b) <= tolerance;
}

export function runGraphicsTests(): void {
  // World constants.
  expect(BlackHoleWorld.cameraDistance === 26, "Camera distance changed");
  expect(BlackHoleWorld.phasePeriod === 3840, "Phase period changed");

  // Relativistic shift at the innermost stable orbit.
  const sideways = 3 / Math.sqrt(1 - 1 / 3);
  expect(close(BlackHoleWorld.shift(3, sideways), Math.sqrt(2)), "Approaching Doppler shift mismatch");
  expect(
    close(BlackHoleWorld.shift(3, -sideways), Math.sqrt(2) / 3),
    "Receding Doppler shift mismatch"
  );

  // Gas statistics.
  const gas = DiskGas.table();
  expect(gas.byteLength === 128 * 256 * 4, "Gas texture size mismatch");

  for (let c = 0; c < 4; c++) {
    let sum = 0;
    let squares = 0;
    for (let i = c; i < gas.length; i += 4) {
      const value = (gas[i] - 127.5) / 42.5;
      sum += value;
      squares += value * value;
    }
    const samples = gas.length / 4;
    const mean = sum / samples;
    const width = Math.sqrt(squares / samples - mean * mean);

    expect(Math.abs(mean) < 0.2, `Gas channel ${c} mean out of range (${mean})`);
    expect(width > 0.65 && width < 1.15, `Gas channel ${c} deviation out of range (${width})`);
  }

  // Companion direction.
  const quarter = Companion.directions(Companion.standard, 0.25, 0.08, 0).body;
  expect(quarter[2] < -0.9 && quarter[1] > 0, "Companion should pass behind first");

  // Uniform layout.
  const dynamics = new BlackHoleDynamics();
  const frame = dynamics.still({
    size: 260,
    state: "opening",
    hasSky: false,
  });

  const packed = packUniforms(frame);
  expect(packed.byteLength === UNIFORM_BYTES, "Uniform size mismatch");
  expect(close(packed[4], 0.08, 1e-6), "Camera elevation offset mismatch");
  expect(close(packed[6], -0.16, 1e-6), "Camera roll offset mismatch");
  expect(packed[8] === 412, "Still phase mismatch");
  expect(packed[9] === 5600, "Kelvin offset mismatch");
  expect(packed[16] === 5, "Layer count mismatch");

  // Swarm data and period.
  expect(SWARM_BYTES === 37840, "Swarm allocation mismatch");
  const pieces = HoleSwarm.pieces(412, frame.camera, HoleSwarm.count(260), 10.5 / 130, 5600);
  expect(pieces.length > 0 && pieces.length <= HoleSwarm.most, "Invalid swarm piece count");

  const buffer = HoleSwarm.data(pieces, [10.5 * 3.2, 10.5 * 2.3]);
  expect(buffer.byteLength === SWARM_BYTES, "Invalid swarm buffer size");

  // Photograph.
  const middle = HolePhotograph.light(0, 0);
  const bottom = HolePhotograph.light(0, 1);
  const top = HolePhotograph.light(0, -1);

  expect(bottom > 0.9 && bottom <= 1.001, "Photograph lower ring mismatch");
  expect(top > 0.25 && top < 0.6 * bottom, "Photograph upper ring mismatch");
  expect(middle < 0.4 * bottom, "Photograph center is too bright");
  expect(HolePhotograph.light(3.3, 0) < 0.01, "Photograph outer light is too bright");

  const nightRest = HolePhotograph.rest(NightPhotographPalette);
  expect(close(nightRest, 0.06719970703125, 1e-5), `Night photograph contrast mismatch (${nightRest})`);

  const departure = HolePhotograph.departure(2.8, 120, 260, true);
  expect(
    departure.finished && close(departure.liveOpacity, 0) && close(departure.photoOpacity, 1),
    "Departure should have settled"
  );

  // Pace.
  const resting = BlackHolePace.fitting({
    size: 260,
    isSeen: true,
    isInFront: true,
    isWorking: false,
    isTouched: false,
    isAsleep: false,
    isCircled: false,
    reducesMotion: false,
    savesPower: false,
    isHot: false,
  });
  expect(resting === 12, "Resting cadence mismatch");

  console.info(
    `Hypergravity graphics CPU checks passed: gas=128x256x4, pieces=${pieces.length}, nightRest=${nightRest}`
  );
}
