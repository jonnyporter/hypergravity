export const day = 86_400_000;
export const due = (last: number, now: number) => !last || now < last || now - last >= day;
export const latest = "https://api.github.com/repos/jonnyporter/hypergravity/releases/latest";
export const releases = "https://github.com/jonnyporter/hypergravity/releases";
type Platform = "windows" | "linux";
const file = (v: string, os: Platform) =>
  "Hypergravity-" + v + (os === "linux" ? "-linux-x86_64.AppImage" : "-windows-x86_64-setup.exe");
export const download = (v: string, os: Platform) => releases + "/download/" + v + "/" + file(v, os);

export function newer(tag: unknown, installed: string): tag is string {
  if (typeof tag !== "string" || !/^(0|[1-9]\d{0,8})(\.(0|[1-9]\d{0,8})){2}$/.test(tag)) return false;
  const current = installed.split(".").map(Number);
  const delta = tag.split(".").map((value, i) => Number(value) - current[i]);
  return (delta.find(n => n !== 0) ?? 0) > 0;
}

// Never open arbitrary links or render markup from release metadata.
export function offer(value: unknown, installed: string, os: Platform): string | null {
  const data = value as { draft?: boolean; prerelease?: boolean; tag_name?: string;
    assets?: { name: string; state: string; size: number }[] } | null;
  if (!data || data.draft !== false || data.prerelease !== false || !Array.isArray(data.assets)) return null;
  const tag = data.tag_name;
  return newer(tag, installed) && data.assets.some(a => a?.state === "uploaded" && a.size > 0 && a.name === file(tag, os)) ? tag : null;
}
