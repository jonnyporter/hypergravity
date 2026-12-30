// Tauri writes a format marker into the executable while creating an installer.
// Give each format an independent copy. Keep the original usable as a portable app.
import { spawnSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync } from "node:fs";
import { rename } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const windows = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const cli = join(windows, "node_modules", "@tauri-apps", "cli", "tauri.js");
const config = join(windows, "src-tauri", "tauri.pack.conf.json");
const onWindows = process.platform === "win32";
const extensions = onWindows ? { nsis: ".exe", msi: ".msi" } : { deb: ".deb", rpm: ".rpm", appimage: ".AppImage" };
const selected = process.argv.slice(2);
const targets = selected.length ? selected : Object.keys(extensions);
for (const name of targets) {
  if (!Object.hasOwn(extensions, name)) throw new Error(`Unknown bundle on this system: ${name}`);
}

const cargo = spawnSync("cargo", ["metadata", "--format-version", "1", "--no-deps", "--locked"], {
  cwd: join(windows, "src-tauri"),
  encoding: "utf8",
});
if (cargo.status !== 0) throw new Error(cargo.error?.message ?? cargo.stderr);
const target = JSON.parse(cargo.stdout).target_directory;
const original = join(target, "release", onWindows ? "Hypergravity.exe" : "Hypergravity");
if (!existsSync(original)) throw new Error(`Build the release before bundling. Missing ${original}`);

for (const name of targets) {
  const work = mkdtempSync(join(target, ".hg-bundle-"));
  try {
    const release = join(work, "release");
    mkdirSync(release);
    copyFileSync(original, join(release, onWindows ? "Hypergravity.exe" : "Hypergravity"));
    const result = spawnSync(process.execPath, [cli, "bundle", "--config", config, "--bundles", name], {
      cwd: windows,
      stdio: "inherit",
      env: { ...process.env, CARGO_TARGET_DIR: work },
    });
    if (result.status !== 0) throw new Error(result.error?.message ?? `Could not create ${name}`);
    const folder = join(release, "bundle", name);
    const products = readdirSync(folder, { withFileTypes: true }).filter((file) => file.isFile() && file.name.endsWith(extensions[name]));
    if (products.length !== 1) throw new Error(`Expected a single ${name} installer`);
    const out = join(target, "release", "bundle", name);
    mkdirSync(out, { recursive: true });
    const path = join(out, products[0].name);
    // A Windows scanner can hold a newly written installer open briefly.
    // Publish the completed file in one rename on the same filesystem.
    for (let attempt = 0; ; attempt++) {
      try {
        await rename(join(folder, products[0].name), path);
        break;
      } catch (error) {
        if (!onWindows || !["EBUSY", "EPERM", "EACCES"].includes(error.code) || attempt >= 7) throw error;
        await delay(Math.min(2000, 100 * 2 ** attempt));
      }
    }
    console.log(`Created ${path}`);
  } finally {
    if (dirname(work) === target) rmSync(work, { recursive: true, force: true, maxRetries: 3 });
  }
}
