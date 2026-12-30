// The development gallery: the real interface over the synthetic data of the Mac picture book.
// `npm run book` serves it at http://127.0.0.1:1430/dev/book.html. It is never part of a build.
import { defineConfig, mergeConfig } from "vite";
import base from "./vite.config";
import { readAnswers, readRoutes } from "./dev/fixtures.mjs";

export default defineConfig((env) =>
  mergeConfig(typeof base === "function" ? base(env) : base, {
    cacheDir: "node_modules/.vite-book",
    server: { port: 1430, strictPort: true, hmr: false },
    plugins: [
      {
        name: "hypergravity-book",
        resolveId: (id: string) => (id === "virtual:book" ? "\0virtual:book" : null),
        load: (id: string) =>
          id === "\0virtual:book"
            ? `export const routes = ${JSON.stringify(readRoutes())};\nexport const answers = ${JSON.stringify(readAnswers())};`
            : null,
      },
    ],
  })
);
