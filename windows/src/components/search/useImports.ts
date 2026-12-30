import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../../api/client";
import { app, putSession, refresh, useApp } from "../../state/app";
import { showSession, win } from "../../state/window";
import { confirmed } from "../SureModal";
import { groupsOf, isFileGone, NO_SUMMARY, problemOf, readPage, type Conversation, type ImportsPage } from "./imports";

const PAGE = 50;
const LOAD_FAILED = "Couldn’t load the scanned conversation list. Your original files are unchanged.";
const SCAN_FAILED = "Couldn’t finish scanning for conversations. Your original files are unchanged.";
const CONTINUE_FAILED = "Couldn’t continue this conversation. Try again.";
const COPY_FAILED = "Couldn’t open a separate copy on this computer. Update Hypergravity and try again.";
const FILE_GONE = "The original conversation file is no longer on this computer. Start with the saved summary instead.";

/** Asking again would bring the same answer. */
const isRefusal = ({ status = 0 }: { status?: number }) => status >= 400 && status < 500 && status !== 408 && status !== 429;
const pause = (time: number) => new Promise<void>((done) => window.setTimeout(done, time));

const START = {
  page: { items: [], total: 0, isScanning: false, scannedAt: null, sources: [] } as ImportsPage,
  /** Whether the search or the source left something out of the page. */
  isFiltered: false,
  hasLoaded: false,
  hasMore: false,
  isSearching: true,
  isLoadingMore: false,
  isScanning: false,
  isBusy: false,
  problem: null as string | null,
  /** The conversation whose file is gone. */
  gone: null as string | null,
  dismissed: [] as string[],
  selected: null as string | null,
  inCopy: false,
};

/** The list of conversations in other tools, the scan that fills it, and going on with one of them. */
export function useImports() {
  const isConnected = useApp((state) => state.isConnected);
  const [state, setState] = useState(START);
  const [query, setQuery] = useState("");
  const [source, setSource] = useState<string | null>(null);
  const looked = useRef({ query, source });
  const readings = useRef(0);
  const scans = useRef(0);
  const put = useCallback((change: Partial<typeof START>) => setState((now) => ({ ...now, ...change })), []);

  const take = useCallback((page: ImportsPage, isNext = false) => {
    setState((now) => {
      const items = [...new Map([...(isNext ? now.page.items : []), ...page.items].map((item) => [item.id, item])).values()];
      const isThere = items.some((item) => item.id === now.selected);
      return {
        ...now,
        page: { ...page, items },
        hasLoaded: true,
        hasMore: page.items.length > 0 && items.length < page.total,
        isFiltered: looked.current.query !== "" || looked.current.source !== null,
        ...(isThere ? {} : { selected: groupsOf(items)[0]?.items[0].id ?? null, inCopy: false, gone: null }),
      };
    });
  }, []);

  const ask = useCallback(async (offset = 0) => {
    const { query, source } = looked.current;
    return readPage(await api.listImports({ q: query || undefined, source: source ?? undefined, offset, limit: PAGE }));
  }, []);

  /** Follows a scan until it is over. `request` is the one that was started here. */
  const follow = useCallback(async (request?: Promise<unknown>) => {
    const mine = ++scans.current;
    const isOver = () => mine !== scans.current;
    let failure: unknown = null;
    let isAnswered = !request;
    const answer = request?.catch((error) => (failure = error)).then(() => (isAnswered = true));
    put({ isScanning: true });
    for (let misses = 0; misses < 4; ) {
      await (isAnswered || !answer ? pause(350 * 2 ** misses) : Promise.race([answer, pause(350)]));
      if (isOver()) return;
      const reading = readings.current;
      try {
        const page = await ask();
        if (isOver()) return;
        misses = 0;
        if (reading === readings.current) take(page);
        if (page.isScanning) failure = null;
        else if (isAnswered) break;
      } catch (error) {
        misses += 1;
        failure ??= error;
        if (error instanceof ApiError && isRefusal(error)) break;
      }
    }
    if (isOver()) return;
    const isElsewhere = failure instanceof ApiError && failure.status === 409;
    put({ isScanning: false, ...(failure && !isElsewhere ? { problem: problemOf(failure, SCAN_FAILED) } : {}) });
  }, [ask, put, take]);

  const read = useCallback(async () => {
    const mine = ++readings.current;
    put({ isSearching: true, problem: null });
    try {
      const page = await ask();
      if (mine !== readings.current) return;
      take(page);
      put({ isSearching: false });
      if (page.isScanning) void follow();
    } catch (error) {
      if (mine === readings.current) put({ isSearching: false, problem: problemOf(error, LOAD_FAILED) });
    }
  }, [ask, follow, put, take]);

  useEffect(() => {
    if (!isConnected) return;
    const next = { query: query.trim(), source };
    // Somebody is still typing.
    const isTyping = next.query !== looked.current.query;
    looked.current = next;
    readings.current += 1;
    put({ isSearching: true });
    const timer = window.setTimeout(() => void read(), isTyping ? 180 : 0);
    return () => window.clearTimeout(timer);
  }, [isConnected, put, query, read, source]);

  useEffect(
    () => () => {
      readings.current += 1;
      scans.current += 1;
    },
    []
  );

  const more = async () => {
    if (state.isLoadingMore) return;
    const reading = readings.current;
    put({ isLoadingMore: true });
    try {
      const page = await ask(state.page.items.length);
      if (reading === readings.current) take(page, true);
    } catch (error) {
      put({ problem: problemOf(error, LOAD_FAILED) });
    }
    put({ isLoadingMore: false });
  };

  const scan = () => {
    put({ problem: null, gone: null, dismissed: [] });
    void follow(api.scanImports());
  };
  const cancelScan = () => {
    scans.current += 1;
    put({ isScanning: false });
  };

  const clear = async () => {
    put({ problem: null });
    const isDone = await confirmed(
      { title: "Clear scanned conversation list?", confirmLabel: "Clear list", destructive: true, check: { method: "DELETE", path: "/api/imports/index" } },
      (code) => api.clearImportIndex(code)
    );
    if (!isDone) return;
    readings.current += 1;
    looked.current = { query: "", source: null };
    setQuery("");
    setSource(null);
    setState({ ...START, hasLoaded: true, isSearching: false });
  };

  const open = (id: string) => {
    void refresh();
    win.set({ isImporting: false });
    showSession(id);
  };
  const goOn = async (item: Conversation) => {
    if (state.isBusy) return;
    const isGone = state.gone === item.id && item.summary !== "";
    if (!isGone && item.session && app.get().sessions.some((one) => one.id === item.session)) return open(item.session);
    const inCopy = state.inCopy && canCopy(item, state.gone);
    put({ isBusy: true, problem: null });
    try {
      const reply = await api.continueImport(item.id, inCopy || isGone ? { own_copy: inCopy, use_summary: isGone } : null);
      if (inCopy && !reply.already_existed && reply.resume_kind === "native") return put({ isBusy: false, problem: COPY_FAILED });
      put({ isBusy: false });
      putSession(reply.session);
      open(reply.session.id);
    } catch (error) {
      put({ isBusy: false, ...(isFileGone(error) ? { gone: item.id, problem: item.summary ? FILE_GONE : NO_SUMMARY } : { problem: problemOf(error, CONTINUE_FAILED) }) });
    }
  };

  const groups = useMemo(() => groupsOf(state.page.items), [state.page.items]);
  const items = groups.flatMap((group) => group.items);
  const select = (id: string) => put(id === state.selected ? {} : { selected: id, inCopy: false, gone: null });
  const move = (step: number) => {
    const next = items[Math.min(Math.max(items.findIndex((item) => item.id === state.selected) + step, 0), items.length - 1)];
    if (next) select(next.id);
  };

  return {
    ...state,
    groups,
    query,
    source,
    selected: items.find((item) => item.id === state.selected) ?? null,
    hasBeenScanned: state.page.scannedAt !== null || state.page.total > 0,
    setQuery,
    setSource,
    read,
    more,
    scan,
    cancelScan,
    clear,
    goOn,
    select,
    move,
    setInCopy: (inCopy: boolean) => put({ inCopy }),
    dismissProblem: () => put({ problem: null }),
    dismissSource: (id: string) => put({ dismissed: [...state.dismissed, id] }),
  };
}

export type Imports = ReturnType<typeof useImports>;

/** Only Claude Code goes on in another folder. */
export const canCopy = (item: Conversation, gone: string | null): boolean => item.source === "claude" && item.isNative && gone !== item.id;
