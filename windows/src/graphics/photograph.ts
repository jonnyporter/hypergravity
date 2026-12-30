// Adapted 1:1 from shared/Design/HolePhotograph.swift.
import { TAU, clamp, rgb, smooth, smoothstep } from "./world";
import type { V3, V4 } from "./world";

export interface PhotographPalette {
  background: V3;
  dim: V3;
  kelvin: number;
}

export const NightPhotographPalette: PhotographPalette = {
  background: rgb(0x0a0a0e),
  dim: rgb(0x87858f),
  kelvin: 5600,
};

function luminance(colour: V3): number {
  const open = (v: number) => (v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4));

  return 0.2126 * open(colour[0]) + 0.7152 * open(colour[1]) + 0.0722 * open(colour[2]);
}

function contrast(a: V3, b: V3): number {
  const x = luminance(a);
  const y = luminance(b);
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

export function glowing(kelvin: number): V3 {
  const m = 1000 / clamp(kelvin, 1500, 40000);

  const cool: V3 = [
    1,
    1.7143 + m * (-5.7617 + m * (7.8102 - 4.031 * m)),
    m > 0.5
      ? 0
      : 3.7418 + m * (-28.6968 + m * (88.6715 + m * (-128.875 + 72.9024 * m))),
  ];

  const hot: V3 = [0.3361 + m * (-0.1097 + 28.3711 * m), 0.47 + m * (1.1028 + 15.1459 * m), 1];

  const selected = m > 0.15375 ? cool : hot;
  return [clamp(selected[0]), clamp(selected[1]), clamp(selected[2])];
}

function sum(lights: V4[], x: number, y: number): number {
  let result = 0;
  for (const [lx, ly, width, strength] of lights) {
    const dx = x - lx;
    const dy = y - ly;
    result += strength * Math.exp(-(dx * dx + dy * dy) / (2 * width * width));
  }
  return result;
}

function makeLights(): V4[] {
  const around = [0.5, 0.72, 0.86, 1.0, 0.78, 0.86, 0.64, 0.43, 0.33, 0.29, 0.3, 0.36];

  const all: V4[] = around.map((strength, i) => {
    const a = (i * Math.PI) / 6;
    return [Math.cos(a), Math.sin(a), 0.4, strength];
  });

  all.push(
    [-1.75, -1.5, 0.58, 0.13],
    [1.8, 1.55, 0.6, 0.11],
    [-0.5, 2.2, 0.55, 0.05],
    [-2.1, -0.1, 0.5, 0.06]
  );

  let most = 0;
  for (let i = 0; i * 0.02 < TAU; i++) {
    const a = i * 0.02;
    most = Math.max(most, sum(all, Math.cos(a), Math.sin(a)));
  }

  return all.map(([x, y, width, strength]) => [x, y, width, strength / most]);
}

const LIGHTS = makeLights();

export const HolePhotograph = {
  above: ((90 - 17) * Math.PI) / 180,
  settles: 2.8,
  beam: 0.4,
  side: 6.8,
  pixels: 384,
  alone: 0.75,

  lights: LIGHTS,

  light(x: number, y: number): number {
    return sum(LIGHTS, x, y);
  },

  color(light: number, kelvin: number): V3 {
    const l = clamp(light);
    const heat = 0.37 + 0.45 * l;
    const glow = glowing(kelvin * heat);
    const amount = Math.pow(l, 2.2) * 2.4;

    const gas: V3 = [glow[0] * amount, glow[1] * amount, glow[2] * amount];
    const gray = gas[0] * 0.35 + gas[1] * 0.45 + gas[2] * 0.2;

    function channel(value: number): number {
      const mixed = value * 0.95 + gray * 0.05;
      const film = (mixed * (1 + mixed / 25)) / (mixed + 0.62);
      return Math.pow(Math.min(film, 1), 1 / 2.2);
    }

    return [channel(gas[0]), channel(gas[1]), channel(gas[2])];
  },

  over(background: V3, light: V3): V3 {
    const left = 1 - Math.min(Math.max(...light), 1);
    return [
      light[0] + background[0] * left,
      light[1] + background[1] * left,
      light[2] + background[2] * left,
    ];
  },

  rest(palette: PhotographPalette): number {
    let low = 0;
    let high = 1;

    for (let i = 0; i < 16; i++) {
      const part = (low + high) / 2;
      const colour = this.color(part, palette.kelvin);
      const ground = this.over(palette.background, colour);

      if (contrast(palette.dim, ground) >= 4.55) {
        low = part;
      } else {
        high = part;
      }
    }

    return low;
  },

  ring(width: number, height: number): number {
    return clamp(Math.min(width, height) * 0.19, 52, 120);
  },

  picture(kelvin: number, share = 1, pixels = 384): ImageData {
    const places = Array.from({ length: pixels }, (_, i) => ((i + 0.5) / pixels - 0.5) * this.side);

    const spread = LIGHTS.map(([x, y, width, strength]) => {
      const falls = -1 / (2 * width * width);
      return {
        x: Float32Array.from(places, (p) => strength * Math.exp(falls * (p - x) * (p - x))),
        y: Float32Array.from(places, (p) => Math.exp(falls * (p - y) * (p - y))),
      };
    });

    const steps = 1024;
    const colors = Array.from({ length: steps + 1 }, (_, i) => {
      const c = this.color((share * i) / steps, kelvin);
      return [c[0] * 255, c[1] * 255, c[2] * 255] as V3;
    });

    const bytes = new Uint8ClampedArray(pixels * pixels * 4);
    let chance = 2_463_534_242;

    for (let row = 0; row < pixels; row++) {
      for (let column = 0; column < pixels; column++) {
        let light = 0;
        for (const source of spread) {
          light = Math.fround(light + Math.fround(source.x[column] * source.y[row]));
        }

        const away = Math.hypot(places[column], places[row]) / (this.side / 2);
        const edge = 1 - smooth((away - 0.72) / 0.28);
        const index = clamp(Math.round(light * edge * steps), 0, steps);
        const color = colors[index];

        chance ^= chance << 13;
        chance ^= chance >>> 17;
        chance ^= chance << 5;
        chance >>>= 0;

        const noise = (chance >>> 8) / 16_777_216;
        if (Math.max(...color) < 0.5) continue;

        const r = Math.min(255, Math.floor(color[0] + noise));
        const g = Math.min(255, Math.floor(color[1] + noise));
        const b = Math.min(255, Math.floor(color[2] + noise));
        const alpha = Math.max(r, g, b);
        if (alpha === 0) continue;

        const at = (row * pixels + column) * 4;
        bytes[at] = Math.round((r * 255) / alpha);
        bytes[at + 1] = Math.round((g * 255) / alpha);
        bytes[at + 2] = Math.round((b * 255) / alpha);
        bytes[at + 3] = alpha;
      }
    }

    return new ImageData(bytes, pixels, pixels);
  },

  departure(seconds: number, ring: number, size = 230, hasOrigin = true) {
    const passed = clamp(seconds / this.settles);
    const eased = smooth(passed);

    const own = ((size / 2) * 2.6) / 10.5;
    const grown = 1 + (ring / own - 1) * eased;
    const reach = size * 2 + (own * 2.1 - size * 2) * smoothstep(0, 0.62, passed);
    const whole = 0.96 - 0.46 * smoothstep(0, 0.3, passed);

    return {
      passed,
      eased,
      scale: grown,
      reach,
      maskStart: whole,
      maskEnd: 1,
      above: this.above * eased,
      light: 1 - 0.25 * eased,
      gasTime: this.settles * (passed - (passed * passed) / 2),
      blur: this.beam * own * 1.15 * eased,
      photoOpacity: smoothstep(0.3, 0.85, passed),
      liveOpacity: (1 - smoothstep(0.55, 1, passed)) * (hasOrigin ? 1 : smoothstep(0, 0.18, passed)),
      offsetFactor: 1 - eased,
      finished: passed >= 1,
    };
  },
};

export interface PhotographPair {
  alone: HTMLCanvasElement;
  behind: HTMLCanvasElement;
}

let cachedKey: string | undefined;
let cachedPictures: PhotographPair | undefined;

function makeCanvas(image: ImageData): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = image.width;
  canvas.height = image.height;

  const context = canvas.getContext("2d");
  if (!context) {
    throw new Error("Could not create photograph canvas.");
  }
  context.putImageData(image, 0, 0);
  return canvas;
}

export function photographs(palette: PhotographPalette): PhotographPair {
  const key = JSON.stringify(palette);
  if (cachedPictures && cachedKey === key) {
    return cachedPictures;
  }

  cachedPictures = {
    alone: makeCanvas(HolePhotograph.picture(palette.kelvin, HolePhotograph.alone)),
    behind: makeCanvas(HolePhotograph.picture(palette.kelvin, HolePhotograph.rest(palette))),
  };
  cachedKey = key;
  return cachedPictures;
}

export function coversMuch(message: {
  content: string;
  imageCount?: number;
  attachmentCount?: number;
}): boolean {
  const graphemes =
    typeof Intl !== "undefined" && "Segmenter" in Intl
      ? Array.from(
          new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(message.content)
        ).length
      : Array.from(message.content).length;

  return (
    graphemes > 140 ||
    (message.content.match(/\r\n|[\n\r\u0085\u2028\u2029]/g)?.length ?? 0) > 3 ||
    (message.imageCount ?? 0) > 0 ||
    (message.attachmentCount ?? 0) > 0
  );
}
