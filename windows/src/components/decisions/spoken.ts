import type { Decision, DecisionAction } from "./queue";

/** What an answer by voice means, as `VoiceDecisionParser.swift` reads it. */

export interface Pending {
  itemID: string;
  action: string;
  /** Read aloud before the second yes. */
  prompt: string;
}

export type Heard =
  | { is: "action"; name: string }
  | { is: "answer"; words: string; isOwn: boolean }
  | { is: "confirm"; pending: Pending }
  | { is: "later" | "aside" | "previous" | "review" | "read" }
  | { is: "problem"; message: string };

export const NOT_CAUGHT = "Didn’t catch that. Say yes, no, later, or tap.";
export const MUST_REVIEW = "Open this item to review before allowing.";
const CHOOSE_OPTION = "Say one of the listed options, or tap.";
export const CONFIRM_SECONDS = 8;

const words = (all: string) => new Set(all.split(" "));
const phrases = (all: string) => new Set(all.split("|"));

const HEDGES = words("maybe perhaps possibly probably might guess suppose unsure idk wait hold hmm hm um uh uhh umm err er sort kind unless except but if");
const NEGATIONS = words("no nope nah not don't dont won't wont never cancel stop deny refuse reject abort skip later");
const FILLERS = words("um uh uhh umm hmm hm er err");
const YES_WORDS = words("yes yeah yep yup ok okay sure allow approve confirm");
const CONTROLS = words("later snooze skip pass next previous prev cancel stop abort pause read repeat review open");
const SMALL_WORDS = words("a an and at by for from in into is it of on or the to with");

const YES = phrases("yes|yes please|yeah|yep|yup|ok|okay|sure|allow|allow it|approve|approve it|yes allow|yes allow it|yes approve|yes approve it");
const CONFIRM = phrases("yes|yes please|yeah|yep|yup|confirm|yes confirm|do it|yes do it");
const NO = phrases("no|nope|nah|deny|deny it|refuse|refuse it|reject|reject it|no thanks|don't allow|dont allow|do not allow|don't approve|dont approve|do not approve|don't do it|do not do it");
const CANCEL = phrases("no|nope|nah|cancel|stop|never mind|nevermind|abort|deny|refuse|reject|don't|dont|do not");
const MOVES: Array<[Set<string>, "later" | "aside" | "previous" | "review" | "read"]> = [
  [phrases("later|remind me later|not now|snooze|snooze it|ask later"), "later"],
  [phrases("put aside|skip|skip it|next|next one|pass|move on"), "aside"],
  [phrases("previous|prev|last one|back one|go to previous"), "previous"],
  [phrases("review|open|open session|open rule|show details|show more|open it|let me see"), "review"],
  [phrases("read|read aloud|read it|repeat|read again|say again|say that again"), "read"],
];

/** What cannot be taken back from here: how it is asked for, what it does, and which second yes counts. */
const HEAVY: Array<{ action: string; asked: Set<string>; effect: (item: Decision) => string; verb: string; yes: Set<string> }> = [
  { action: "always_allow", asked: phrases("always|always allow|always allow it|always here|allow always"), effect: (item) => `Always allow ${item.proof.text.trim() || "this command"} in ${item.project || "this project"}`, verb: "always allow", yes: phrases("yes always|yes always allow") },
  { action: "land", asked: phrases("merge|merge it|merge into main|land|land it"), effect: (item) => `Merge ${item.title} into main`, verb: "merge", yes: phrases("yes merge|yes land") },
  { action: "land_group", asked: phrases("merge all|merge group|land group"), effect: (item) => `Merge all parts of ${item.title} into main`, verb: "merge", yes: phrases("yes merge|yes merge all|yes land") },
  { action: "clean_up", asked: phrases("clean up|remove copy|remove its copy|delete copy"), effect: (item) => `Remove the copy for ${item.title}`, verb: "remove it", yes: phrases("yes remove|yes remove it|yes clean up") },
  { action: "remove_loser", asked: phrases("remove loser|remove other copy|remove the other copy"), effect: (item) => `Remove the other copy for ${item.title}`, verb: "remove it", yes: phrases("yes remove|yes remove it|yes clean up") },
  { action: "keep_race", asked: phrases("keep race|keep this one"), effect: (item) => `Keep ${item.title} from this race`, verb: "keep it", yes: phrases("yes keep|yes keep it") },
  { action: "go_back", asked: phrases("go back|undo changes|revert|revert changes|restore files"), effect: (item) => `Restore files for ${item.title}`, verb: "restore them", yes: phrases("yes restore|yes go back") },
  { action: "push", asked: phrases("push|push it|push changes"), effect: (item) => `Push ${item.title}`, verb: "push", yes: phrases("yes push") },
];

const PLACES: Record<string, number> = { "1": 0, one: 0, first: 0, "2": 1, two: 1, second: 1, "3": 2, three: 2, third: 2, "4": 3, four: 3, fourth: 3, "5": 4, five: 4, fifth: 4 };

function plain(raw: string): string {
  return raw.toLowerCase().replace(/[’‘]/g, "'").replace(/[^\p{L}\p{N}\s']/gu, " ").split(/\s+/).filter(Boolean).join(" ");
}

const problem = (message = NOT_CAUGHT): Heard => ({ is: "problem", message });
const isUnclear = (tokens: string[]) => tokens.some((token) => HEDGES.has(token) || NEGATIONS.has(token));

export function understand(raw: string, item: Decision): Heard {
  const said = plain(raw);
  const tokens = said.split(" ").filter(Boolean);
  const isAsking = raw.includes("?");
  if (tokens.every((token) => FILLERS.has(token))) return problem();
  const isHedged = isAsking || tokens.some((token) => HEDGES.has(token));

  // An option can be called "Later", so the options come first.
  if (item.why === "question" && !isHedged) {
    const option = optionFor(said, tokens, item.options);
    if (option) return { is: "answer", words: option, isOwn: false };
  }
  const move = MOVES.find(([all]) => all.has(said));
  if (move) return { is: move[1] };
  if (item.why === "question") return isHedged ? problem() : ownAnswer(raw.trim(), said, tokens, item);

  if (!isAsking) {
    const refusal = refused(raw.trim(), said, tokens, item);
    if (refusal) return refusal;
  }
  if (isAsking || isUnclear(tokens)) return problem();

  const heavy = HEAVY.find((one) => one.asked.has(said));
  if (heavy) {
    if (item.isAtStake || !item.canDecide) return problem(MUST_REVIEW);
    const action = item.actions.find((one) => one.name === heavy.action);
    return action ? askAgain(action, item) : problem();
  }
  if (!YES.has(said)) return problem();
  if (item.isAtStake || !item.canDecide) return problem(MUST_REVIEW);
  if (item.why === "approval" || item.isRuleStep) return { is: "action", name: "allow" };
  const first = item.actions.find((action) => !action.isQuiet) ?? item.actions[0];
  if (!first) return problem();
  if (first.name === "review") return problem(MUST_REVIEW);
  const isHeavy = !["allow", "refuse", "deny"].includes(first.name) && (first.irreversible || HEAVY.some((one) => one.action === first.name));
  return isHeavy ? askAgain(first, item) : { is: "action", name: first.name };
}

/** The second yes. Anything that is not clearly one changes nothing. */
export function isConfirmed(raw: string, pending: Pending, seconds: number): "yes" | "no" | "unclear" {
  const said = plain(raw);
  const tokens = said.split(" ").filter(Boolean);
  if (seconds >= CONFIRM_SECONDS || tokens.length === 0 || CANCEL.has(said) || tokens[0] === "no" || tokens.includes("cancel")) return "no";
  if (raw.includes("?") || isUnclear(tokens)) return "unclear";
  return CONFIRM.has(said) || HEAVY.find((one) => one.action === pending.action)?.yes.has(said) ? "yes" : "unclear";
}

function askAgain(action: DecisionAction, item: Decision): Heard {
  const heavy = HEAVY.find((one) => one.action === action.name);
  const effect = heavy?.effect(item) ?? `${action.title} for ${item.title}`;
  return { is: "confirm", pending: { itemID: item.id, action: action.name, prompt: `${effect}. Say yes again to ${heavy?.verb ?? "continue"}, or no to cancel.` } };
}

function optionFor(said: string, tokens: string[], options: string[]): string | undefined {
  const named = tokens.length === 1 ? tokens[0] : tokens.length === 2 && ["option", "number", "choice", "the"].includes(tokens[0]) ? tokens[1] : "";
  return options[PLACES[named]] ?? options.find((option) => plain(option) === said);
}

function ownAnswer(raw: string, said: string, tokens: string[], item: Decision): Heard {
  if (tokens.some((token) => token.length > 1 && !SMALL_WORDS.has(token)) && !tokens.some((token) => NEGATIONS.has(token))) {
    const close = item.options.filter((option) => {
      const parts = plain(option).split(" ");
      return tokens.every((token) => parts.includes(token));
    });
    if (close.length === 1) return { is: "answer", words: close[0], isOwn: false };
  }
  if (!item.allowsOwnAnswer && item.options.length > 0) return problem(CHOOSE_OPTION);
  // A bare yes or no is no answer to an open question.
  if (YES.has(said) || NO.has(said)) return problem(item.options.length ? CHOOSE_OPTION : NOT_CAUGHT);
  return { is: "answer", words: afterNo(raw) ?? raw, isOwn: true };
}

function refused(raw: string, said: string, tokens: string[], item: Decision): Heard | null {
  if (!NO.has(said) && !["no", "nope", "nah", "deny", "refuse", "reject"].includes(tokens[0])) return null;
  if (!item.isRuleStep && item.why !== "approval" && !item.actions.some((action) => action.name === "refuse" || action.name === "deny")) return problem();
  const refusal: Heard = { is: "action", name: item.isRuleStep ? "deny" : "refuse" };
  if (NO.has(said)) return refusal;
  const rest = afterNo(raw);
  if (!rest) return problem();
  const note = plain(rest);
  if (NO.has(note)) return refusal;
  const isMixed = note.split(" ").some((token) => HEDGES.has(token) || YES_WORDS.has(token) || CONTROLS.has(token)) || /\b(not now|put aside|never mind|don't know|dont know)\b/.test(note);
  return isMixed ? problem() : refusal;
}

/** What follows a "no" at the beginning. */
function afterNo(raw: string): string | null {
  const [, rest] = /^(?:no|nope|nah)[,\s](.*)$/is.exec(raw.trim()) ?? [];
  const said = rest?.replace(/^[\s\p{P}]+|[\s\p{P}]+$/gu, "") ?? "";
  return plain(said).split(" ").some((token) => token && !FILLERS.has(token)) ? said : null;
}
