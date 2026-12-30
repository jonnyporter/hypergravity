import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const ENDINGS = ["", ".ts", ".tsx"];
const OPTIONS = {
  target: ts.ScriptTarget.ESNext,
  module: ts.ModuleKind.ESNext,
  jsx: ts.JsxEmit.ReactJSX,
  useDefineForClassFields: true,
  isolatedModules: true,
  inlineSourceMap: true,
  inlineSources: true,
};
const ASSET = /\.(css|svg|png|woff2?|wgsl)(\?.*)?$/;

/** Loads the sources as Vite does: imports without an ending, pages with their markup, and nothing for styles and pictures. */
registerHooks({
  resolve(name, context, next) {
    let first;
    for (const ending of name.startsWith(".") && !ASSET.test(name) ? ENDINGS : [""]) {
      try {
        return next(name + ending, context);
      } catch (error) {
        first ??= error;
      }
    }
    throw first;
  },
  load(url, context, next) {
    if (ASSET.test(url)) return { format: "module", source: "export default ''", shortCircuit: true };
    if (!/\.tsx?$/.test(url)) return next(url, context);
    const file = fileURLToPath(url);
    const { outputText } = ts.transpileModule(readFileSync(file, "utf8"), { compilerOptions: OPTIONS, fileName: file });
    return { format: "module", source: outputText, shortCircuit: true };
  },
});
