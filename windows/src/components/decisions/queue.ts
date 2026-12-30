import { count, number } from "../../model/words";

/** What waits for an answer, one thing after another, as `DecisionQueue.swift` does it. */

type Raw = Record<string, unknown>;
const object = (value: unknown): Raw => (value && typeof value === "object" && !Array.isArray(value) ? (value as Raw) : {});
const text = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value.trim() : null);
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

export interface DecisionAction {
  name: string;
  title: string;
  /** It is asked about once more when it was only spoken. */
  irreversible: boolean;
  isQuiet: boolean;
}

export interface Decision {
  id: string;
  sessionID: string | null;
  title: string;
  project: string;
  projectLabel: string;
  why: string;
  line: string;
  asksID: string | null;
  questionID: string | null;
  options: string[];
  allowsOwnAnswer: boolean;
  ruleID: string | null;
  stepRunID: string | null;
  payloadHash: string | null;
  isRuleStep: boolean;
  isQuestion: boolean;
  isAtStake: boolean;
  /** It can be answered here. Otherwise it is opened and read first. */
  canDecide: boolean;
  mustRead: string | null;
  proof: { text: string; note: string | null };
  actions: DecisionAction[];
  order: number;
}

export type DecisionTarget =
  | { to: "do"; sessionID: string; action: string; why: string; asksID: string | null }
  | { to: "answer"; questionID: string; answer: string }
  | { to: "later"; sessionID: string; until: string }
  | { to: "step"; ruleID: string; stepRunID: string; decision: "allow" | "deny" | "cancel" | "mark_done"; payloadHash: string }
  | { to: "review"; sessionID?: string; ruleID?: string };

const SAFE_EFFECTS = ["read_only", "local_copy"];
const UNSAFE_EFFECTS = ["external_once", "change_rule", "uncertain"];
const READ_FIRST = ["secret", "lost", ...UNSAFE_EFFECTS];
const RULE_REASONS = ["rule_step", "rule_hold", ...UNSAFE_EFFECTS];
const CHANGES = ["diff", "changes", "file"];
const HARD_CLASHES = ["clash_binary", "clash_multi", "clash_whole"];
const LONGEST_COMMAND = 80;
export const REVIEW = "Review";
export const MUST_READ_CHANGES = "Open to review file changes before allowing.";

function isSafe(segment: string | null): segment is string {
  return segment !== null && segment !== "." && segment !== ".." && !/[/\\\p{Cc}]/u.test(segment);
}

/** The helper names what can be decided at once. What does not look safe here too is read first. */
export function readDecision(value: unknown): Decision {
  const raw = object(value);
  const proof = object(raw.proof);
  const asks = raw.asks ? object(raw.asks) : null;
  const why = (text(raw.why) ?? "").toLowerCase();
  const effect = text(raw.effect)?.toLowerCase() ?? null;
  const [sessionID, questionID, ruleID, stepRunID, payloadHash] = [raw.session_id, raw.question_id, raw.rule_id, raw.step_run_id, raw.payload_sha256].map(text);
  const isUncertain = raw.is_uncertain === true;
  const isRuleStep = Boolean(ruleID || stepRunID || payloadHash || effect) || isUncertain || RULE_REASONS.includes(why);
  const kind = (text(proof.kind) ?? "").toLowerCase();
  const command = typeof proof.text === "string" ? proof.text : "";

  const showsChanges = Boolean(text(raw.diff_preview) ?? text(proof.diff_preview)) || CHANGES.includes(kind);
  const isUnsafe =
    (text(raw.tool_name) ?? "run_command") !== "run_command" ||
    raw.sandboxed === false ||
    showsChanges ||
    (kind === "command" && (command.length > LONGEST_COMMAND || /[\p{Cc}\p{Cf}]/u.test(command)));
  const isAtStake =
    asks?.at_stake === true || isUncertain || UNSAFE_EFFECTS.includes(why) || (isRuleStep && !SAFE_EFFECTS.includes(effect ?? "")) || (why === "approval" && !asks) || isUnsafe;

  const canDecide = (() => {
    if (raw.can_decide !== true || READ_FIRST.includes(why) || isUncertain || UNSAFE_EFFECTS.includes(effect ?? "")) return false;
    if (asks && (asks.at_stake !== false || asks.fits_banner !== true)) return false;
    if (HARD_CLASHES.includes(kind)) return false;
    if (isRuleStep) return isSafe(ruleID) && isSafe(stepRunID) && payloadHash !== null && SAFE_EFFECTS.includes(effect ?? "") && !isUnsafe;
    if (why === "question") return isSafe(questionID);
    if (!isSafe(sessionID)) return false;
    return why !== "approval" || (asks !== null && !isUnsafe);
  })();

  const reason = () => {
    if (isUncertain || effect === "uncertain" || why === "uncertain") return "Check whether this finished before running it again.";
    if (isRuleStep) return "Open this rule to review before allowing.";
    if (why === "secret") return "Enter secret values in the private .env prompt.";
    if (why === "lost") return "Review lines missing from main before deciding.";
    if (showsChanges) return MUST_READ_CHANGES;
    if (asks && asks.at_stake === false && asks.fits_banner !== true) return "Open to read the full command before allowing.";
    return "High-risk action. Open to review before allowing.";
  };

  const project = text(raw.project) ?? "";
  const asksID = asks ? text(asks.id) : null;
  return {
    id:
      ruleID !== null ? `rule:${ruleID}:${stepRunID ?? why}`
      : questionID !== null ? `question:${sessionID ?? ""}:${questionID}`
      : asks ? `session:${sessionID ?? ""}:${text(asks.kind) ?? ""}:${asksID ?? ""}`
      : `session:${sessionID ?? ""}:${why}`,
    sessionID,
    title: typeof raw.title === "string" ? raw.title : "",
    project,
    projectLabel: [project, text(raw.place)].filter(Boolean).join(" · "),
    why,
    line: typeof raw.line === "string" ? raw.line : "",
    asksID,
    questionID,
    options: list(raw.options).map(text).filter((option) => option !== null),
    allowsOwnAnswer: raw.allow_custom === true,
    ruleID,
    stepRunID,
    payloadHash,
    isRuleStep,
    isQuestion: why === "question" && isSafe(questionID),
    isAtStake,
    canDecide,
    mustRead: text(raw.must_read_reason) ?? (canDecide ? null : reason()),
    proof: { text: command, note: text(proof.note) },
    actions: offered(list(raw.actions).map(readAction).filter((action) => action !== null), canDecide, isRuleStep),
    order: typeof raw.order === "number" ? raw.order : 0,
  };
}

function readAction(value: unknown): DecisionAction | null {
  const raw = object(value);
  const name = text(raw.do);
  return name === null ? null : { name, title: text(raw.title) ?? name, irreversible: raw.irreversible === true, isQuiet: raw.quiet === true };
}

/** What has to be read first is opened and not allowed from here. */
function offered(actions: DecisionAction[], canDecide: boolean, isRuleStep: boolean): DecisionAction[] {
  let hasReview = actions.some((action) => action.name === "review");
  return actions.flatMap((action) => {
    if (action.name === "always_allow" && (isRuleStep || !canDecide)) return [];
    if (action.name !== "allow" || canDecide) return [action];
    if (hasReview) return [];
    hasReview = true;
    return [{ name: "review", title: REVIEW, irreversible: true, isQuiet: false }];
  });
}

// The queue

export interface Queue {
  items: Decision[];
  at: number;
  /** In the order they were put aside. They stay at the end. */
  aside: string[];
  /** Seconds that the helper reckons, while nothing was answered yet. */
  estimate: number | null;
}

export const EMPTY: Queue = { items: [], at: 0, aside: [], estimate: null };
const MOST_NEXT = 8;

export function refreshed(queue: Queue, answer: unknown, only: string[] | undefined): Queue {
  const raw = object(answer);
  const seen = new Set<string>();
  const items = list(raw.items)
    .map(readDecision)
    .filter((item) => (!only || (item.sessionID !== null && only.includes(item.sessionID))) && !seen.has(item.id) && Boolean(seen.add(item.id)))
    .sort((a, b) => a.order - b.order);
  const aside = queue.aside.filter((id) => seen.has(id));
  const ordered = [...items.filter((item) => !aside.includes(item.id)), ...aside.flatMap((id) => items.filter((item) => item.id === id))];
  const kept = ordered.findIndex((item) => item.id === queue.items[queue.at]?.id);
  return {
    items: ordered,
    at: kept >= 0 ? kept : queue.at < ordered.length ? queue.at : 0,
    aside,
    estimate: !only && typeof raw.estimated_seconds === "number" ? Math.max(0, raw.estimated_seconds) : null,
  };
}

export function putAside(queue: Queue): Queue {
  const item = queue.items[queue.at];
  if (!item || queue.items.length < 2) return queue;
  const items = [...queue.items.filter((one) => one !== item), item];
  return { ...queue, items, at: queue.at >= items.length - 1 ? 0 : queue.at, aside: [...queue.aside.filter((id) => id !== item.id), item.id] };
}

export function goneBack(queue: Queue): Queue {
  return { ...queue, at: (queue.at - 1 + queue.items.length) % queue.items.length };
}

export function without(queue: Queue, id: string): Queue {
  const place = queue.items.findIndex((item) => item.id === id);
  if (place < 0) return queue;
  const items = queue.items.filter((item) => item.id !== id);
  const at = place < queue.at ? queue.at - 1 : queue.at;
  return { items, at: at < items.length ? at : 0, aside: queue.aside.filter((one) => one !== id), estimate: null };
}

function secondsFor(items: Decision[]): number {
  return items.reduce((sum, item) => {
    if (item.why === "question") return sum + 20;
    if (item.canDecide && item.why === "approval") return sum + 15;
    return sum + (item.isRuleStep || item.isAtStake || item.why === "secret" ? 25 : 30);
  }, 0);
}

export function summaryOf(queue: Queue): string {
  const seconds = queue.estimate ?? secondsFor(queue.items);
  const items = count(queue.items.length, "decision");
  if (seconds < 45) return `${items}, under a minute`;
  if (seconds < 90) return `${items}, about a minute`;
  return `${items}, about ${number(Math.max(2, Math.round(seconds / 60)))} minutes`;
}

/** What comes after this one, and how many more there are than fit. */
export function nextOf(queue: Queue): { shown: Decision[]; more: number } {
  const next = [...queue.items.slice(queue.at + 1), ...queue.items.slice(0, queue.at)];
  return { shown: next.slice(0, MOST_NEXT), more: Math.max(0, next.length - MOST_NEXT) };
}

// Where an answer goes. `null` when it has to be opened and read first.

const inOneHour = () => new Date(Date.now() + 3_600_000).toISOString().replace(/\.\d+Z$/, "Z");

export function targetOf(action: string, item: Decision): DecisionTarget | null {
  const { sessionID, ruleID, stepRunID, payloadHash } = item;
  if (action === "later") return !item.isRuleStep && isSafe(sessionID) ? { to: "later", sessionID, until: inOneHour() } : null;
  if (item.isRuleStep) {
    if (!isSafe(ruleID)) return null;
    if (action === "review") return { to: "review", ruleID };
    if (!isSafe(stepRunID) || payloadHash === null) return null;
    if (action === "deny" || action === "refuse") return { to: "step", ruleID, stepRunID, decision: "deny", payloadHash };
    if (action === "cancel") return { to: "step", ruleID, stepRunID, decision: "cancel", payloadHash };
    if (action !== "allow" && action !== "mark_done") return null;
    return item.canDecide ? { to: "step", ruleID, stepRunID, decision: action, payloadHash } : { to: "review", ruleID };
  }
  if (!isSafe(sessionID)) return null;
  if (action === "review") return { to: "review", sessionID };
  if (item.why === "question") return null;
  const isOffered = item.actions.some((one) => one.name === action);
  const done = (name: string): DecisionTarget => ({ to: "do", sessionID, action: name, why: item.why, asksID: item.asksID });
  if (action === "deny" || action === "refuse") {
    return item.why === "approval" || item.actions.some((one) => one.name === "refuse" || one.name === "deny") ? done("refuse") : null;
  }
  if (!item.canDecide && action !== "stop") return { to: "review", sessionID };
  return isOffered ? done(action) : null;
}

export function answerTo(item: Decision, words: string, isOwn: boolean): DecisionTarget | null {
  const answer = words.trim();
  if (item.isRuleStep || !item.isQuestion || item.questionID === null || !answer) return null;
  const option = isOwn ? undefined : item.options.find((one) => one.toLowerCase() === answer.toLowerCase());
  if (!option && !item.options.includes(answer) && !item.allowsOwnAnswer && item.options.length > 0) return null;
  return { to: "answer", questionID: item.questionID, answer: option ?? answer };
}
