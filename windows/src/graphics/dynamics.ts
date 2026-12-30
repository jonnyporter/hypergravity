// Adapted 1:1 from shared/Design/BlackHolePace.swift and BlackHoleView.swift.
import { BlackHoleLook, BlackHoleWorld, Companion, HoleSky, TAU, clamp, rgb } from "./world";
import type { BlackHoleUniforms, Framing, HoleCompanion, V2, V3, V4 } from "./world";

export const STATES = {
  idle: { speed: 1.9, brightness: 0.96, working: false },
  opening: { speed: 2.9, brightness: 1.0, working: false },
  waiting: { speed: 2.4, brightness: 0.96, working: false },
  loading: { speed: 5.0, brightness: 1.0, working: true },
  thinking: { speed: 6.5, brightness: 1.05, working: true },
  running: { speed: 6.5, brightness: 1.05, working: true },
  streaming: { speed: 8.5, brightness: 1.1, working: true },
} as const;

export type BlackHoleState = keyof typeof STATES;

export interface Situation {
  size: number;
  isSeen: boolean;
  isInFront: boolean;
  isWorking: boolean;
  isTouched: boolean;
  isAsleep: boolean;
  isCircled: boolean;
  reducesMotion: boolean;
  savesPower: boolean;
  isHot: boolean;
}

export const BlackHolePace = {
  still: 0,
  resting: 12,
  touched: 60,
  circled: 30,

  smallest: 72,
  restsAfter: 120,
  stopsIn: 5,
  settlesIn: 2.5,
  shockwaveDuration: 0.9,

  fitting(now: Situation): number {
    if (
      !now.isSeen ||
      !now.isInFront ||
      now.size < this.smallest ||
      now.reducesMotion ||
      now.savesPower ||
      now.isHot
    ) {
      return this.still;
    }

    if (now.isTouched) {
      return this.touched;
    }

    if (now.isAsleep && !now.isWorking) {
      return this.still;
    }

    return now.isCircled ? this.circled : this.resting;
  },
};

export interface HoleOptions {
  state?: BlackHoleState;
  size: number;
  framing?: Framing;
  hasSky?: boolean;
  light?: number;
  edge?: number;
  kelvin?: number;
  diskSpeed?: number;
  companion?: HoleCompanion;
  dot?: V3;
  displayScale?: number;
  isHot?: boolean;
}

export interface MotionInput {
  drag?: V2;
  push?: number;
  stopping?: boolean;
  shockStart?: number;
}

export interface StillInput {
  seconds?: number;
  begin?: number;
  above?: number;
  staysInPlace?: boolean;
}

export function orbitTarget(drag?: V2): V2 {
  if (!drag) return [0, 0];
  return [-1.1 * Math.tanh(drag[0] / 150), 0.85 * Math.tanh(drag[1] / 150)];
}

export class ScreenPull {
  drag?: V2;
  pace = 0;
  rippleStart?: number;

  private refreshes = 0;

  move(drag?: V2, pace = 0): void {
    this.drag = drag;
    this.pace = drag ? pace : 0;
  }

  get busy(): boolean {
    return !!this.drag || this.refreshes > 0;
  }

  get push(): number {
    return Math.min(this.pace / 900, 1) * 16 + (this.refreshes > 0 ? 11 : 0);
  }

  async whileRefreshing(work: () => Promise<void>): Promise<void> {
    this.refreshes++;
    const start = performance.now();
    this.rippleStart = start / 1000;

    try {
      await work();
    } finally {
      const remaining = 450 - (performance.now() - start);
      if (remaining > 0) {
        await new Promise<void>((resolve) => {
          window.setTimeout(resolve, remaining);
        });
      }
      this.refreshes--;
    }
  }
}

export class BlackHoleDynamics {
  private speed?: number;
  private brightness = 1;
  private kelvin = BlackHoleLook.warmest;

  phase = Math.random() * BlackHoleWorld.phasePeriod;

  private clock = 0;
  private push = 0;

  private companion?: HoleCompanion;
  private turn = Companion.stillTurn;

  private orbit: V2 = [0, 0];
  private velocity: V2 = [0, 0];

  private lastTime?: number;

  still(options: HoleOptions, input: StillInput = {}): BlackHoleUniforms {
    const state = STATES[options.state ?? "idle"];

    const seconds = input.seconds ?? 0;
    const speed = options.diskSpeed ?? state.speed;

    this.speed = speed;
    this.brightness = state.brightness * (options.light ?? 1);
    this.kelvin = options.kelvin ?? BlackHoleLook.warmest;
    this.companion = options.companion;

    if (!input.staysInPlace) {
      this.turn = (Companion.stillTurn + seconds / Companion.period) % 1;
      this.phase =
        ((input.begin ?? BlackHoleWorld.stillPhase) + seconds * speed) %
        BlackHoleWorld.phasePeriod;
    }

    this.orbit = [0, input.above ?? 0];
    this.velocity = [0, 0];
    this.lastTime = undefined;

    return this.frame(options, seconds, -1);
  }

  advance(time: number, options: HoleOptions, input: MotionInput = {}): BlackHoleUniforms {
    const dt = clamp(this.lastTime === undefined ? 0 : time - this.lastTime, 0, 0.2);

    const state = STATES[options.state ?? "idle"];
    const wanted = options.diskSpeed ?? state.speed;
    const targetKelvin = options.kelvin ?? BlackHoleLook.warmest;
    const light = options.light ?? 1;

    if (this.lastTime === undefined && this.speed === undefined) {
      this.speed = wanted;
      this.brightness = state.brightness * light;
      this.kelvin = targetKelvin;
    }

    this.lastTime = time;

    const ease = 1 - Math.exp(-3.2 * dt);
    let current = this.speed ?? wanted;

    current +=
      ((input.stopping ? 0 : wanted) - current) *
      (input.stopping ? 1 - Math.exp(-1.1 * dt) : ease);

    this.speed = current;
    this.brightness += (state.brightness * light - this.brightness) * ease;

    const pace = input.stopping && wanted > 0 ? Math.min(current / wanted, 1) : 1;
    this.turn = (this.turn + (pace * dt) / Companion.period) % 1;

    if (this.companion && options.companion) {
      this.companion = Companion.moved(this.companion, options.companion, 1 - Math.exp(-2.4 * dt));
    } else {
      this.companion = options.companion;
    }

    this.kelvin += (targetKelvin - this.kelvin) * (1 - Math.exp(-9 * dt));

    const targetPush = input.push ?? 0;
    this.push +=
      (targetPush - this.push) * (1 - Math.exp(-(targetPush > this.push ? 9 : 1.5) * dt));

    this.phase = (this.phase + dt * (current + this.push)) % BlackHoleWorld.phasePeriod;
    this.clock = (this.clock + dt) % 3600;

    this.stepOrbit(orbitTarget(input.drag), input.drag !== undefined, dt);

    let shockAge = -1;
    if (input.shockStart !== undefined) {
      const age = time - input.shockStart;
      if (age >= 0 && age < BlackHolePace.shockwaveDuration) {
        shockAge = age;
      }
    }

    return this.frame(options, this.clock, shockAge);
  }

  private stepOrbit(target: V2, dragging: boolean, dt: number): void {
    const frequency = dragging ? 22 : 8.5;
    const damping = dragging ? 1 : 0.52;

    let remaining = dt;

    while (remaining > 1e-5) {
      const h = Math.min(remaining, 1 / 240);

      for (let i = 0; i < 2; i++) {
        const acceleration =
          (target[i] - this.orbit[i]) * (frequency * frequency) -
          this.velocity[i] * (2 * damping * frequency);

        this.velocity[i] += acceleration * h;
        this.orbit[i] += this.velocity[i] * h;
      }

      remaining -= h;
    }
  }

  private frame(options: HoleOptions, time: number, shockAge: number): BlackHoleUniforms {
    const framing = options.framing ?? "open";
    const open = framing === "open";
    const wide = open && !!options.hasSky;

    const size = options.size;
    const edge = options.edge ?? 1;
    const light = options.light ?? 1;

    const sway = time === 0 ? 0 : 0.012 * Math.sin((time * TAU) / 24);
    const elevation = BlackHoleLook.elevation + this.orbit[1] + sway;
    const azimuth = this.orbit[0];
    const extent = open ? 10.5 : 7.15;

    const camera: V4 = [elevation, azimuth, BlackHoleLook.roll + azimuth * 0.1, extent];
    const plasma: V4 = [
      this.phase,
      this.kelvin,
      BlackHoleLook.exposure * this.brightness,
      BlackHoleLook.turbulence,
    ];
    const effects: V4 = [
      BlackHoleLook.glare,
      shockAge,
      wide ? HoleSky.brightness * light : open ? 0.6 : 0.25,
      open ? edge - 0.3 : 2,
    ];

    let body: V4 = [0, 0, 0, 0];
    let orbit: V4 = [0, 0, 0, 0];
    let colour: V4 = [0, 0, 0, 0];
    let lit = 0;

    if (this.companion) {
      const c = this.companion;
      const directions = Companion.directions(c, c.done ?? this.turn, elevation, azimuth);

      body = [...directions.body, c.distance];
      orbit = [...directions.axis, c.radius];

      const emission = Companion.light(options.dot ?? rgb(0xff5a3c));
      colour = [...emission, options.companion?.line ?? c.line];
      lit = TAU * (c.done ?? 0);
    }

    const quality: V4 = [options.isHot || size < 180 ? 3 : 5, edge, lit, options.displayScale ?? 1];

    const sky: V4 = wide
      ? [
          HoleSky.width,
          HoleSky.height,
          (HoleSky.turns * TAU * Math.fround(this.phase)) / BlackHoleWorld.phasePeriod,
          HoleSky.share(size),
        ]
      : [0, 0, 0, 0];

    return {
      bounds: [0, 0, size * (wide ? HoleSky.width : 1), size * (wide ? HoleSky.height : 1)],
      camera,
      plasma,
      effects,
      quality,
      body,
      orbit,
      colour,
      sky,
    };
  }
}
