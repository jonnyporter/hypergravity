import { api } from "../../api/client";
import { app } from "../../state/app";
import type { SessionSummary, TurnWorker } from "../../types/hypergravity";
import { editDraft, readDraft } from "./draft";

/** What is being looked for: the word after an `@`, `#`, `$` or `/` at the end of the message. */
export interface Query {
  marker: string;
  search: string;
  /** What stands before it. */
  before: string;
}

export interface Reference {
  kind: string;
  title: string;
  text: string;
  isSnippet?: boolean;
  worker?: TurnWorker;
}

export const keyOf = (one: Reference): string => (one.worker ? `${one.worker.agent_id}:${one.worker.model_id}:${one.worker.effort ?? ""}` : `${one.kind}\n${one.isSnippet ? one.title : one.text}`);

export function queryIn(message: string): Query | null {
  const { prompt, files } = readDraft(message);
  const token = /\S*$/.exec(prompt)![0];
  const marker = token[0];
  if (!marker || !"@#$/".includes(marker) || token.length > (marker === "@" ? 640 : 201)) return null;
  if (marker === "/" && (token.length !== prompt.length || files.length)) return null;
  return { marker, search: token.slice(1), before: prompt.slice(0, prompt.length - token.length) };
}

export function inserted({ before }: Query, one: Reference, message: string): string {
  if (one.isSnippet) return one.text;
  return editDraft(message, () => ({ prompt: one.worker ? before : `${before}${one.text} ` }));
}

export const workerWords = (one: TurnWorker): string => [one.name, one.name === one.model_name ? null : one.model_name, one.effort].filter(Boolean).join(" · ");
export const tokenOf = (one: TurnWorker): string => `@${one.agent_id}:${one.model_id}${one.effort ? `:${one.effort}` : one.efforts?.length ? ":" : ""}`;

const has = (text: string, search: string) => text.toLocaleLowerCase().includes(search.toLocaleLowerCase());
const matching = (all: Reference[], search: string) => all.filter((one) => !search || has(one.title, search) || (one.worker && has(tokenOf(one.worker), search)));

function workersFor(workers: TurnWorker[], search: string): Reference[] {
  const row = (worker: TurnWorker): Reference => ({ kind: "Agent", title: workerWords(worker), text: "", worker });
  // "agent:model:effort", where the last part may hold colons of its own.
  const [agent, model, ...rest] = search.split(":");
  const effort = rest.length ? rest.join(":") : undefined;
  if (model === undefined) return matching(workers.map(row), search);
  return workers.filter((one) => one.agent_id.toLowerCase() === agent.toLowerCase() && has(one.model_id, model)).flatMap((one) =>
    effort === undefined ? [row(one)] : (one.efforts ?? []).filter((level) => level.startsWith(effort.toLowerCase())).map((level) => row({ ...one, effort: level }))
  );
}

function sessionReference(session: SessionSummary): Reference {
  const name = session.title.slice(0, 100);
  const note = (session.current_focus ?? session.plan_steps?.at(-1)?.title ?? "").slice(0, 200);
  return { kind: "Session", title: name, text: `@[${name}] (${session.id})${note ? ` ${note}` : ""}` };
}

type Found = { path: string; kind?: string | null };
type Listed = { number: number; title: string; url: string };
const listed = (answer: Record<string, unknown> | null, name: string) => ((answer?.[name] as Listed[] | undefined) ?? []);
const isDocument = ({ path, kind }: Found) => ["pdf", "document", "spreadsheet", "presentation"].includes(kind ?? "") || /\.md$/i.test(path);

export async function find(query: Query, session: SessionSummary, commands: string[]): Promise<Reference[]> {
  const path = session.copy_of ?? session.workspace_path;
  const { marker, search } = query;
  if (marker === "/") {
    const saved = await api.listSnippets().catch(() => ({}) as Record<string, string>);
    const snippets = Object.keys(saved).sort().map((name) => ({ kind: "Snippet", title: name, text: saved[name], isSnippet: true }));
    return matching([...commands.map((one) => ({ kind: "Command", title: one, text: one })), ...snippets], search);
  }
  if (marker === "$") {
    const tools = await api.listTools(path).catch(() => null);
    const names = ((tools?.skills ?? []) as Array<{ name?: string; is_muted?: boolean }>).filter((one) => one.name && !one.is_muted).map((one) => one.name!);
    return matching(names.map((name) => ({ kind: "Skill", title: name, text: `$${name}` })), search);
  }
  if (marker === "#") {
    const [issues, requests] = await Promise.all([api.listProjectIssues(path).catch(() => null), api.listProjectRequests(path, { view: "open" }).catch(() => null)]);
    const row = (kind: string) => (one: Listed) => ({ kind, title: `#${one.number} ${one.title}`, text: one.url });
    return matching([...listed(issues, "issues").map(row("Issue")), ...listed(requests, "requests").map(row("Pull request"))], search);
  }
  const workers = await api.turnWorkers(session.id).catch(() => [] as TurnWorker[]);
  if (search.includes(":")) {
    const exact = workersFor(workers, search);
    if (exact.length) return exact;
  }
  const names = (await api.searchFileNames({ session: session.id }, search, 40).catch(() => null)) as { files?: Found[] } | null;
  const files = (names?.files ?? []).filter((one) => one.kind !== "env" && one.kind !== "secret").map((one) => ({ kind: isDocument(one) ? "Document" : "File", title: one.path, text: `@${one.path}` }));
  const { sessions, projects } = app.get();
  const others = [...sessions.filter((one) => one.id !== session.id).map(sessionReference), ...projects.map((one) => ({ kind: "Project", title: one.name, text: `@${one.path}` }))];
  const who = workersFor(workers, search);
  return [...who.filter((one) => !one.worker?.blocked), ...files, ...matching(others, search), ...who.filter((one) => one.worker?.blocked)];
}
