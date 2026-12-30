import { useSyncExternalStore } from "react";
import type { MessageAttachment } from "../types/hypergravity";
import { Store } from "./store";

/** What was typed and not sent, by session or by `project:` and its folder. It stays on this PC. */
const KEY = "hypergravity.drafts.v1";
const MOST = 60;
type Drafts = Record<string, { text: string; at: number }>;

let drafts = read();
const listeners = new Set<() => void>();

function read(): Drafts {
  try {
    return JSON.parse(window.localStorage.getItem(KEY) ?? "{}") as Drafts;
  } catch {
    return {};
  }
}

window.addEventListener("storage", (event) => {
  if (event.key !== KEY) return;
  drafts = read();
  listeners.forEach((listener) => listener());
});

export const projectDraft = (folder: string | null | undefined): string => `project:${folder ?? ""}`;

export function draftOf(id: string): string {
  return drafts[id]?.text ?? "";
}

export function hasDraft(id: string): boolean {
  return draftOf(id).trim() !== "";
}

export function putDraftOf(id: string, text: string): void {
  if (draftOf(id) === text) return;
  const { [id]: _, ...rest } = drafts;
  drafts = text ? { ...rest, [id]: { text, at: Date.now() } } : rest;
  const kept = Object.entries(drafts).sort(([, a], [, b]) => b.at - a.at).slice(0, MOST);
  try {
    window.localStorage.setItem(KEY, JSON.stringify(Object.fromEntries(kept)));
  } catch {
    // It still holds for this run.
  }
  listeners.forEach((listener) => listener());
}

export function useDrafts(): Drafts {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => drafts
  );
}

/** Pictures are too large to keep on this PC, so they stay for as long as the app runs. */
export const pictures = new Store<Record<string, string[]>>({});

export const putPicturesOf = (id: string, next: string[]): void => pictures.set({ [id]: next });

/** A window of another app that goes along with a message. Its picture is one of the pictures. */
export interface CapturedWindow extends MessageAttachment {
  kind: "window";
  text: string;
  id: string;
}

/** Something said, for a model that can hear. The helper takes it in this shape. */
export interface VoiceClip {
  id: string;
  mime: "audio/mp4";
  /** In base64. */
  data: string;
  duration_seconds: number;
  size_bytes: number;
}

export const clips = new Store<Record<string, VoiceClip | null>>({});

export const putClipOf = (id: string, next: VoiceClip | null): void => clips.set({ [id]: next });

export const windows = new Store<Record<string, CapturedWindow[]>>({});

export const putWindowsOf = (id: string, next: CapturedWindow[]): void => windows.set({ [id]: next });
