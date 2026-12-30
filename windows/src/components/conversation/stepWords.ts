import type { MarkKind } from "../../graphics/markBody";
import { count, nameOf, number } from "../../model/words";
import type { ApprovalRequest, ToolCallItem } from "../../types/hypergravity";
import { diffOf, type FileDiff } from "../side/diff";

/** Turns the tools' own names into sentences, as `StepWords` in `Steps.swift`. No tool name reaches the screen. */

export interface StepText {
  words: string;
  /** The file or the command, as code. */
  code?: string;
  rest: string;
  isBad: boolean;
  counts?: { added: number; removed: number };
  /** How many seconds it took. */
  seconds?: number;
}

const textIs = (words: string, more: Partial<StepText> = {}): StepText => ({ words, rest: "", isBad: false, ...more });
export const plainText = (one: StepText): string => one.words + (one.code ? ` ${one.code}` : "") + one.rest;

type Arguments = Record<string, unknown>;
const parsed = new WeakMap<ToolCallItem, Arguments>();

export function argumentsOf(tool: ToolCallItem): Arguments {
  let known = parsed.get(tool);
  if (!known) parsed.set(tool, (known = readArguments(tool.arguments_json)));
  return known;
}

function readArguments(raw: string): Arguments {
  try {
    const value: unknown = JSON.parse(raw);
    return value && typeof value === "object" && !Array.isArray(value) ? (value as Arguments) : {};
  } catch {
    return {};
  }
}

const textOf = (values: Arguments, key: string): string | undefined => {
  const value = values[key];
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
};
const wholeOf = (values: Arguments, key: string): number | undefined => (Number.isInteger(values[key]) ? (values[key] as number) : undefined);

/** Null where nothing would show. */
export function changeOf(diff: string | null | undefined): FileDiff | null {
  const read = diff ? diffOf(diff) : null;
  return read && (read.added || read.removed) ? read : null;
}

/** Tools that only look. Several in a row share one line. */
const LOOKS = new Set([
  "read_file", "read_document", "list_dir", "find_files", "search_files", "git_status", "git_diff", "update_plan", "update_focus",
  "web_search", "web_fetch", "describe_tool", "use_skill",
]);
export const isLook = (name: string): boolean => LOOKS.has(name);

/** How a step ended that did not do what it was for. */
const ENDINGS = ["denied", "stopped", "skipped", "not allowed", "timed out", "failed"] as const;
type Ending = (typeof ENDINGS)[number];

function endingOf(tool: ToolCallItem): Ending | null {
  if (tool.status !== "rejected" && tool.status !== "error") return null;
  switch (tool.stop_reason) {
    case "Interrupted":
    case "Cancelled":
      return "stopped";
    case "Skipped":
      return "skipped";
    case "Blocked":
      return "not allowed";
  }
  if (typeof tool.timed_out === "boolean") return tool.status === "rejected" ? "denied" : tool.timed_out ? "timed out" : "failed";
  // Older helpers and saved conversations only have output for some endings.
  const output = tool.output ?? "";
  if (output.startsWith("Interrupted") || output.startsWith("Cancelled")) return "stopped";
  if (output.startsWith("Skipped")) return "skipped";
  if (output.startsWith("Blocked")) return "not allowed";
  if (tool.status === "rejected") return "denied";
  return output.startsWith("Command timed out") ? "timed out" : "failed";
}

export const isStopped = (tool: ToolCallItem): boolean => endingOf(tool) === "stopped";
const isNotDone = (ending: Ending) => ending !== "timed out" && ending !== "failed";

/** What a tool does, in the forms that a line about it needs: "Reading", "Read", "read" for what it did not do. */
interface Doing {
  now: string;
  past: string;
  plain: string;
  /** Between that and the name: "for" in "Searched for App". */
  link?: string;
  name?: string;
  after?: string;
  /** Where the name is not known: "a file". */
  any?: string;
}

const doingIs = (now: string, past: string, plain: string, more: Partial<Doing> = {}): Doing => ({ now, past, plain, ...more });
const reading = (more: Partial<Doing>) => doingIs("Reading", "Read", "read", more);
const writing = (more: Partial<Doing>) => doingIs("Writing", "Wrote", "write", more);
const looking = (more: Partial<Doing>) => doingIs("Looking", "Looked", "look", more);
const searching = (more: Partial<Doing>) => doingIs("Searching", "Searched", "search", more);
const checking = (more: Partial<Doing>) => doingIs("Checking", "Checked", "check", more);
const using = (more: Partial<Doing>) => doingIs("Using", "Used", "use", more);
const loading = (more: Partial<Doing>) => doingIs("Loading", "Loaded", "load", more);

/** The server and the page, without what a program needs in between. */
function webPlace(address: string): string {
  try {
    const url = new URL(address);
    return url.host + (url.pathname === "/" ? "" : url.pathname);
  } catch {
    return address;
  }
}

/** The first line as it stands, for a command that waits for a yes: nothing after an && may be missing there. */
function firstLine(command: string): string {
  const lines = command.split(/\r?\n/).filter(Boolean);
  return lines.length > 1 ? `${lines[0]} …` : (lines[0] ?? command);
}

export function shortCommand(command: string): string {
  const lines = command.split(/\r?\n/).filter(Boolean);
  let line = (lines[0] ?? command).trim();
  let isCut = lines.length > 1;
  // Only a plain change of folder goes. Anything else in front of the && stays in sight.
  const chain = line.indexOf("&& ");
  if (line.startsWith("cd ") && chain >= 0 && !/[;|&`$()<>]/.test(line.slice(0, chain))) line = line.slice(chain + 3);
  const next = line.includes(" && ") ? line.indexOf(" && ") : line.indexOf(" ; ");
  if (next > 0 && line.slice(0, next).trim()) {
    line = line.slice(0, next).trim();
    isCut = true;
  }
  if (line.length > 72) {
    line = line.slice(0, 71).trim();
    isCut = true;
  }
  return isCut ? `${line} …` : line;
}

function skillFile(values: Arguments): string | undefined {
  const path = textOf(values, "path");
  if (!path || path.endsWith("/")) return undefined;
  const leaf = nameOf(path);
  return !leaf || [".", "..", "/"].includes(leaf) || leaf.toLowerCase() === "skill.md" ? undefined : leaf;
}

export const isSwarm = (tool: ToolCallItem): boolean => tool.name === "helper" && textOf(argumentsOf(tool), "kind") === "swarm";

/** The exact model stays visible even when the Agents panel is closed. */
export function helperLabel(tool: ToolCallItem): string | undefined {
  if (tool.name !== "helper" || isSwarm(tool)) return undefined;
  const values = argumentsOf(tool);
  const [agent, model] = [textOf(values, "agent"), textOf(values, "model_name")];
  return agent && model && model !== agent ? `${agent} · ${model}` : agent;
}

export function providerOf(tool: ToolCallItem): string | undefined {
  const values = argumentsOf(tool);
  return textOf(values, "provider") ?? textOf(values, "agent_id");
}

/** The session in which another agent does what this step asks for. */
export const askedSession = (tool: ToolCallItem): string | undefined => (tool.name === "helper" ? textOf(argumentsOf(tool), "session") : undefined);
export const askedTask = (tool: ToolCallItem): string | undefined =>
  tool.name === "helper" ? (textOf(argumentsOf(tool), "task") ?? textOf(argumentsOf(tool), "prompt")) : undefined;

function swarmDoing(values: Arguments): Doing {
  const agent = textOf(values, "agent") ?? "Swarm";
  const many = wholeOf(values, "worker_count") ?? 1;
  switch (textOf(values, "swarm_action")) {
    case "add":
      return doingIs("Starting", "Started", "start", { name: many > 1 ? `${number(many)} ${agent} swarm agents` : `swarm agent ${agent}` });
    case "kill":
      return doingIs("Stopping", "Stopped", "stop", { name: `swarm agent ${agent}` });
    case "model": {
      const model = textOf(values, "model");
      return doingIs("Switching", "Switched", "switch", { name: agent, after: model && ` to ${model}` });
    }
    default:
      return checking({ name: "swarm status" });
  }
}

function helperDoing(tool: ToolCallItem, values: Arguments): Doing {
  if (isSwarm(tool)) return swarmDoing(values);
  const agent = helperLabel(tool);
  const task = textOf(values, "task");
  if (!agent) return doingIs("Using another agent", "Used another agent", "use another agent", { link: "for", name: task && shortCommand(task) });
  const [phase, owner] = [textOf(values, "phase"), wholeOf(values, "owner")];
  if (phase && owner !== undefined && textOf(values, "team_id")) {
    const files = Array.isArray(values.files) ? (values.files as unknown[]).filter((one): one is string => typeof one === "string") : [];
    return doingIs("Agents", "Agents", "Agents", { link: agent, name: [`${owner} · ${phase}`, ...files.slice(0, 2)].join(" · "), any: agent });
  }
  const line = task?.split(/\r?\n/)[0];
  return doingIs("Asking", "Asked", "ask", { link: agent, name: line && (line === task ? line : `${line} …`), any: agent });
}

function doingOf(tool: ToolCallItem): Doing {
  const values = argumentsOf(tool);
  const value = (key: string) => (typeof values[key] === "string" && values[key] ? values[key] : undefined);
  const path = value("path");
  const file = path && nameOf(path);
  switch (tool.name) {
    case "run_command": {
      const command = value("command");
      const isAsked = tool.status === "pending_approval";
      const name = (isAsked ? undefined : textOf(values, "summary")) ?? (command && (isAsked ? firstLine(command) : shortCommand(command)));
      return doingIs("Running", "Ran", "run", { name, any: "a command" });
    }
    case "edit_file":
    case "write_file":
      return tool.name === "write_file" && (changeOf(tool.diff_preview)?.isNewFile ?? true)
        ? writing({ name: file, any: "a file" })
        : doingIs("Changing", "Changed", "change", { name: file, any: "a file" });
    case "read_file":
      return reading({ name: file, any: "a file" });
    case "read_document": {
      if (values.ocr !== true) return reading({ name: file, any: "a document" });
      const [start, end] = [wholeOf(values, "page_start") ?? 0, wholeOf(values, "page_end") ?? 0];
      const pages = start > 0 ? ` ${end > start ? `pages ${number(start)} to ${number(end)}` : `page ${number(start)}`} of` : "";
      return doingIs(`Reading text from${pages}`, `Read text from${pages}`, `read text from${pages}`, { name: file, any: "a document" });
    }
    case "write_document":
      return writing({ name: file, any: "a document" });
    case "list_dir":
      return looking({ link: "in", name: path === "." ? undefined : file, any: "in the folder" });
    case "find_files":
      return looking({ link: "for", name: value("pattern"), any: "for files" });
    case "search_files":
      return searching({ link: "for", name: value("query"), any: "files" });
    case "git_status":
      return checking({ any: "changes" });
    case "git_diff":
      return doingIs("Viewing", "Viewed", "view", { link: "changes in", name: file, any: "changes" });
    case "update_plan":
      return doingIs("Updating", "Updated", "update", { any: "plan" });
    case "update_focus":
      return doingIs("Moving", "Moved", "move", { any: "to the next step" });
    case "web_search":
      return doingIs("Searching the web", "Searched the web", "search the web", { link: "for", name: value("query") });
    case "web_fetch": {
      const url = value("url");
      return reading({ name: url && webPlace(url), any: "a web page" });
    }
    case "describe_tool": {
      const [server, name, query] = [textOf(values, "server"), textOf(values, "tool"), textOf(values, "query")];
      const after = server && ` on ${server}`;
      if (name) return checking({ link: "tool", name, after });
      if (query) return checking({ link: "tools for", name: query, after });
      return checking(server ? { link: "tools on", name: server } : { any: "tools" });
    }
    case "call_tool": {
      const [server, name] = [textOf(values, "server"), textOf(values, "tool")];
      if (name) return using({ name, after: server && ` on ${server}` });
      return using(server ? { link: "a tool on", name: server } : { any: "a tool" });
    }
    case "use_skill": {
      const [name, part, query] = [textOf(values, "name"), skillFile(values), textOf(values, "query")];
      if (part) return loading({ name: part, after: ` from ${name ?? "a skill"}` });
      if (name) return loading({ link: "skill", name });
      return query ? searching({ link: "skills for", name: query }) : loading({ any: "a skill" });
    }
    case "helper":
      return helperDoing(tool, values);
    default: {
      // `mcp__server__tool`, as other agents name what a connected tool does.
      const parts = tool.name.split("__");
      if (parts.length > 2 && parts[0] === "mcp") return using({ name: parts.slice(2).join(" ").replace(/_/g, " "), after: ` on ${parts[1]}` });
      return using({ name: value("tool") ?? tool.name.replace(/_/g, " ") });
    }
  }
}

function sentence(one: Doing, words: string, rest = "", isBad = false): StepText {
  const end = one.name === undefined ? one.any : one.link;
  return textIs(end ? `${words} ${end}` : words, { code: one.name, rest: (one.after ?? "") + rest, isBad });
}

/** "3 failed", where the output of a command says how many. */
function failures(tool: ToolCallItem): string | undefined {
  for (const [, many] of (tool.output ?? "").matchAll(/\b(\d{1,6}) (failed|failures?|errors?)\b/g)) if (Number(many)) return `${many} failed`;
  return undefined;
}

export function describeTool(tool: ToolCallItem): StepText {
  const ending = endingOf(tool);
  const isError = tool.status === "error";
  if (tool.name === "ask_user") {
    if (!ending) return textIs(tool.status === "completed" ? "Question answered" : "Waiting for your answer");
    if (ending === "denied") return textIs("Question unanswered");
    return isNotDone(ending) ? textIs("Question unanswered", { rest: `, ${ending}`, isBad: isError }) : textIs("Couldn’t ask a question", { isBad: true });
  }
  const one = doingOf(tool);
  // The other session started, even if its work ended early.
  if (ending && askedSession(tool)) return sentence(one, one.past, `, ${ending}`, isError);
  if (ending && isNotDone(ending)) {
    // What was stopped had begun.
    const plain = tool.name === "run_command" && ending === "stopped" ? "finish" : one.plain;
    return sentence(one, `Didn’t ${plain}`, `, ${ending}`, isError);
  }
  if (ending) {
    // A command that fails has run. Anything else did nothing.
    if (tool.name === "run_command") return sentence(one, one.past, `, ${ending === "failed" ? (failures(tool) ?? ending) : ending}`, true);
    return sentence(one, `Couldn’t ${one.plain}`, ending === "failed" ? "" : `, ${ending}`, true);
  }
  // One that waits for a yes or an answer has not done it yet either.
  const said = sentence(one, tool.status === "completed" ? one.past : one.now);
  const diff = ["edit_file", "write_file"].includes(tool.name) ? changeOf(tool.diff_preview) : null;
  return diff ? { ...said, counts: { added: diff.added, removed: diff.removed } } : said;
}

/** Several looks in a row on one line: "Read 6 files, searched 2 times". What did not work stands at the end. */
export function describeLooks(tools: ToolCallItem[]): StepText {
  const endings = tools.map(endingOf).filter((one): one is Ending => one !== null);
  const rest = ENDINGS.flatMap((ending) => {
    const many = endings.filter((one) => one === ending).length;
    return many ? [`, ${many} ${ending}`] : [];
  }).join("");
  if (endings.length === tools.length) {
    const first = describeTool(tools[0]);
    const after = doingOf(tools[0]).after ?? "";
    // All for the same reason: the first says it for them.
    const why = endings.every((one) => one === endings[0]) ? (first.rest.startsWith(after) ? first.rest.slice(after.length) : first.rest) : rest;
    return { ...first, rest: `${after} and ${tools.length - 1} more${why}` };
  }
  const done = tools.filter((one) => !endingOf(one));
  const many = (...names: string[]) => done.filter((one) => names.includes(one.name)).length;
  const parts: string[] = [];
  const add = (value: number, words: (value: number) => string) => value > 0 && parts.push(words(value));
  add(new Set(done.filter((one) => one.name === "read_file" || one.name === "read_document").map((one) => argumentsOf(one).path ?? one.id)).size, (one) => `read ${count(one, "file")}`);
  add(many("list_dir"), (one) => `looked in ${count(one, "folder")}`);
  add(many("web_search", "web_fetch"), () => "checked the web");
  add(many("search_files", "find_files"), (one) => (one === 1 ? "searched once" : `searched ${number(one)} times`));
  add(many("git_status", "git_diff"), () => "checked changes");
  add(many("update_plan", "update_focus"), () => "updated plan");
  add(many("describe_tool"), (one) => `checked ${count(one, "tool")}`);
  const skills = done.filter((one) => one.name === "use_skill").map(argumentsOf);
  const unnamed = skills.filter((one) => !textOf(one, "name"));
  const files = unnamed.filter((one) => skillFile(one));
  const looks = unnamed.filter((one) => !skillFile(one) && textOf(one, "query"));
  add(new Set(skills.flatMap((one) => textOf(one, "name") ?? [])).size + unnamed.length - files.length - looks.length, (one) => `loaded ${count(one, "skill")}`);
  add(files.length, (one) => `loaded ${count(one, "skill file")}`);
  add(looks.length, (one) => (one === 1 ? "searched skills" : `searched skills ${number(one)} times`));
  const words = parts.join(", ");
  return textIs(words.charAt(0).toUpperCase() + words.slice(1), { rest });
}

/** The file that a step is about, and the first line that it changed or read. */
export function spotOf(tools: ToolCallItem[]): { path: string; line?: number } | null {
  const [tool] = tools;
  if (tools.length !== 1 || !["edit_file", "write_file", "read_file", "read_document", "write_document", "git_diff"].includes(tool.name)) return null;
  const path = textOf(argumentsOf(tool), "path");
  return path ? { path, line: changeOf(tool.diff_preview)?.firstLine ?? wholeOf(argumentsOf(tool), "start_line") } : null;
}

export function markOfTool(tool: ToolCallItem): MarkKind {
  switch (tool.status) {
    case "running":
      return "working";
    case "pending_approval":
    case "waiting_answer":
      return "waiting";
    case "completed":
      return "arrived";
    case "rejected":
      return "unfinished";
    case "error":
      return "failed";
  }
}

export const hasDetails = (tool: ToolCallItem): boolean =>
  tool.name === "run_command" || tool.name === "helper" || Boolean(tool.diff_preview) || Boolean(tool.output);

/** The output without the lines that only the model needs. */
export function readableOutput(tool: ToolCallItem): string | null {
  if (!tool.output) return null;
  if (tool.name !== "run_command") return tool.output;
  const output = tool.output
    .split(/\r?\n/)
    .filter((line) => !["exit_code: 0", "stdout:", "stderr:"].includes(line))
    .map((line) => (line.startsWith("exit_code: ") ? `Exited with code ${line.slice(11)}` : line))
    .join("\n")
    .replace(/^\n+|\n+$/g, "");
  return output || null;
}

// A thought in few words

/** Its first sentence, without marks for headings and the like. */
export function gist(thought: string): string | null {
  for (const line of thought.split(/\r?\n/)) {
    const bare = line.trim();
    // Models repeat the tags around what they were given ("<project_instructions"). Nobody else has to read them.
    if (/^<[/\p{L}]/u.test(bare) && (bare.endsWith(">") || !bare.includes(" "))) continue;
    const plain = bare.replace(/\*\*|`/g, "").replace(/^[#>*\-\s]+|[#>*\-\s]+$/g, "");
    if (!/\p{L}/u.test(plain)) continue;
    const end = plain.search(/[.?!] /);
    // "1. Look at the file" is cut after the number otherwise.
    return end >= 12 ? plain.slice(0, end) : plain;
  }
  return null;
}

/** The last words of a thought under way. */
export function tail(thought: string, limit = 700): string {
  if (thought.length <= limit) return thought;
  const end = thought.slice(-limit);
  return `… ${end.slice(end.search(/\s/) + 1)}`;
}

// Approvals

export interface ApprovalText {
  /** "Change Delivery.swift?" */
  title: string;
  /** The same as a statement: words, a file or command, the rest. */
  wants: string;
  code?: string;
  rest: string;
  path?: string;
  command?: string;
  diff?: string;
  isCommand: boolean;
}

export function approvalText(approval: ApprovalRequest): ApprovalText {
  const values = readArguments(approval.arguments_json);
  const path = textOf(values, "path");
  const change = changeOf(approval.diff_preview);
  const file = path && nameOf(path);
  const is = (title: string, wants: string, code?: string, rest = ""): ApprovalText => ({
    title, wants, code, rest, path, diff: change ? (approval.diff_preview ?? undefined) : undefined, isCommand: false,
  });
  switch (approval.tool_name) {
    case "run_command": {
      const command = approval.command ?? textOf(values, "command");
      const code = command && inOneLine(command);
      return { ...is("Run this command?", code ? "Waiting to run" : "Waiting to run a command", code || undefined), command, isCommand: true };
    }
    case "edit_file":
    case "write_file": {
      if (!file) break;
      const rest = change ? `, ${changeWords(change)}` : "";
      return approval.tool_name === "write_file" && change?.isNewFile
        ? is(`Create ${file}?`, "Waiting to create", file, rest)
        : is(`Change ${file}?`, "Waiting to change", file, rest);
    }
    case "web_fetch": {
      const url = textOf(values, "url");
      if (url) return is("Read this web page?", "Waiting to read", webPlace(url));
      break;
    }
    case "web_search": {
      const query = textOf(values, "query");
      return is("Search the web?", query ? "Waiting to search the web for" : "Waiting to search the web", query);
    }
  }
  const tool = textOf(values, "tool");
  return tool ? is(`Use ${tool}?`, "Waiting to use", tool) : is("Allow this step?", "Waiting for approval to continue");
}

/** In one line, with the file or command between backticks. */
export const approvalLine = (one: ApprovalText): string => (one.code ? `${one.wants} \`${one.code.replace(/`/g, "'")}\`${one.rest}` : one.wants);

function changeWords({ added, removed }: { added: number; removed: number }): string {
  if (!removed) return `${count(added, "line")} added`;
  if (!added) return `${count(removed, "line")} removed`;
  return `${count(added, "line")} added and ${number(removed)} removed`;
}

/** The command as it is, with nothing left out unless it ends in "…". */
function inOneLine(command: string): string {
  const all = command.trim();
  const start = all.split(/\r?\n/)[0].slice(0, 120);
  return start.length < all.length ? `${start} …` : start;
}

/** Characters that do not show could make a command look like another one. */
export const hidesSomething = (command: string): boolean => /\p{Cf}|[^\P{Cc}\n\t]/u.test(command);

/** The command stands in the conversation, so the row can only allow what can be read there right now. */
export function canAllowHere(approval: ApprovalRequest, isInSight: boolean): boolean {
  const one = approvalText(approval);
  if (one.isCommand) return isInSight && Boolean(one.command?.trim()) && !hidesSomething(one.command ?? "");
  return isInSight || (one.diff !== undefined && one.path !== undefined);
}

/** What the tool was given, laid out for reading. */
export function readableArguments(approval: ApprovalRequest): string {
  try {
    return JSON.stringify(JSON.parse(approval.arguments_json), null, 2);
  } catch {
    return approval.arguments_json;
  }
}
