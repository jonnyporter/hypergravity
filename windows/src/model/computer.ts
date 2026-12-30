import type { ApprovalDecision, ApprovalRequest, ComputerApp } from "../types/hypergravity";

/** A question about work in another app, out of the arguments of an approval, as `ComputerQuestion` in `ComputerWork.swift`. */
export interface ComputerQuestion {
  kind: "app" | "site" | "files" | "clipboard" | "typing" | "script" | "step" | "other";
  title: string;
  text: string;
  app: ComputerApp | null;
  window: string;
  /** What will happen, for whoever can't see the picture, and all of what would be typed or run. */
  lines: Array<{ name: string; value: string }>;
  read: string | null;
  readTexts: Array<{ source: string; text: string }>;
  picture: string | null;
  /** What will be pressed, in parts of the picture's width and height. */
  frame: { x: number; y: number; width: number; height: number } | null;
  choices: Array<{ decision: ApprovalDecision; words: string; isFilled: boolean }>;
}

const KINDS = ["app", "site", "files", "clipboard", "typing", "script", "step"] as const;
const DECISIONS: ApprovalDecision[] = ["approve", "reject", "approve_session", "approve_always", "approve_hook", "allow_site"];

const text = (value: unknown): string => (typeof value === "string" ? value : "");
const list = (value: unknown): Array<Record<string, unknown>> =>
  Array.isArray(value) ? value.filter((one): one is Record<string, unknown> => typeof one === "object" && one !== null) : [];

/** Null for every other approval. */
export function questionOf(approval: Pick<ApprovalRequest, "arguments_json">): ComputerQuestion | null {
  let raw: Record<string, unknown>;
  try {
    const parsed: unknown = JSON.parse(approval.arguments_json);
    if (typeof parsed !== "object" || parsed === null) return null;
    raw = parsed as Record<string, unknown>;
  } catch {
    return null;
  }
  const title = text(raw.title);
  if (typeof raw.kind !== "string" || !title || !Array.isArray(raw.choices)) return null;

  const lines: ComputerQuestion["lines"] = [];
  const add = (name: string, value: unknown) => {
    if (text(value)) lines.push({ name, value: text(value) });
  };
  add("Site", raw.site);
  add("Address", raw.address);
  add("File", raw.file);
  for (const field of list(raw.fields)) {
    const value = text(field.value);
    const length = typeof field.length === "number" ? field.length : 0;
    lines.push({ name: text(field.name), value: length > value.length ? `${value}\nMore not shown, ${length} characters total.` : value });
  }
  add("Text to type", raw.writes);
  add("Script", raw.script);

  const choices: ComputerQuestion["choices"] = [];
  for (const choice of list(raw.choices)) {
    const decision = choice.decision as ApprovalDecision;
    if (!text(choice.words) || !DECISIONS.includes(decision) || choices.some((one) => one.decision === decision)) continue;
    const isFilled = decision !== "reject" && !choices.some((one) => one.isFilled);
    choices.push({ decision, words: text(choice.words), isFilled });
  }
  // A yes is never made up for a question that this app does not know.
  if (!choices.some((one) => one.decision === "reject")) choices.push({ decision: "reject", words: "No", isFilled: false });

  const app = raw.app as ComputerApp | undefined;
  return {
    kind: KINDS.find((one) => one === raw.kind) ?? "other",
    title,
    text: text(raw.text),
    app: app && typeof app === "object" && text(app.id) ? app : null,
    window: text(raw.window),
    lines,
    read: text(raw.read) || null,
    readTexts: list(raw.read_texts).map((one) => ({ source: text(one.source), text: text(one.text) })),
    picture: text(raw.picture) || null,
    frame: placeOf(raw.frame),
    choices,
  };
}

function placeOf(raw: unknown): ComputerQuestion["frame"] {
  if (!Array.isArray(raw) || raw.length !== 4 || !raw.every((one) => typeof one === "number" && one >= 0 && one <= 1)) return null;
  const [x, y, width, height] = raw as number[];
  return width > 0 && height > 0 ? { x, y, width, height } : null;
}

const RANKS: Record<string, number> = { to: 0, cc: 0, bcc: 0, recipient: 0, payee: 0, email: 0, name: 0, amount: 1, total: 1, price: 1, sum: 1, subject: 2, item: 2, description: 2, message: 2, body: 2 };

/** Who gets it and how much comes first where there is little room. */
export function reviewLines(question: ComputerQuestion): ComputerQuestion["lines"] {
  const rank = (name: string) => RANKS[name.toLowerCase().replace(/^[\s:]+|[\s:]+$/g, "")] ?? 3;
  return question.lines.map((line, index) => ({ line, index })).sort((a, b) => rank(a.line.name) - rank(b.line.name) || a.index - b.index).map(({ line }) => line);
}

/** Whether the yes that a card shows still stands. It belongs to one question, with its picture and its step. */
export function standingOf(shown: ApprovalRequest, pending: ApprovalRequest[]): "open" | "changed" | "gone" {
  const same = pending.find((one) => one.id === shown.id);
  if (same) return same.arguments_json === shown.arguments_json ? "open" : "changed";
  return pending.some((one) => one.tool_call_id === shown.tool_call_id && one.session_id === shown.session_id) ? "changed" : "gone";
}
