import { moment, planLimits, spanTitle, type LimitsRow, type Span } from "../../model/limits";
import { nameOf, number } from "../../model/words";
import type { AgentInfo, AgentModelInfo, ModelInfo, WorkerAgentUsage } from "../../types/hypergravity";
import type { MemoryShare } from "../MemoryRing";
import { USUAL_EFFORTS, shortEffort, type Effort } from "./efforts";
import { gigabytes, sizeText } from "./lengths";

/**
 * Everything that is decided where somebody chooses who does the work, as `ModelChoices.swift`: who stands where, how
 * much each of them has left, which models are shown and what about them, what a search finds, and what the keys do.
 */

// Who

export interface Worker {
  agent: string;
  model: string;
}

/** The model that an agent takes by itself. */
export const ANY_MODEL = "default";
const HERE = "local";
export const isLocal = (worker: Worker): boolean => worker.agent === HERE;

/** An agent, `agent::model`, or the id of a model on this PC, as the stores keep it. */
export function readWorker(chosen: string, agents: AgentInfo[]): Worker | null {
  if (!chosen) return null;
  if (chosen.includes("::")) {
    const [agent, model] = chosen.split("::", 2);
    return { agent: agent || HERE, model: model || ANY_MODEL };
  }
  return agents.some((one) => one.id === chosen && one.id !== HERE) ? { agent: chosen, model: ANY_MODEL } : { agent: HERE, model: chosen };
}

export const writeWorker = (worker: Worker): string =>
  isLocal(worker) ? worker.model : worker.model && worker.model !== ANY_MODEL ? `${worker.agent}::${worker.model}` : worker.agent;

const agentName = (agent: AgentInfo): string => (agent.label && !agent.name.endsWith(`, ${agent.label}`) ? `${agent.name}, ${agent.label}` : agent.name);
const modelTitle = (model: AgentModelInfo): string => model.name || model.display_name || model.id;
const uses = (agent: AgentInfo, model: AgentModelInfo, worker: Worker) =>
  worker.agent === agent.id && (worker.model === model.id || (worker.model === ANY_MODEL && model.id === (agent.default_model || ANY_MODEL)));
const modelOf = (worker: Worker, agents: AgentInfo[]) => {
  const agent = agents.find((one) => one.id === worker.agent);
  return agent?.models?.find((one) => uses(agent, one, worker));
};

/** Whether a recording can go to it. */
export function hearsSound(worker: Worker | null, agents: AgentInfo[], models: ModelInfo[]): boolean {
  if (!worker) return false;
  return (isLocal(worker) ? models.find((one) => one.id === worker.model) : modelOf(worker, agents))?.accepts_audio === true;
}

function isSame(one: Worker, other: Worker, agents: AgentInfo[]): boolean {
  if (one.agent !== other.agent) return false;
  if (one.model === other.model) return true;
  const agent = isLocal(one) ? undefined : agents.find((each) => each.id === one.agent);
  return Boolean(agent?.models?.some((model) => uses(agent, model, one) && uses(agent, model, other)));
}

/** The model by the name a person knows it by, and only without one the agent. */
export function workerName(worker: Worker, models: ModelInfo[], agents: AgentInfo[]): string {
  if (isLocal(worker)) return models.find((one) => one.id === worker.model || (one.download_id && worker.model === `download:${one.download_id}`))?.display_name ?? nameOf(worker.model);
  const agent = agents.find((one) => one.id === worker.agent);
  const model = modelOf(worker, agents);
  const own = agent ? agentName(agent) : worker.agent === "phone" ? "iPhone" : worker.agent;
  if (!model) return !worker.model || worker.model === ANY_MODEL ? own : worker.model;
  return model.id === ANY_MODEL ? (model.stands_for ?? own) : modelTitle(model);
}

/** The levels to choose from, from the fastest to the deepest. None while the agent can't work. */
export function effortsOf(worker: Worker | null, models: ModelInfo[], agents: AgentInfo[]): Effort[] {
  if (!worker) return [];
  if (isLocal(worker)) {
    const model = models.find((one) => one.id === worker.model);
    return model ? (model.efforts ?? USUAL_EFFORTS) : [];
  }
  const agent = agents.find((one) => one.id === worker.agent);
  return agent?.state === "ready" ? (modelOf(worker, agents)?.efforts ?? []) : [];
}

/** What the faster service of the plan costs with this model. Null where there is none. */
export const fastPrice = (worker: Worker | null, agents: AgentInfo[]): string | null =>
  worker && !isLocal(worker) ? (modelOf(worker, agents)?.fast_description ?? null) : null;

/** What the button says: the model, then what else was chosen for it. */
export function chosenWords(name: string, levels: Effort[], effort: Effort, isFast: boolean): { short: string; rest: string | null; text: string } {
  const rest = [shortEffort(effort, levels), isFast ? "Fast" : null].filter(Boolean).join(", ") || null;
  return { short: cutMiddle(name, 30), rest, text: [name, rest].filter(Boolean).join(", ") };
}

/** Without its middle: the beginning says which model it is, the end which kind of it. */
export function cutMiddle(name: string, most: number): string {
  if (name.length <= most) return name;
  const end = Math.floor((most - 1) / 2);
  return `${name.slice(0, most - 1 - end).trim()}…${name.slice(-end).trim()}`;
}

// What is left

/** What is left of an agent's plan, or of the memory of this PC. */
export interface Left {
  /** How much of the ring is drawn, 0...1. Null where nobody knows. */
  share: number | null;
  number: string | null;
  line: string | null;
  others: string[];
  isLow: boolean;
}

const percentLeft = ({ amount }: Span): number | null =>
  typeof amount === "object" ? 100 - amount.used : amount === "usedUp" ? 0 : amount === "startedOver" ? 100 : null;
const isOfOneModel = (span: Span) => spanTitle(span) !== span.name;

/** The limit that is reached first is the one that ends the work, so that one makes the ring. */
function leftOfPlan(row: LimitsRow, now: number): Left {
  const all = [row.main, ...row.others];
  const whole = all.filter((one) => !isOfOneModel(one));
  const spans = whole.length ? whole : all;
  const first = spans.reduce((best, one) => ((percentLeft(one) ?? 101) < (percentLeft(best) ?? 101) ? one : best));
  const percent = percentLeft(first);
  const lineOf = (span: Span, isNamed: boolean) => {
    if (span.amount === "noNumbers") return "Plan usage not reported";
    const value = typeof span.amount === "object" ? `${percentLeft(span)}% left` : span.amount === "usedUp" ? "Used up" : "Limit reset";
    const line = isNamed ? `${spanTitle(span)}: ${value}` : value;
    return span.resetsAt === null ? line : `${line}, resets ${moment(span.resetsAt, "sentence", now)}`;
  };
  return {
    share: percent === null ? null : percent / 100,
    // After it has started over nobody has counted yet.
    number: percent === null || first.amount === "startedOver" ? null : `${percent}%`,
    isLow: percent !== null && percent <= 10,
    line: lineOf(first, spans.length > 1),
    others: [
      ...all.filter((one) => one !== first && one.amount !== "noNumbers").map((one) => lineOf(one, true)),
      ...(row.lastsUntil === null ? [] : [`At this pace, it lasts until ${moment(row.lastsUntil, "sentence", now)}`]),
      ...(row.asOf === null ? [] : [`Updated ${moment(row.asOf, "since", now)}`]),
    ],
  };
}

function leftOfMemory(memory: MemoryShare): Left {
  const room = memory.isModelKnown ? memory.model + memory.free : memory.free;
  const words = gigabytes(room);
  return { share: Math.min(Math.max(room / memory.total, 0), 1), number: words, line: `${words} of memory for models`, others: [], isLow: false };
}

export const spokenLeft = (left: Left | null): string | null => (left ? [left.line, ...left.others].filter(Boolean).join(". ") || null : null);

// What the maker says about a model

const trimmed = (words: string): string => words.replace(/^[ .,;:]+|[ .,;:]+$/g, "").replace(/,?\s+(and|or)$/, "").replace(/[ .,;:]+$/, "");
const capital = (words: string): string => words.charAt(0).toUpperCase() + words.slice(1);

/** "Sonnet 5.6 · Best for everyday tasks." says "Best for everyday tasks" beside the name "Sonnet 5.6". */
function purposeOf(said: string | null | undefined, name: string): string | null {
  if (!said) return null;
  const own = name.toLowerCase();
  const parts = said.split(/[·•|\n]/).map((one) => one.trim()).filter(Boolean);
  if (parts.length > 1 && own && (parts[0].toLowerCase().startsWith(own) || own.startsWith(parts[0].toLowerCase()))) parts.shift();
  const words = trimmed(parts.join(", ").split(". ")[0]);
  return !words || words.toLowerCase() === own ? null : capital(words);
}

/** Without its last part, then without the last two, as long as more than one word is left. */
function shorter(words: string): string[] {
  const found = [words];
  let rest = words;
  while (found.length < 5) {
    const end = Math.max(...[", ", "; ", " (", " that ", " while "].map((one) => rest.lastIndexOf(one)));
    if (end < 0) break;
    rest = rest.slice(0, end);
    const next = trimmed(rest);
    if (!next.includes(" ")) break;
    if (next !== found[found.length - 1]) found.push(next);
  }
  return found;
}

const EMPTY_WORDS = ["best", "good", "great", "ideal", "optimized", "built", "made", "designed", "suited", "tuned"];

/** The same words, each time shorter, always where a thought ends. The first that has room is shown. */
function cutsOf(words: string): string[] {
  let found = shorter(words);
  // "Frontier model for complex coding" is good for complex coding. What comes before says little.
  const good = words.indexOf(" for ");
  if (good >= 0) {
    const before = words.slice(0, good).toLowerCase().split(/[^a-z]+/).filter(Boolean);
    const saysLittle = before.includes("model") || before.includes("models") || !before[0] || EMPTY_WORDS.includes(before[0]);
    if (saysLittle) found = [...found.filter((one) => one.includes(" for ")), ...shorter(capital(words.slice(good + 5)))];
    else if (trimmed(words.slice(0, good)).includes(" ")) found.push(trimmed(words.slice(0, good)));
  }
  return [...new Set(found)];
}

// Who and which model

/** One on the left side: `recent`, `local`, or the id of an agent. */
export type Who = string;
export const RECENT: Who = "recent";
const whoOf = (worker: Worker): Who => worker.agent;

/** The one thing to do before an agent can work. */
export type Need = "Sign in" | "Install" | "Update" | "Fix";

export function needOf(agent: AgentInfo): Need | null {
  if (agent.state === "ready" || agent.state === "checking") return null;
  // An address of one's own has a key. Nobody signs in or installs something there.
  if (agent.kind === "api") return "Fix";
  return agent.state === "signed_out" ? "Sign in" : agent.state === "missing" ? "Install" : agent.state === "too_old" ? "Update" : "Fix";
}

export interface Row {
  who: Who;
  name: string;
  left: Left | null;
  need: Need | null;
  isLooking: boolean;
  /** What is chosen stands behind this one. */
  holdsChosen: boolean;
}

/** One model that can be chosen. */
export interface Choice {
  worker: Worker;
  name: string;
  /** What can stand beside the name. The first that has room is taken. */
  notes: string[];
  /** At the right: how large it is. */
  size: string | null;
  isInMemory: boolean;
  isUsedUp: boolean;
  isChosen: boolean;
  canTake: boolean;
}

/** The right side for one on the left. */
export interface Page {
  who: Who;
  /** Above the models: what is left, or why nothing can be chosen here now. */
  line: string | null;
  choices: Choice[];
  /** Behind one line below them: older versions, or what is too large for this PC. */
  folded: Choice[];
  foldTitle: string;
  /** It can't work yet. Said instead of models. */
  setup: AgentInfo | null;
  empty: string | null;
  isLooking: boolean;
}

export interface Found {
  row: Row;
  choices: Choice[];
}

export interface Known {
  agents: AgentInfo[];
  models: ModelInfo[];
  usage: WorkerAgentUsage[];
  memory: MemoryShare | null;
  /** The latest first. */
  recent: Worker[];
  noModels: string | null;
}

export interface ChoiceRules {
  /** While it works only another model of the same agent can take over. */
  isWorking?: boolean;
  /** Work can wait for a model that is still downloading. */
  takesDownloads?: boolean;
}

const isReadyOrFits = (model: ModelInfo) => model.loaded || model.state === "loading" || ((model.state ?? "ready") === "ready" && model.fits_in_memory);
const isIt = (one: Worker, other: Worker) => one.agent === other.agent && one.model === other.model;

export class Choices {
  readonly rows: Row[];
  private limits = new Map<string, Left>();
  /** Models of an agent whose own limit has nothing left, by the word it calls them. */
  private usedUp = new Map<string, string[]>();
  private pages = new Map<Who, Page>();

  constructor(readonly known: Known, readonly chosen: Worker | null, readonly rules: ChoiceRules = {}, now = Date.now() / 1000) {
    for (const row of planLimits(known.agents, known.usage, now)) {
      this.limits.set(row.id, leftOfPlan(row, now));
      this.usedUp.set(row.id, [row.main, ...row.others].filter((one) => one.amount === "usedUp" && isOfOneModel(one)).map((one) => spanTitle(one).replace("Week, ", "").toLowerCase()));
    }
    this.rows = this.makeRows();
  }

  private makeRows(): Row[] {
    const { agents, memory } = this.known;
    const rowOf = (who: Who, name: string, more: Partial<Row> = {}): Row => ({
      who, name, left: null, need: null, isLooking: false, holdsChosen: Boolean(this.chosen && whoOf(this.chosen) === who), ...more,
    });
    const able: Row[] = [];
    const others: Row[] = [];
    // Fewer recent ones than two say nothing that the list does not.
    if (this.recent().length >= 2) able.push(rowOf(RECENT, "Recent"));
    // What is chosen has its place before anybody has told who else there is, and also when it is gone.
    if (this.chosen && !isLocal(this.chosen) && !agents.some((one) => one.id === this.chosen?.agent)) {
      able.push(rowOf(this.chosen.agent, this.chosen.agent, { isLooking: !agents.length }));
    }
    const shown = agents.filter((one) => one.id !== HERE && one.id !== "phone");
    // Somebody's own addresses stand below the programs.
    for (const agent of [...shown.filter((one) => one.kind !== "api"), ...shown.filter((one) => one.kind === "api")]) {
      const need = needOf(agent);
      (need ? others : able).push(rowOf(agent.id, agentName(agent), { left: this.limits.get(agent.id) ?? null, need, isLooking: agent.state === "checking" }));
    }
    able.push(rowOf(HERE, "Models on this computer", { left: memory && leftOfMemory(memory) }));
    // Signing in is a click, so those come before what has to be installed first.
    return [...able, ...others.filter((one) => one.need !== "Install"), ...others.filter((one) => one.need === "Install")];
  }

  row(who: Who): Row | undefined {
    return this.rows.find((one) => one.who === who);
  }

  /** Why nothing of this one can be chosen now. */
  hindrance(who: Who): string | null {
    return this.rules.isWorking && this.chosen && who !== RECENT && who !== whoOf(this.chosen) ? "You can switch agents after this work is done." : null;
  }

  isChosen(worker: Worker): boolean {
    return this.chosen !== null && isSame(this.chosen, worker, this.known.agents);
  }

  /** What the level is set for. */
  get chosenName(): string {
    return this.chosen ? workerName(this.chosen, this.known.models, this.known.agents) : "";
  }

  /** Who could go on from this list with a summary, instead of the whole conversation. */
  heir(who: Who): Worker | null {
    if (!this.chosen || whoOf(this.chosen) === who || who === RECENT) return null;
    if (who === HERE) {
      const model = this.known.models.find((one) => one.loaded) ?? this.known.models.find(isReadyOrFits);
      return model ? { agent: HERE, model: model.id } : null;
    }
    const agent = this.known.agents.find((one) => one.id === who);
    if (agent?.state !== "ready" || agent.kind === "api" || this.row(who)?.left?.share === 0) return null;
    return { agent: who, model: agent.default_model || ANY_MODEL };
  }

  page(who: Who): Page {
    let page = this.pages.get(who);
    if (!page) {
      page = who === RECENT ? { ...EMPTY_PAGE, who, choices: this.recentChoices() } : who === HERE ? this.localPage() : this.agentPage(who);
      page.line = this.hindrance(who) ?? page.line;
      this.pages.set(who, page);
    }
    return page;
  }

  private agentPage(who: Who): Page {
    const { agents } = this.known;
    const agent = agents.find((one) => one.id === who);
    const page: Page = { ...EMPTY_PAGE, who };
    const lost = this.chosen && whoOf(this.chosen) === who ? this.chosen : null;
    if (!agent) return { ...page, isLooking: !agents.length, choices: agents.length && lost ? [this.lostChoice(lost)] : [] };
    if (needOf(agent)) return agent.kind === "api" ? { ...page, empty: agent.detail ?? agent.line ?? null } : { ...page, setup: agent };
    // One that names no models still has the one it takes by itself.
    const models = agent.models?.length ? agent.models : [{ id: agent.default_model || ANY_MODEL, name: agentName(agent) }];
    const all = models.map((model) => ({ model, choice: this.agentChoice(model, agent) }));
    page.isLooking = agent.state === "checking";
    page.line = this.limits.get(who)?.line ?? null;
    page.foldTitle = "Older versions";
    page.choices = all.filter((one) => !one.model.is_older).map((one) => one.choice);
    page.folded = all.filter((one) => one.model.is_older).map((one) => one.choice);
    // A model that its agent no longer names stays visible where it is in use.
    if (lost && agent.models?.length && !all.some((one) => one.choice.isChosen)) page.choices.unshift(this.lostChoice(lost));
    return unfoldedIfAlone(page);
  }

  private lostChoice(worker: Worker): Choice {
    return { ...EMPTY_CHOICE, worker, name: workerName(worker, this.known.models, this.known.agents), notes: ["No longer listed"], isChosen: true };
  }

  private agentChoice(model: AgentModelInfo, agent: AgentInfo): Choice {
    const name = modelTitle(model);
    const isAny = model.id === ANY_MODEL;
    const purpose = purposeOf(model.description, name);
    const isDefault = model.id === agent.default_model && (agent.models?.length ?? 0) > 1;
    const isUsedUp = (this.usedUp.get(agent.id) ?? []).some((one) => (model.stands_for ?? name).toLowerCase().includes(one));
    const note = isUsedUp ? "Used up" : isAny ? (model.stands_for ? `${model.stands_for} right now` : (purpose ?? "The agent picks one")) : (purpose ?? (isDefault ? "Default" : null));
    return {
      ...EMPTY_CHOICE,
      worker: { agent: agent.id, model: model.id },
      name: isAny ? "Default" : name,
      notes: note ? cutsOf(note) : [],
      isUsedUp,
      isChosen: Boolean(this.chosen && uses(agent, model, this.chosen)),
      canTake: this.hindrance(agent.id) === null,
    };
  }

  private localPage(): Page {
    const { models, noModels } = this.known;
    const ready = models.filter(isReadyOrFits);
    const arriving = models.filter((one) => one.state === "downloading");
    const rest = models.filter((one) => !isReadyOrFits(one) && one.state !== "downloading");
    const page: Page = {
      ...EMPTY_PAGE,
      who: HERE,
      line: this.row(HERE)?.left?.line ?? null,
      choices: [...ready.filter((one) => one.loaded), ...ready.filter((one) => !one.loaded), ...arriving].map((one) => this.localChoice(one)),
      folded: rest.map((one) => this.localChoice(one)),
      foldTitle: `${number(rest.length)} ${rest.every((one) => one.state === "too_large" || !one.fits_in_memory) ? "too large for your computer" : "not ready to use"}`,
      empty: models.length ? null : noModels,
    };
    const lost = this.chosen && isLocal(this.chosen) ? this.chosen : null;
    if (lost?.model && models.length && ![...page.choices, ...page.folded].some((one) => one.isChosen)) {
      page.choices.unshift({ ...EMPTY_CHOICE, worker: lost, name: nameOf(lost.model), isChosen: true });
    }
    return unfoldedIfAlone(page);
  }

  private localChoice(model: ModelInfo): Choice {
    const state = model.state ?? "ready";
    const isArriving = state === "downloading";
    const id = isArriving && model.download_id ? `download:${model.download_id}` : model.id;
    const isTight = model.fit === "tight" && state === "ready";
    let notes: string[] = [];
    if (model.loaded) notes = ["In memory"];
    // Of the others there is nothing to say. That they fit is what somebody expects.
    else if (isTight) notes = [model.line || "Tight fit", "Tight fit"];
    else if (state !== "ready" || !model.fits_in_memory) notes = [model.line || LOCAL_NOTES[state] || "Too large for your computer’s memory"];
    const isChosen = Boolean(this.chosen && isLocal(this.chosen) && (this.chosen.model === id || this.chosen.model === model.id));
    const isUsable = isReadyOrFits(model) || (isArriving && Boolean(this.rules.takesDownloads && model.download_id));
    return {
      ...EMPTY_CHOICE,
      worker: { agent: HERE, model: id },
      name: model.display_name,
      notes: [...new Set(notes)],
      size: sizeText(model.size_bytes),
      isInMemory: model.loaded,
      isChosen,
      canTake: (isUsable || isChosen) && this.hindrance(HERE) === null,
    };
  }

  // What was used last

  private recent(): Worker[] {
    const { agents, models, recent } = this.known;
    const found: Worker[] = [];
    for (const worker of recent) {
      if (found.length >= 6) break;
      const isThere = isLocal(worker)
        ? models.some((one) => one.id === worker.model && isReadyOrFits(one))
        : agents.some((one) => one.id === worker.agent && one.state === "ready" && one.models?.some((model) => uses(one, model, worker)));
      if (isThere && !found.some((one) => isSame(one, worker, agents))) found.push(worker);
    }
    return found;
  }

  private recentChoices(): Choice[] {
    return this.recent().flatMap((worker) => {
      const page = this.page(whoOf(worker));
      const choice = [...page.choices, ...page.folded].find((one) => isSame(one.worker, worker, this.known.agents));
      if (!choice) return [];
      // Here it matters whose model it is, and not what it is good for.
      const owner = this.row(whoOf(worker))?.name;
      return [{ ...choice, name: workerName(worker, this.known.models, this.known.agents), notes: choice.isUsedUp || !owner ? choice.notes : [owner], size: null }];
    });
  }

  // Search

  /**
   * Every word has to be in the name of the model or of its agent. Signs between letters and digits don't count, so
   * "gpt63" finds "GPT-6.3". "mini" finds what is called Mini and not every Gemini, unless there is nothing else.
   */
  search(query: string): Found[] {
    const words = query.split(/\s+/).map((one) => plainName(one).letters).filter(Boolean);
    if (!words.length) return [];
    const found = this.find(words, (name, word) => name.starts.some((start) => name.letters.startsWith(word, start)));
    return found.length ? found : this.find(words, (name, word) => name.letters.includes(word));
  }

  private find(words: string[], isIn: (name: PlainName, word: string) => boolean): Found[] {
    return this.rows.filter((row) => row.who !== RECENT).flatMap((row) => {
      const agent = plainName(row.name);
      const left = words.filter((word) => !isIn(agent, word));
      if (row.need) return left.length ? [] : [{ row, choices: [] }];
      const page = this.page(row.who);
      const choices = [...page.choices, ...page.folded].filter((choice) => {
        const said = plainName(this.fieldsOf(choice));
        return left.every((word) => isIn(said, word));
      });
      return choices.length ? [{ row, choices }] : [];
    });
  }

  private fieldsOf({ name, worker }: Choice): string {
    const model = this.known.models.find((one) => isLocal(worker) && one.id === worker.model);
    const own = isLocal(worker) ? undefined : modelOf(worker, this.known.agents);
    return [name, worker.model, model?.architecture, model?.params_label, model?.quant_format, own?.stands_for, own && modelTitle(own)].filter(Boolean).join(" ");
  }
}

const LOCAL_NOTES: Record<string, string> = {
  downloading: "Downloading", incomplete: "Incomplete", drive_missing: "Drive not connected", no_access: "No access", unsupported: "Not supported",
};
const EMPTY_PAGE: Page = { who: "", line: null, choices: [], folded: [], foldTitle: "", setup: null, empty: null, isLooking: false };
const EMPTY_CHOICE: Choice = { worker: { agent: "", model: "" }, name: "", notes: [], size: null, isInMemory: false, isUsedUp: false, isChosen: false, canTake: true };

/** A list of nothing but one line that hides all of it helps nobody. */
const unfoldedIfAlone = (page: Page): Page => (page.choices.length ? page : { ...page, choices: page.folded, folded: [] });

interface PlainName {
  letters: string;
  /** Where a word begins: after a sign, between letters and digits, and at a capital in the middle. */
  starts: number[];
}

function plainName(name: string): PlainName {
  let letters = "";
  const starts: number[] = [];
  let last = "";
  for (const sign of name.normalize("NFD").replace(/\p{M}/gu, "")) {
    if (/[\p{L}\p{N}]/u.test(sign)) {
      const isStart = !/[\p{L}\p{N}]/u.test(last) || /\p{N}/u.test(last) !== /\p{N}/u.test(sign) || (/\p{Ll}/u.test(last) && /\p{Lu}/u.test(sign));
      if (isStart) starts.push(letters.length);
      letters += sign.toLowerCase();
    }
    last = sign;
  }
  return { letters, starts };
}

// What somebody does with it

/** Where the keys stand: on a model, or on the line that the older versions stand behind. */
export type Spot = { model: Worker } | { fold: Who };
const sameSpot = (one: Spot | null, other: Spot): boolean =>
  one !== null && ("fold" in one ? "fold" in other && one.fold === other.fold : "model" in other && isIt(one.model, other.model));
export const isAtModel = (spot: Spot | null, worker: Worker): boolean => sameSpot(spot, { model: worker });
export const isAtFold = (spot: Spot | null, who: Who): boolean => sameSpot(spot, { fold: who });

export interface ChooserState {
  query: string;
  shown: Who | null;
  spot: Spot | null;
  unfolded: Who[];
  /** Who stood where when it opened, and who could not work yet. */
  order: Who[];
  waiting: Who[];
  showsMissing: boolean;
  /** How much a model can keep in mind takes the place of the list while somebody chooses it. */
  showsLength: boolean;
}

export const isSearching = (state: ChooserState): boolean => state.query.trim() !== "";

/** Whose models stand on the right side. */
export function whoIn(state: Pick<ChooserState, "shown">, choices: Choices): Who | null {
  if (state.shown ?? choices.chosen) return state.shown ?? choices.chosen?.agent ?? null;
  const rows = choices.rows.filter((one) => one.who !== RECENT);
  return (rows.find((one) => choices.page(one.who).choices.length) ?? rows.find((one) => one.need === "Sign in") ?? rows[0])?.who ?? null;
}

function onChosen(state: ChooserState, choices: Choices): ChooserState {
  if (!state.shown) return state;
  const page = choices.page(state.shown);
  const chosen = [...page.choices, ...page.folded].find((one) => one.isChosen) ?? page.choices.find((one) => one.canTake);
  const isBehind = page.folded.some((one) => one.isChosen);
  return { ...state, spot: chosen ? { model: chosen.worker } : null, unfolded: isBehind ? [...new Set([...state.unfolded, state.shown])] : state.unfolded };
}

/** The chosen one is what somebody sees first, also when it is an older version. */
export function openedChooser(choices: Choices): ChooserState {
  return onChosen(
    {
      query: "", spot: null, unfolded: [], showsMissing: false, showsLength: false,
      shown: whoIn({ shown: null }, choices),
      order: choices.rows.map((one) => one.who),
      waiting: choices.rows.filter((one) => one.need).map((one) => one.who),
    },
    choices
  );
}

/** More has become known. What is already seen keeps its place. */
export function filledChooser(state: ChooserState, choices: Choices): ChooserState {
  const fresh = choices.rows.filter((one) => one.who !== RECENT && !state.order.includes(one.who));
  const knewAgents = state.order.some((one) => one !== RECENT && one !== HERE);
  if (!knewAgents && fresh.length) {
    const opened = openedChooser(choices);
    return { ...opened, query: state.query, shown: state.shown ?? opened.shown, spot: state.spot ?? opened.spot };
  }
  const next = fresh.length
    ? { ...state, order: [...state.order, ...fresh.map((one) => one.who)], waiting: [...state.waiting, ...fresh.filter((one) => one.need).map((one) => one.who)] }
    : state;
  return next.spot ? next : onChosen({ ...next, shown: next.shown ?? whoIn(next, choices) }, choices);
}

/** Who can work, then who can't yet, and how many more could be installed. Who has just signed in stays where they stood. */
export function rowsIn(state: ChooserState, choices: Choices): { able: Row[]; others: Row[]; hidden: number } {
  const place = (row: Row) => (state.order.includes(row.who) ? state.order.indexOf(row.who) : state.order.length);
  const rows = choices.rows.filter((one) => one.who !== RECENT || state.order.includes(RECENT)).sort((a, b) => place(a) - place(b));
  const able = rows.filter((one) => !state.waiting.includes(one.who));
  const others = rows.filter((one) => state.waiting.includes(one.who));
  if (state.showsMissing || others.length <= 3) return { able, others, hidden: 0 };
  const seen = others.filter((one, index) => index < 3 || one.need !== "Install" || one.holdsChosen || one.who === state.shown);
  return { able, others: seen, hidden: others.length - seen.length };
}

function spotsOf(state: ChooserState, page: Page): Spot[] {
  const models = (all: Choice[]): Spot[] => all.filter((one) => one.canTake).map((one) => ({ model: one.worker }));
  if (!page.folded.length) return models(page.choices);
  return [...models(page.choices), { fold: page.who }, ...(state.unfolded.includes(page.who) ? models(page.folded) : [])];
}

/** Everything the keys can stand on, in the order it is seen. */
function spotsIn(state: ChooserState, choices: Choices): Spot[] {
  if (isSearching(state)) return choices.search(state.query).flatMap((one) => one.choices.filter((choice) => choice.canTake).map((choice) => ({ model: choice.worker })));
  const who = whoIn(state, choices);
  return who ? spotsOf(state, choices.page(who)) : [];
}

/** Someone points at an agent, or goes there with the keys. Nothing is chosen by that. */
export function lookedAt(state: ChooserState, who: Who, choices: Choices): ChooserState {
  return state.shown === who && !isSearching(state) ? state : onChosen({ ...state, query: "", shown: who, showsLength: false }, choices);
}

/** Somebody has taken a model. Out of a search the way leads back to the list it stands in. */
export function tookModel(state: ChooserState, worker: Worker, choices: Choices): ChooserState {
  const spot: Spot = { model: worker };
  if (!isSearching(state)) return { ...state, spot };
  const isBehind = choices.page(worker.agent).folded.some((one) => isIt(one.worker, worker));
  return { ...state, query: "", shown: worker.agent, spot, unfolded: isBehind ? [...new Set([...state.unfolded, worker.agent])] : state.unfolded };
}

export function typedQuery(state: ChooserState, query: string, choices: Choices): ChooserState {
  const next = { ...state, query, showsLength: false };
  if (!isSearching(next)) return isSearching(state) ? onChosen(next, choices) : next;
  const spots = spotsIn(next, choices);
  const stays = isSearching(state) && spots.some((one) => sameSpot(state.spot, one));
  return stays ? next : { ...next, spot: spots[0] ?? null };
}

export const toggledFold = (state: ChooserState, who: Who): ChooserState => ({
  ...state,
  spot: { fold: who },
  unfolded: state.unfolded.includes(who) ? state.unfolded.filter((one) => one !== who) : [...state.unfolded, who],
});

/** Past the last model of one agent comes the first of the next, so that everything can be reached without the pointer. */
export function movedSpot(state: ChooserState, step: 1 | -1, choices: Choices): ChooserState {
  const spots = spotsIn(state, choices);
  const index = spots.findIndex((one) => sameSpot(state.spot, one));
  if (index < 0 && spots.length) return { ...state, spot: step > 0 ? spots[0] : spots[spots.length - 1] };
  if (spots[index + step]) return { ...state, spot: spots[index + step] };
  if (isSearching(state)) return state;
  const rows = walkOf(state, choices);
  for (let at = rows.findIndex((one) => one.who === whoIn(state, choices)) + step; rows[at]; at += step) {
    const next = spotsOf(state, choices.page(rows[at].who));
    if (next.length) return { ...state, shown: rows[at].who, showsLength: false, spot: step > 0 ? next[0] : next[next.length - 1] };
  }
  return state;
}

function walkOf(state: ChooserState, choices: Choices): Row[] {
  const { able, others } = rowsIn(state, choices);
  return [...able, ...others];
}

/** From one agent to the next, also to those that can't work yet. */
export function movedWho(state: ChooserState, step: 1 | -1, choices: Choices): ChooserState {
  const rows = walkOf(state, choices);
  const next = rows[Math.max(rows.findIndex((one) => one.who === whoIn(state, choices)) + step, 0)];
  return next ? lookedAt(state, next.who, choices) : state;
}

/** What Enter does where the keys stand. */
export function atSpot(state: ChooserState, choices: Choices): Spot | null {
  return spotsIn(state, choices).find((one) => sameSpot(state.spot, one)) ?? null;
}

/** "Codex, 62% left, resets today at 4:00 PM" */
export const spokenRow = (row: Row): string => [row.name, row.isLooking ? "Loading" : (row.need ?? spokenLeft(row.left))].filter(Boolean).join(", ");
export const spokenChoice = (choice: Choice): string => [choice.name, choice.notes[0], choice.size].filter(Boolean).join(", ");
