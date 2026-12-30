// Adapted 1:1 from shared/Design/BlackHoleWorld.swift and BlackHoleView.swift.

export type V2 = [number, number];
export type V3 = [number, number, number];
export type V4 = [number, number, number, number];

export const TAU = 2 * Math.PI;

export function clamp(value: number, low = 0, high = 1): number {
  return Math.min(high, Math.max(low, value));
}

export function smooth(value: number): number {
  const x = clamp(value);
  return x * x * (3 - 2 * x);
}

export function smoothstep(from: number, to: number, value: number): number {
  return smooth((value - from) / (to - from));
}

export function dot(a: V3, b: V3): number {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

export function cross(a: V3, b: V3): V3 {
  return [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ];
}

export function rgb(hex: number): V3 {
  return [((hex >>> 16) & 255) / 255, ((hex >>> 8) & 255) / 255, (hex & 255) / 255];
}

export const BlackHoleWorld = {
  cameraDistance: 26,
  advectionCycle: 60,
  phasePeriod: 60 * 64,
  stillPhase: 412,

  orbitSpeed(distance: number): number {
    return Math.sqrt(0.5) / (distance * Math.sqrt(distance));
  },

  shift(distance: number, momentum: number): number {
    return Math.sqrt(1 - 1.5 / distance) / (1 - this.orbitSpeed(distance) * momentum);
  },
};

export const BlackHoleLook = {
  exposure: 1.7,
  turbulence: 1.35,
  glare: 0.03,
  elevation: 0.08,
  roll: -0.16,
  warmest: 5600,
  bluest: 26000,

  kelvin(blueness: number): number {
    return this.warmest * Math.pow(this.bluest / this.warmest, clamp(blueness));
  },
};

export const HoleSky = {
  width: 3.2,
  height: 2.3,
  turns: 2,
  brightness: 0.9,

  share(size: number): number {
    return 0.12 + 0.14 * clamp((size - 130) / 210);
  },
};

export type Framing = "open" | "ring";

export interface HoleCompanion {
  distance: number;
  tilt: number;
  radius: number;
  line: number;
  rests: boolean;
  done?: number;
}

export const Companion = {
  period: 14,
  stillTurn: 0.125,

  standard: {
    distance: 5,
    tilt: 0.14,
    radius: 0.22,
    line: 0.008,
    rests: true,
  } satisfies HoleCompanion,

  aroundCard: {
    distance: 6.8,
    tilt: 0.74,
    radius: 0.22,
    line: 0.008,
    rests: false,
  } satisfies HoleCompanion,

  loading(part: number): HoleCompanion {
    return {
      distance: 5.6,
      tilt: 0.52,
      radius: 0.24,
      line: 0.035,
      rests: false,
      done: clamp(part),
    };
  },

  moved(current: HoleCompanion, wanted: HoleCompanion, part: number): HoleCompanion {
    const between = (a: number, b: number) => (Math.abs(b - a) < 1e-4 ? b : a + (b - a) * part);

    return {
      distance: between(current.distance, wanted.distance),
      tilt: between(current.tilt, wanted.tilt),
      radius: between(current.radius, wanted.radius),
      line: between(current.line, wanted.line),
      rests: wanted.rests,
      done: wanted.done === undefined ? undefined : between(current.done ?? 0, wanted.done),
    };
  },

  directions(
    companion: HoleCompanion,
    turn: number,
    elevation: number,
    azimuth: number
  ): { body: V3; axis: V3 } {
    const angle = TAU * turn;
    const tilt = companion.tilt;

    const body: V3 = [
      Math.cos(angle),
      Math.sin(angle) * Math.sin(tilt),
      -Math.sin(angle) * Math.cos(tilt),
    ];

    const axis: V3 = [0, Math.cos(tilt), Math.sin(tilt)];

    const back: V3 = [
      Math.cos(elevation) * Math.sin(azimuth),
      Math.sin(elevation),
      Math.cos(elevation) * Math.cos(azimuth),
    ];

    const right: V3 = [Math.cos(azimuth), 0, -Math.sin(azimuth)];
    const up = cross(back, right);

    const seen = (v: V3): V3 => [dot(v, right), dot(v, up), dot(v, back)];

    return {
      body: seen(body),
      axis: seen(axis),
    };
  },

  light(colour: V3): V3 {
    const one = (encoded: number) => {
      const shown = Math.pow(clamp(encoded), 2.2);
      return 12.5 * (Math.sqrt((1 - shown) * (1 - shown) + 0.0992 * shown) - (1 - shown));
    };

    return [one(colour[0]), one(colour[1]), one(colour[2])];
  },
};

// -----------------------------------------------------------------------------
// DiskGas (128 x 256 RGBA8UINT deterministic procedural gas table)
// -----------------------------------------------------------------------------

const U64 = (x: bigint) => BigInt.asUintN(64, x);
const GOLD = 0x9e3779b97f4a7c15n;
const F = Math.fround;

export class DiskGas {
  static readonly around = 128;
  static readonly across = 256;
  static readonly waves = 72;

  private static cached?: Uint8Array<ArrayBuffer>;

  static table(): Uint8Array<ArrayBuffer> {
    return (this.cached ??= this.make());
  }

  static make(): Uint8Array<ArrayBuffer> {
    const around = this.around;
    const across = this.across;
    const waves = this.waves;
    const terms = waves * 2;

    let state = U64(7n * GOLD) | 1n;

    function chance(low = 0, high = 1): number {
      state = U64(state ^ (state << 13n));
      state ^= state >> 7n;
      state = U64(state ^ (state << 17n));

      return low + (Number(state >> 11n) / 2 ** 53) * (high - low);
    }

    const ranges = [
      [1, 4, 1, 5, 0],
      [2, 8, 7, 16, 0.3],
      [4, 16, 20, 40, 0.5],
      [8, 30, 48, 84, 0.5],
    ];

    const table = new Uint8Array(around * across * 4);

    ranges.forEach(([turnMin, turnMax, ringMin, ringMax, threads], ch) => {
      const down = new Float32Array(across * terms);
      const along = new Float32Array(terms * around);

      for (let wave = 0; wave < waves; wave++) {
        const ring = Math.round(chance(ringMin, ringMax));
        const turn = Math.round(chance(turnMin, turnMax)) * (chance() < 0.5 ? -1 : 1);
        const start = chance(0, TAU);

        for (let y = 0; y < across; y++) {
          const angle = (TAU * ring * y) / across + start;
          const at = (y * waves + wave) * 2;
          down[at] = Math.cos(angle);
          down[at + 1] = Math.sin(angle);
        }

        for (let x = 0; x < around; x++) {
          const angle = (TAU * turn * x) / around;
          const at = wave * 2 * around + x;
          along[at] = Math.cos(angle);
          along[at + around] = -Math.sin(angle);
        }
      }

      const scale = F(1 / Math.sqrt(waves / 2));
      const thread = F(threads);

      for (let y = 0; y < across; y++) {
        for (let x = 0; x < around; x++) {
          let sum = 0;

          for (let k = 0; k < terms; k++) {
            sum = F(sum + down[y * terms + k] * along[k * around + x]);
          }

          let value = F(sum * scale);

          value = F(
            F(value * F(1 - thread)) + F(F(F(F(1.13) - 2 * Math.abs(value)) * F(0.83)) * thread)
          );

          table[(y * around + x) * 4 + ch] = clamp(F(127.5 + F(value * 42.5)), 0, 255);
        }
      }
    });

    return table;
  }
}

// -----------------------------------------------------------------------------
// GPU uniform packing (144 bytes, 16-byte aligned)
// -----------------------------------------------------------------------------

export interface BlackHoleUniforms {
  bounds: V4;
  camera: V4;
  plasma: V4;
  effects: V4;
  quality: V4;
  body: V4;
  orbit: V4;
  colour: V4;
  sky: V4;
}

export const UNIFORM_BYTES = 144;

export const UniformOffset = {
  bounds: 0,
  camera: 16,
  plasma: 32,
  effects: 48,
  quality: 64,
  body: 80,
  orbit: 96,
  colour: 112,
  sky: 128,
} as const;

export function packUniforms(
  u: BlackHoleUniforms,
  out = new Float32Array(UNIFORM_BYTES / 4)
): Float32Array<ArrayBuffer> {
  out.set(u.bounds, 0);
  out.set(u.camera, 4);
  out.set(u.plasma, 8);
  out.set(u.effects, 12);
  out.set(u.quality, 16);
  out.set(u.body, 20);
  out.set(u.orbit, 24);
  out.set(u.colour, 28);
  out.set(u.sky, 32);

  return out;
}
