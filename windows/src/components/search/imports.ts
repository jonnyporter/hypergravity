import { ApiError } from "../../api/client";
import { count, nameOf, parseTime } from "../../model/words";
import { shortPath } from "../pc/tools/model";

/** Conversations of other tools, as `ImportedWork.swift` reads and says them. */

export interface Conversation {
  id: string;
  source: string;
  sourceID: string;
  title: string;
  project: string;
  projectName: string;
  updatedAt: string | null;
  messages: number;
  isNative: boolean;
  summary: string;
  /** The session that goes on with it already. */
  session: string | null;
}

export interface ImportsPage {
  items: Conversation[];
  total: number;
  isScanning: boolean;
  scannedAt: string | null;
  sources: Array<{ id: string; error: string | null }>;
}

export interface ConversationGroup {
  key: string;
  name: string;
  project: string;
  items: Conversation[];
}

export const SOURCES: Array<[string, string]> = [["claude", "Claude Code"], ["codex", "Codex"], ["pi", "Pi"], ["t3code", "T3 Code"]];
export const sourceName = (source: string): string => SOURCES.find(([id]) => id === source.toLowerCase())?.[1] ?? (source || "Other");

type Raw = Record<string, unknown>;
const list = (value: unknown): Raw[] => (Array.isArray(value) ? (value as Raw[]) : []);
const text = (value: unknown): string => (typeof value === "string" ? value.trim() : "");
const amount = (value: unknown): number => (typeof value === "number" && value > 0 ? value : 0);

export function readPage(reply: Raw): ImportsPage {
  const items = list(reply.groups).flatMap((group) =>
    list(group.items).map((item): Conversation => {
      const project = text(item.project) || text(group.project);
      const id = text(item.id);
      const sourceID = text(item.source_id);
      const isNew = !text(item.existing_session_id);
      const source = text(item.source);
      return {
        id,
        source,
        sourceID,
        title: text(item.title) || sourceID || id,
        project,
        projectName: text(item.project_name) || text(group.name) || nameOf(project),
        updatedAt: text(item.updated_at) || null,
        messages: amount(item.message_count),
        isNative: isNew && text(item.resume_kind) === "native" && commandOf(source, sourceID) !== null,
        summary: text(item.summary),
        session: text(item.existing_session_id) || null,
      };
    })
  );
  return {
    items: items.filter((item) => item.id),
    total: Math.max(amount(reply.total), items.length),
    isScanning: reply.is_scanning === true,
    scannedAt: text(reply.scanned_at) || null,
    sources: list(reply.sources).map((source) => ({ id: text(source.id), error: text(source.error) || null })),
  };
}

const time = (item: Conversation) => parseTime(item.updatedAt)?.getTime() ?? -Infinity;

/** By project, with the one somebody worked in last at the top. */
export function groupsOf(items: Conversation[]): ConversationGroup[] {
  const groups = new Map<string, ConversationGroup>();
  for (const item of [...items].sort((a, b) => time(b) - time(a) || a.title.localeCompare(b.title) || a.id.localeCompare(b.id))) {
    const key = item.project || `name:${item.projectName}`;
    const group = groups.get(key) ?? { key, name: item.projectName || "Other", project: item.project, items: [] };
    group.items.push(item);
    groups.set(key, group);
  }
  return [...groups.values()];
}

function commandOf(source: string, id: string): string | null {
  if (source === "claude") return id ? `claude --resume ${id}` : "claude --resume";
  return source === "codex" ? "thread/resume" : null;
}

export const wayOf = (item: Conversation): string =>
  item.session ? "Already in Hypergravity" : item.isNative ? "Resumes directly" : "Starts with summary and file link";

export const messagesOf = (item: Conversation): string => count(item.messages, "message");

export function footerNote(item: Conversation, inCopy: boolean): string {
  if (item.session) return "Already in Hypergravity";
  if (inCopy) return "Opens a copy with a redacted summary and file link.";
  if (!item.isNative) return "Starts a new session with a redacted summary and a link to the original file.";
  const opens = `Opens in ${item.project ? shortPath(item.project) : item.projectName} using ${commandOf(item.source, item.sourceID)}.`;
  return item.source === "codex" ? `${opens} Earlier turns stay in Codex until your next reply.` : opens;
}

export const sourceProblem = ({ id, error }: { id: string; error: string | null }): string =>
  error ?? (id === "t3code" ? "Couldn’t read T3 Code’s data on this computer. Other tools were still scanned." : `Couldn’t read ${sourceName(id)} on this computer. Other tools were still scanned.`);

/** Its file was moved or deleted since the scan. */
export const isFileGone = (error: unknown): boolean => error instanceof ApiError && error.body?.code === "source_file_missing";

const UNREACHABLE = "Couldn’t reach Hypergravity on this computer. Your original files are unchanged.";
export const NO_SUMMARY = "Original file is missing and there’s no saved summary. Other files stayed unchanged.";

/** The words of the helper where it has some of its own. */
export function problemOf(error: unknown, otherwise: string): string {
  if (error instanceof ApiError && error.isUnreachable) return UNREACHABLE;
  const words = error instanceof Error ? error.message.trim() : "";
  return !words || /^Your computer couldn’t do that \(/.test(words) ? otherwise : words;
}
