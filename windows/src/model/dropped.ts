import type { GivenPath } from "../api/native";

/** A larger file is used where it lies. */
export const MOST_BYTES = 12 << 20;

export const isPictureName = (name: string): boolean => /\.(png|jpe?g|gif|webp|bmp|avif|ico)$/i.test(name);

/** What a file becomes in a message, as `DroppedFiles.way`. */
export type Way = "picture" | "document" | "name" | "in-place";

export function wayOf(file: Pick<GivenPath, "name" | "size" | "isFolder" | "inside">): Way {
  const isLarge = file.isFolder || file.size >= MOST_BYTES;
  if (!isLarge && isPictureName(file.name)) return "picture";
  if (file.inside === null && !file.isFolder) return "document";
  return isLarge ? "in-place" : "name";
}

/** Relative to the folder of the session where it lies inside, in quotes where it has spaces. */
export function nameInText(file: Pick<GivenPath, "path" | "inside">): string {
  const name = file.inside ?? file.path;
  return /\s/.test(name) ? `"${name}"` : name;
}
