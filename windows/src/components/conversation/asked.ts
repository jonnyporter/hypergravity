import type { AgentInfo, AskedFor, ChatMessage, Work } from "../../types/hypergravity";
import { count } from "../../model/words";

const GO_ON = ["Continue with the remaining work.", "Go on with what is still open."];

/** What a button asked for, also of a helper that does not mark it yet. Null for the person's own words. */
export function askedIn(message: ChatMessage): AskedFor | null {
  if (!["user", "steer"].includes(message.role) || message.image_data_urls?.length) return null;
  if (message.asked) return message.asked;
  const text = message.content;
  if (text.startsWith("These checks failed:\n")) return { do: "fix_checks" };
  if (GO_ON.includes(text)) return { do: "go_on" };
  const clash = /^(\S+) has changed the same lines as you\. It is being merged into your branch/.exec(text);
  return clash ? { do: "fix_clash", branch: clash[1].charAt(0).toLowerCase() + clash[1].slice(1) } : null;
}

export function askedLine(asked: AskedFor): string {
  switch (asked.do) {
    case "fix_checks":
      if (asked.round && asked.of_rounds) return `Asked agent to fix failed checks, round ${asked.round} of ${asked.of_rounds}`;
      return `Asked agent to fix failed checks${asked.auto && asked.round ? `, round ${asked.round}` : ""}`;
    case "fix_clash": return `Asked agent to resolve the clash with ${asked.branch || "main"}`;
    case "go_on": return "Asked agent to continue";
    case "hand_over": return asked.clean ? "Started clean, kept agreed goal" : asked.auto ? "Limit reached, handed over to another agent" : "Handed over to another agent";
    case "help": return `${asked.by || "Another agent"} asked for help`;
    default: return "Sent request to agent";
  }
}

/** Who took over from whom, as far as the newest one is known. */
export function handOverLine(asked: AskedFor, handover: Work["handover"], isLatest: boolean, agents: AgentInfo[]): string {
  const to = handover?.to_agent?.trim();
  if (!isLatest || !handover || !to || Boolean(handover.auto) !== Boolean(asked.auto)) return askedLine(asked);
  const nameOf = (id: string) => (id === "local" ? "a model on this computer" : (agents.find((one) => one.id === id)?.name ?? id));
  if (asked.clean || handover.clean) return `Started clean with ${nameOf(to)}, kept agreed goal`;
  const place = handover.step ? ` at ${handover.step}` : "";
  const kept = handover.kept_attempts ? `goal and ${count(handover.kept_attempts, "failed attempt")}` : "agreed goal";
  const line = `Handed over to ${nameOf(to)}${place}, kept ${kept}`;
  if (!handover.auto) return line;
  const from = handover.from_agent?.trim();
  return from ? `${nameOf(from)} limit reached. ${line}` : `Limit reached. ${line}`;
}
