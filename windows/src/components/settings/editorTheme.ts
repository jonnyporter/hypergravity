import type { ColorSettings } from "../../theme/colorStore";

/** The background and the text that a theme of VS Code brought. */
export interface EditorColors {
  editorBackground?: string;
  editorForeground?: string;
}

const LIMIT = 2 * 1024 * 1024;

/** Takes comments and commas before a closing bracket out, but not from inside strings. */
function plainJson(text: string): string {
  return text
    .replace(/("(?:\\.|[^"\\])*")|\/\/[^\n]*|\/\*[\s\S]*?\*\//g, (_, string?: string) => string ?? " ")
    .replace(/("(?:\\.|[^"\\])*")|,(?=\s*[}\]])/g, (_, string?: string) => string ?? "");
}

/** `EditorTheme.swift`: reads literal colors from one file, and nothing else it may hold. */
export async function colorsOfTheme(file: File, settings: ColorSettings): Promise<ColorSettings & EditorColors> {
  if (file.size > LIMIT) throw new Error("Too large");
  const { colors } = JSON.parse(plainJson(await file.text()).replace(/^\uFEFF/, "")) as { colors: Record<string, unknown> };
  const color = (...keys: string[]): string | undefined => {
    for (const key of keys) {
      const value = colors[key];
      if (typeof value !== "string" || !/^#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(value)) continue;
      const digits = value.length < 6 ? value.slice(1).replace(/./g, "$&$&") : value.slice(1);
      if (digits.length === 8 && digits.endsWith("00")) continue;
      return `#${digits.slice(0, 6).toLowerCase()}`;
    }
  };
  const accent = color("focusBorder", "button.background", "textLink.foreground", "activityBarBadge.background");
  const added = color("gitDecoration.addedResourceForeground", "editorGutter.addedBackground", "diffEditor.insertedTextBackground");
  const removed = color("gitDecoration.deletedResourceForeground", "editorGutter.deletedBackground", "diffEditor.removedTextBackground");
  const background = color("editor.background");
  if (!accent && !added && !removed && !background) throw new Error("No colors");
  return {
    ...settings,
    ...(accent && { accent: "own", ownAccentHex: accent }),
    ...((added || removed) && { changedLines: "own", ownAddedHex: added ?? settings.ownAddedHex, ownRemovedHex: removed ?? settings.ownRemovedHex }),
    ...(background && { editorBackground: background, editorForeground: color("editor.foreground") }),
  };
}
