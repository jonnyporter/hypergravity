/** The shells that read a word as `/bin/sh` does. On Windows that is the one of Git. */
const LIKE_SH = /^(ba|z|da|k|fi)?sh$/i;

/** File paths as this shell reads them. PowerShell takes curly quotes for quotes too, and cmd knows only straight double ones. */
export function quotedPaths(paths: string[], shell: string, isWindows: boolean): string {
  if (isWindows && /^cmd$/i.test(shell)) return paths.map((path) => `"${path}"`).join(" ");
  const quoted = isWindows && !LIKE_SH.test(shell) ? (path: string) => path.replace(/['‘’‚‛]/g, "$&$&") : (path: string) => path.replaceAll("'", "'\\''");
  return paths.map((path) => `'${quoted(path)}'`).join(" ");
}
