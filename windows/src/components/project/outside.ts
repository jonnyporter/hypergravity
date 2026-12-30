import { openExternalUrl } from "../../api/client";
import { openPath } from "../../api/native";
import { app, wordsOf } from "../../state/app";

const say = (error: unknown) => app.set({ problem: wordsOf(error) });

export const openUrl = (url: string): void => void openExternalUrl(url).catch(say);

/** Something of this PC in the program that it belongs to. */
export const act = (work: Promise<void>): void => void work.catch(say);

export const portUrl = (port: number): string | null => (Number.isInteger(port) && port >= 1 && port <= 65_535 ? `http://127.0.0.1:${port}` : null);

/** A page at the top of the project as a file of this PC, or null for anything that leads out of it. */
export function pagePath(project: string, page: string): string | null {
  const name = page.trim();
  const isIn = !/[\\\0:]/.test(name) && name.split("/").every((part) => part !== "" && part !== "." && part !== "..");
  if (!project || !isIn || !/\.html?$/i.test(name)) return null;
  const isWindows = /^[a-z]:[\\/]|^\\\\/i.test(project);
  const path = `${project.replace(/[\\/]+$/, "")}/${name}`;
  return isWindows ? path.replace(/\//g, "\\") : path;
}

export const openFile = (path: string): void => act(openPath(path));
