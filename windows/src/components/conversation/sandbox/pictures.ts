import { bytesOf, LARGEST_PAGE, readLink } from "./policy";

/** Where a picture in an answer comes from. Nothing is ever fetched from the network for one. */
export type PictureSource =
  | { from: "file"; path: string; isDrawing: boolean }
  | { from: "data"; url: string }
  | { from: "drawing"; svg: string }
  | { from: "web"; link: { url: string; host: string } | null }
  | { from: "nowhere" };

export const LARGEST_PICTURE = 10 * 1024 * 1024;
const KINDS = ["png", "jpg", "jpeg", "gif", "webp", "bmp", "svg"];
const HIDDEN = /[\u0000-\u001F\u007F-\u009F\u061C\u200B-\u200F\u202A-\u202E\u2060\u2066-\u2069\uFEFF]/;
const NOWHERE: PictureSource = { from: "nowhere" };

/** `folder` is where the session works. Agents often name a file in it by its whole path. */
export function readPicture(raw: string, folder?: string | null): PictureSource {
  const text = raw.trim();
  if (/^(https?:)?\/\//i.test(text)) return { from: "web", link: HIDDEN.test(text) ? null : readLink(text) };
  if (/^data:/i.test(text)) return readData(text);
  if (!text || HIDDEN.test(text)) return NOWHERE;
  const path = text.replaceAll("%20", " ").replaceAll("\\", "/");
  if (!/^(\/|[a-z]:\/)/i.test(path)) return readPath(path);
  const place = folder && `${folder.replaceAll("\\", "/").replace(/\/+$/, "")}/`;
  // Windows does not tell upper from lower case. A drawing is counted before the folder is known, so this one stays a link.
  if (!place || place.length < 2 || !path.toLowerCase().startsWith(place.toLowerCase())) return NOWHERE;
  return readPath(path.slice(place.length));
}

function readPath(path: string): PictureSource {
  if (/^[/~]|[?#%:]/.test(path)) return NOWHERE;
  const parts = path.split("/").filter((part) => part && part !== ".");
  const kind = /\.([a-z]+)$/i.exec(parts.at(-1) ?? "")?.[1].toLowerCase();
  if (!kind || !KINDS.includes(kind) || parts.includes("..")) return NOWHERE;
  return { from: "file", path: parts.join("/"), isDrawing: kind === "svg" };
}

function readData(text: string): PictureSource {
  const comma = text.indexOf(",");
  const [kind, ...rest] = text.slice(5, comma).toLowerCase().split(";").map((part) => part.trim());
  const isBase64 = rest.includes("base64");
  const content = text.slice(comma + 1);
  if (comma < 0 || (isBase64 ? !/^[A-Za-z0-9+/=\s]+$/.test(content) : HIDDEN.test(content))) return NOWHERE;
  try {
    if (kind === "image/svg+xml") {
      if (content.length > LARGEST_PAGE * 4) return NOWHERE;
      const svg = isBase64 ? wordsIn(content) : decodeURIComponent(content);
      return svg && bytesOf(svg) <= LARGEST_PAGE ? { from: "drawing", svg } : NOWHERE;
    }
  } catch {
    return NOWHERE;
  }
  const isPicture = /^image\/(png|jpe?g|gif|webp|bmp)$/.test(kind) && isBase64;
  return isPicture && content.length * 0.75 <= LARGEST_PICTURE ? { from: "data", url: text } : NOWHERE;
}

/** Text out of base64. It throws where that holds none. */
export const wordsIn = (base64: string): string =>
  new TextDecoder("utf-8", { fatal: true }).decode(Uint8Array.from(atob(base64.replace(/\s/g, "")), (letter) => letter.charCodeAt(0)));

/** Drawings can hold scripts, so they are shown the way pages are. */
export const needsSandbox = (source: PictureSource): boolean => source.from === "drawing" || (source.from === "file" && source.isDrawing);
