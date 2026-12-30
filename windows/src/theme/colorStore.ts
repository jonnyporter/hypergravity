/**
 * Exact TypeScript port of shared/Design/Colors.swift + optional Windows Paper extension.
 * Computes WCAG 4.5:1 text readability and OKLab color separation dynamically
 * from user choices (accent, background, black hole warmth, changed line theme).
 */

import type { PhotographPalette } from "../graphics/photograph";
import type { V3 } from "../graphics/world";

export interface RGB {
  r: number; // 0..1
  g: number; // 0..1
  b: number; // 0..1
}

export type AccentPreset = "indigo" | "blue" | "teal" | "green" | "amber" | "rose" | "own";
export type BackgroundPreset = "night" | "black" | "slate" | "paper";
export type ChangedLinesPreset = "greenAndRed" | "blueAndOrange" | "app" | "own";

export interface ColorSettings {
  accent: AccentPreset;
  ownAccentHex: string;
  background: BackgroundPreset;
  /** 0 = warm (5600K), ~0.5 = white, 1 = blue (26000K) */
  holeBlueness: number;
  changedLines: ChangedLinesPreset;
  ownAddedHex: string;
  ownRemovedHex: string;
  /** The background and the text of an imported editor theme. */
  editorBackground?: string;
  editorForeground?: string;
}

export interface DiffLinePalette {
  back: string;
  sign: string;
}

export interface CodePalette {
  keyword: string;
  string: string;
  number: string;
  key: string;
  comment: string;
}

export interface ComputedPalette {
  theme: BackgroundPreset;
  background: string;
  raised: string;
  rule: string;
  code: string;
  ink: string;
  muted: string;
  dim: string;
  accent: string;
  accentText: string;
  accentSoft: string;
  onAccent: string;
  dot: string;
  bad: string;
  badName: string;
  badSoft: string;
  added: DiffLinePalette;
  removed: DiffLinePalette;
  codeParts: CodePalette;
  kelvin: number;
}

export const ACCENT_PRESETS: Array<{ id: Exclude<AccentPreset, "own">; name: string; hex: string }> = [
  { id: "indigo", name: "Indigo", hex: "#9297ff" },
  { id: "blue", name: "Blue", hex: "#6fb1ff" },
  { id: "teal", name: "Teal", hex: "#4cc4b0" },
  { id: "green", name: "Green", hex: "#7ccf7a" },
  { id: "amber", name: "Amber", hex: "#e6b155" },
  { id: "rose", name: "Rose", hex: "#f08bb0" },
];

export const BACKGROUND_PRESETS: Array<{ id: BackgroundPreset; name: string; hex: string }> = [
  { id: "night", name: "Night", hex: "#0a0a0e" },
  { id: "black", name: "Black", hex: "#000000" },
  { id: "slate", name: "Slate", hex: "#14171c" },
  { id: "paper", name: "Paper", hex: "#f7f6f2" },
];

export const DEFAULT_COLOR_SETTINGS: ColorSettings = {
  accent: "indigo",
  ownAccentHex: "#9297ff",
  background: "night",
  holeBlueness: 0,
  changedLines: "greenAndRed",
  ownAddedHex: "#6fd394",
  ownRemovedHex: "#ff8a87",
};

const STORAGE_KEY = "hypergravity.colors.v1";
const WARMEST_KELVIN = 5600;
const BLUEST_KELVIN = 26000;
const APART = 0.1;
const APART_IN_CODE = 0.055;

export function fromHex(hex: string): RGB {
  const clean = hex.replace(/^#/, "").trim();
  const num = Number.parseInt(clean.length === 3 ? clean.replace(/(.)/g, "$1$1") : clean, 16);
  if (Number.isNaN(num)) return { r: 0.57, g: 0.59, b: 1 };
  return {
    r: ((num >> 16) & 0xff) / 255,
    g: ((num >> 8) & 0xff) / 255,
    b: (num & 0xff) / 255,
  };
}

export function hexToV3(hex: string): V3 {
  const c = fromHex(hex);
  return [c.r, c.g, c.b];
}

export function toHex(c: RGB): string {
  const part = (v: number) =>
    Math.round(Math.min(1, Math.max(0, v)) * 255)
      .toString(16)
      .padStart(2, "0");
  return `#${part(c.r)}${part(c.g)}${part(c.b)}`;
}

function toLinear(v: number): number {
  return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
}

export function luminance(c: RGB): number {
  return 0.2126 * toLinear(c.r) + 0.7152 * toLinear(c.g) + 0.0722 * toLinear(c.b);
}

export function contrastRatio(a: RGB, b: RGB): number {
  const la = luminance(a);
  const lb = luminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

export function mixRgb(a: RGB, b: RGB, amount: number): RGB {
  return {
    r: a.r + (b.r - a.r) * amount,
    g: a.g + (b.g - a.g) * amount,
    b: a.b + (b.b - a.b) * amount,
  };
}

function oklab(c: RGB): [number, number, number] {
  const x = toLinear(c.r);
  const y = toLinear(c.g);
  const z = toLinear(c.b);
  const l = Math.cbrt(0.4122214708 * x + 0.5363325363 * y + 0.0514459929 * z);
  const m = Math.cbrt(0.2119034982 * x + 0.6806995451 * y + 0.1073969566 * z);
  const s = Math.cbrt(0.0883024619 * x + 0.2817188376 * y + 0.6299787005 * z);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ];
}

function oklabDistance(a: RGB, b: RGB): number {
  const oa = oklab(a);
  const ob = oklab(b);
  return Math.hypot(oa[0] - ob[0], oa[1] - ob[1], oa[2] - ob[2]);
}

function readable(color: RGB, backgrounds: RGB[], ratio = 4.5): RGB {
  const passes = (c: RGB) => backgrounds.every((bg) => contrastRatio(c, bg) >= ratio);
  if (passes(color)) return color;
  const white = { r: 1, g: 1, b: 1 };
  const black = { r: 0, g: 0, b: 0 };
  for (let step = 1; step <= 50; step++) {
    const amount = step / 50;
    for (const end of [white, black]) {
      const moved = fromHex(toHex(mixRgb(color, end, amount)));
      if (passes(moved)) return moved;
    }
  }
  const highLum = Math.max(...backgrounds.map(luminance)) > 0.18;
  return highLum ? black : white;
}

export function holeTemperatureLabel(blueness: number): string {
  if (blueness < 0.3) return "Warm";
  if (blueness <= 0.7) return "White";
  return "Blue";
}

export function computePalette(settings: ColorSettings): ComputedPalette {
  const blueness = Math.min(1, Math.max(0, settings.holeBlueness));
  const kelvin = WARMEST_KELVIN * Math.pow(BLUEST_KELVIN / WARMEST_KELVIN, blueness);

  // Proposed Windows light-surface extension ("Paper")
  if (settings.background === "paper" && !settings.editorBackground) {
    const background = fromHex("#f7f6f2");
    const raised = fromHex("#ffffff");
    const rule = fromHex("#dad9d4");
    const code = fromHex("#efefec");
    const surfaces = [background, raised, code];

    const chosenHex =
      settings.accent === "indigo"
        ? "#5055b5"
        : ACCENT_PRESETS.find((p) => p.id === settings.accent)?.hex ?? settings.ownAccentHex;
    const accent = readable(fromHex(chosenHex), surfaces, 4.5);
    const accentSoft =
      settings.accent === "indigo" ? fromHex("#e5e6fa") : mixRgb(background, accent, 0.14);

    return {
      theme: "paper",
      background: toHex(background),
      raised: toHex(raised),
      rule: toHex(rule),
      code: toHex(code),
      ink: "#1b1b20",
      muted: "#50505a",
      dim: "#62616b",
      accent: toHex(accent),
      accentText: toHex(accent),
      accentSoft: toHex(accentSoft),
      onAccent: "#ffffff",
      dot: "#b43c29",
      bad: "#a23625",
      badName: "coral",
      badSoft: "#f8e2db",
      added:
        settings.changedLines === "blueAndOrange"
          ? { back: "#dceafe", sign: "#1d5fa8" }
          : { back: "#dbefe1", sign: "#21653c" },
      removed:
        settings.changedLines === "blueAndOrange"
          ? { back: "#fce8d5", sign: "#9c4d14" }
          : { back: "#f6e0e0", sign: "#952e31" },
      codeParts: {
        keyword: toHex(accent),
        string: "#80511e",
        number: "#23665f",
        key: "#315e87",
        comment: "#62616b",
      },
      kelvin,
    };
  }

  const night = fromHex("#0a0a0e");
  let background: RGB;
  let raised: RGB;
  let rule: RGB;
  let code: RGB;

  const surface = settings.editorBackground ? fromHex(settings.editorBackground) : null;
  switch (surface ? "editor" : settings.background) {
    case "editor":
      // The app keeps its dark surfaces, also with a light theme.
      background = luminance(surface!) <= 0.045 ? surface! : mixRgb(surface!, night, 0.84);
      code = background;
      raised = mixRgb(background, fromHex("#ffffff"), 0.04);
      rule = mixRgb(background, fromHex("#ffffff"), 0.14);
      break;
    case "black":
      background = fromHex("#000000");
      raised = fromHex("#111116");
      rule = fromHex("#232329");
      code = fromHex("#0a0a0d");
      break;
    case "slate":
      background = fromHex("#14171c");
      raised = fromHex("#1f232a");
      rule = fromHex("#30353e");
      code = fromHex("#1a1e24");
      break;
    case "night":
    default:
      background = night;
      raised = fromHex("#15151b");
      rule = fromHex("#26262d");
      code = fromHex("#101015");
      break;
  }

  const surfaces = [background, raised, code];
  const dim = readable(fromHex("#87858f"), surfaces);

  const chosenAccentHex =
    ACCENT_PRESETS.find((p) => p.id === settings.accent)?.hex ?? settings.ownAccentHex;
  const accent = readable(fromHex(chosenAccentHex), surfaces, 3);
  const accentText = readable(accent, surfaces, 4.5);
  const onAccent =
    [night, fromHex("#ffffff"), fromHex("#000000")].find((c) => contrastRatio(c, accent) >= 4.5) ??
    night;

  const isOriginal = !surface && settings.accent === "indigo" && settings.background === "night";
  const accentSoft = isOriginal ? fromHex("#1f2040") : mixRgb(background, accent, 0.17);

  const apart = (candidates: RGB[]): RGB =>
    candidates.find((c) => oklabDistance(c, accent) >= APART) ??
    candidates.reduce((best, cur) =>
      oklabDistance(cur, accent) > oklabDistance(best, accent) ? cur : best
    );

  const coral = fromHex("#ff7a60");
  const yellow = fromHex("#ffb545");
  const pink = fromHex("#ff86c8");
  const warning = apart([coral, yellow, pink]);
  const badName =
    toHex(warning) === toHex(yellow)
      ? "yellow"
      : toHex(warning) === toHex(pink)
        ? "pink"
        : "coral";
  const bad = readable(warning, surfaces);
  const badSoft =
    toHex(bad) === toHex(coral) && settings.background === "night" && !surface
      ? fromHex("#38201d")
      : mixRgb(code, bad, 0.17);
  const dot = readable(
    apart([fromHex("#ff5a3c"), fromHex("#ffc53d"), fromHex("#eceae3")]),
    surfaces,
    3
  );

  const muted = readable(fromHex("#aba9b0"), [...surfaces, accentSoft, badSoft]);

  const makeLine = (color: RGB): { back: RGB; sign: RGB } => {
    let back = code;
    for (let step = 20; step >= 1; step--) {
      const candidate = fromHex(toHex(mixRgb(code, color, step / 100)));
      if (contrastRatio(muted, candidate) >= 4.5) {
        back = candidate;
        break;
      }
    }
    return { back, sign: readable(color, [...surfaces, back]) };
  };

  let addedRgb: { back: RGB; sign: RGB };
  let removedRgb: { back: RGB; sign: RGB };

  switch (settings.changedLines) {
    case "blueAndOrange":
      addedRgb = makeLine(fromHex("#7db4ff"));
      removedRgb = makeLine(fromHex("#ffb067"));
      break;
    case "app":
      addedRgb = { back: accentSoft, sign: readable(accentText, [...surfaces, accentSoft]) };
      removedRgb = { back: badSoft, sign: readable(bad, [...surfaces, badSoft]) };
      break;
    case "own":
      addedRgb = makeLine(fromHex(settings.ownAddedHex));
      removedRgb = makeLine(fromHex(settings.ownRemovedHex));
      break;
    case "greenAndRed":
    default:
      addedRgb = { back: fromHex("#11301f"), sign: fromHex("#6fd394") };
      removedRgb = { back: fromHex("#3b191b"), sign: fromHex("#ff8a87") };
      break;
  }

  const ink = readable(fromHex(settings.editorForeground ?? "#eceae3"), [
    ...surfaces,
    addedRgb.back,
    removedRgb.back,
    accentSoft,
    badSoft,
  ]);

  const codeFields = [code, addedRgb.back, removedRgb.back];
  const used: RGB[] = [ink, dim];
  const pickCode = (candidates: string[]): string => {
    const read = candidates.map((h) => readable(fromHex(h), codeFields));
    const room = (c: RGB) => Math.min(...used.map((u) => oklabDistance(u, c)));
    const picked =
      read.find((c) => room(c) >= APART_IN_CODE) ??
      read.reduce((best, cur) => (room(cur) > room(best) ? cur : best));
    used.push(picked);
    return toHex(picked);
  };

  return {
    theme: surface && settings.background === "paper" ? "night" : settings.background,
    background: toHex(background),
    raised: toHex(raised),
    rule: toHex(rule),
    code: toHex(code),
    ink: toHex(ink),
    muted: toHex(muted),
    dim: toHex(dim),
    accent: toHex(accent),
    accentText: toHex(accentText),
    accentSoft: toHex(accentSoft),
    onAccent: toHex(onAccent),
    dot: toHex(dot),
    bad: toHex(bad),
    badName,
    badSoft: toHex(badSoft),
    added: { back: toHex(addedRgb.back), sign: toHex(addedRgb.sign) },
    removed: { back: toHex(removedRgb.back), sign: toHex(removedRgb.sign) },
    codeParts: {
      keyword: pickCode([toHex(mixRgb(accentText, ink, 0.2)), "#a4a8f9", "#8fb8f0"]),
      string: pickCode(["#dcb98a", "#a5c99a", "#d8a7a0"]),
      number: pickCode(["#86c9bd", "#d3a4d6", "#b9c97e"]),
      key: pickCode(["#93bfe6", "#e0a9b8", "#bfc58a"]),
      comment: toHex(readable(dim, codeFields)),
    },
    kelvin,
  };
}

export function paletteToPhotographPalette(palette: ComputedPalette): PhotographPalette {
  return {
    background: hexToV3(palette.background),
    dim: hexToV3(palette.dim),
    kelvin: palette.kelvin,
  };
}

export function loadColorSettings(): ColorSettings {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_COLOR_SETTINGS;
    const parsed = JSON.parse(raw) as Partial<ColorSettings>;
    return {
      ...DEFAULT_COLOR_SETTINGS,
      ...parsed,
      holeBlueness: Math.min(1, Math.max(0, Number(parsed.holeBlueness ?? 0))),
    };
  } catch {
    return DEFAULT_COLOR_SETTINGS;
  }
}

export function saveColorSettings(settings: ColorSettings): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
  } catch {
    // Ignore storage errors.
  }
}

export function applyPaletteToDocument(palette: ComputedPalette): void {
  const root = document.documentElement;
  root.dataset.theme = palette.theme;
  root.style.colorScheme = palette.theme === "paper" ? "light" : "dark";
  root.style.setProperty("--hg-bg", palette.background);
  root.style.setProperty("--hg-background", palette.background);
  root.style.setProperty("--hg-raised", palette.raised);
  root.style.setProperty("--hg-rule", palette.rule);
  root.style.setProperty("--hg-code", palette.code);
  root.style.setProperty("--hg-ink", palette.ink);
  root.style.setProperty("--hg-muted", palette.muted);
  root.style.setProperty("--hg-dim", palette.dim);
  root.style.setProperty("--hg-accent", palette.accent);
  root.style.setProperty("--hg-accent-text", palette.accentText);
  root.style.setProperty("--hg-accent-soft", palette.accentSoft);
  root.style.setProperty("--hg-on-accent", palette.onAccent);
  root.style.setProperty("--hg-dot", palette.dot);
  root.style.setProperty("--hg-bad", palette.bad);
  root.style.setProperty("--hg-bad-soft", palette.badSoft);
  root.style.setProperty("--hg-added", palette.added.sign);
  root.style.setProperty("--hg-added-back", palette.added.back);
  root.style.setProperty("--hg-removed", palette.removed.sign);
  root.style.setProperty("--hg-removed-back", palette.removed.back);
  root.style.setProperty("--hg-code-keyword", palette.codeParts.keyword);
  root.style.setProperty("--hg-code-string", palette.codeParts.string);
  root.style.setProperty("--hg-code-number", palette.codeParts.number);
  root.style.setProperty("--hg-code-key", palette.codeParts.key);
  root.style.setProperty("--hg-code-comment", palette.codeParts.comment);
}
