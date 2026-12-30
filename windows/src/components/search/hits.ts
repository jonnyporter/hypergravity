import { folderName, listSessions } from "../../model/sessions";
import { nameOf } from "../../model/words";
import type { AppState } from "../../state/app";
import type { ProjectSummary, SearchSessionsResponse, SessionSummary } from "../../types/hypergravity";
import { shortPath } from "../pc/tools/model";

export interface SessionHit {
  session: SessionSummary;
  /** What in it has the words. Without it the title or the folder has them. */
  match: { in: string; text: string; from: number; to: number; message: string | null } | null;
}

export interface SessionAnswer {
  hits: SessionHit[];
  hasMore: boolean;
  isIndexing: boolean;
}

const plain = (text: string) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
export const wordsIn = (query: string): string[] => query.trim().split(/\s+/).filter(Boolean);

/** Every word is somewhere in it, whatever its case and accents. */
export function hasWords(text: string, query: string): boolean {
  const all = plain(text);
  return wordsIn(query).every((word) => all.includes(plain(word)));
}

/** Those whose title begins with the words come first, then those that have them in it. */
export function ranked<Item>(items: Item[], query: string, titleOf: (item: Item) => string, textOf: (item: Item) => string): Item[] {
  const start = query.trim().toLowerCase();
  const rank = (item: Item) => {
    const title = titleOf(item).toLowerCase();
    return title.startsWith(start) ? 0 : title.includes(start) ? 1 : 2;
  };
  return items.filter((item) => hasWords(textOf(item), query)).sort((a, b) => rank(a) - rank(b));
}

const FEW_PROJECTS = 4;
export function projectHits(projects: ProjectSummary[], query: string): ProjectSummary[] {
  const found = projects.filter(({ name, path }) => hasWords([name || nameOf(path), shortPath(path), path].join(" "), query));
  return wordsIn(query).length ? found : found.slice(0, FEW_PROJECTS);
}

/** In the order of the list, then those put aside, then the others that were open, such as archived ones. */
export function knownSessions({ sessions, projects, details }: AppState, order: "state" | "project"): SessionSummary[] {
  const list = listSessions(sessions, order, projects);
  const open = Object.values(details).map((detail) => detail.session).sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  const seen = new Set<string>();
  return [...list.all, ...list.later, ...open].filter((one) => !seen.has(one.id) && seen.add(one.id));
}

export const localHits = (sessions: SessionSummary[], query: string): SessionHit[] =>
  sessions.filter((one) => hasWords([one.title, folderName(one), one.current_focus ?? ""].join(" "), query)).map((session) => ({ session, match: null }));

/** Those of the helper come first. What is known here about a session is newer. */
export function mergedHits(found: SessionHit[], known: SessionSummary[], query: string): SessionHit[] {
  const now = new Map(known.map((one) => [one.id, one]));
  const hits = new Map(found.map((hit) => [hit.session.id, { ...hit, session: now.get(hit.session.id) ?? hit.session }]));
  for (const hit of localHits(known, query)) if (!hits.has(hit.session.id)) hits.set(hit.session.id, hit);
  return [...hits.values()];
}

export function readAnswer(reply: SearchSessionsResponse): SessionAnswer {
  const hits = (reply.results ?? []).flatMap((one): SessionHit[] => {
    const session = one.session as SessionSummary | undefined;
    if (!session?.id) return [];
    const match = one.match as { in?: string; text?: string; at?: number[]; message_id?: string | null } | null | undefined;
    if (!match?.text) return [{ session, match: null }];
    const [start = 0, length = 0] = Array.isArray(match.at) ? match.at : [];
    const from = Math.min(Math.max(start, 0), match.text.length);
    return [{ session, match: { in: match.in ?? "", text: match.text, from, to: Math.min(from + Math.max(length, 0), match.text.length), message: match.message_id || null } }];
  });
  return { hits, hasMore: reply.has_more === true, isIndexing: reply.is_indexing === true };
}

const PLACES: Record<string, { label: string; isCode: boolean }> = {
  branch: { label: "Branch", isCode: true },
  file: { label: "File", isCode: true },
  pr: { label: "Pull request", isCode: true },
  project: { label: "Project", isCode: false },
};

/** The words around what was found, unless the title already says all of it. */
export function snippetOf({ session, match }: SessionHit): { label: string | null; isCode: boolean; before: string; found: string; after: string } | null {
  if (!match?.text.trim() || (match.in === "title" && match.text.trim() === session.title)) return null;
  const { text, from, to } = match;
  const place = PLACES[match.in];
  return { label: place?.label ?? null, isCode: place?.isCode ?? false, before: text.slice(0, from), found: text.slice(from, to), after: text.slice(to) };
}
