import { useSyncExternalStore } from "react";
import {
  DEFAULT_COLOR_SETTINGS,
  applyPaletteToDocument,
  computePalette,
  hexToV3,
  loadColorSettings,
  saveColorSettings,
  type ColorSettings,
} from "../theme/colorStore";

/** The colors that the person chose, and what follows from them. All windows of the app share them. */
function resolve(settings: ColorSettings) {
  const palette = computePalette(settings);
  return { settings, palette, dot: hexToV3(palette.dot) };
}

let current = resolve(loadColorSettings());
const listeners = new Set<() => void>();

function show(next: typeof current): void {
  current = next;
  applyPaletteToDocument(next.palette);
  listeners.forEach((listener) => listener());
}

export function colors() {
  return current;
}

export function setColors(patch: Partial<ColorSettings>): void {
  const settings = { ...current.settings, ...patch };
  saveColorSettings(settings);
  show(resolve(settings));
}

export function resetColors(): void {
  saveColorSettings(DEFAULT_COLOR_SETTINGS);
  show(resolve(DEFAULT_COLOR_SETTINGS));
}

/** Puts the colors on the page and follows what another window changes. */
export function followColors(): () => void {
  applyPaletteToDocument(current.palette);
  const onStorage = () => {
    const kept = loadColorSettings();
    if (JSON.stringify(kept) !== JSON.stringify(current.settings)) show(resolve(kept));
  };
  window.addEventListener("storage", onStorage);
  return () => window.removeEventListener("storage", onStorage);
}

export function useColors() {
  return useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
  }, colors);
}
