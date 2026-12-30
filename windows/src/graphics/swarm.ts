// Adapted 1:1 from shared/Design/HoleSwarm.swift.
import { BlackHoleWorld, TAU, clamp, cross, dot, smooth } from "./world";
import type { V2, V3, V4 } from "./world";

const GOLD = 0x9e3779b97f4a7c15n;
const U64 = (x: bigint) => BigInt.asUintN(64, x);

const LIFE = BlackHoleWorld.phasePeriod / 3;
const END = 6.6;

const COLUMNS = 32;
const ROWS = 20;
const PLACES = 40;
const MOST = 255;

const TILE_BYTES = COLUMNS * ROWS * PLACES;
const PIECE_BYTES = 48;

export const SWARM_BYTES = TILE_BYTES + MOST * PIECE_BYTES;

class Dice {
  private state: bigint;

  constructor(seed: number) {
    this.state = U64(BigInt(seed) * GOLD);
  }

  roll(): number {
    this.state = U64(this.state + GOLD);
    let z = this.state;
    z = U64((z ^ (z >> 30n)) * 0xbf58476d1ce4e5b9n);
    z = U64((z ^ (z >> 27n)) * 0x94d049bb133111ebn);
    return Number((z ^ (z >> 31n)) >> 11n) / 2 ** 53;
  }
}

class Star {
  age: number;
  size: number;
  oval: number;
  tilt: number;
  node: number;
  closest: number;
  mean: number;
  kelvin: number;
  brightness: number;
  spread: number;

  constructor(number: number, count: number, clock: number) {
    const own = new Dice(number);
    const lives = clock / LIFE + (number + 0.7 * own.roll()) / Math.max(count, 1);
    const life = Math.floor(lives);
    const age = lives - life;

    const dice = new Dice(1009 * (number + 1) + (((life % 3) + 3) % 3));

    const outer = 12.5 + 5 * dice.roll();
    const first = outer * Math.sqrt(outer);
    const last = END * Math.sqrt(END);
    const now = first - (first - last) * age;

    this.size = Math.pow(now, 2 / 3);

    const gone = ((Math.sqrt(0.5) * LIFE) / (first - last)) * Math.log(first / now);
    this.mean = TAU * dice.roll() + gone;

    const left = 1 - age;

    this.oval =
      Math.min(1 - 7.5 / outer, 22 / outer - 1) *
      (0.35 + 0.65 * dice.roll()) *
      Math.pow(left, 1.3);

    this.tilt = (0.12 + 0.75 * dice.roll()) * Math.pow(left, 1.2);
    this.node = TAU * dice.roll();
    this.closest = TAU * dice.roll() + (1.5 * gone) / (this.size * (1 - this.oval * this.oval));

    const warmth = dice.roll();
    const light = dice.roll();

    this.kelvin = 3600 + 7400 * warmth * warmth;
    this.brightness = 0.18 + 0.85 * light * light * light;
    this.spread = 0.003 + 0.8 * Math.pow(age, 5);
    this.age = age;
  }

  get shown(): number {
    return smooth(this.age / 0.06) * (1 - smooth((this.age - 0.86) / 0.14));
  }

  place(part: number): V3 {
    const mean = this.mean + part * this.spread;
    const size = this.size * (1 - 0.12 * part * this.age * this.age);

    let turn = mean + this.oval * Math.sin(mean);

    for (let i = 0; i < 4; i++) {
      turn -= (turn - this.oval * Math.sin(turn) - mean) / (1 - this.oval * Math.cos(turn));
    }

    const r = size * (1 - this.oval * Math.cos(turn));
    const angle =
      Math.atan2(Math.sqrt(1 - this.oval * this.oval) * Math.sin(turn), Math.cos(turn) - this.oval) +
      this.closest;

    const along: V3 = [Math.cos(this.node), 0, -Math.sin(this.node)];
    const across: V3 = [
      -Math.sin(this.node) * Math.cos(this.tilt),
      Math.sin(this.tilt),
      -Math.cos(this.node) * Math.cos(this.tilt),
    ];

    const ca = Math.cos(angle);
    const sa = Math.sin(angle);

    return [
      r * (ca * along[0] + sa * across[0]),
      r * (ca * along[1] + sa * across[1]),
      r * (ca * along[2] + sa * across[2]),
    ];
  }
}

interface Camera {
  elevation: number;
  azimuth: number;
  roll: number;
}

interface Sight {
  at: V2;
  impact: number;
  behind: number;
  shift: number;
  gathered: number;
}

interface Knot {
  part: number;
  sight: Sight;
}

export interface Piece {
  ends: V4;
  light: V4;
  place: V4;
}

function distance2(a: V2, b: V2): number {
  return Math.hypot(a[0] - b[0], a[1] - b[1]);
}

function follow(start: number, angle: number, steps = 8): V2 {
  function pull(u: V2): V2 {
    return [u[0] * (1.5 * u[0] - 1), (3 * u[0] - 1) * u[1]];
  }

  const u: V2 = [1 / BlackHoleWorld.cameraDistance, 0];
  const v: V2 = [start, 1];
  const h = angle / steps;

  for (let i = 0; i < steps; i++) {
    const a = pull(u);
    const b = pull([
      u[0] + h * (0.5 * v[0] + 0.125 * h * a[0]),
      u[1] + h * (0.5 * v[1] + 0.125 * h * a[1]),
    ]);
    const c = pull([u[0] + h * (v[0] + 0.5 * h * b[0]), u[1] + h * (v[1] + 0.5 * h * b[1])]);

    for (let j = 0; j < 2; j++) {
      u[j] += h * (v[j] + (h / 6) * (a[j] + 2 * b[j]));
      v[j] += (h / 6) * (a[j] + 4 * b[j] + c[j]);
    }
  }

  return u;
}

function sight(place: V3, camera: Camera): Sight {
  const far = BlackHoleWorld.cameraDistance;
  const inner = 1 / far;

  const se = Math.sin(camera.elevation);
  const ce = Math.cos(camera.elevation);

  const sa = Math.sin(camera.azimuth);
  const ca = Math.cos(camera.azimuth);

  const toCamera: V3 = [ce * sa, se, ce * ca];
  const right: V3 = [ca, 0, -sa];
  const up = cross(toCamera, right);

  const x = dot(place, right);
  const y = dot(place, up);
  const z = dot(place, toCamera);

  const aside = Math.max(Math.hypot(x, y), 1e-6);
  const way: V2 = [x / aside, y / aside];

  const r = Math.hypot(...place);
  const angle = Math.atan2(aside, z);

  const distance = Math.hypot(
    place[0] - far * toCamera[0],
    place[1] - far * toCamera[1],
    place[2] - far * toCamera[2]
  );

  const straight = (far * aside) / Math.max(distance, 1e-6);
  const depth = Math.max(0, -z);
  const ring = (2 * far * depth) / (far + depth);

  const guess = Math.max((straight + Math.sqrt(straight * straight + 4 * ring)) / 2, 1e-3);
  const lift = inner * inner * (1 - inner);

  let start = Math.sqrt(Math.max(1 / (guess * guess) - lift, 1e-6));

  for (let i = 0; i < 3; i++) {
    const [u, change] = follow(start, angle);
    const step = (u - 1 / r) / change;

    start = Number.isFinite(step)
      ? Math.max(start - clamp(step, -0.5 * start, 0.5 * start), 1e-4)
      : start * 0.7;
  }

  const impact = Math.min(1 / Math.sqrt(start * start + lift), 0.995 * far);
  const reach = (impact * far) / Math.sqrt(far * far - impact * impact);

  const above = se < 0 ? -1 : 1;
  const first = Math.atan2(Math.max(Math.abs(se), 1e-3), -above * ce * way[1]);

  let gathered = 1;
  if (ring > 0.01) {
    const off = Math.max(straight / Math.sqrt(ring), 0.05);
    gathered = Math.min((off * off + 2) / (2 * off * Math.sqrt(off * off + 4)) + 0.5, 3);
  }

  const near = Math.min(Math.pow(far / Math.max(distance, 1), 2), 2.5) * smooth((distance - 3) / 5);

  const sr = Math.sin(camera.roll);
  const cr = Math.cos(camera.roll);

  return {
    at: [reach * (cr * way[0] - sr * way[1]), reach * (sr * way[0] + cr * way[1])],
    impact,
    behind: smooth(((angle - first) * r) / 0.6 + 0.5),
    shift: BlackHoleWorld.shift(Math.max(r, 3), -impact * ce * way[0]),
    gathered: gathered * near,
  };
}

function knots(star: Star, camera: Camera): Knot[] {
  const knot = (part: number): Knot => ({
    part,
    sight: sight(star.place(part), camera),
  });

  const first = knot(-1);
  const last = knot(1);

  if (distance2(first.sight.at, last.sight.at) < 1.2 && star.spread < 0.12) {
    return [first, last];
  }

  let thread: Knot[] = [first, ...[-0.7, -0.35, 0, 0.35, 0.7].map(knot), last];

  for (let pass = 0; pass < 3; pass++) {
    const finer: Knot[] = [thread[0]];

    for (let i = 0; i < thread.length - 1; i++) {
      const from = thread[i];
      const to = thread[i + 1];

      if (distance2(from.sight.at, to.sight.at) > 0.9 && thread.length < 20) {
        finer.push(knot((from.part + to.part) / 2));
      }

      finer.push(to);
    }

    if (finer.length === thread.length) {
      break;
    }

    thread = finer;
  }

  let previous = thread[0].sight.at;
  const inner = thread.slice(1, -1).filter((k) => {
    if (distance2(k.sight.at, previous) <= 0.35) {
      return false;
    }
    previous = k.sight.at;
    return true;
  });

  return [
    thread[0],
    ...(inner.length ? inner : [thread[Math.floor(thread.length / 2)]]),
    thread[thread.length - 1],
  ];
}

export const HoleSwarm = {
  life: LIFE,
  columns: COLUMNS,
  rows: ROWS,
  places: PLACES,
  most: MOST,
  end: END,

  count(size: number): number {
    return Math.trunc(10 + 12 * clamp((size - 130) / 210));
  },

  pieces(clock: number, cameraVector: V4, count: number, point: number, kelvin: number): Piece[] {
    const camera: Camera = {
      elevation: clamp(Math.fround(cameraVector[0]), -1.4, 1.4),
      azimuth: Math.fround(cameraVector[1]),
      roll: Math.fround(cameraVector[2]),
    };

    const all: Piece[] = [];

    for (let number = 0; number < count; number++) {
      const star = new Star(number, count, clock);
      if (star.shown < 0.01) continue;

      const thread = knots(star, camera);
      if (all.length + thread.length - 1 > MOST) break;

      let long = 0;
      for (let i = 0; i < thread.length - 1; i++) {
        long += distance2(thread[i].sight.at, thread[i + 1].sight.at);
      }

      const wide = point * (0.62 + 0.45 * star.brightness) * (1 + 0.5 * star.age * star.age);
      const reach = Math.sqrt(wide * wide + (long * long) / 16);
      const light = (star.brightness * star.shown * (wide + 0.15 * long)) / reach;
      const becomesGas = smooth((star.age - 0.35) / 0.5);

      const ends = (knot: Knot): V2 => {
        const s = knot.sight;
        const share = thread.length > 2 ? Math.exp(-4 * knot.part * knot.part) : 1;
        const gas = kelvin * Math.pow(3 / star.size, 0.75);

        return [
          Math.fround(Math.min(light * share * Math.pow(s.shift, 3) * s.gathered, 2.5)),
          Math.fround((star.kelvin + (gas - star.kelvin) * becomesGas) * s.shift),
        ];
      };

      for (let i = 0; i < thread.length - 1; i++) {
        const from = thread[i];
        const to = thread[i + 1];
        const one = ends(from);
        const other = ends(to);
        const a = from.sight.at;
        const b = to.sight.at;

        all.push({
          ends: [Math.fround(a[0]), Math.fround(a[1]), Math.fround(b[0]), Math.fround(b[1])],
          light: [one[0], other[0], one[1], other[1]],
          place: [
            Math.fround(from.sight.behind),
            Math.fround(to.sight.behind),
            Math.fround(wide),
            thread.length > 2 ? 0 : Math.fround(reach),
          ],
        });
      }
    }

    return all;
  },

  data(pieces: Piece[], half: V2, buffer = new ArrayBuffer(SWARM_BYTES)): ArrayBuffer {
    const tiles = new Uint8Array(buffer, 0, TILE_BYTES);
    tiles.fill(0);

    const floats = new Float32Array(buffer, TILE_BYTES);
    const tileX = (2 * half[0]) / COLUMNS;
    const tileY = (2 * half[1]) / ROWS;
    const count = Math.min(pieces.length, MOST);

    for (let i = 0; i < count; i++) {
      const piece = pieces[i];

      floats.set(piece.ends, i * 12);
      floats.set(piece.light, i * 12 + 4);
      floats.set(piece.place, i * 12 + 8);

      const [x0, y0, x1, y1] = piece.ends;
      const room = 3 * piece.place[2] + 0.5;

      const left = Math.floor((Math.min(x0, x1) - room + half[0]) / tileX);
      const right = Math.floor((Math.max(x0, x1) + room + half[0]) / tileX);
      const top = Math.floor((half[1] - Math.max(y0, y1) - room) / tileY);
      const bottom = Math.floor((half[1] - Math.min(y0, y1) + room) / tileY);

      if (left >= COLUMNS || right < 0 || top >= ROWS || bottom < 0) continue;

      for (let row = Math.max(top, 0); row <= Math.min(bottom, ROWS - 1); row++) {
        for (let column = Math.max(left, 0); column <= Math.min(right, COLUMNS - 1); column++) {
          const begin = (row * COLUMNS + column) * PLACES;
          for (let place = begin; place < begin + PLACES; place++) {
            if (tiles[place] === 0) {
              tiles[place] = i + 1;
              break;
            }
          }
        }
      }
    }

    return buffer;
  },
};
