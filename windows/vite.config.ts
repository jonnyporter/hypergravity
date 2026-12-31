import { existsSync, readFileSync } from "node:fs";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { inLinuxWords } from "./linuxWords";

const host = process.env.TAURI_DEV_HOST;

/** Every app takes its version from here. A release writes its own over it. */
const versions = Object.fromEntries(
  ["../Version.xcconfig", "../build/Version.xcconfig"]
    .map((path) => new URL(path, import.meta.url))
    .filter((path) => existsSync(path))
    .flatMap((path) => [...readFileSync(path, "utf8").matchAll(/^\s*(\w+)\s*=\s*(\S+)/gm)].map(([, name, value]) => [name, value]))
);

export default defineConfig({
  plugins: [inLinuxWords((process.env.TAURI_ENV_PLATFORM ?? process.platform) === "linux"), react()],
  define: {
    __HG_LINUX__: (process.env.TAURI_ENV_PLATFORM ?? process.platform) === "linux",
    __HG_VERSION__: JSON.stringify(versions.MARKETING_VERSION),
  },
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: host || "127.0.0.1",
    hmr: host
      ? {
          protocol: "ws",
          host,
          port: 1421,
        }
      : undefined,
    watch: {
      ignored: ["**/src-tauri/**"],
    },
  },
  build: {
    target: "esnext",
    minify: "esbuild",
    sourcemap: false,
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("node_modules")) {
            if (id.includes("@xterm")) return "xterm";
            if (id.includes("react-markdown") || id.includes("remark")) return "markdown";
            if (id.includes("lucide-react") || id.includes("qrcode")) return "ui";
            if (id.includes("react")) return "react";
          }
          if (id.includes("/src/components/settings/") || id.includes("\\src\\components\\settings\\")) {
            return "settings";
          }
          if (id.includes("/src/components/sidepanel/") || id.includes("\\src\\components\\sidepanel\\")) {
            return "sidepanel";
          }
        },
      },
    },
  },
});
