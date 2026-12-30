/** Numbers and times as `Words.swift` writes them. */

export const number = (value: number): string => value.toLocaleString("en-US");

/** `{ 1, "file" }` is "1 file", `{ 2, "file" }` "2 files". */
export function count(value: number, one: string, many = `${one}s`): string {
  return `${number(value)} ${value === 1 ? one : many}`;
}

export function parseTime(raw: string | null | undefined): Date | null {
  if (!raw) return null;
  const date = new Date(raw);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** The time for today, the day for anything older. */
export function shortTime(raw: string | Date | null | undefined, now = new Date()): string {
  const date = raw instanceof Date ? raw : parseTime(raw);
  if (!date) return "";
  if (date.toDateString() === now.toDateString()) return date.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  return date.toLocaleDateString("en-US", {
    day: "numeric",
    month: "short",
    ...(date.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }),
  });
}

/** "4 s", "2 min 10 s". */
export function shortDuration(seconds: number): string {
  const total = Math.round(Math.max(0, seconds));
  if (total < 60) return `${Math.max(total, 1)} s`;
  return total % 60 ? `${Math.floor(total / 60)} min ${total % 60} s` : `${total / 60} min`;
}

/** A running clock: "0:48", "1:02:10". */
export function clock(seconds: number): string {
  const total = Math.floor(Math.max(0, seconds));
  const [hours, minutes, rest] = [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60];
  const two = (value: number) => String(value).padStart(2, "0");
  return hours > 0 ? `${hours}:${two(minutes)}:${two(rest)}` : `${minutes}:${two(rest)}`;
}

/** As much of a name as fits beside other words, ending after a word where that leaves half of it. */
export function cut(text: string, limit: number): string {
  if (text.length <= limit) return text;
  let start = text.slice(0, limit);
  const space = start.lastIndexOf(" ");
  if (/[\p{L}\p{N}]/u.test(text[limit]) && space * 2 >= limit) start = start.slice(0, space);
  return `${start.replace(/[\s\p{P}]+$/u, "")}…`;
}

/** The last part of a path, for either kind of slash. */
export function nameOf(path: string | null | undefined): string {
  if (!path) return "";
  const parts = path.replace(/[\\/]+$/, "").split(/[\\/]/);
  return parts[parts.length - 1] || path;
}

/** One form for the same folder. Windows ignores case and takes both slashes. */
export function samePath(path: string): string {
  const plain = path.replace(/(?<=.)[\\/]+$/, "");
  return /^[a-z]:|\\/i.test(plain) ? plain.replace(/\//g, "\\").toLowerCase() : plain;
}
