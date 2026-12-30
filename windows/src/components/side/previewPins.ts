import type { MessagePin } from "../../types/hypergravity";
import { bounded } from "./previewEntries";
import { Preview as Words } from "./words";

/** What the page says about an element. The page wrote it, so nothing in it is taken as it is. */
export interface Pointed {
  role: string;
  text: string;
  selector: string | null;
  rect: number[] | null;
  view: [number, number] | null;
  file: string | null;
  line: number | null;
  isSensitive: boolean;
}

const isNumber = (one: unknown): one is number => typeof one === "number" && Number.isFinite(one) && Math.abs(one) <= 0x7fffffff;

export function readPointed(raw: Record<string, unknown>): Pointed {
  const isSensitive = raw.isSensitive === true;
  const file = bounded(raw.sourceFile, 512);
  const isInside = file !== null && !/^[/~]|\\|^[a-z]:/i.test(file) && !file.split("/").includes("..");
  const { rect, view, sourceLine } = raw;
  return {
    role: bounded(raw.role, 48) ?? "element",
    text: isSensitive ? "" : bounded(raw.text, 240) ?? "",
    selector: bounded(raw.selector, 400),
    rect: Array.isArray(rect) && rect.length === 4 && rect.every(isNumber) && rect[2] >= 0 && rect[3] >= 0 ? rect : null,
    view: Array.isArray(view) && view.length === 2 && view.every((one) => isNumber(one) && one > 0) ? [view[0], view[1]] : null,
    file: isInside ? file : null,
    line: isNumber(sourceLine) && sourceLine >= 1 ? Math.floor(sourceLine) : null,
    isSensitive,
  };
}

/** The part of the page that shows the element, or null where there is nothing to see of it. */
export function cropOf({ rect, view }: Pointed): [number, number, number, number] | null {
  if (!rect || !view || rect[2] <= 0 || rect[3] <= 0) return null;
  const left = Math.max(0, rect[0] - 4);
  const top = Math.max(0, rect[1] - 4);
  const right = Math.min(view[0], rect[0] + rect[2] + 4);
  const bottom = Math.min(view[1], rect[1] + rect[3] + 4);
  if (right - left < 2 || bottom - top < 2) return null;
  const [x, y] = [Math.floor(left), Math.floor(top)];
  return [x, y, Math.ceil(right) - x, Math.ceil(bottom) - y];
}

const spotOf = (file?: string | null, line?: number | null): string | null => {
  const name = file?.split("/").pop();
  return name ? `${name}${line ? `:${line}` : ""}` : null;
};

export function pinFrom({ role, text, selector, rect, file, line, isSensitive }: Pointed, picture: string | null): MessagePin {
  const spot = spotOf(file, line);
  const short = [...text].slice(0, 32).join("");
  return {
    id: `pin_${crypto.randomUUID().slice(0, 8)}`,
    kind: "dom",
    label: spot ? `The ${role}${short ? ` ${short}` : ""}, ${spot}` : "",
    source_file: file,
    source_line: line,
    selector,
    role,
    text: text || null,
    rect,
    image_data_url: !isSensitive && picture?.startsWith("data:image/jpeg;base64,/9j/") ? picture : null,
  };
}

/** What a pin is called: what the page of the app says, or its role, its words and its size. */
export function pinTitle({ label, role, text, rect, source_file, source_line }: MessagePin): string {
  if (label) return label;
  const spot = spotOf(source_file, source_line);
  const [width, height] = [Math.round(rect?.[2] ?? 0), Math.round(rect?.[3] ?? 0)];
  const name = role || "element";
  const base = width > 0 && height > 0 ? Words.pinFallback(name, text ?? "", width, height) : text ? `${name} “${text}”` : name;
  return spot ? `${base}, ${spot}` : base;
}

/** What is shown of a pin: its name, cut to 60 letters, and the place in the code, which is never cut. */
export function pinParts(pin: MessagePin): { lead: string; spot: string | null } {
  const spot = spotOf(pin.source_file, pin.source_line);
  const full = pinTitle(pin);
  if (full === spot) return { lead: "", spot };
  const lead = [...(spot && full.endsWith(`, ${spot}`) ? full.slice(0, -spot.length - 2) : full)];
  const room = Math.max(20, 60 - (spot ? spot.length + 2 : 0));
  return { lead: lead.length > room ? `${lead.slice(0, room - 1).join("")}…` : lead.join(""), spot };
}
