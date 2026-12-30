import { ApiError, api } from "../../api/client";
import { askPreview, closePreview, onPreviewNews, openPreview, type PreviewNews, type PreviewPicture, type PreviewRules, type PreviewState } from "../../api/native";
import { ManagedSocket } from "../../api/ws";
import { wordsOf } from "../../state/app";
import { previewTookKeys } from "../../state/front";
import { bindings, runCommand, type AppCommand } from "../../state/keymap";
import { Store } from "../../state/store";
import type { PreviewInfo, ProofSummary, SessionSummary } from "../../types/hypergravity";
import { changesOf } from "./changesWork";
import { added, consoleAnswer, consoleEntry, EMPTY, networkAnswer, networkEntry, recent, scrubbed, type ConsoleEntry, type Entries, type NetworkEntry } from "./previewEntries";
import { FIND, previewKeys } from "./previewKeys";
import { cropOf, pinFrom, readPointed } from "./previewPins";
import { MOST_PINS, pinsOf, putPinsOf } from "./previewPinStore";
import { isLoopback, localPort, normalOrigin, originOf, signedInSites } from "./previewPlaces";
import { PreviewReloads } from "./previewReloads";
import { Preview as Words } from "./words";

export type PreviewSize = "window" | "tablet" | "phone";

/** An agent wants something of the page. The answer goes to the helper. */
export interface BrowserCommand {
  type: "browser_command";
  request_id: string;
  tool: string;
  args: Record<string, unknown>;
  origin: string | null;
}

interface Answer {
  ok: boolean;
  payload: unknown;
}

interface State {
  info: PreviewInfo | null;
  isLooking: boolean;
  /** The helper is older than Preview. */
  isUnsupported: boolean;
  /** The browser is there and does what it is asked. */
  isOpen: boolean;
  url: string | null;
  address: string;
  isLoading: boolean;
  canGoBack: boolean;
  canGoForward: boolean;
  problem: string | null;
  reloadNote: string | null;
  pinProblem: string | null;
  size: PreviewSize;
  zoom: number;
  reloadsItself: boolean;
  isPointing: boolean;
  /** Somebody types in the page. */
  hasKeys: boolean;
  isFinding: boolean;
  words: string;
  isMissing: boolean;
  console: Entries<ConsoleEntry>;
  network: Entries<NetworkEntry>;
  inspector: "console" | "network" | null;
  asksSignIn: boolean;
  isSigningIn: boolean;
  signInProblem: string | null;
  /** Signed in as the helper knows it, as the cookies say it, and where the person went to sign in. */
  confirmed: string[];
  found: string[];
  allowed: string[];
  sawSignIn: boolean;
  proof: ProofSummary | null;
  isProofUnsupported: boolean;
  proofProblem: string | null;
  isCapturing: boolean;
  showsProof: boolean;
  /** When the recording began. */
  recordingSince: string | null;
  recordingNote: string | null;
  lastFrame: string | null;
}

const LOOK_AGAIN = 5000;
const REFUSED: Answer = { ok: false, payload: { error: Words.portRefused } };
const NOT_OPEN: Answer = { ok: false, payload: { error: Words.openView } };

const all = new Map<string, PreviewWork>();

export function previewOf(session: SessionSummary): PreviewWork {
  let work = all.get(session.id);
  if (!work) all.set(session.id, (work = new PreviewWork(session)));
  return work;
}

const isOld = (error: unknown): boolean => error instanceof ApiError && (error.status === 404 || error.status === 405);
const signInWords = (error: unknown): string => (error instanceof ApiError && error.status === 403 ? Words.signInMissing : wordsOf(error));
const together = (...lists: string[][]): string[] => [...new Set(lists.flat())].sort();
const pause = (ms: number) => new Promise<void>((done) => setTimeout(done, ms));

export const isSignedIn = ({ confirmed, found }: Pick<State, "confirmed" | "found">): boolean => confirmed.length > 0 || found.length > 0;

/** The preview of one session. The browser is only there while the panel shows it, and the rest stays. */
export class PreviewWork extends Store<State> {
  readonly reloads = new PreviewReloads(() => void this.reload(true));
  /** The browser that is there now. */
  view: string | null = null;
  private ready: Promise<boolean> = Promise.resolve(false);
  private page = 0;
  private stops: Array<() => void> = [];
  /** Ports that somebody typed while the helper couldn't name any. */
  private typedPorts: number[] = [];
  /** A site that an agent may see once. */
  private visit: string | null = null;
  private isReloadingItself = false;
  private wanted: string | null = null;
  private recordingTree = "";
  /** Where the models of this computer answer. No page may open that. */
  private modelsPort: number | null = null;
  /** The keys leave the page with Tab. */
  onLeave: (isBack: boolean) => void = () => {};

  constructor(private readonly session: SessionSummary) {
    super({
      info: null, isLooking: false, isUnsupported: false, isOpen: false, url: null, address: "", isLoading: false, canGoBack: false, canGoForward: false,
      problem: null, reloadNote: null, pinProblem: null, size: "window", zoom: 100, reloadsItself: true, isPointing: false, hasKeys: false,
      isFinding: false, words: "", isMissing: false, console: EMPTY, network: EMPTY, inspector: null,
      asksSignIn: false, isSigningIn: false, signInProblem: null, confirmed: [], found: [], allowed: [], sawSignIn: false,
      proof: null, isProofUnsupported: false, proofProblem: null, isCapturing: false, showsProof: false, recordingSince: null, recordingNote: null, lastFrame: null,
    });
  }

  private get project(): string {
    return this.session.copy_of ?? this.session.workspace_path;
  }

  private get tree(): string {
    return changesOf(this.session.id).get().changes?.tree ?? "";
  }

  /** Somebody may have edited a file since the changes were read. */
  private async treeNow(): Promise<string> {
    await changesOf(this.session.id).load();
    return this.tree;
  }

  /** The panel shows it from now on, until the returned function is called. */
  open(): () => void {
    const view = crypto.randomUUID();
    this.view = view;
    this.page = 0;
    this.stops = [onPreviewNews((news) => news.view === this.view && this.hear(news))];
    const opening = this.start(view);
    this.ready = opening;
    void this.begin(view, opening);
    return () => {
      if (this.view !== view) return;
      this.view = null;
      this.reloads.cancel();
      this.stops.forEach((stop) => stop());
      previewTookKeys(false);
      this.set({ isOpen: false, isLoading: false, hasKeys: false, isPointing: false, recordingSince: null, lastFrame: null });
      // One that is only being made is closed when it is there.
      void closePreview(view);
      void opening.then(() => closePreview(view));
    };
  }

  private async start(view: string): Promise<boolean> {
    try {
      const accent = getComputedStyle(document.documentElement).getPropertyValue("--hg-accent").trim();
      await openPreview(view, this.project, this.rules(), accent);
      if (this.view !== view) return false;
      await askPreview(view, "keys", { keys: previewKeys(bindings()) });
      this.set({ isOpen: true });
      return true;
    } catch {
      if (this.view === view) this.set({ problem: Words.unreachable });
      return false;
    }
  }

  private async begin(view: string, opening: Promise<boolean>): Promise<void> {
    this.set({ isLooking: true });
    await Promise.all([this.look(), this.lookAtProof(), this.lookAtModels(), opening]);
    if (this.view !== view) return;
    this.set({ isLooking: false });
    await this.follow();
    const { url, info } = this.get();
    const first = this.wanted ?? url ?? info?.url;
    this.wanted = null;
    if (first) await this.go(first);
    await this.lookAtCookies();
    if (this.view !== view || !this.get().isOpen) return;

    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible" && (document.hasFocus() || this.get().hasKeys)) void this.look().then(() => this.follow()).then(() => this.goToRunning());
    }, LOOK_AGAIN);
    const socket = new ManagedSocket(
      { kind: "session", id: this.session.id },
      {
        onOpen: () => socket.sendJson({ type: "preview_attached", preview_rpc: true }),
        onMessage: (raw) => {
          if (!raw.includes('"browser_command"')) return;
          const event = JSON.parse(raw) as BrowserCommand;
          if (event.type === "browser_command") void this.answer(event);
        },
      },
    );
    this.stops.push(() => window.clearInterval(timer), () => socket.close());
  }

  /** Asks the browser that is there now, once it is ready. */
  private async ask<What extends Parameters<typeof askPreview>[1]>(what: What, args?: Record<string, unknown>) {
    const view = this.view;
    if (!view || !(await this.ready) || this.view !== view) throw new Error("gone");
    return askPreview(view, what, args);
  }

  /** The same where nobody waits for an answer. */
  tell(what: Parameters<typeof askPreview>[1], args?: Record<string, unknown>): void {
    void this.ask(what, args).catch(() => {});
  }

  // What may be opened

  private get ports(): number[] {
    const { info, isUnsupported } = this.get();
    return [...new Set([...(info?.project_ports ?? []), ...(info?.port ? [info.port] : []), ...(isUnsupported ? this.typedPorts : [])])];
  }

  private rules(): PreviewRules {
    const { info, allowed } = this.get();
    return { ports: this.ports, origins: together(info?.allowed_origins ?? [], allowed, this.visit ? [this.visit] : []), blocked: this.modelsPort ? [this.modelsPort] : [] };
  }

  /** Tells the browser what it may reach now. A page that it may not reach any more is gone. */
  private async follow(): Promise<void> {
    const isAllowed = await this.ask("rules", { rules: this.rules() }).catch(() => true);
    if (isAllowed !== false) return;
    this.cancelRecording();
    this.set({ url: null, address: "", lastFrame: null, isLoading: false, problem: Words.portRefused });
  }

  /** An app that starts again, or only now, is opened as long as nobody typed something else. */
  private async goToRunning(): Promise<void> {
    const { url, address, info } = this.get();
    if (!url && !address && info?.url) await this.go(info.url);
  }

  private async look(): Promise<void> {
    try {
      this.set({ info: await api.getPreview(this.session.id), isUnsupported: false });
    } catch (error) {
      if (isOld(error)) this.set({ isUnsupported: true });
      else if (this.get().isLooking) this.set({ problem: wordsOf(error) });
    }
  }

  private async lookAtModels(): Promise<void> {
    const settings = await api.getSettings().catch(() => null);
    this.modelsPort = localPort(settings?.lm_studio_url);
  }

  lookAtProof = async (): Promise<void> => {
    try {
      this.set({ proof: await api.getProof(this.session.id), isProofUnsupported: false, proofProblem: null });
    } catch (error) {
      this.set(isOld(error) ? { isProofUnsupported: true } : { proofProblem: wordsOf(error) });
    }
  };

  // Going places

  go = async (raw: string): Promise<void> => {
    const text = raw.trim();
    if (!text) return;
    let url: string;
    try {
      url = new URL(text.includes("://") ? text : `http://${text}`).href;
    } catch {
      return this.set({ problem: Words.portRefused });
    }
    const port = localPort(url);
    if (this.get().isUnsupported && port) {
      this.typedPorts.push(port);
      await this.follow();
    }
    this.isReloadingItself = false;
    try {
      const state = await this.ask("go", { url });
      this.set((now) => ({ ...state, url, address: url, problem: null, reloadNote: null, sawSignIn: now.sawSignIn || isSignedIn(now) }));
    } catch (error) {
      this.set({ problem: error === "refused" ? Words.portRefused : Words.unreachable });
    }
  };

  /** Shows a page that another part of the app asked for, also if the panel opens only now. */
  request(url: string): void {
    if (this.get().isOpen && !this.get().isLooking) void this.go(url);
    else this.wanted = url;
  }

  reload = async (isByItself = false): Promise<void> => {
    const { url, address } = this.get();
    this.isReloadingItself = isByItself;
    this.set((now) => ({ reloadNote: null, ...(!isByItself && { problem: null, sawSignIn: now.sawSignIn || isSignedIn(now) }) }));
    if (url) await this.ask("reload").catch(() => this.set({ problem: Words.unreachable }));
    else if (!isByItself) await this.go(address);
  };

  // What the browser says

  private hear(news: PreviewNews): void {
    switch (news.news) {
      case "state":
        return this.hearState(news.state, news.outcome);
      case "entries": {
        // Nothing of a page that somebody signed in to is kept.
        const now = this.get();
        if (isSignedIn(now) || now.sawSignIn) return;
        return this.set({
          console: added(now.console, news.console.map((one) => consoleEntry(one))),
          network: added(now.network, news.network.flatMap((one) => networkEntry(one) ?? [])),
        });
      }
      case "hot":
        return this.reloads.noteHot();
      case "pin":
        return void this.takePin(news.pin);
      case "key":
        return this.press(news.name);
      case "leave":
        return this.onLeave(news.back);
      case "focus":
        previewTookKeys(news.on);
        return this.set({ hasKeys: news.on });
      case "film":
        return void this.stopRecording(news.limit === "time" ? Words.recordingLimit : Words.recordingTooLarge);
    }
  }

  /** The app took a key while somebody typed in the page. Where something else gets the cursor, the keys follow it. */
  private press(name: string): void {
    const before = document.activeElement;
    if (name === FIND) this.set({ isFinding: true });
    else runCommand(name as AppCommand);
    window.setTimeout(() => {
      if (document.activeElement !== before) this.tell("leave");
    }, 100);
  }

  private hearState(state: PreviewState, outcome: Extract<PreviewNews, { news: "state" }>["outcome"]): void {
    const isNew = state.page !== this.page;
    this.page = state.page;
    this.set((now) => ({
      isLoading: state.isLoading,
      canGoBack: state.canGoBack,
      canGoForward: state.canGoForward,
      // What somebody types into the field stays while the same page goes on.
      ...(state.url && state.url !== now.url && { url: state.url, address: state.url }),
      ...(isNew && state.isLoading && { reloadNote: null }),
    }));
    if (outcome === "refused") return this.set({ problem: Words.portRefused });
    if (outcome === "unreachable") return this.set(this.isReloadingItself ? { reloadNote: Words.reloadFailed } : { problem: Words.unreachable });
    if (outcome === "gone") return void this.reopen();
    if (outcome !== "finished" || !state.url) return;
    this.set((now) => ({ problem: null, sawSignIn: now.sawSignIn || isSignedIn(now) }));
    void this.lookAtCookies().then(() => !isSignedIn(this.get()) && this.set({ sawSignIn: false }));
    void this.picture({ edge: 960, quality: 0.8 }).then((picture) => picture && this.set({ lastFrame: picture.dataUrl }));
  }

  /** The browser itself ended. The new one is empty, and only the address is left. */
  private async reopen(): Promise<void> {
    const view = this.view;
    if (!view) return;
    this.cancelRecording();
    this.set({ isOpen: false, isLoading: false, url: null, canGoBack: false, canGoForward: false, problem: Words.unreachable });
    this.page = 0;
    this.ready = this.start(view);
    await this.ready;
  }

  picture(shape: { edge: number; quality: number; crop?: number[]; view?: number[] }): Promise<PreviewPicture | null> {
    return this.ask("picture", shape).catch(() => null);
  }

  // Finding words

  find = async (back = false, isNew = false): Promise<void> => {
    const { words } = this.get();
    const isFound = await this.ask("find", { text: words, back, isNew }).catch(() => true);
    if (words === this.get().words) this.set({ isMissing: words !== "" && !isFound });
  };

  endFind = (): void => {
    this.set({ isFinding: false, words: "", isMissing: false });
    this.tell("find", { text: "", back: false, isNew: true });
  };

  // Pointing

  private async takePin(raw: Record<string, unknown>): Promise<void> {
    const id = this.session.id;
    const isFull = () => pinsOf(id).length >= MOST_PINS;
    if (isFull()) return this.set({ pinProblem: Words.pinLimit });
    this.set({ pinProblem: null });
    const { url } = this.get();
    const pointed = readPointed(raw);
    await this.lookAtCookies();
    const mayShow = () => !isSignedIn(this.get()) && !this.get().sawSignIn;
    const crop = pointed.file || pointed.isSensitive || !mayShow() ? null : cropOf(pointed);
    const picture = crop && (await this.picture({ edge: 256, quality: 0.72, crop, view: pointed.view! }));
    if (url !== this.get().url || !this.view) return;
    if (isFull()) return this.set({ pinProblem: Words.pinLimit });
    putPinsOf(id, [...pinsOf(id), pinFrom(pointed, picture && mayShow() ? picture.dataUrl : null)]);
  }

  // Signing in

  /** The sites of the cookies that are there. Of a cookie only its site is looked at. */
  private async lookAtCookies(): Promise<void> {
    const cookies = await this.ask("sites").catch(() => null);
    if (!cookies) return;
    const { confirmed, allowed, info } = this.get();
    const known = together(confirmed, allowed, info?.allowed_origins ?? []).filter((one) => normalOrigin(one));
    const found = signedInSites(cookies, this.ports, known);
    if (found.join() !== this.get().found.join()) this.set({ found });
    if (found.length) this.set({ sawSignIn: true, console: EMPTY, network: EMPTY });
    for (const origin of found.filter((one) => !this.get().confirmed.includes(one))) {
      try {
        await this.tellSignIn(origin, true);
      } catch (error) {
        // It still counts as signed in here.
        if (error instanceof ApiError && error.status === 403) this.set({ signInProblem: Words.signInMissing });
      }
    }
  }

  private async tellSignIn(origin: string, active: boolean): Promise<void> {
    const answer = await api.updatePreviewSignIn({ project: this.project, session_id: this.session.id, origin, active });
    const origins = (Array.isArray(answer.origins) ? answer.origins : []).flatMap((one) => (typeof one === "string" && normalOrigin(one)) || []);
    this.set(({ confirmed }) => ({ confirmed: active ? together(confirmed, origins, [origin]) : origins.filter((one) => one !== origin) }));
  }

  signIn = async (raw: string): Promise<void> => {
    const origin = normalOrigin(raw);
    const port = localPort(origin);
    const isUnsupported = this.get().isUnsupported;
    if (!origin || (port && !isUnsupported && !this.ports.includes(port))) return this.set({ signInProblem: Words.invalidSite });
    if (port && isUnsupported) this.typedPorts.push(port);
    this.set({ isSigningIn: true, signInProblem: null });
    try {
      await this.tellSignIn(origin, true);
      this.set(({ allowed }) => ({ allowed: together(allowed, [origin]), sawSignIn: true, asksSignIn: false }));
      await this.follow();
      await this.go(origin);
    } catch (error) {
      this.set({ signInProblem: signInWords(error) });
    } finally {
      this.set({ isSigningIn: false });
    }
  };

  /** Takes what the site kept here first. Only then the helper hears that nobody is signed in there. */
  clearSignIn = async (origin: string): Promise<void> => {
    this.set({ isSigningIn: true, signInProblem: null });
    try {
      if (!(await this.ask("forget", { origin }).catch(() => false))) return this.set({ signInProblem: Words.signInKept });
      await this.tellSignIn(origin, false);
      this.set(({ found, allowed }) => ({ found: found.filter((one) => one !== origin), allowed: allowed.filter((one) => one !== origin) }));
      await this.follow();
    } catch (error) {
      this.set({ signInProblem: signInWords(error) });
    } finally {
      this.set({ isSigningIn: false });
    }
  };

  // Proof

  capture = async (kind: "before" | "after"): Promise<void> => {
    if (this.get().recordingSince || this.get().isCapturing) return;
    this.set({ isCapturing: true, proofProblem: null });
    const tree = await this.treeNow();
    const picture = this.get().url ? await this.picture({ edge: 1280, quality: 0.8 }) : null;
    if (picture && tree === this.tree) await this.keepProof(kind, tree, picture.dataUrl);
    else this.set({ proofProblem: Words.captureFailed });
    this.set({ isCapturing: false });
  };

  private async keepProof(kind: "before" | "after" | "recording", tree: string, data_url: string): Promise<void> {
    await this.lookAtCookies();
    const now = this.get();
    try {
      const proof = await api.postProof(this.session.id, { kind, tree, data_url, source: "preview", had_sign_in: isSignedIn(now) || now.sawSignIn });
      this.set({ proof, isProofUnsupported: false, proofProblem: null });
    } catch (error) {
      this.set(isOld(error) ? { isProofUnsupported: true, proofProblem: Words.updateMac } : { proofProblem: signInWords(error) });
    }
  }

  record = async (): Promise<void> => {
    const { url, isLoading, recordingSince, isCapturing } = this.get();
    if (recordingSince || isCapturing) return;
    if (!url || isLoading) return this.set({ problem: Words.openForProof });
    this.set({ isCapturing: true });
    this.recordingTree = await this.treeNow();
    try {
      await this.ask("film");
      this.set({ problem: null, recordingNote: null, recordingSince: new Date().toISOString() });
    } catch {
      this.set({ problem: Words.recordingFailed });
    } finally {
      this.set({ isCapturing: false });
    }
  };

  stopRecording = async (note: string | null = null): Promise<void> => {
    if (!this.get().recordingSince) return;
    this.set({ recordingSince: null, isCapturing: true });
    try {
      const film = await this.ask("endFilm", { keeps: true });
      this.set({ recordingNote: note });
      await this.keepProof("recording", this.recordingTree, film!);
    } catch {
      this.set({ problem: Words.recordingFailed });
    } finally {
      this.set({ isCapturing: false });
    }
  };

  private cancelRecording(): void {
    if (!this.get().recordingSince) return;
    this.set({ recordingSince: null });
    this.tell("endFilm", { keeps: false });
  }

  // What an agent asks

  private async answer(command: BrowserCommand): Promise<void> {
    const { ok, payload } = await this.carryOut(command).catch(() => REFUSED);
    await api.postBrowserResult(this.session.id, { request_id: command.request_id, ok, payload }).catch(() => {});
  }

  async carryOut({ tool, args, origin }: BrowserCommand): Promise<Answer> {
    const view = this.view;
    const before = this.get().confirmed.join();
    await this.lookAtCookies();
    const { confirmed, found, url } = this.get();
    // Somebody signed in while nobody asked. The helper decides again with that.
    if (!view || view !== this.view || before !== confirmed.join() || found.some((one) => !confirmed.includes(one))) return REFUSED;
    const here = originOf(url);
    const page = url ? `${view}-${this.page}` : null;
    if (tool === "preview_context") return { ok: true, payload: { mode: "app", origin: here, udid: null, page } };
    if (typeof args.page === "string" && args.page !== page) return REFUSED;

    switch (tool) {
      case "browser_console":
      case "browser_network": {
        const now = this.get();
        if (!origin || origin !== here || isSignedIn(now) || now.sawSignIn) return REFUSED;
        const entries = tool === "browser_console" ? recent(now.console).map(consoleAnswer) : recent(now.network).map(networkAnswer);
        return { ok: true, payload: tool === "browser_network" ? scrubbed({ entries }) : { entries } };
      }
      case "browser_look":
        try {
          return await this.lookFor(args, origin, view);
        } finally {
          if (this.visit) {
            this.visit = null;
            await this.follow();
          }
        }
      case "browser_click":
      case "browser_type":
        return this.run(tool, args, origin);
      case "browser_screenshot": {
        if (!origin || origin !== here || this.get().isLoading) return NOT_OPEN;
        const picture = await this.picture({ edge: 1280, quality: 0.8 });
        const label = typeof args.label === "string" ? args.label : "";
        return { ok: picture !== null, payload: { url, label, captured: picture !== null, ...(picture && { width: picture.width, height: picture.height }) } };
      }
      default:
        return { ok: false, payload: { error: `Unsupported browser command: ${tool}` } };
    }
  }

  private async lookFor(args: Record<string, unknown>, origin: string | null, view: string): Promise<Answer> {
    if (args.size === "window" || args.size === "tablet" || args.size === "phone") this.set({ size: args.size });
    if (typeof args.url === "string" && args.url) {
      if (args.approvedVisit === true && origin?.startsWith("https://") && originOf(args.url) === origin) {
        this.visit = origin;
        await this.follow();
      }
      if (!origin || originOf(args.url) !== origin) return REFUSED;
      await this.go(args.url);
      for (let wait = 0; wait < 90 && this.view === view && this.get().isLoading; wait += 1) await pause(100);
    }
    if (this.view !== view || this.get().isLoading || this.get().problem) return REFUSED;
    return this.run("browser_look", args, origin);
  }

  private async run(tool: string, args: Record<string, unknown>, origin: string | null): Promise<Answer> {
    if (!origin || originOf(this.get().url) !== origin || this.get().isLoading) return REFUSED;
    const answer = (await this.ask("run", { tool, args, origin })) as Partial<Answer> | null;
    return { ok: answer?.ok ?? answer !== null, payload: scrubbed(answer?.payload ?? answer) };
  }
}

/** The port that the status line names. */
export function runningPort({ info, url }: Pick<State, "info" | "url">): number | null {
  if (info?.port) return info.port;
  const port = localPort(url);
  return port && info?.project_ports.includes(port) ? port : null;
}

export const siteOfAddress = (url: string | null): string => {
  const origin = originOf(url);
  return origin && (origin.startsWith("https:") || isLoopback(new URL(origin).hostname)) ? origin : "";
};
