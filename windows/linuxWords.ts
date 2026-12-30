import type { Plugin } from "vite";

/** What the sentences for Windows say on Linux. The helper does the same in `platform/names.py`. */
const WORDS: [RegExp, string][] = [
  [/(Show folder|Show|Reveal) in File Explorer/g, "$1 in file manager"],
  [/\bFile Explorer\b/g, "your file manager"],
  [/\bRecycle Bin\b/g, "Trash"],
  [/\bin Windows Settings\b/g, "in the system settings"],
  [/\bWindows Credential Manager\b/g, "the system keyring"],
];

export const linuxWords = (text: string) => WORDS.reduce((said, [windows, linux]) => said.replace(windows, linux), text);

/** Every sentence is written once, for Windows. The app for Linux gets its words while it is built. */
export const inLinuxWords = (isLinux: boolean): Plugin => ({
  name: "hypergravity-linux-words",
  enforce: "pre",
  transform: (code, id) => (isLinux && /\/src\/.*\.tsx?$/.test(id.replaceAll("\\", "/")) ? { code: linuxWords(code), map: null } : null),
});
