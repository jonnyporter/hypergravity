/** What the last night brought, as words for a voice (`SpeechScript.morningReport`). */

interface Item {
  title: string;
  proof?: string | null;
  question?: string | null;
  reason?: string | null;
}

export interface MorningReport {
  stop_reason?: string | null;
  ready?: Item[];
  needs_you?: Item[];
  not_done?: Item[];
  cost?: { duration_seconds?: number | null; local_tasks?: number; estimated_usd?: number | null } | null;
}

const MOST_ITEMS = 3;
const NUMBERS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"];
const spoken = (value: number) => NUMBERS[value] ?? String(value);
const plain = (text: string | null | undefined) => (text ?? "").trim().replace(/\.$/, "");
const LINE_COUNTS = /(?:^|,\s*)\+\d+\s+-\d+(?:\s*,\s*|\s*$)/g;
const lowered = (text: string) => (/^\p{Lu}(?!\p{Lu})/u.test(text) ? text[0].toLowerCase() + text.slice(1) : text);
const plural = (value: number, one: string) => `${value} ${one}${value === 1 ? "" : "s"}`;

function listed(items: string[]): string {
  return items.length < 3 ? items.join(" and ") : `${items.slice(0, -1).join(", ")}, and ${items[items.length - 1]}`;
}

function timeWords(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  if (!minutes) return "under a minute";
  return [...(minutes >= 60 ? [plural(Math.floor(minutes / 60), "hour")] : []), ...(minutes % 60 ? [plural(minutes % 60, "minute")] : [])].join(" ");
}

function costSentence(cost: MorningReport["cost"]): string | null {
  const seconds = Math.round(cost?.duration_seconds ?? 0);
  const dollars = cost?.estimated_usd ?? 0;
  const time = seconds > 0 ? `Total time ${timeWords(seconds)}` : null;
  const amount = dollars > 0 ? `about $${dollars.toFixed(2)}` : (cost?.local_tasks ?? 0) > 0 ? "free" : null;
  const words = [time, amount].filter(Boolean).join(", ");
  return words && `${words[0].toUpperCase()}${words.slice(1)}.`;
}

function section(heading: string, items: Item[], more: (item: Item) => string): string | null {
  const said = items.slice(0, MOST_ITEMS).flatMap((item) => (plain(item.title) ? [plain(item.title) + more(item)] : []));
  if (!said.length) return null;
  const rest = items.length - said.length;
  return `${heading}: ${said.map((one) => (/[.?!]$/.test(one) ? one : `${one}.`)).join(" ")}${rest > 0 ? ` And ${spoken(rest)} more.` : ""}`;
}

/** `null` if there is nothing to read. */
export function morningWords(report: MorningReport): string | null {
  const { ready = [], needs_you: waiting = [], not_done: left = [] } = report;
  const stop = plain(report.stop_reason);
  const cost = costSentence(report.cost);
  const counts = [
    ...(ready.length ? [`${spoken(ready.length)} ready`] : []),
    ...(waiting.length ? [`${spoken(waiting.length)} needs you`] : []),
    ...(left.length ? [`${spoken(left.length)} not done`] : []),
  ];
  if (!counts.length && !stop && !cost) return null;
  return [
    counts.length ? `Last night, ${listed(counts)}.` : "Last night, nothing ran.",
    stop && `Stopped because ${lowered(stop)}.`,
    section("Ready", ready, ({ proof }) => {
      const words = plain(proof?.replace(LINE_COUNTS, ""));
      return words && `, ${lowered(words)}`;
    }),
    section("Needs you", waiting, ({ question }) => (question ? `. ${question}` : "")),
    // The reason of the night is not said twice.
    section("Not done", left, ({ reason }) => (reason && !(left.length === 1 && plain(reason).toLowerCase() === stop.toLowerCase()) ? `. ${reason}` : "")),
    cost,
  ]
    .filter(Boolean)
    .join(" ");
}
