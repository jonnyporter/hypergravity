import { api, ApiError, openExternalUrl } from "../api/client";
import { openWindow, type Opened } from "../api/native";
import { placeOf, readLink } from "../model/links";
import { app, putSession } from "./app";
import { draftOf, projectDraft, putDraftOf } from "./drafts";
import { start, startPlace } from "./start";
import { openFile, openSide, showDecisions, showProject, showSession, startNew, win } from "./window";

const INVALID = "Couldn’t open that link.";
const UNREACHABLE = "Can’t reach your computer right now. Open this link again once connected.";

/** Says something in a sheet, or asks and tells whether the answer was yes. */
export function ask(title: string, yes?: string, no = yes ? "Cancel" : "OK"): Promise<boolean> {
  win.get().asked?.answer(false);
  return new Promise((answer) => win.set({ asked: { title, yes, no, answer: (isYes) => (win.set({ asked: null }), answer(isYes)) } }));
}

/** What the app was opened with: a folder that somebody dropped on it or named with `hyg`, or a link. The latest one counts. */
export async function openGiven(given: Opened): Promise<void> {
  if (given.new) return startNew();
  if (given.folder) return startNew(given.folder);
  if (!given.link) return;
  const mine = ++turn;
  await follow(given.link, () => mine === turn);
}

let turn = 0;

async function follow(raw: string, isCurrent: () => boolean): Promise<void> {
  const link = readLink(raw);
  if (!link) return void ask(INVALID);
  switch (link.to) {
    case "pair":
      return openWindow("pair");
    case "guest":
      if (await ask("Open guest link in your browser?", "Open")) await openExternalUrl(link.url);
      return;
    case "sessions":
      return win.set({ showsSidebar: true });
    case "decisions":
      return showDecisions();
    case "project": {
      if (!(await helper(isCurrent))) return void (isCurrent() && ask(UNREACHABLE));
      const path = placeOf(link.path, places());
      return path ? showProject(path) : void ask(INVALID);
    }
    case "new": {
      if (link.project) await helper(isCurrent);
      if (!isCurrent()) return;
      const { isStarting, pictures, queued } = start.get();
      if (isStarting) return void ask(INVALID);
      startNew();
      const isTaken = draftOf(projectDraft(startPlace())).trim() !== "" || pictures.length > 0 || queued !== null;
      if (isTaken && !(await ask("Replace your current draft?", "Replace", "Keep draft"))) return;
      const folder = link.project ? placeOf(link.project, places()) : null;
      if (folder) startNew(folder);
      putDraftOf(projectDraft(startPlace()), link.prompt);
      const source = link.from ? `Draft filled from a link. Source not verified: ${link.from}. Review before sending.` : "Draft filled from an external link. Source not verified. Review before sending.";
      // A link never brings rights along: every change asks.
      start.set({ pictures: [], queued: null, mode: "confirm", approvesAll: false, prepared: link.prompt ? source : null });
      win.set((state) => ({ focus: state.focus + 1 }));
      if (link.project && !folder) void ask(`Couldn’t find project “${link.project}”. Using your current folder instead.`);
      return;
    }
    case "session": {
      if (!(await helper(isCurrent))) return void (isCurrent() && ask(UNREACHABLE));
      try {
        const { session } = await api.getSession(link.id);
        if (!isCurrent()) return;
        putSession(session);
        showSession(session.id, { message: link.message });
        if (!link.file) return;
        // Whether it lies in the project is for the helper to say, which also knows where links in there lead.
        if (/(^|\/)\.env(\.[^/]*)?$/i.test(link.file)) {
          openSide("env");
          win.set({ env: link.file });
        } else openFile({ path: link.file, line: link.line });
      } catch (error) {
        if (!isCurrent()) return;
        const isGone = error instanceof ApiError && error.status === 404;
        if (isGone) win.set({ showsSidebar: true });
        void ask(isGone ? "That session is no longer available." : UNREACHABLE);
      }
    }
  }
}

const places = () => [...app.get().projects.map((one) => one.path), ...app.get().sessions.map((one) => one.workspace_path)];

/** Waits up to ten seconds for the helper and its list. */
async function helper(isCurrent: () => boolean): Promise<boolean> {
  for (let tried = 0; tried < 100; tried += 1) {
    if (!isCurrent()) return false;
    if (app.get().isConnected && app.get().hasLoaded) return true;
    await new Promise((done) => window.setTimeout(done, 100));
  }
  return false;
}
