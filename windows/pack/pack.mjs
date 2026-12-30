// Builds Hypergravity for this system with everything it needs inside: Python, the helper, its engine and hands, and `hyg`.
//   npm run pack            the parts and the installers
//   npm run pack -- --parts only the parts, in src-tauri/pack
//   npm run pack -- --perigee  include the compiled Radeon engine on Windows
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const windows = resolve(dirname(fileURLToPath(import.meta.url)), "..");
// Rust includes absolute dependency paths in panic messages. Keep the builder's
// profile out of the published binaries, including on machines with spaces in paths.
const flags = process.env.CARGO_ENCODED_RUSTFLAGS?.split("\x1f") ??
  process.env.RUSTFLAGS?.trim().split(/\s+/).filter(Boolean) ?? [];
for (const [from, to] of [[homedir(), "/builder"], [dirname(windows), "/hypergravity"]]) {
  flags.push(`--remap-path-prefix=${from}=${to}`);
}
process.env.CARGO_ENCODED_RUSTFLAGS = flags.join("\x1f");

const python = join(windows, "..", "server", ".venv", ...(process.platform === "win32" ? ["Scripts", "python.exe"] : ["bin", "python"]));
if (!existsSync(python)) {
  console.error("The helper has no Python environment. Make it once with: cd server && uv sync");
  process.exit(1);
}

function run(program, given) {
  const { status, error } = spawnSync(program, given, { cwd: windows, stdio: "inherit" });
  if (error) console.error(error.message);
  if (status !== 0) process.exit(status ?? 1);
}

const options = process.argv.includes("--perigee") ? ["--perigee"] : [];
run(python, ["-B", "-X", "utf8", join("pack", "parts.py"), ...options]);
if (!process.argv.includes("--parts")) {
  run(process.execPath, [join("node_modules", "@tauri-apps", "cli", "tauri.js"), "build", "--no-bundle", "--config", join("src-tauri", "tauri.pack.conf.json")]);
  run(process.execPath, [join("pack", "bundles.mjs")]);
}
